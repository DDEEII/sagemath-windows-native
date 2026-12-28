"""Build Sage's pbori extension for MinGW UCRT64 CPython 3.14.

Use the official BRiAl headers matched to the native shared libraries.
After installing the extension, enable brial_enabled in sage/config.py.
"""
from pathlib import Path
from sage_version import SOURCE, component_args
import os, subprocess, argparse, hashlib, urllib.request, tarfile

def build(source, runtime, toolchain, dest):
    src = source / 'src'
    site = runtime / 'lib/python3.14/site-packages'
    bindir = runtime / 'bin'
    tcbin = toolchain / 'bin'
    dest.mkdir(exist_ok=True, parents=True)
    pkg = source / 'build/pkgs/brial'
    ver = (pkg / 'package-version.txt').read_text().strip()
    ref = dict(row.split('=',1) for row in (pkg/'checksums.ini').read_text().splitlines() if '=' in row)
    if f'Version: {ver}' not in (runtime/'lib/pkgconfig/brial.pc').read_text():
        raise ValueError('BRiAl runtime version mismatch')
    arc = dest / ref['tarball'].replace('VERSION',ver)
    if not arc.is_file():
        if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
            raise RuntimeError(f"Offline cache missing or invalid: {arc}")
        url = ref['upstream_url'].replace('VERSION',ver)
        arc.write_bytes(urllib.request.urlopen(url,timeout=90).read())
    if hashlib.sha256(arc.read_bytes()).hexdigest() != ref['sha256']:
        raise ValueError('BRiAl source archive checksum mismatch')
    folder = dest / ('brial-' + ver)
    with tarfile.open(arc) as tf:
        for entry in tf:
            if not entry.isfile():
                continue
            p = dest / entry.name
            if not p.resolve().is_relative_to(folder.resolve()):
                raise ValueError('unsafe archive entry')
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(tf.extractfile(entry).read())

    # The generated header shipped in the source archive targets LP64.
    # Regenerate the long size for Windows LLP64.
    hdr = folder / 'libbrial/include/polybori/config.h'
    hdr.write_text(hdr.read_text().replace('#define SIZEOF_LONG 8','#define SIZEOF_LONG 4'))
    # A Windows unsigned long is only 32 bits.  Preserve full addresses
    # when masking CUDD's low-bit markers on 64-bit Windows.
    header = folder / 'cudd/cudd.h'
    data = header.read_text().replace('#include <polybori/config.h>',
                                     '#include <stdint.h>\n#include <polybori/config.h>')
    data = data.replace('(unsigned long)(node)', '(uintptr_t)(node)')
    data = data.replace('(long)(node)', '(uintptr_t)(node)')
    data = data.replace('(long) (node)', '(uintptr_t)(node)')
    header.write_text(data)
    internal = folder / 'cudd/cuddInt.h'
    internal.write_text(internal.read_text().replace('typedef unsigned long ptruint;',
                                                      'typedef uintptr_t ptruint;'))
    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ['PATH']]))
    env.pop('PYTHONHOME',None)
    env.pop('PYTHONPATH',None)
    includes = [folder / 'libbrial/include', folder / 'groebner/include',
                toolchain / 'include/python3.14', site / 'cysignals',
                site / 'numpy/_core/include', src]
    includes += [src / 'sage' / name for name in
                 ('cpython', 'ext', 'libs/flint', 'libs/ntl', 'rings', 'rings/finite_rings')]
    directives = ('auto_pickle=False,autotestdict=False,binding=True,'
                  'c_api_binop_methods=True,cdivision=True,cpow=True,'
                  'embedsignature=True,fast_getattr=True')
    code = dest / 'pbori.cpp'
    pyd = dest / 'pbori.cp314-mingw_x86_64_ucrt_gnu.pyd'
    def run(*cmd):
        subprocess.run(cmd, cwd=src, env=env, check=True)
    run(tcbin / 'python.exe', '-I', '-B', '-c',
        "import sys; sys.path.insert(0,sys.argv.pop(1)); "
        "from Cython.Compiler.Main import setuptools_main; "
        "sys.path.pop(0); setuptools_main()",
        site, '-3', '--cplus', '--module-name', 'sage.rings.polynomial.pbori.pbori', '-I', '.',
        '--embed-positions', '-X', directives, '-o', code, 'sage/rings/polynomial/pbori/pbori.pyx')
    libraries = [bindir / lib for lib in ['libpython3.14.dll', 'libbrial_groebner-3.dll',
                                          'libbrial-3.dll','libgmp-10.dll','libm4ri-2.dll','libpng16-16.dll']]
    run(tcbin / 'g++.exe', '-std=c++17','-O1','-g0','-DNDEBUG',
        '-fno-strict-aliasing','-shared','-Wa,-mbig-obj','-Wl,--no-insert-timestamp',
        '-s', *['-I' + str(p) for p in includes],code,*libraries,'-o',pyd)
    imports = subprocess.check_output([tcbin / 'objdump.exe', '-p', pyd], env=env)
    if b'msys-2.0.dll' in imports.lower() or b'cygwin1.dll' in imports.lower():
        raise RuntimeError('Unexpected dependency on POSIX emulation')
    print(hashlib.sha256(pyd.read_bytes()).hexdigest(), pyd.name, flush=True)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--runtime', type=Path, default=None)
    parser.add_argument('--toolchain', type=Path, default=Path('work/ucrt/ucrt64'))
    parser.add_argument('--dest', type=Path, default=Path('work/pbori'))
    build(**{k:v.resolve() for k,v in vars(component_args(parser)).items()})
