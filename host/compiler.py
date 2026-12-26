"""Build the Z50II C1.03 release loader with LLVM (clang + ld.lld / rust-lld)."""
from __future__ import annotations

import glob
from pathlib import Path
import os
import shutil
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def branch(site, destination, link=False):
    delta = destination - site
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError('out-of-range AArch64 branch')
    return struct.pack('<I', (0x94000000 if link else 0x14000000) | ((delta // 4) & 0x3ffffff))


def run(*command, timeout=120):
    res = subprocess.run(command, cwd=ROOT, timeout=timeout, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0:
        raise RuntimeError(f'command failed ({res.returncode}): {" ".join(str(c) for c in command)}\n{res.stderr}')
    return res.stdout


def _find_clang():
    for cand in (os.environ.get('Z502_CLANG'), shutil.which('clang'), '/usr/bin/clang'):
        if cand and (Path(cand).is_file() or shutil.which(cand)):
            return cand
    raise RuntimeError('clang is required (set Z502_CLANG)')


def _find_lld():
    candidates = [
        os.environ.get('Z502_LLD'),
        shutil.which('ld.lld'),
        shutil.which('rust-lld'),
    ]
    candidates.extend(sorted(glob.glob(str(Path.home() / '.rustup/toolchains/*/lib/rustlib/*/bin/rust-lld'))))
    for cand in candidates:
        if cand and (Path(cand).is_file() or shutil.which(cand)):
            return cand
    raise RuntimeError('ld.lld or rust-lld is required (set Z502_LLD)')


def _parse_elf64(data: bytes):
    if len(data) < 64 or data[:6] != b'\x7fELF\x02\x01':
        raise ValueError('expected little-endian ELF64')
    shoff = struct.unpack_from('<Q', data, 0x28)[0]
    shentsize, shnum, shstrndx = struct.unpack_from('<HHH', data, 0x3A)
    secs = []
    for i in range(shnum):
        sec = struct.unpack_from('<IIQQQQIIQQ', data, shoff + i * shentsize)
        secs.append(sec)
    strsec = secs[shstrndx]
    shstr = data[strsec[4]:strsec[4] + strsec[5]]

    def sec_name(off):
        end = shstr.find(b'\x00', off)
        return shstr[off:end].decode('ascii', errors='replace')

    sections = {}
    symbols = {}
    for s in secs:
        nm = sec_name(s[0])
        sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, _info, _align, sh_entsize = s[1:]
        sections[nm] = (sh_type, sh_flags, sh_addr, sh_offset, sh_size)
        if sh_type == 2:  # SHT_SYMTAB
            tab = secs[sh_link]
            symstr = data[tab[4]:tab[4] + tab[5]]
            ent = sh_entsize or 24
            for pos in range(sh_offset, sh_offset + sh_size, ent):
                st_name, _st_info, _st_other, _st_shndx, st_value, _st_size = struct.unpack_from('<IBBHQQ', data, pos)
                end = symstr.find(b'\x00', st_name)
                sname = symstr[st_name:end].decode('ascii', errors='replace')
                if sname:
                    symbols[sname] = st_value
    return sections, symbols


def _extract_flat(elf_bytes: bytes, loader: int, control: int):
    sections, symbols = _parse_elf64(elf_bytes)
    for forbid in ('.data', '.bss'):
        if forbid in sections and sections[forbid][4] != 0:
            raise ValueError(f'loader section {forbid} must be empty (got {sections[forbid][4]} B)')
    entry = symbols.get('fx_card_boot_entry')
    if entry != loader:
        raise ValueError(f'unexpected fx_card_boot_entry address: {entry}')
    alloc = []
    for nm, (sh_type, sh_flags, sh_addr, sh_offset, sh_size) in sections.items():
        # SHF_ALLOC (0x2) and SHT_PROGBITS (1)
        if (sh_flags & 2) and sh_type == 1 and sh_size > 0:
            alloc.append((sh_addr, sh_offset, sh_size, nm))
    if not alloc:
        raise ValueError('no allocated PROGBITS sections in loader ELF')
    alloc.sort()
    start = alloc[0][0]
    if start != loader:
        raise ValueError(f'loader image starts at {start:#x}, expected {loader:#x}')
    end = max(va + sz for va, _off, sz, _nm in alloc)
    total = end - start
    if not 0 < total <= control - loader:
        raise ValueError(f'loader image {total} B exceeds capacity {control - loader} B')
    image = bytearray(total)
    for va, off, sz, _nm in alloc:
        image[va - start:va - start + sz] = elf_bytes[off:off + sz]
    return bytes(image)


def _link_once(cc, ld, out, sources, trampoline, continuation, *, loader, control, use_lto, timeout=120):
    objects = []
    for source in (*sources, trampoline):
        obj = out / (source.stem + '.o')
        flags = [
            '-std=c11', '-Oz', '-fomit-frame-pointer', '-moutline',
            '-Wall', '-Wextra', '-Werror', '-Wconversion', '-Wshadow',
            '-DFX_FREESTANDING=1', '-DFX_RAM_TINY=1', '-ffreestanding', '-fno-builtin',
            '-mgeneral-regs-only', '-mstrict-align', '-fno-stack-protector',
            '-fno-asynchronous-unwind-tables', '-ffunction-sections', '-fdata-sections',
        ] if source.suffix == '.c' else []
        if source.suffix == '.c' and use_lto:
            flags.append('-flto')
        run(cc, '--target=aarch64-none-elf', *flags, '-I', str(ROOT / 'include'), '-I', str(out),
            '-c', str(source), '-o', str(obj), timeout=timeout)
        objects.append(obj)

    script = out / 'bootstrap.ld'
    script.write_text(f'''ENTRY(fx_card_boot_entry)
SECTIONS {{
  . = {loader:#x};
  .text : {{ KEEP(*(.text.card_boot_entry)) *(.text*) }}
  .rodata : {{ *(.rodata*) }}
  .data : {{ *(.data*) }}
  .bss : {{ *(.bss*) *(COMMON) }}
  ASSERT(. <= {control:#x}, "loader exceeds its reservation")
  ASSERT(SIZEOF(.data) + SIZEOF(.bss) == 0, "loader needs initialized storage")
  /DISCARD/ : {{ *(.comment) *(.eh_frame*) *(.note*) }}
}}
''', encoding='ascii')
    elf, binary = out / 'bootstrap.elf', out / 'bootstrap.bin'
    ld_cmd = [ld]
    if 'rust-lld' in Path(ld).name:
        ld_cmd += ['-flavor', 'gnu']
    ld_cmd += [
        '-m', 'aarch64elf', '-T', str(script), '--no-undefined', '--gc-sections',
        f'--defsym=fx_card_boot_continue={continuation:#x}',
        *(str(o) for o in objects), '-o', str(elf),
    ]
    run(*ld_cmd, timeout=timeout)
    image = _extract_flat(elf.read_bytes(), loader, control)
    binary.write_bytes(image)
    return image


def link_loader(out, trampoline, continuation, *, loader, control, timeout=120):
    cc = _find_clang()
    ld = _find_lld()
    sources = [ROOT / 'src' / name for name in ('card_boot_entry.c', 'card_boot_native.c', 'card_payload.c', 'memory.c')]
    sources.append(ROOT / 'src/platform/z50ii_c103/boot_read.c')

    try:
        return _link_once(cc, ld, out, sources, trampoline, continuation,
                          loader=loader, control=control, use_lto=True, timeout=timeout)
    except (RuntimeError, ValueError):
        # Fallback: single-TU unity build with LTO for maximum cross-TU optimization.
        unity = out / 'unity.c'
        lines = [
            f'#include "{ROOT / "src/memory.c"}"',
            f'#include "{ROOT / "src/card_payload.c"}"',
            f'#include "{ROOT / "src/platform/z50ii_c103/boot_read.c"}"',
            f'#include "{ROOT / "src/card_boot_native.c"}"',
            '#undef NATIVE',
            f'#include "{ROOT / "src/card_boot_entry.c"}"',
        ]
        unity.write_text('\n'.join(lines) + '\n', encoding='ascii')
        return _link_once(cc, ld, out, [unity], trampoline, continuation,
                          loader=loader, control=control, use_lto=True, timeout=timeout)
