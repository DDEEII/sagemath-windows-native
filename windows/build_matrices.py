"""Build Sage's M4RI and M4RIE modules for MinGW UCRT64 CPython 3.14.

Run with the workspace root as cwd, or specify all paths explicitly.
Inputs include MSYS2 UCRT64 Python, GCC, M4RI 20260122, M4RIE 20250128,
GMP, libgd and Git. Link against the DLLs in the actual runtime because
Sage's M4RI includes interrupt support missing from stock MSYS2 headers.
"""
from pathlib import Path
from sage_version import SOURCE, component_args
import argparse
import hashlib
import os
import shutil
import subprocess


def build(source, runtime, toolchain, dest):
    src = source / 'src'
    site = runtime / 'lib/python3.14/site-packages'
    bindir = runtime / 'bin'
    tcbin = toolchain / 'bin'
    dest.mkdir(exist_ok=True, parents=True)
    inc = dest / 'include'
    (inc / 'm4ri').mkdir(exist_ok=True, parents=True)
    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ['PATH']]))
    env.pop('PYTHONHOME', None)
    env.pop('PYTHONPATH', None)

    def run(*cmd, cwd=src):
        subprocess.run(cmd, cwd=cwd, env=env, check=True)

    # Restore the declarations for m4ri_set_interrupt_check, already implemented
    # in the runtime. Do not modify the compiler's original installed headers.
    header = toolchain / 'include/m4ri/m4ri.h'
    shutil.copyfile(header, inc / 'm4ri/m4ri.h')
    if 'm4ri/interrupt.h' not in header.read_text(encoding='utf-8'):
        (inc / 'm4ri/interrupt.h').unlink(missing_ok=True)
        run('git', 'apply', '--include=m4ri/m4ri.h', '--include=m4ri/interrupt.h',
            source / 'build/pkgs/m4ri/patches/interrupt_check.patch', cwd=inc)
    includes = [inc, toolchain / 'include/python3.14', site / 'cysignals',
                site / 'numpy/_core/include', src]
    includes += [src / 'sage' / name for name in
                 ('cpython', 'ext', 'libs/flint', 'libs/ntl', 'rings', 'rings/finite_rings')]
    directives = ('auto_pickle=False,autotestdict=False,binding=True,'
                  'c_api_binop_methods=True,cdivision=True,cpow=True,'
                  'embedsignature=True,fast_getattr=True')
    for folder, name, cxx, extra in [
            ('matrix', 'matrix_mod2_dense', True, ['libm4ri-2.dll', 'libgd-3.dll', 'libgmp-10.dll']),
            ('matrix', 'matrix_gf2e_dense', False, ['libm4ri-2.dll', 'libm4rie-1.dll']),
            ('arith', 'multi_modular', False, ['libgmp-10.dll'])]:
        code = dest / (name + ('.cpp' if cxx else '.c'))
        pyd = dest / (name + '.cp314-mingw_x86_64_ucrt_gnu.pyd')
        # Use the runtime's Cython and cysignals. Explicit module name allows
        # a pristine source tree with namespace packages, before Meson setup.
        run(tcbin / 'python.exe', '-I', '-B', '-c',
            "import sys; sys.path.insert(0,sys.argv.pop(1)); "
            "from Cython.Compiler.Main import setuptools_main; "
            "sys.path.pop(0); setuptools_main()",
            site, '-3', *(['--cplus'] if cxx else []),
            '--module-name', f'sage.{folder}.{name}', '-I', '.',
            '--embed-positions', '-X', directives, '-o', code, f'sage/{folder}/{name}.pyx')
        libraries = [bindir / lib for lib in ['libpython3.14.dll', *extra]]
        run(tcbin / ('g++.exe' if cxx else 'gcc.exe'), '-std=c++17' if cxx else '-std=c17',
            '-O2', '-g0', '-DNDEBUG', '-fno-strict-aliasing', '-shared',
            '-Wl,--no-insert-timestamp', '-s', *['-I' + str(p) for p in includes],
            code, *libraries, '-o', pyd)
        imports = subprocess.check_output([tcbin / 'objdump.exe', '-p', pyd], env=env)
        if name == 'matrix_mod2_dense' and b'm4ri_set_interrupt_check' not in imports:
            raise RuntimeError('M4RI interrupt callback was not linked')
        if b'msys-2.0.dll' in imports.lower() or b'cygwin1.dll' in imports.lower():
            raise RuntimeError('Unexpected dependency on POSIX emulation')
        print(hashlib.sha256(pyd.read_bytes()).hexdigest(), pyd.name, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--runtime', type=Path, default=None)
    parser.add_argument('--toolchain', type=Path, default=Path('work/ucrt/ucrt64'))
    parser.add_argument('--dest', type=Path, default=Path('work/matrices'))
    build(**{k: v.resolve() for k, v in vars(component_args(parser)).items()})
