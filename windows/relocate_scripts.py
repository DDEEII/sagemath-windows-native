"""Relocate distlib console scripts and their metadata in the pinned portable base."""

import argparse
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import zipfile


def install(root):
    site = root / 'lib/python3.14/site-packages'
    launcher = (site / 'pip/_vendor/distlib/t64.exe').read_bytes()
    if hashlib.sha256(launcher).hexdigest() != '81a618f21cb87db9076134e70388b6e9cb7c2106739011b6a51772d22cae06b7':
        raise RuntimeError('Unexpected base distlib launcher')
    relocated = b'#!<launcher_dir>\\python-utf8.exe'
    changed = {}
    for p in (root / 'bin').glob('*.exe'):
        with p.open('rb') as f:
            if f.read(len(launcher)) != launcher:
                continue
            line = f.readline().rstrip(b'\r\n')
            payload = f.read()
        if line != relocated:
            if not re.fullmatch(rb'#![A-Za-z]:[/\\][^\r\n]+[/\\]bin[/\\]python3\.exe', line):
                raise RuntimeError(f'Unexpected console launcher: {p.name}')
            with zipfile.ZipFile(io.BytesIO(payload)) as z:
                if z.namelist() != ['__main__.py'] or z.testzip():
                    raise RuntimeError(f'Unexpected console entry point: {p.name}')
            p.write_bytes(launcher + relocated + b'\n' + payload)
        changed['../../../bin/' + p.name] = p
    if len(changed) != 61:
        raise RuntimeError(f'Expected 61 distlib launchers, found {len(changed)}')
    for name in ('closure', 'handle_error'):
        for p in (site/'cypari2').glob(name + '.*.pyd'):
            changed[p.relative_to(site).as_posix()] = p
    # A file URL pointing into the original builder's private wheel directory
    # is not a usable installation source on the end user's computer.
    removed = 0
    for record in site.glob('*.dist-info/RECORD'):
        url = record.with_name('direct_url.json')
        if url.is_file() and re.match(r'^file:///[a-zA-Z]:?/Users/', json.loads(url.read_bytes())['url'], re.I):
            url.unlink()
            removed += 1
        url_key = url.relative_to(site).as_posix()
        with record.open(encoding='utf-8', newline='') as f:
            old = list(csv.reader(f))
        rows = []
        for row in old:
            key = row[0]
            if key == url_key and not url.exists():
                continue
            if key in changed:
                data = changed[key].read_bytes()
                digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode('ascii').rstrip('=')
                row = [key, 'sha256=' + digest, str(len(data))]
            rows.append(row)
        if rows != old:
            with record.open('w', encoding='utf-8', newline='') as f:
                csv.writer(f).writerows(rows)
    print(f'Checked 61 relocatable distlib launchers. Removed {removed} local wheel URLs.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    install(parser.parse_args().runtime.resolve(strict=True))
