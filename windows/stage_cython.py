"""Stage the relocatable native compiler for Sage's runtime Cython support.

Run after bootstrap.py and build_cvxpy.py. All input paths are local.
The compiler uses the Sage runtime's own numeric DLLs. Only public headers
and license files are taken from the checked NumPy wheel.
"""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
import zipfile

import pefile
import zstandard


HERE = Path(__file__).resolve().parent
NUMPY_WHEEL = 'numpy-2.4.4-cp314-cp314-win_amd64.whl'
PACKAGES = set("""
binutils crt flint gcc gettext-runtime gf2x gmp gsl headers isl libatomic
libgcc libgd libgomp libiconv libpng libstdc++ libwinpthread m4ri m4rie mpc
mpfi mpfr ntl openblas python windows-default-manifest winpthreads zlib zstd
""".split())
BINUTILS = set("as.exe ld.exe ar.exe ranlib.exe nm.exe dlltool.exe strip.exe windres.exe objcopy.exe".split())
LIBRARIES = set("""
libm.a libmingwex.a libmingw32.a libmingwthrd.a libkernel32.a libuser32.a
libadvapi32.a libshell32.a libgdi32.a libmsvcrt.a libmsvcrt-os.a libucrt.a
libucrtbase.a libucrt_vcruntime140.a libgcc_s.a libstdc++.dll.a libgomp.dll.a
libatomic.dll.a libpthread.dll.a libwinpthread.dll.a libssp_nonshared.a
libws2_32.a libole32.a libpython3.14.dll.a libz.dll.a libuuid.a libntdll.a
libshlwapi.a libversion.a libcomdlg32.a libcomctl32.a libwinmm.a libbcrypt.a
""".split())


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def package_files(blob, expected):
    """Use MSYS2 package ownership and per-file hashes to select the headers."""
    if digest(blob) != expected:
        raise ValueError(f'Package checksum mismatch: {blob}')
    with blob.open('rb') as f, zstandard.ZstdDecompressor().stream_reader(f) as stream:
        with tarfile.open(fileobj=stream, mode='r|') as archive:
            for meta in archive:
                if meta.name == '.MTREE':
                    data = gzip.decompress(archive.extractfile(meta).read()).decode('utf-8')
                    break
            else:
                raise ValueError(f'No .MTREE found in {blob}')
    for line in data.splitlines():
        if line.startswith('./ucrt64/') and 'sha256digest=' in line:
            rel = line.split(' ', 1)[0].removeprefix('./ucrt64/')
            rel = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1), 8)), rel)
            yield Path(rel), line.split('sha256digest=', 1)[1].split()[0]


def needed(path):
    key = path.as_posix()
    if key.startswith(('include/', 'share/licenses/', 'x86_64-w64-mingw32/lib/ldscripts/')):
        return True
    if key.startswith('lib/gcc/x86_64-w64-mingw32/16.2.0/'):
        return path.name != 'lto1.exe' and 'install-tools' not in path.parts
    if path.parent.as_posix() in ('bin', 'x86_64-w64-mingw32/bin'):
        return path.name in BINUTILS or key in ('bin/gcc.exe', 'bin/g++.exe')
    return path.parent == Path('lib') and (path.suffix == '.o' or path.name in LIBRARIES)


def collect(src, blobs, packages):
    expected = {}
    for package in packages:
        expected.update(package_files(blobs / package['filename'], package['sha256']))
    files = {path for path in expected if needed(path)}
    queue = [path for path in files if path.suffix in {'.dll', '.exe'}]
    while queue:
        path = queue.pop()
        with pefile.PE(str(src / path), fast_load=True) as pe:
            pe.parse_data_directories(directories=[1, 13])
            imports = getattr(pe, 'DIRECTORY_ENTRY_IMPORT', []) + getattr(pe, 'DIRECTORY_ENTRY_DELAY_IMPORT', [])
            for imp in imports:
                name = imp.dll.decode('ascii')
                if name.lower().startswith(('msys-', 'cyg')):
                    raise RuntimeError(f'{path} requires a POSIX layer: {name}')
                dll = Path('bin') / name
                if dll not in files and (src / dll).is_file():
                    files.add(dll)
                    queue.append(dll)
    for path in files:
        if path not in expected or digest(src / path) != expected[path]:
            raise ValueError(f'Unpinned or modified file: {path}')
    return sorted(files)


def compiler_image(path):
    """Align the auxiliary tools' Windows code page with gcc.exe and cc1.exe."""
    # These pinned, unsigned MSYS2 binaries ship the same manifest. Keep
    # their asInvoker privileges and Windows 10 compatibility declaration.
    # A same-size replacement preserves every unrelated section and the
    # overlay. No compiler from the original build tree is modified.
    original = path.read_bytes()
    with pefile.PE(data=original, fast_load=True) as pe:
        pe.parse_data_directories(directories=[2])
        if pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size:
            raise ValueError(f'Cannot change the manifest of a signed file: {path}')
        kind, = pe.DIRECTORY_ENTRY_RESOURCE.entries
        name, = kind.directory.entries
        lang, = name.directory.entries
        if (kind.id, name.id, lang.id) != (24, 1, 0):
            raise ValueError(f'Unexpected resource structure in {path}')
        resource = lang.data.struct
        old = pe.get_data(resource.OffsetToData, resource.Size)
        if hashlib.sha256(old).hexdigest() != 'e989bc9ba32a3f5b1f5a565d5971e07462a2d6a504e7af682bd36cc8cc263f29':
            raise ValueError(f'Unexpected manifest in {path}')
        new = (b'<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">'
               b'<trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges>'
               b'<requestedExecutionLevel level="asInvoker"/></requestedPrivileges></security></trustInfo>'
               b'<compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1"><application>'
               b'<supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/></application></compatibility>'
               b'<application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings>'
               b'<activeCodePage xmlns="http://schemas.microsoft.com/SMI/2019/WindowsSettings">'
               b'UTF-8</activeCodePage>'
               b'</windowsSettings></application></assembly>')
        if len(new) > len(old):
            raise ValueError(f'Manifest too long: {len(new)}')
        offset = pe.get_offset_from_rva(resource.OffsetToData)
        image = bytearray(original)
        image[offset:offset+len(old)] = new.ljust(len(old))
        if pe.OPTIONAL_HEADER.CheckSum:
            with pefile.PE(data=bytes(image), fast_load=True) as updated:
                location = pe.OPTIONAL_HEADER.get_field_absolute_offset('CheckSum')
                image[location:location+4] = updated.generate_checksum().to_bytes(4, 'little')
    return bytes(image)


def stage(toolchain, dest, numpy_wheel, *, link=False, cache=None, manifests=HERE):
    """Install verified files. --link is only for local, read-only staging."""
    src = Path(toolchain).resolve(strict=True)
    dest = Path(dest).resolve()
    if src.is_relative_to(dest) or dest.is_relative_to(src):
        raise ValueError('The compiler and installation trees must be separate')
    cache = Path(cache) if cache else src.parent / 'cache'
    lock = json.loads((manifests / 'ucrt64.lock.json').read_text(encoding='utf-8'))
    numpy = json.loads((manifests / 'cvxpy_sources.json').read_text(encoding='utf-8'))[NUMPY_WHEEL]
    if digest(numpy_wheel) != numpy[1]:
        raise ValueError(f'NumPy wheel checksum mismatch: {numpy_wheel}')
    packages = [item for item in lock['packages'] if item['name'] in PACKAGES]
    missing = PACKAGES - {item['name'] for item in packages}
    if missing:
        raise ValueError(f'Unknown toolchain packages: {sorted(missing)}')
    files = collect(src, cache, packages)
    changed = {}
    for rel in files:
        path, target = src / rel, dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.name in {'collect2.exe', 'ld.exe', 'as.exe'}:
            image = compiler_image(path)
            changed[rel.as_posix()] = hashlib.sha256(image).hexdigest()
            if target.exists():
                if target.read_bytes() == image:
                    continue
                if target.samefile(path) or digest(target) != digest(path):
                    raise ValueError(f'Unexpected compiler or hard link: {target}')
            # Never modify the source compiler or a hard-linked staging copy.
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
                temp = Path(out.name)
                out.write(image)
            try:
                os.replace(temp, target)
            finally:
                temp.unlink(missing_ok=True)
        elif target.exists():
            if not target.samefile(path) and digest(target) != digest(path):
                raise ValueError(f'Unexpected file already in destination: {target}')
        elif link:
            os.link(path, target)
        else:
            shutil.copy2(path, target)
    with zipfile.ZipFile(numpy_wheel) as archive:
        for name in archive.namelist():
            if name.endswith('/'):
                continue
            if name.startswith('numpy/_core/include/'):
                target = dest / 'include' / name.removeprefix('numpy/_core/include/')
            elif '.dist-info/licenses/' in name:
                target = dest / 'share/licenses/numpy' / name.split('.dist-info/licenses/', 1)[1]
            else:
                continue
            if not target.resolve().is_relative_to(dest):
                raise ValueError(f'Invalid NumPy entry: {name}')
            target.parent.mkdir(exist_ok=True, parents=True)
            data = archive.read(name)
            if not target.exists():
                target.write_bytes(data)
            elif target.read_bytes() != data:
                raise ValueError(f'Unexpected NumPy file: {target}')
    lock['packages'] = packages
    lock['utf8_manifest_sha256'] = changed
    lock['numpy_headers'] = dict(filename=NUMPY_WHEEL, url=numpy[0], sha256=numpy[1])
    (dest / 'sources.json').write_text(json.dumps(lock, indent=2) + '\n', encoding='utf-8', newline='\n')
    print(f'Staged {len(files)} verified UCRT64 files and NumPy headers in {dest}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--toolchain', type=Path, default=Path('work/ucrt/ucrt64'))
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--numpy', type=Path, default=Path('work/cvxpy') / NUMPY_WHEEL)
    parser.add_argument('--dest', type=Path, default=Path('work/cython/tools/ucrt64'))
    parser.add_argument('--manifests', type=Path, default=HERE)
    parser.add_argument('--link', action='store_true', help='Test only. Hard-link an immutable compiler tree.')
    args = parser.parse_args()
    stage(args.toolchain, args.dest, args.numpy, cache=args.cache, link=args.link, manifests=args.manifests)


if __name__ == '__main__':
    main()
