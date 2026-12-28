"""Build the ten Sage polynomial extensions for native Windows x64.

Use the patched Sage source. The build reuses the same Singular 4.4.1
checkout and public Factory headers as build_ginac.py. Output goes to
the selected build directory under patched/, without altering the runtime.
"""
import argparse
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from sage_version import SOURCE, component_args
import shutil
import subprocess

MODULES = ('multi_polynomial_libsingular', 'multi_polynomial', 'polynomial_element',
           'laurent_polynomial', 'laurent_polynomial_mpair', 'plural', 'ore_polynomial_element',
           'polynomial_gf2x', 'polynomial_zmod_flint', 'polynomial_zz_pex')
TEMPLATE_MODULES = ('polynomial_gf2x', 'polynomial_zmod_flint', 'polynomial_zz_pex')
SINGULAR_MODULES = ('multi_polynomial_libsingular', 'plural')
DIRECTIVES = ('auto_pickle=False,autotestdict=False,binding=True,'
              'c_api_binop_methods=True,cdivision=True,cpow=True,'
              'embedsignature=True,fast_getattr=True')
SINGULAR_COMMIT = 'fc93f43aefd9c6fa6a606ce46eb9f34864d8baee'


def headers(source, singular, inc):
    """Prepare a separate LLP64 header tree and only the required declarations."""
    commit = subprocess.check_output(['git', '-C', singular, 'rev-parse', 'HEAD'],
                                     text=True).strip()
    if commit != SINGULAR_COMMIT:
        raise ValueError(f'Expected Singular 4.4.1 at {SINGULAR_COMMIT}, found {commit}')
    for sub in ('Singular', 'kernel', 'libpolys/coeffs', 'libpolys/misc',
                'libpolys/reporter', 'libpolys/polys', 'resources', 'omalloc'):
        base = inc if sub == 'omalloc' else inc / 'singular'
        for path in (singular / sub).rglob('*.h'):
            q = base / Path(sub).name / path.relative_to(singular / sub)
            q.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(path, q)
    (inc / 'singular/factory').mkdir(exist_ok=True)
    shutil.copyfile(singular / 'factory/globaldefs.h', inc / 'singular/factory/globaldefs.h')
    # The binary distribution uses the xalloc allocator and default ring options.
    settings = {'SIZEOF_LONG': 4, 'SIZEOF_VOIDP': 8, 'SIZEOF_INT': 4,
                'HAVE_PLURAL': 1, 'HAVE_SHIFTBBA': 1, 'HAVE_RINGS': 1,
                'HAVE_GMP_H': 1, 'HAVE_LIBGMP': 1}
    config = '#pragma once\n#include <stdint.h>\n' + ''.join(
        f'#define {k} {v}\n' for k, v in settings.items())
    for name in ('singular/singularconfig.h', 'singular/libpolysconfig.h', 'omalloc/omConfig.h'):
        (inc / name).write_text(config, encoding='ascii')
    header = inc / 'singular/coeffs/longrat.h'
    text = header.read_text(encoding='latin-1')
    text = text.replace('((long)(A))', '((intptr_t)(A))')
    text = text.replace('(((long)SR) >> 2)', '(((intptr_t)SR) >> 2)')
    header.write_text(text, encoding='latin-1')

    # This extension only calls the public conversion dispatchers. Their
    # specialized Givaro/NTL implementations live in a different extension.
    # Avoid pulling their private C++ headers into the generated code.
    p = inc / 'sage/libs/singular/singular.pxd'
    p.parent.mkdir(exist_ok=True, parents=True)
    for folder in (inc / 'sage', inc / 'sage/libs', p.parent):
        (folder / '__init__.py').touch()
    declarations = (source / 'src/sage/libs/singular/singular.pxd').read_text(encoding='utf-8')
    p.write_text(''.join(line for line in declarations.splitlines(True)
                         if not any(w in line for w in ('givaro', 'Givaro', 'ntl_gf2e', 'NTLGF2E'))),
                 encoding='utf-8')


def build(source, runtime, toolchain, dest, ginac, jobs, overlay=None):
    src = source / 'src'
    site = runtime / 'lib/python3.14/site-packages'
    bindir = runtime / 'bin'
    tcbin = toolchain / 'bin'
    dest.mkdir(exist_ok=True, parents=True)
    inc = dest / 'include'
    out = dest / 'patched'
    out.mkdir(exist_ok=True)
    if not (ginac / 'include/factory/factory.h').is_file():
        raise FileNotFoundError('Generate Factory headers with build_ginac.py first')
    headers(source, ginac / 'Singular', inc)
    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ['PATH']]))
    env.pop('PYTHONHOME', None)
    env.pop('PYTHONPATH', None)
    includes = [inc, inc / 'singular', ginac / 'include', toolchain / 'include/python3.14',
                site / 'cysignals', site / 'numpy/_core/include', src]
    includes.extend(src / 'sage' / name for name in
                    ('cpython', 'ext', 'libs/flint', 'libs/ntl', 'libs/gmp', 'libs/singular',
                     'rings', 'rings/finite_rings', 'rings/polynomial'))
    libs = [bindir / dll for dll in ('libpython3.14.dll', 'libgmp-10.dll', 'libflint-24.dll',
                                     'libfactory-4-4-1.dll', 'libpolys-4-4-1.dll',
                                     'libSingular-4-4-1.dll', 'libomalloc-0-9-6.dll',
                                     'libsingular_resources-4-4-1.dll', 'libntl-45.dll',
                                     'libgf2x-3.dll', 'libm4ri-2.dll')]
    relative = Path('sage/rings/polynomial')
    (inc / relative).mkdir(parents=True, exist_ok=True)

    def get_source(name):
        if overlay and (overlay / name).is_file():
            return overlay / name
        return src / relative / name

    if set(MODULES).intersection(TEMPLATE_MODULES):
        template = get_source('polynomial_template.pxi')
        if 'cdef size_t result = 0' not in template.read_text(encoding='utf-8'):
            raise ValueError(f'{template} is missing the Windows polynomial hash patch')
        shutil.copyfile(template, inc / relative / template.name)
        shutil.copyfile(template, out / template.name)
        # Polynomial_ZZ_pEX calls Cache_givaro methods through the Cython vtable.
        # Its private C++ domain pointer is opaque to this translation unit.
        wrapper = inc / 'sage/rings/finite_rings/element_givaro.pxd'
        wrapper.parent.mkdir(exist_ok=True, parents=True)
        for folder in (inc / 'sage/rings', wrapper.parent):
            (folder / '__init__.py').touch()
        decl = (src / wrapper.relative_to(inc)).read_text(encoding='utf-8')
        decl = (decl[:decl.index('cdef extern from "givaro/')] +
                decl[decl.index('cdef class FiniteField_givaroElement('):])
        wrapper.write_text(decl.replace('GivaroGfq *objectptr', 'void *objectptr'), encoding='utf-8')

    def compile_one(name):
        cxx = name in TEMPLATE_MODULES + SINGULAR_MODULES
        original = get_source(name + '.pyx')
        text = original.read_text(encoding='utf-8')
        if name not in TEMPLATE_MODULES and not ('_polynomial_hash(' in text or 'cdef size_t result = 0' in text):
            raise ValueError(f'{original} is missing the Windows polynomial hash patch')
        pyx = relative / original.name
        shutil.copyfile(original, inc / pyx)
        code = dest / (name + ('.cpp' if cxx else '.c'))
        pyd = out / (name + '.cp314-mingw_x86_64_ucrt_gnu.pyd')
        log = dest / (name + '.log')
        with log.open('wb') as stream:
            def run(*cmd):
                try:
                    subprocess.run(cmd, cwd=inc, env=env, check=True,
                                   stdout=stream, stderr=subprocess.STDOUT)
                except subprocess.CalledProcessError as error:
                    raise RuntimeError(f'{name} compilation failed. See {log}') from error

            run(tcbin / 'python.exe', '-I', '-B', '-c',
                "import sys; sys.path.insert(0,sys.argv.pop(1)); "
                "from Cython.Compiler.Main import setuptools_main; "
                "sys.path.pop(0); setuptools_main()",
                site, '-3', *(['--cplus'] if cxx else []),
                '--module-name', 'sage.rings.polynomial.' + name,
                '-I', inc, '-I', src, '-I', site, '--embed-positions',
                '-X', DIRECTIVES, '-o', code, pyx)
            run(tcbin / ('g++.exe' if cxx else 'gcc.exe'), '-std=c++17' if cxx else '-std=c17',
                '-O1', '-g0', '-DNDEBUG', '-DSING_NDEBUG', '-DOM_NDEBUG',
                '-fno-strict-aliasing', '-fwrapv', '-shared', '-Wl,--no-insert-timestamp',
                '-s', *['-I' + str(path) for path in includes], code, *libs, '-o', pyd)
        imports = subprocess.check_output([tcbin / 'objdump.exe', '-p', pyd], env=env).lower()
        if b'msys-2.0.dll' in imports or b'cygwin1.dll' in imports:
            raise RuntimeError(f'{name} unexpectedly depends on a POSIX compatibility layer')
        if name in SINGULAR_MODULES and b'libsingular-4-4-1.dll' not in imports:
            raise RuntimeError('The Singular backend did not link to the native DLL')
        shutil.copyfile(inc / pyx, out / pyx.name)
        print(hashlib.sha256(pyd.read_bytes()).hexdigest(), pyd.name, flush=True)

    with ThreadPoolExecutor(jobs) as pool:
        list(pool.map(compile_one, MODULES))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key, default in dict(source=SOURCE, runtime=None,
                             toolchain='work/ucrt/ucrt64', dest='work/poly',
                             ginac='work/ginac').items():
        parser.add_argument('--' + key, type=Path, default=Path(default) if default is not None else None)
    parser.add_argument('--jobs', type=int, default=3)
    parser.add_argument('--overlay', type=Path, help='Use .pyx files from a separate patched directory')
    build(**{k: v.resolve() if isinstance(v, Path) else v for k, v in vars(component_args(parser)).items()})
