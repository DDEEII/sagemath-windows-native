"""Validate the Sage native Windows build cache without downloads.

Pass --work to point at the same folder as compile_native.py, not ucrt64/.
An offline rebuild needs the archives at their exact relative locations and
an intact Singular checkout. Run this script before preparing a fresh prefix.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


def audit(work, manifest, stage):
    counts = Counter()
    sizes = Counter()
    errors = []
    for entry in manifest['archives']:
        if stage and entry['stage'] not in stage:
            continue
        path = work / entry['path']
        try:
            size = path.stat().st_size
            if 'bytes' in entry and size != entry['bytes']:
                raise ValueError('incorrect size')
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != entry['sha256']:
                    raise ValueError('incorrect SHA-256')
            counts[entry['stage']] += 1
            sizes[entry['stage']] += size
        except (OSError, ValueError) as exc:
            errors.append(f"{entry['path']} ({exc})")
    if not stage or 'compile' in stage:
        singular = manifest['singular']
        root = work / singular['path']
        git = ['git', '--no-optional-locks', '-C', root]
        env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GIT_NO_LAZY_FETCH': '1'}
        try:
            if not (root / '.git').is_dir():
                raise ValueError('copy the Git checkout including its .git directory')
            commit = subprocess.check_output(git + ['rev-parse', 'HEAD'], text=True, env=env).strip()
            if commit != singular['commit']:
                raise ValueError(f'unexpected commit {commit}')
            if subprocess.check_output(git + ['status', '--short', '--untracked-files=all'], env=env):
                raise ValueError('checkout differs from the pinned commit')
            print(f"Singular {commit} OK")
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            errors.append(f"{singular['path']} ({exc})")
    for stage, count in counts.items():
        print(f'{stage}: {count} archives, {sizes[stage]:,} bytes OK')
    for msg in errors:
        print('ERROR', msg, file=sys.stderr)
    print(f'{sum(counts.values())} archives verified, {sum(sizes.values()):,} bytes, {len(errors)} errors')
    return int(bool(errors))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, default=Path('work'))
    parser.add_argument('--manifest', type=Path, default=Path(__file__).with_name('windows-cache.json'))
    parser.add_argument('--stage', choices=['bootstrap', 'runtime', 'compile', 'install'], nargs='+')
    args = parser.parse_args()
    sys.exit(audit(args.work, json.loads(args.manifest.read_text(encoding='utf-8')), args.stage))
