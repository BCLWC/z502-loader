#!/usr/bin/env python3
"""Verify Nikon Z50II (C1.03) one-time NOR loader inside z50ii-qemu."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import time

STAGES = (
    'NONE', 'LOADER_READ', 'CORE_ENTERED', 'PORT_READ', 'PORT_VALIDATE',
    'PORT_COPY', 'PORT_INSTALL', 'PORT_ATTACH', 'COMPLETE', 'ATTACH_DEFERRED',
)
RESULTS = (
    'OK', 'ARGUMENT', 'STATE', 'CAPABILITY', 'BUDGET', 'BUSY', 'STALE',
    'TIMEOUT', 'IO', 'BOUNDS', 'INTEGRITY', 'CLOSE', 'EMPTY', 'INTERRUPTED',
)


def decode(data: bytes) -> dict:
    n = min(len(data) // 4, 18)
    w = struct.unpack_from(f'<{n}I', data)
    out = {
        'phase': w[0],
        'gate': w[1],
        'drive': chr(w[4] & 255) if (w[4] >> 8) == 0x465844 else None,
        'stage': w[5],
        'stage_name': STAGES[w[5]] if w[5] < len(STAGES) else 'UNKNOWN',
        'result': w[6],
        'result_name': RESULTS[w[6]] if w[6] < len(RESULTS) else 'UNKNOWN',
        'abi': w[7],
        'flags': hex(w[8]),
        'progress': w[9],
        'alias': hex(w[10] + (w[11] << 32)),
        'mount': w[12],
        'events': hex(w[13]),
        'pending_mount': w[14],
        'open_trace': w[15],
        'seen_shutdown': w[16],
    }
    if n >= 18:
        out['power_diag'] = hex(w[17])
    return out


def parse_hmp_words(text: str, count: int) -> list[int]:
    return [int(x, 16) for x in re.findall(r'0x([0-9a-fA-F]{8})', text)][:count]


def run_qemu(args: argparse.Namespace) -> dict:
    qemu_bin = args.qemu.resolve()
    fw_dir = args.fw_dir.resolve()
    eg_path = args.eg.resolve()
    with tempfile.TemporaryDirectory(prefix='z502ld_', dir='/tmp') as tmp_str:
        tmp = Path(tmp_str)
        snor_copy = tmp / 'snor_user.bin'
        nand_copy = tmp / 'nand.img'
        sock = tmp / 'qmp.sock'
        ppm = tmp / 'frame.ppm'
        serial_log = tmp / 'serial.log'
        stderr_log = tmp / 'stderr.log'
        shutil.copyfile(fw_dir / 'snor_user.bin', snor_copy)
        shutil.copyfile(fw_dir / 'nand.img', nand_copy)

        machine = (
            f'nikon-z63,loader={fw_dir / "LOADER"}'
            f',snor-user={snor_copy},nand={nand_copy}'
            f',mcu-image={fw_dir / "ex2295_010300.bi"}'
            ',mcu-wires=B14=a3:2+E3=a3:3+D12=a4:3+G6=a4:7+D7=a3:7'
            ',mcu-capture-sync=on,gfx-skip-unmodelled=on'
            f',scanout-dump={ppm}'
        )
        cmd = [
            str(qemu_bin), '-machine', machine,
            '-cpu', 'cortex-a53', '-smp', '4,maxcpus=5',
            '-bios', str(eg_path),
            '-display', 'none',
            '-action', 'shutdown=pause',
            '-serial', f'file:{serial_log}',
            '-qmp', f'unix:{sock},server,nowait',
        ]
        if args.sd:
            sd_copy = tmp / 'sd_card.raw'
            shutil.copyfile(args.sd.resolve(), sd_copy)
            cmd += ['-drive', f'if=sd,file={sd_copy},format=raw']
        samples = []
        with open(stderr_log, 'wb') as ef:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=ef)
            try:
                for _ in range(150):
                    if proc.poll() is not None:
                        raise RuntimeError(f'QEMU exited early rc={proc.returncode}')
                    if sock.exists():
                        break
                    time.sleep(0.1)
                if not sock.exists():
                    raise RuntimeError('QMP socket did not appear')

                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(15.0)
                    s.connect(str(sock))
                    f = s.makefile('rwb', buffering=0)
                    f.readline()

                    def qmp(command: str, arguments: dict | None = None):
                        req = {'execute': command}
                        if arguments:
                            req['arguments'] = arguments
                        f.write((json.dumps(req) + '\n').encode())
                        while True:
                            line = f.readline()
                            if not line:
                                raise RuntimeError('QMP EOF')
                            obj = json.loads(line)
                            if 'event' not in obj:
                                if 'error' in obj:
                                    raise RuntimeError(f'QMP error: {obj}')
                                return obj.get('return')

                    qmp('qmp_capabilities')

                    def read_ctrl() -> dict | None:
                        out = qmp('human-monitor-command', {
                            'cpu-index': 0,
                            'command-line': 'x /18wx 0x401ff000',
                        })
                        words = parse_hmp_words(out, 18)
                        if len(words) != 18:
                            return None
                        return decode(struct.pack('<18I', *words))

                    def read_payload_proof() -> list[str] | None:
                        out = qmp('human-monitor-command', {
                            'cpu-index': 0,
                            'command-line': 'x /10wx 0x401ff080',
                        })
                        words = parse_hmp_words(out, 10)
                        if len(words) != 10:
                            return None
                        return [f'{w:#010x}' for w in words]

                    def key_reports() -> list[str]:
                        if not stderr_log.exists():
                            return []
                        return [ln for ln in stderr_log.read_text(errors='ignore').splitlines()
                                if 'Z63_KEY_REPORT' in ln]

                    def press_key(name: str) -> tuple[bool, bool]:
                        n0 = len(key_reports())
                        qmp('qom-set', {'path': '/machine', 'property': 'mcu-keys', 'value': name})
                        dl = time.time() + 10.0
                        got_dn = False
                        while time.time() < dl:
                            reps = key_reports()
                            if len(reps) > n0 and any('(all idle)' not in r for r in reps[n0:]):
                                got_dn = True
                                break
                            time.sleep(0.1)
                        time.sleep(0.35)
                        n1 = len(key_reports())
                        qmp('qom-set', {'path': '/machine', 'property': 'mcu-keys', 'value': ''})
                        dl = time.time() + 10.0
                        got_up = False
                        while time.time() < dl:
                            reps = key_reports()
                            if len(reps) > n1 and any('(all idle)' in r for r in reps[n1:]):
                                got_up = True
                                break
                            time.sleep(0.1)
                        return got_dn, got_up

                    t0 = time.time()
                    booted = False
                    last_key = None
                    early_off_ctrl = None
                    while time.time() - t0 < args.boot_timeout:
                        if proc.poll() is not None:
                            raise RuntimeError(f'QEMU exited early rc={proc.returncode}')
                        ser_ok = serial_log.exists() and b"Enter 'help'" in serial_log.read_bytes()
                        key_ok = stderr_log.exists() and 'Z63_KEY_REPORT' in stderr_log.read_text(errors='ignore')
                        if not booted and ser_ok and key_ok:
                            booted = True
                            break
                        time.sleep(0.5)

                    if not booted:
                        raise RuntimeError('boot timeout waiting for Linux shell and MCU key reports')

                    t_boot = time.time()
                    last_sig = None
                    for i in range(args.dwell):
                        time.sleep(1.0)
                        cur = read_ctrl()
                        dt = round(time.time() - t_boot, 2)
                        if cur:
                            sig = (cur['phase'], cur['gate'], cur['abi'], cur['progress'],
                                   cur['events'], cur['mount'], cur['result'], cur['seen_shutdown'])
                            if sig != last_sig or i == args.dwell - 1:
                                entry = {'t': dt, **cur}
                                samples.append(entry)
                                print(json.dumps(entry), flush=True)
                                last_sig = sig
                        if args.early_power_off and cur and cur['abi'] == 3 and cur['phase'] == 1:
                            early_off_ctrl = cur
                            break

                    key_ok = None
                    if args.check_keys and not args.early_power_off:
                        key_ok = press_key('menu')
                        print(f'key_menu: down={key_ok[0]} up={key_ok[1]}', flush=True)

                    proof = read_payload_proof()
                    if proof:
                        print('payload_proof @ 0x401ff080:', json.dumps(proof), flush=True)
                    stderr_tail = stderr_log.read_text(errors='ignore').splitlines()[-25:] if stderr_log.exists() else []

                    qmp('qom-set', {'path': '/machine', 'property': 'mcu-keys', 'value': 'power=off'})
                    shutdown_status = None
                    post_off_ctrl = None
                    for _ in range(20):
                        time.sleep(0.5)
                        st = qmp('query-status')['status']
                        cur = read_ctrl()
                        if cur:
                            post_off_ctrl = cur
                        if st == 'shutdown':
                            shutdown_status = st
                            break

                    try:
                        qmp('quit')
                    except Exception:
                        pass
                    proc.wait(timeout=5)

                    return {
                        'booted_s': round(t_boot - t0, 2),
                        'samples': samples,
                        'payload_proof': proof,
                        'key_menu': key_ok,
                        'early_off_ctrl': early_off_ctrl,
                        'post_off_ctrl': post_off_ctrl,
                        'shutdown_status': shutdown_status,
                        'stderr_tail': stderr_tail,
                    }
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--control', type=Path, help='decode a 68-byte control page dump offline')
    parser.add_argument('--qemu', type=Path, help='path to qemu-system-aarch64')
    parser.add_argument('--fw-dir', type=Path, help='directory with LOADER, snor_user.bin, nand.img, ex2295_010300.bi')
    parser.add_argument('--eg', type=Path, help='patched eg2295_0103d0.bi')
    parser.add_argument('--sd', type=Path, help='virtual SD card .raw image (-drive if=sd,...)')
    parser.add_argument('--dwell', type=int, default=18, help='seconds to sample control page after boot')
    parser.add_argument('--boot-timeout', type=int, default=90, help='boot timeout in seconds')
    parser.add_argument('--check-keys', action='store_true', help='press menu key after dwell')
    parser.add_argument('--early-power-off', action='store_true', help='trigger power=off while phase==STARTED')
    parser.add_argument('--json-out', type=Path, help='write full report JSON to this path')
    args = parser.parse_args()

    if args.control:
        print(json.dumps(decode(args.control.read_bytes()[:72]), indent=2))
        return 0
    if not (args.qemu and args.fw_dir and args.eg):
        parser.error('supply --control or --qemu --fw-dir --eg')
    report = run_qemu(args)
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({
        'booted_s': report['booted_s'],
        'final': report['samples'][-1] if report['samples'] else None,
        'payload_proof': report['payload_proof'],
        'key_menu': report['key_menu'],
        'shutdown_status': report['shutdown_status'],
    }, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
