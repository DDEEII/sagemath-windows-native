"""Build relaxed p-adics and file-descriptor tools for UCRT64 Python 3.14."""
from pathlib import Path
from sage_version import SOURCE, component_args
import argparse
import hashlib
import os
import subprocess


def build(source, runtime, toolchain, dest):
    src = source / 'src'
    site = runtime / 'lib/python3.14/site-packages'
    bindir = runtime / 'bin'
    tcbin = toolchain / 'bin'
    dest.mkdir(exist_ok=True, parents=True)
    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ['PATH']]))
    env.pop('PYTHONHOME', None)
    env.pop('PYTHONPATH', None)

    def run(*cmd):
        subprocess.run(cmd, cwd=src, env=env, check=True)

    includes = [toolchain / 'include/python3.14', site / 'cysignals', src]
    includes += [src / 'sage' / folder for folder in
                 ('cpython', 'ext', 'libs/flint', 'libs/ntl', 'rings', 'rings/finite_rings')]
    directives = ('auto_pickle=False,autotestdict=False,binding=True,'
                  'c_api_binop_methods=True,cdivision=True,cpow=True,'
                  'embedsignature=True,fast_getattr=True')
    for module, extra in [('sage.misc.sage_ostools', []),
                          ('sage.rings.padics.padic_relaxed_element', ['libgmp-10.dll','libflint-24.dll'])]:
        name = module.split('.')[-1]
        code = dest / (name + '.c')
        pyd = dest / (name + '.cp314-mingw_x86_64_ucrt_gnu.pyd')
        run(tcbin / 'python.exe', '-I', '-B', '-c',
            "import sys; sys.path.insert(0,sys.argv.pop(1)); "
            "from Cython.Compiler.Main import setuptools_main; "
            "sys.path.pop(0); setuptools_main()",
            site, '-3', '--module-name', module, '-I', '.',
            '--embed-positions', '-X', directives, '-o', code, module.replace('.', '/')+'.pyx')
        libraries = [bindir / lib for lib in ['libpython3.14.dll', *extra]]
        run(tcbin / 'gcc.exe', '-std=c17', '-O2', '-g0', '-DNDEBUG', '-fno-strict-aliasing',
            '-shared', '-Wl,--no-insert-timestamp', '-s', *['-I' + str(p) for p in includes],
            code, *libraries, '-o', pyd)
        imports = subprocess.check_output([tcbin / 'objdump.exe', '-p', pyd], env=env)
        if b'msys-2.0.dll' in imports.lower() or b'cygwin1.dll' in imports.lower():
            raise RuntimeError('Unexpected dependency on POSIX emulation')
        print(hashlib.sha256(pyd.read_bytes()).hexdigest(), pyd.name, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--runtime', type=Path, default=None)
    parser.add_argument('--toolchain', type=Path, default=Path('work/ucrt/ucrt64'))
    parser.add_argument('--dest', type=Path, default=Path('work/padics'))
    build(**{k: v.resolve() for k, v in vars(component_args(parser)).items()})
