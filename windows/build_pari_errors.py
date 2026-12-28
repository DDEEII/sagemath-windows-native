"""Rebuild cypari2 callbacks and Sage PARI real conversion for Win64 UCRT.

Use the Sage source checksums and the runtime's generated cypari2 .pxd
files. Install the callbacks in cypari2 and the converter in sage/libs/pari.
"""

import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
from sage_version import SOURCE, component_args
import shutil
import subprocess
import tarfile
import urllib.request


def fetch(source, cache, package, version, offline):
    pkg = source / 'build/pkgs' / package
    if (pkg / 'package-version.txt').read_text().strip() != version:
        raise ValueError('Review the PARI Windows ABI before changing ' + package)
    settings = dict(line.split('=', 1) for line in
                    (pkg / 'checksums.ini').read_text().splitlines() if '=' in line)
    name = settings['tarball'].replace('VERSION', version)
    path = cache / name
    if not path.is_file() and not offline:
        urls = [settings['upstream_url'].replace('VERSION', version),
                'https://mirrors.mit.edu/sage/spkg/upstream/' + package + '/' + name]
        if package == 'pari':
            urls.reverse()
        for url in urls:
            try:
                with urllib.request.urlopen(url, timeout=60) as response:
                    data = response.read()
                if hashlib.sha256(data).hexdigest() == settings['sha256']:
                    path.write_bytes(data)
                    break
            except OSError as e:
                print(url, e)
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != settings['sha256']:
        raise ValueError('Missing or incorrect source archive ' + str(path))
    return path


# Compile against the exported PARI functions in libpari.dll. Disabling the
# inlines avoids generating a second copy of the machine-specific GMP kernel.
PARICFG = """\
#define LONG_IS_64BIT
#define PARI_VERSION_CODE 135425
#define PARI_VERSION(a,b,c) (((a) << 16) + ((b) << 8) + (c))
#define PARI_NO_MPINL_H
#define PARI_NO_PARIINL_H
#define DISABLE_INLINE
#define INLINE extern
"""

# On Windows UCRT, raise(SIGABRT) can return without restoring sig_on(), or
# terminate the interpreter on the next error. The PARI callback is synchronous.
# Use cysignals' normal positive return path for an existing Python exception.
# Never jump to a frame belonging to a different thread or a different fiber.
RECOVER = """\
    if (cysigs.sig_on_count > 0 && PyErr_Occurred()) {
        ULONG_PTR low, high;
        GetCurrentThreadStackLimits(&low, &high);
        const _JUMP_BUFFER *saved = (const _JUMP_BUFFER *)cysigs.env;
        if (saved->Rsp >= low && saved->Rsp < high)
            cylongjmp(cysigs.env, SIGABRT);
    }
"""

# PARI uses a 64-bit word on Win64. Preserve cypari2's exported void(long)
# capsule and use a 64-bit callback for the DLL's small signed error codes.
WIN_CALLBACK = """
cdef extern from "pari/pari.h":
    void (*pari_recover64 "cb_pari_err_recover")(long long) noexcept

cdef void _pari_recover64(long long errnum) noexcept:
    _pari_err_recover(<long>errnum)
"""


def prepare(source, site, dest, offline):
    cache = dest / 'cache'
    cache.mkdir(parents=True, exist_ok=True)
    inc = dest / 'include/pari'
    inc.mkdir(parents=True, exist_ok=True)
    src = dest / 'cypari2'
    src.mkdir(exist_ok=True)
    with tarfile.open(fetch(source, cache, 'pari', '2.17.1', offline)) as tar:
        for member in tar:
            path = PurePosixPath(member.name)
            if (member.isfile() and path.parent.as_posix() == 'pari-2.17.1/src/headers'
                    and path.suffix == '.h'):
                (inc / path.name).write_bytes(tar.extractfile(member).read())
        (inc / 'parimt.h').write_bytes(tar.extractfile('pari-2.17.1/src/mt/single.h').read())
    (inc / 'paricfg.h').write_text(PARICFG)
    # PARI makes 'long' mean 'long long' while parsing its headers. Do not
    # let that macro alter the CPython or Cython interfaces on LLP64 Windows.
    names = ['long', 'ulong', 'labs', 'LONG_MAX', 'ULONG_MAX']
    opening = ''.join(f'#pragma push_macro("{n}")\n' for n in names)
    closing = ''.join(f'#pragma pop_macro("{n}")\n' for n in reversed(names))
    public = inc / 'pari.h'
    private = inc / 'paripriv.h'
    public.write_text(opening + public.read_text(encoding='latin1'), encoding='latin1')
    private.write_text(private.read_text(encoding='latin1') + '\n' + closing, encoding='latin1')
    with tarfile.open(fetch(source, cache, 'cypari', '2.2.9', offline)) as tar:
        for name in ('closure.pyx', 'handle_error.pyx', 'callback_signals.pxi'):
            (src / name).write_bytes(tar.extractfile('cypari2-2.2.9/cypari2/' + name).read())
        test = tar.extractfile('cypari2-2.2.9/tests/test_callback_regressions.py').read()
        (dest / 'test_callback_regressions.py').write_bytes(test)
    for name in ('closure.pxd', 'handle_error.pxd'):
        shutil.copyfile(site / 'cypari2' / name, src / name)
    handler = src / 'handle_error.pyx'
    text = handler.read_text(encoding='utf8')
    original = 'global cb_pari_err_recover'
    assignment = 'cb_pari_err_recover = _pari_err_recover'
    if text.count(original) != 1 or text.count(assignment) != 1:
        raise ValueError('Unexpected cypari2 callback declaration')
    text = text.replace(original, 'global pari_recover64')
    # The runtime's Win64 library has a pthread engine but process-wide
    # evaluator state. Follow sage.libs.pari's safe default even if cypari2
    # is used directly before importing Sage.
    text = text.replace(assignment, 'pari_recover64 = _pari_recover64\n'
                                    '    sd_nbthreads("1", d_SILENT)')
    handler.write_text(text + WIN_CALLBACK, encoding='utf8')
    macros = (site / 'cysignals/macros.h').read_text(encoding='utf8')
    start = 'static inline void sig_error(void)'
    before, after = macros.split(start)
    if after.count('    proc_raise(SIGABRT);') != 1:
        raise ValueError('Unexpected cysignals header')
    after = after.replace('    proc_raise(SIGABRT);', RECOVER + '    proc_raise(SIGABRT);')
    (inc.parent / 'macros.h').write_text(before + start + after, encoding='utf8')


def build_mpfr(source, runtime, toolchain, dest, env):
    """Build the Sage REAL conversion using the PARI DLL's 64-bit GEN words."""
    src = source / 'src'
    site = runtime / 'lib/python3.14/site-packages'
    tc = toolchain / 'bin'
    inc = dest / 'mpfr-include'
    shutil.copytree(dest / 'include/pari', inc / 'pari', dirs_exist_ok=True)
    # parigen.h defines long to be long long during the declaration phase.
    # Its deferred macros (signe, lg, expo, ...) still need 64-bit casts
    # and masks after restoring the LLP64 C environment for MPFR/Cython.
    header = inc / 'pari/parigen.h'
    text = header.read_text(encoding='latin1')
    text = text.replace('1UL', '1ULL').replace('~0x0UL', '~0x0ULL')
    text = text.replace('(long)', '(int64_t)').replace('(ulong)', '(pari_ulong)')
    text = text.replace('(ulong*)', '(pari_ulong*)')
    header.write_text(text, encoding='latin1')
    # This public-API extension includes cypari.h but not paripriv.h.
    names = ('ULONG_MAX', 'LONG_MAX', 'labs', 'ulong', 'long')
    closing = ''.join(f'#pragma pop_macro("{n}")\n' for n in names)
    closing += ('_Static_assert(sizeof(long) == 4 && BITS_IN_LONG == 64 && '
                'sizeof(*(GEN)0) == 8, "Unexpected PARI ABI");\n')
    (inc / 'cypari.h').write_text((site / 'cypari2/cypari.h').read_text() + '\n' + closing)
    name = 'convert_sage_real_mpfr'
    code = dest / (name + '.c')
    pyd = dest / (name + '.cp314-mingw_x86_64_ucrt_gnu.pyd')
    subprocess.run([
        tc / 'python.exe', '-I', '-B', '-c',
        'import sys; sys.path.insert(0,sys.argv.pop(1)); '
        'from Cython.Compiler.Main import setuptools_main; '
        'sys.path.pop(0); setuptools_main()',
        site, '-3', '--module-name', 'sage.libs.pari.' + name, '-I', '.', '-I', site,
        '--embed-positions', '-X', 'cdivision=True,autotestdict=False,auto_pickle=False,embedsignature=True',
        '-o', code, Path('sage/libs/pari') / (name + '.pyx')
    ], cwd=src, env=env, check=True)
    includes = [inc, toolchain / 'include/python3.14', site / 'cysignals',
                site / 'cypari2', site / 'gmpy2', src, src / 'sage/libs/gmp',
                src / 'sage/libs/flint', src / 'sage/cpython', src / 'sage/ext', src / 'sage/rings']
    libs = ('libpython3.14.dll', 'libpari.dll', 'libgmp-10.dll', 'libmpfr-6.dll')
    subprocess.run([
        tc / 'gcc.exe', '-std=c17', '-O2', '-g0', '-DNDEBUG', '-fno-strict-aliasing',
        '-shared', '-Wl,--no-insert-timestamp', '-s', '-Werror=shift-count-overflow',
        *['-I' + str(i) for i in includes], code.name,
        *[runtime / 'bin' / dll for dll in libs], '-o', pyd.name
    ], cwd=dest, env=env, check=True)
    imports = subprocess.check_output([tc / 'objdump.exe', '-p', pyd], env=env).lower()
    if not all(dll.encode() in imports for dll in libs):
        raise RuntimeError('Missing native PARI/MPFR dependency in ' + name)
    if any(symbol in imports for symbol in (b'msys-2.0.dll', b'cygwin1.dll')):
        raise RuntimeError('Unexpected POSIX dependency in ' + name)
    print(hashlib.sha256(pyd.read_bytes()).hexdigest(), pyd.name, flush=True)


def build(source, runtime, toolchain, dest, offline):
    tc = toolchain / 'bin'
    site = runtime / 'lib/python3.14/site-packages'
    env = dict(os.environ, PATH=os.pathsep.join([str(tc), os.environ['PATH']]))
    env.pop('PYTHONHOME', None)
    env.pop('PYTHONPATH', None)
    prepare(source, site, dest, offline)
    for name in ('handle_error', 'closure'):
        pyx = dest / 'cypari2' / (name + '.pyx')
        code = pyx.with_suffix('.c')
        pyd = dest / (name + '.cp314-mingw_x86_64_ucrt_gnu.pyd')
        subprocess.run([
            tc / 'python.exe', '-I', '-B', '-c',
            'import sys; sys.path.insert(0,sys.argv.pop(1)); '
            'from Cython.Compiler.Main import setuptools_main; '
            'sys.path.pop(0); setuptools_main()',
            site, '-3', '--module-name', 'cypari2.' + name,
            '-I', dest, '-I', site, '-o', code, pyx
        ], cwd=dest, env=env, check=True)
        subprocess.run([
            tc / 'gcc.exe', '-std=c17', '-O2', '-g0', '-DNDEBUG', '-D_WIN32_WINNT=0x0A00',
            '-DWIN32_LEAN_AND_MEAN', '-include', 'windows.h', '-fno-strict-aliasing', '-shared', '-Wl,--no-insert-timestamp', '-s',
            '-I' + str(dest / 'include'), '-I' + str(toolchain / 'include/python3.14'),
            '-I' + str(site / 'cysignals'), '-I' + str(site / 'cypari2'),
            code.relative_to(dest), runtime / 'bin/libpython3.14.dll', runtime / 'bin/libpari.dll', '-o', pyd.name
        ], cwd=dest, env=env, check=True)
        imports = subprocess.check_output([tc / 'objdump.exe', '-p', pyd], env=env).lower()
        required = (b'getcurrentthreadstacklimits', b'longjmp', b'libpari.dll')
        if not all(symbol in imports for symbol in required):
            raise RuntimeError('Missing native error recovery in ' + name)
        if any(symbol in imports for symbol in (b'msys-2.0.dll', b'cygwin1.dll')):
            raise RuntimeError('Unexpected POSIX dependency in ' + name)
        print(hashlib.sha256(pyd.read_bytes()).hexdigest(), pyd.name, flush=True)
    build_mpfr(source, runtime, toolchain, dest, env)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--runtime', type=Path, default=None)
    parser.add_argument('--toolchain', type=Path, default=Path('work/ucrt/ucrt64'))
    parser.add_argument('--dest', type=Path, default=Path('work/pari_errors'))
    parser.add_argument('--offline', action='store_true')
    opts = component_args(parser)
    build(opts.source.resolve(), opts.runtime.resolve(), opts.toolchain.resolve(),
          opts.dest.resolve(), opts.offline)
