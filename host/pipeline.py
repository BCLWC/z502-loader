"""Offline Nikon Z50II (C1.03) build, bounded EG edits and SAPLUGIN v6 round trips."""
from __future__ import annotations

from binascii import crc_hqx
import json
from pathlib import Path
import tomllib

from compiler import branch, link_loader
from file_io import read_bounded, sha
from zplugin import HEADER_V6, RECORD_V6, inspect_zplugin, serialize_v6


def encoded(obj):
    return (json.dumps(obj, sort_keys=True, indent=2) + '\n').encode()


# New profiles must pass the layout, ABI, and SHA-256 checks below.
REVIEWED_PROFILES = {
    ('Z50II', 0x00010003): '7565475fcfe79d8c4083a15b103aa5b51f95aef092eb29b858a0afee32497415',
}


def profile(path):
    p = tomllib.loads(read_bounded(path, 65536).decode())
    pin = REVIEWED_PROFILES.get((p['model'], p['firmware']))
    if not pin:
        raise ValueError('unsupported target')
    if (p['arena'], p['loader'] - p['arena'], p['control']) != (0x401a0000, 0x5d000, 0x401ff000):
        raise ValueError('profile disagrees with the C loader ABI')
    if not (0 < p['base'] <= p['arena'] and
            p['control'] + 4096 <= p['dispatch'] <= p['base'] + p['body_bytes'] - 16 and
            p['dispatch'] % 4 == 0 and p['original_word'] == 0xa9bc63f9):
        raise ValueError('invalid dispatch or EG layout')
    if Path(p['member']).name != p['member'] or not p['member']:
        raise ValueError('expected simple firmware filename')
    if (p.get('loader_abi'), p.get('payload_abi'), p.get('boot_drives')) != (3, 1, ['A']):
        raise ValueError('unsupported ABI or drive order')
    if p.get('has_crc16_trailer', False) is not False:
        raise ValueError('Z50II C1.03 EG member has no CRC16 trailer')
    if sha(encoded(p)) != pin:
        raise ValueError('unreviewed profile changes, check the audited profile')
    return p


def build(p, out, eg):
    extra = 2 if p.get('has_crc16_trailer', False) else 0
    original = read_bounded(eg, p['body_bytes'] + extra)
    digest = sha(stock_body(p, original))
    identity = ','.join(str(b) for b in bytes.fromhex(digest))
    tag = digest[:6].upper()
    out.mkdir(parents=True, exist_ok=False)
    out = out.resolve()
    fields = ''.join(f'#define FX_BOOT_{k} {v:#x}\n' for k, v in p['native'].items())
    (out / 'card_boot_profile.h').write_text(
        '#ifndef FX_CARD_BOOT_PROFILE_H\n#define FX_CARD_BOOT_PROFILE_H\n'
        '#include <stdint.h>\n' + fields +
        f'#define FX_BOOT_DDR_MIN UINT64_C({p["ddr_min"]:#x})\n'
        f'#define FX_BOOT_DDR_MAX UINT64_C({p["ddr_max"]:#x})\n'
        f'#define FX_BOOT_TARGET "P_{tag}"\n'
        f'static const uint8_t fx_boot_application_sha[32] = {{{identity}}};\n' + r"""
#define FX_BOOT_EXPEED7 1
#define FX_BOOT_NON_BLOCKING_BOOT 1
#define FX_BOOT_DRIVE 'A'
#define FX_BOOT_LAST_DRIVE 'A'
#define FX_BOOT_PAYLOAD_PATH "A:\\FENESTRA\\BOOT.BIN"
#define FX_BOOT_ASYNC 1
#endif
""", encoding='ascii')
    asm = out / 'boot_trampoline.S'
    asm.write_text(f""".section .text.card_boot_entry,"ax",%progbits
.global fx_card_boot_entry
fx_card_boot_entry:
b fx_card_boot_dispatch
.text
.global fx_card_boot_original
fx_card_boot_original:
.inst {p['original_word']:#x}
b fx_card_boot_continue
""", encoding='ascii')
    raw = link_loader(out, asm, p['dispatch'] + 4, loader=p['loader'], control=p['control'])
    result = manifest(p, raw, digest)
    (out / 'bootstrap.json').write_bytes(encoded(result))
    return result


def manifest(p, raw, digest):
    return dict(
        profile_sha256=sha(encoded(p)),
        loader_sha256=sha(raw),
        loader_bytes=len(raw),
        loader_va=hex(p['loader']),
        hook_va=hex(p['dispatch']),
        branch_le=branch(p['dispatch'], p['loader']).hex(),
        capacity=p['control'] - p['loader'],
        loader_abi=p['loader_abi'],
        payload_abi=p['payload_abi'],
        boot_drives=p['boot_drives'],
        target='P_' + digest[:6].upper(),
        application_sha256=digest,
        includes_crc16=False,
        has_crc16_trailer=bool(p.get('has_crc16_trailer', False)),
    )


def stock_body(p, data):
    has_crc = bool(p.get('has_crc16_trailer', False))
    expected_len = p['body_bytes'] + (2 if has_crc else 0)
    if len(data) != expected_len or sha(data) != p['member_sha256']:
        raise ValueError('expected exact original Z50II C1.03 EG member')
    if has_crc and crc_hqx(data, 0):
        raise ValueError('expected valid CRC16 trailer')
    site = p['dispatch'] - p['base']
    if (sha(data[site:site + 16]) != p['dispatch_sha256'] or
            data[site:site + 4] != p['original_word'].to_bytes(4, 'little') or
            any(data[p['arena'] - p['base']:p['control'] + 4096 - p['base']])):
        raise ValueError('dispatcher or reserved area differs')
    return data[:-2] if has_crc else data


def windows(p):
    base = p['base']
    return p['loader'] - base, p['control'] - base, p['dispatch'] - base


def member(p, body):
    if p.get('has_crc16_trailer', False):
        return bytes(body) + crc_hqx(body, 0).to_bytes(2, 'big')
    return bytes(body)


def validate_changes(p, original, edited):
    start, end, hook = windows(p)
    if (len(edited) != len(original) or edited[:start] != original[:start] or
            edited[end:hook] != original[end:hook] or edited[hook + 4:] != original[hook + 4:] or
            edited[start:end] == original[start:end] or
            edited[hook:hook + 4] != branch(p['dispatch'], p['loader'])):
        raise ValueError('expected only loader and dispatch changes')


def insert(p, original, path):
    start, end, hook = windows(p)
    raw = read_bounded(path, end - start)
    if not raw or json.loads(read_bounded(path.with_suffix('.json'), 4096)) != manifest(p, raw, sha(original)):
        raise ValueError('binary and build manifest disagree')
    body = bytearray(original)
    body[start:start + len(raw)] = raw
    body[hook:hook + 4] = branch(p['dispatch'], p['loader'])
    validate_changes(p, original, body)
    return bytes(body)


def replay(p, original, patch):
    has_crc = bool(p.get('has_crc16_trailer', False))
    header = inspect_zplugin(patch)
    if header['version'] != 6:
        raise ValueError('expected a single SAPLUGIN v6 patch')
    full = has_crc and header['region_bytes'] == len(original) + 2
    source = member(p, original) if full else original
    info = inspect_zplugin(patch, original=source)
    if (info['version'] != 6 or info['vendor'] != 'Nikon' or info['model'] != p['model'] or
            int(info['firmware_u32'], 16) != p['firmware'] or info['region'] != 'nor-eg' or
            not info['replayed']):
        raise ValueError('expected Z50II C1.03 nor-eg SAPLUGIN v6')
    body = bytearray(original)
    start, end, hook = windows(p)
    for i in range(info['records']):
        _, size, pos, data, _, _ = RECORD_V6.unpack_from(patch, HEADER_V6.size + i * RECORD_V6.size)
        if not (start <= pos < pos + size <= end or hook <= pos < pos + size <= hook + 4):
            raise ValueError('record outside loader or dispatch')
        body[pos:pos + size] = patch[data:data + size]
    validate_changes(p, original, body)
    if sha(body + source[-2:] if full else body) != info['result_sha256']:
        raise ValueError('replay digest mismatch')
    return bytes(body)


def plugin(p, original, edited):
    start, end, hook = windows(p)
    patch = serialize_v6(
        vendor='Nikon',
        model=p['model'],
        firmware=p['firmware'],
        region='nor-eg',
        original=original,
        patched=edited,
        spans=[(start, end), (hook, hook + 4)],
    )
    if replay(p, original, patch) != edited:
        raise ValueError('zplugin round trip differs')
    return patch
