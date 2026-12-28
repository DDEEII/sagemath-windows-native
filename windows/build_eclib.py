"""Build the four Sage eclib bindings with Windows UCRT64 GCC and its CPython 3.14.

Use the shared eclib 20250627 provided by the native runtime.  Verify the
matching upstream source archive from Sage's Meson wrap before extracting
the public C++ headers required by Cython.
"""
from pathlib import Path
from sage_version import SOURCE, component_args
import os, subprocess, argparse, hashlib, concurrent.futures, urllib.request, configparser, tarfile

def build(source, runtime, toolchain, dest, jobs=2):
    src = source / 'src'
    site = runtime / 'lib/python3.14/site-packages'
    bindir = runtime / 'bin'
    tcbin = toolchain / 'bin'
    dest.mkdir(exist_ok=True, parents=True)
    wrap = configparser.ConfigParser()
    wrap.read(source / 'subprojects/eclib.wrap')
    ref = wrap['wrap-file']
    ver = ref['directory'].split('-')[-1]
    if f'Version: {ver}' not in (runtime/'lib/pkgconfig/eclib.pc').read_text():
        raise ValueError('eclib runtime version mismatch')
    arc = dest / ref['source_filename']
    if not arc.is_file():
        if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
            raise RuntimeError(f"Offline cache missing or invalid: {arc}")
        arc.write_bytes(urllib.request.urlopen(ref['source_url'],timeout=90).read())
    if hashlib.sha256(arc.read_bytes()).hexdigest() != ref['source_hash']:
        raise ValueError('eclib source archive checksum mismatch')
    folder = dest / ref['directory'] / 'libsrc'
    with tarfile.open(arc) as tf:
        for entry in tf:
            if not entry.name.startswith(ref['directory'] + '/libsrc/eclib/') or not entry.isfile():
                continue
            p = dest / entry.name
            if not p.resolve().is_relative_to(folder.resolve()):
                raise ValueError('unsafe archive entry')
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(tf.extractfile(entry).read())

    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ['PATH']]))
    env.pop('PYTHONHOME',None)
    env.pop('PYTHONPATH',None)
    includes = [folder, toolchain / 'include/python3.14', site / 'cysignals',
                site / 'numpy/_core/include', src]
    includes += [src / 'sage' / name for name in
                 ('cpython', 'ext', 'libs/eclib', 'libs/flint', 'libs/ntl', 'rings', 'rings/finite_rings')]
    directives = ('auto_pickle=False,autotestdict=False,binding=True,'
                  'c_api_binop_methods=True,cdivision=True,cpow=True,'
                  'embedsignature=True,fast_getattr=True')
    def compile_module(name):
        code = dest / (name + '.cpp')
        pyd = dest / (name + '.cp314-mingw_x86_64_ucrt_gnu.pyd')
        logfile = dest / (name + '.log')
        with logfile.open('w') as log:
            def run(*cmd):
                subprocess.run(cmd, cwd=src, env=env, check=True, stdout=log, stderr=subprocess.STDOUT)
            run(tcbin / 'python.exe', '-I', '-B', '-c',
                "import sys; sys.path.insert(0,sys.argv.pop(1)); "
                "from Cython.Compiler.Main import setuptools_main; "
                "sys.path.pop(0); setuptools_main()",
                site, '-3', '--cplus', '--module-name', 'sage.libs.eclib.' + name, '-I', '.',
                '--embed-positions', '-X', directives, '-o', code, 'sage/libs/eclib/' + name + '.pyx')
            libraries = [bindir / lib for lib in ['libpython3.14.dll', 'libec-14.dll',
                                                  'libntl-45.dll','libgmp-10.dll','libflint-24.dll']]
            run(tcbin / 'g++.exe', '-std=c++17','-O2','-g0','-DNDEBUG','-DFLINT=1',
                '-fno-strict-aliasing','-shared','-Wa,-mbig-obj','-Wl,--no-insert-timestamp',
                '-s', *['-I' + str(p) for p in includes],code,*libraries,'-o',pyd)
        imports = subprocess.check_output([tcbin / 'objdump.exe', '-p', pyd], env=env)
        if b'msys-2.0.dll' in imports.lower() or b'cygwin1.dll' in imports.lower():
            raise RuntimeError('Unexpected dependency on POSIX emulation')
        print(hashlib.sha256(pyd.read_bytes()).hexdigest(), pyd.name, flush=True)
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        list(pool.map(compile_module, ['mat','mwrank','newforms','homspace']))

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--runtime', type=Path, default=None)
    parser.add_argument('--toolchain', type=Path, default=Path('work/ucrt/ucrt64'))
    parser.add_argument('--dest', type=Path, default=Path('work/eclib'))
    parser.add_argument('--jobs', type=int, default=2)
    opts=vars(component_args(parser))
    jobs=opts.pop('jobs')
    build(**{k:v.resolve() for k,v in opts.items()},jobs=jobs)
