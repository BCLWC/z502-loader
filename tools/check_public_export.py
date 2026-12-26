#!/usr/bin/env python3
"""Check the public z502-loader source tree for forbidden binaries, keys, or personal paths."""
from __future__ import annotations

from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_SUFFIXES = {
    '.bi', '.bin', '.img', '.raw', '.zplugin', '.z63diff', '.z50diff',
    '.key', '.pem', '.elf', '.o', '.a', '.so', '.dylib', '.exe', '.ppm', '.dump',
}
FORBIDDEN_PATTERNS = [
    (re.compile(r'/Users/[^\s"\']+'), 'personal /Users/ path'),
    (re.compile(r'/home/[^\s"\']+'), 'personal /home/ path'),
    (re.compile(r'BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY'), 'private key material'),
    (re.compile(r'ghp_[A-Za-z0-9]{20,}'), 'GitHub token'),
]
SKIP_DIRS = {'.git', '__pycache__', 'build', 'out', 'dist'}


def main() -> int:
    violations: list[str] = []
    checked = 0
    for path in sorted(ROOT.rglob('*')):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        checked += 1
        if path.suffix.lower() in FORBIDDEN_SUFFIXES:
            violations.append(f'{rel}: forbidden binary suffix {path.suffix}')
            continue
        if path.stat().st_size > 2 * 1024 * 1024:
            violations.append(f'{rel}: file exceeds 2 MiB public export cap')
            continue
        if rel.as_posix() == 'tools/check_public_export.py':
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            violations.append(f'{rel}: unexpected non-UTF-8 binary file')
            continue
        for pat, desc in FORBIDDEN_PATTERNS:
            m = pat.search(text)
            if m:
                violations.append(f'{rel}: {desc} ({m.group(0)[:48]!r})')
    if violations:
        print(f'FAIL: {len(violations)} violation(s) across {checked} files:', file=sys.stderr)
        for v in violations:
            print(f'  - {v}', file=sys.stderr)
        return 1
    print(f'PASS: 0 violations across {checked} files')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
