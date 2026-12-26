#!/usr/bin/env python3
"""Nikon Z50II (C1.03) offline card loader tools."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'host'))
import pipeline as api
from file_io import atomic_new, read_bounded, sha
from zplugin import inspect_zplugin


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest='command', required=True)
    for name, description in (
        ('build', 'compile bootstrap.bin and its manifest'),
        ('zplugin', 'generate an AnyZCam SAPLUGIN v6 patch'),
        ('inject', 'write a patched EG member'),
        ('inspect', 'inspect a .zplugin patch without applying it'),
    ):
        sub = commands.add_parser(name, help=description)
        if name == 'inspect':
            sub.add_argument('patch', type=Path)
            continue
        sub.add_argument('--profile', type=Path, required=True)
        sub.add_argument('--eg', type=Path, required=True)
        sub.add_argument('--output', type=Path, required=True)
        if name == 'inject':
            group = sub.add_mutually_exclusive_group(required=True)
            group.add_argument('--loader', type=Path)
            group.add_argument('--zplugin', type=Path)
        if name == 'zplugin':
            sub.add_argument('--loader', type=Path, required=True)
    args = cli.parse_args()
    if args.command == 'inspect':
        return inspect_zplugin(read_bounded(args.patch))
    p = api.profile(args.profile)
    out = args.output
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    if args.command == 'build':
        return api.build(p, out, args.eg)
    extra = 2 if p.get('has_crc16_trailer', False) else 0
    stock = api.stock_body(p, read_bounded(args.eg, p['body_bytes'] + extra))
    if args.loader:
        body = api.insert(p, stock, args.loader)
    else:
        body = api.replay(p, stock, read_bounded(args.zplugin, 1024 * 1024))
    if args.command == 'zplugin':
        data = api.plugin(p, stock, body)
    else:
        data = api.member(p, body)
    atomic_new(out, data)
    return dict(output=str(out), bytes=len(data), sha256=sha(data))


if __name__ == '__main__':
    try:
        print(json.dumps(main(), indent=2))
    except (OSError, ValueError, KeyError, RuntimeError, ImportError, subprocess.SubprocessError) as exc:
        sys.exit(f'error: {exc}')
