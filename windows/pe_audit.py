"""Read-only, dependency-free Windows x64 PE import audit for a portable tree.

Use on Windows for System32 resolution. This checks image headers, regular and
delay-load import tables. It cannot detect LoadLibrary calls, exported symbol
mismatches or failures at DLL initialization. The enclosing directory is
checked before bin and lib. The user's PATH is deliberately ignored.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import struct
import sys

PE_SUFFIXES = frozenset('.dll .exe .pyd .fas .so .dylib .ocx .cpl .sys .scr .drv .ax .node .xll .mexw64 .x .bak'.split())
MACHINES = {0x8664: 'x64', 0x14c: 'x86', 0xaa64: 'arm64', 0xa641: 'arm64ec'}


def pe_imports(path):
    with path.open('rb') as f:
        if f.read(2) != b'MZ':
            return None
        f.seek(0x3c)
        start = struct.unpack('<I', f.read(4))[0]
        f.seek(start)
        if f.read(4) != b'PE\0\0':
            return None
        machine, nsections, _, _, _, size, _ = struct.unpack('<HHIIIHH', f.read(20))
        opt = f.read(size)
        magic = struct.unpack_from('<H', opt)[0]
        if magic not in (0x10b, 0x20b):
            raise ValueError('invalid PE optional header')
        offset = 112 if magic == 0x20b else 96
        count = struct.unpack_from('<I', opt, offset - 4)[0]
        base = struct.unpack_from('<Q' if magic == 0x20b else '<I', opt, 24 if magic == 0x20b else 28)[0]
        headers = struct.unpack_from('<I', opt, 60)[0]
        sections = []
        for _ in range(nsections):
            vsize, va, rawsize, raw = struct.unpack_from('<4I', f.read(40), 8)
            sections.append((va, va + max(vsize, rawsize), raw))

        def seek_rva(rva):
            if rva < headers:
                return f.seek(rva)
            for start, end, raw in sections:
                if start <= rva < end:
                    return f.seek(raw + rva - start)
            raise ValueError('unmapped RVA 0x%x' % rva)

        def imports(index, descriptor):
            if index >= count:
                return []
            va, length = struct.unpack_from('<II', opt, offset + index * 8)
            if va == 0:
                return []
            names = set()
            for i in range(65536):
                seek_rva(va + i * descriptor.size)
                fields = descriptor.unpack(f.read(descriptor.size))
                if not any(fields):
                    return sorted(names)
                name = fields[3] if index == 1 else fields[1] - (0 if fields[0] & 1 else base)
                if not name:
                    raise ValueError('empty DLL name in a nonempty descriptor')
                seek_rva(name)
                dll = f.read(1024).split(b'\0', 1)[0].decode('ascii').lower()
                if not dll or '/' in dll or '\\' in dll or ':' in dll or dll in ('.', '..'):
                    raise ValueError('unexpected DLL name ' + repr(dll))
                names.add(dll)
            raise ValueError('unterminated PE import table')

        return dict(machine=MACHINES.get(machine, hex(machine)), direct=imports(1, struct.Struct('<5I')),
                    delayed=imports(13, struct.Struct('<8I')))


def inspect_file(path):
    try:
        return pe_imports(path)
    except (OSError, ValueError, struct.error) as e:
        return {'error': str(e)}


def files(directory):
    return {p.name.lower(): p for p in directory.iterdir() if p.is_file()} if directory.is_dir() else {}


def audit(args):
    root = args.root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Expected a directory')
    system = args.system32 or (Path(os.environ['SystemRoot']) / 'System32' if 'SystemRoot' in os.environ else None)
    sysfiles = files(system) if system else {}
    candidates = files(args.source_bin) if args.source_bin else {}
    local = {}
    images, errors, wrong, found_system = {}, {}, {}, set()
    forbidden, missing, after, extra = defaultdict(list), defaultdict(list), defaultdict(list), {}
    all_paths = []
    files_checked = 0
    for d, dirs, names in os.walk(root, onerror=lambda err: (_ for _ in ()).throw(err)):
        d = Path(d)
        local[d] = {n.lower() for n in names}
        for name in names:
            p = d / name
            if not args.quick or p.suffix.lower() in PE_SUFFIXES or not p.suffix or '.so.' in name.lower():
                all_paths.append(p)
    all_paths.sort()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for start in range(0, len(all_paths), 2048):
            paths = all_paths[start:start + 2048]
            for p, rec in zip(paths, pool.map(inspect_file, paths)):
                files_checked += 1
                if rec is None:
                    continue
                rel = p.relative_to(root).as_posix()
                if 'error' in rec:
                    errors[rel] = rec['error']
                    continue
                images[rel] = rec
                if rec['machine'] != 'x64':
                    wrong[rel] = rec['machine']
    if not images:
        errors['.'] = 'No PE images found'

    def resolve(image_dir, importer, rec, target):
        search = [image_dir, root/'bin', root/'lib']
        # Only the compiler subprocesses get this private PATH prefix.
        if importer.startswith('tools/ucrt64/'):
            search.insert(1, root/'tools/ucrt64/bin')
        # This wheel's __init__ registers the vendor directory before the
        # scip extension is loaded. It is not a global search directory.
        if image_dir == root/'lib/python3.14/site-packages/pyscipopt':
            init = image_dir/'__init__.py'
            loader = init.read_text(encoding='utf-8') if init.is_file() else ''
            if 'os.add_dll_directory(libs_dir)' in loader and 'pyscipopt.libs' in loader:
                search.append(image_dir.parent/'pyscipopt.libs')
        for table in ('direct', 'delayed'):
            for dll in rec[table]:
                where = dict(image=importer, kind=table)
                if dll.startswith(('cygwin', 'msys-', 'msys2-', 'cygposix')):
                    forbidden[dll].append(where)
                if any(dll in local.get(directory, ()) for directory in search):
                    continue
                if dll.startswith(('api-ms-win-', 'ext-ms-win-')) or dll in sysfiles:
                    found_system.add(dll)
                    continue
                target[dll].append(where)

    for name, rec in images.items():
        resolve((root / name).parent, name, rec, missing)
    after.update({k: v.copy() for k, v in missing.items()})
    queue = sorted(after)
    attempted = set()
    while queue:
        dll = queue.pop()
        if dll in attempted:
            continue
        attempted.add(dll)
        source = candidates.get(dll)
        if not source or dll.startswith(('cygwin', 'msys-', 'msys2-', 'cygposix')):
            continue
        rec = inspect_file(source)
        if not rec or rec.get('machine') != 'x64':
            continue
        extra[dll] = dict(source=source.name, destination='bin/' + source.name,
                          sha256=hashlib.sha256(source.read_bytes()).hexdigest(), **rec)
        resolve(root/'bin', 'bin/' + source.name, rec, after)
        queue.extend(k for k in after if k not in attempted)
    after = {k:v for k,v in after.items() if k not in extra}
    summary = dict(files_checked=files_checked, pe_count=len(images), by_machine=dict(Counter(x['machine'] for x in images.values())),
                   direct_entries=sum(len(r['direct']) for r in images.values()),
                   delayed_entries=sum(len(r['delayed']) for r in images.values()), parse_errors=len(errors),
                   non_x64=len(wrong), msys_or_cygwin=len(forbidden), missing_dlls=len(missing),
                   candidate_copies=len(extra), missing_after_copies=len(after))
    return dict(tree=root.name, mode='quick' if args.quick else 'all-files', summary=summary,
                policy='Search importer directory, bin, lib, private compiler bin for compiler tools, PySCIPOpt registered wheel directory for that package only, Windows API sets and host System32. Ignore external PATH. Probe PE import and delay-load tables only.',
                errors=errors, non_x64=wrong, forbidden_imports=forbidden, missing=missing, suggested_copy=extra,
                remaining_after_copy=after, system_or_api_set=sorted(found_system), images=images)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--source-bin', type=Path, help='Look here for matching x64 DLLs. No files are copied.')
    parser.add_argument('--system32', type=Path, help='Windows system DLL directory, default %%SystemRoot%%/System32')
    parser.add_argument('--quick', action='store_true', help='Only scan common executable, backup and extensionless files')
    parser.add_argument('--strict-x64', action='store_true', help='Fail on auxiliary x86 and ARM64 files as well')
    parser.add_argument('--jobs', type=int, default=8)
    parser.add_argument('-o','--output', type=Path, help='Write JSON report to file. Default stdout.')
    args = parser.parse_args()
    result = audit(args)
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    if args.output:
        args.output.write_text(text, encoding='utf-8')
    else:
        sys.stdout.buffer.write(text.encode('utf-8'))
    print(json.dumps(result['summary'], sort_keys=True),file=sys.stderr)
    for group in ['missing', 'suggested_copy', 'remaining_after_copy', 'forbidden_imports', 'errors', 'non_x64']:
        if result[group]:
            print(group, ', '.join(sorted(result[group])),file=sys.stderr)
    failure = bool(result['missing'] or result['errors'] or result['forbidden_imports'])
    sys.exit(1 if failure or (args.strict_x64 and result['non_x64']) else 0)
