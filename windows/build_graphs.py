"""Build the SageMath graph extensions with MinGW UCRT64.

Call with the workspace as current directory. Requires a CPython 3.14
UCRT64 build prefix with g++, objdump, GMP and Boost, and the Sage Python
runtime for Cython, cysignals and memory_allocator. The host Python needs
zstandard. The optional libraries are pinned to MSYS2 package SHA-256 sums.
Only the destination directory is written during this build.
"""
import argparse
import concurrent.futures
import hashlib
import os
from pathlib import Path
from sage_version import SOURCE, component_args
import shutil
import subprocess
import tarfile
import urllib.request
import zstandard

PACKAGES = {
    'bliss-0.77.r17.g104c138-1': 'c4b8808ffd27d6fae789487b580889024f5db064f933df13855d3bb7ee95555b',
    'mcqd-1.0.0-1': 'fda1304bcc375cdea8a179a525b3f75d4606d2bd839254ea535c7d3f30e0713f',
    'treedec-0.9.3-3': 'd36bcd61b5869939992718eacbab6655244270be05a172df1c6ecafc92fb9a71',
}


def get_package(dest, package):
    cache = dest / 'cache'
    cache.mkdir(parents=True, exist_ok=True)
    file = cache / ('mingw-w64-ucrt-x86_64-' + package + '-any.pkg.tar.zst')
    if not file.exists() or hashlib.sha256(file.read_bytes()).hexdigest() != PACKAGES[package]:
        if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
            raise RuntimeError(f"Offline cache missing or invalid: {file}")
        with urllib.request.urlopen('https://repo.msys2.org/mingw/ucrt64/' + file.name, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != PACKAGES[package]:
            raise RuntimeError('Unexpected SHA-256 for ' + file.name)
        file.write_bytes(data)
    prefix = dest / 'ucrt64'
    # Resolve a stable prefix before concurrent archive members create it.
    prefix.mkdir(exist_ok=True, parents=True)
    prefix = prefix.resolve(strict=True)
    with file.open('rb') as raw, zstandard.ZstdDecompressor().stream_reader(raw) as stream, tarfile.open(fileobj=stream, mode='r|') as archive:
        for member in archive:
            if not member.isfile() or not member.name.startswith('ucrt64/'):
                continue
            target = (dest / member.name).resolve()
            if not target.is_relative_to(prefix.resolve()):
                raise RuntimeError(member.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.extractfile(member).read())
    print('verified', file.name, flush=True)


def build(source, runtime, toolchain, dest):
    src = source / 'src'
    site = runtime / 'lib/python3.14/site-packages'
    tcbin = toolchain / 'bin'
    dest.mkdir(exist_ok=True, parents=True)
    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ['PATH']]),
               TEMP=str(dest), TMP=str(dest))
    env.pop('PYTHONHOME', None)
    env.pop('PYTHONPATH', None)
    prefix = dest / 'ucrt64'
    stage = dest / 'stage'
    out = stage / 'lib/python3.14/site-packages/sage/graphs'
    (out / 'graph_decompositions').mkdir(exist_ok=True, parents=True)
    (stage / 'bin').mkdir(exist_ok=True, parents=True)

    def run(*cmd, cwd=src):
        subprocess.run(cmd, cwd=cwd, env=env, check=True)

    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda p: get_package(dest, p), PACKAGES))
    shutil.copytree(prefix / 'share/licenses', stage / 'share/licenses', dirs_exist_ok=True)
    dll = stage / 'bin/libbliss.dll'
    shutil.copyfile(prefix / 'bin/libbliss.dll', dll)

    # Sage allocates qmax using MemoryAllocator. MSYS2 MCQD overwrites
    # this pointer with new[] and leaks it. Write into Sage's n-element
    # buffer and suppress progress output like Sage's own build does.
    header = prefix / 'include/mcqd.h'
    h = header.read_text(encoding='utf-8')
    allocation = 'maxclique = new int[QMAX.size()];'
    if h.count(allocation) != 1:
        raise RuntimeError('Unexpected MCQD header')
    h = h.replace(allocation, '// Use the n entries allocated by Sage.')
    header.write_text(''.join(line for line in h.splitlines(keepends=True)
                              if not ('std::cout' in line and 'current max' in line)), encoding='utf-8')

    # Avoid indexing the first row of a zero-row adjacency matrix. Use
    # size_t to avoid a signed 32-bit multiplication for large orders.
    copied = dest / 'src/sage/graphs'
    copied.mkdir(exist_ok=True, parents=True)
    mcqd = src / 'sage/graphs/mcqd.pyx'
    data = mcqd.read_text(encoding='utf-8')
    if '    if n == 0:' not in data:
        data = data.replace('    cdef int n = G.order()', '    cdef int n = G.order()\n    if n == 0:\n        return []')
    data = data.replace('mem.calloc(n*n,', 'mem.calloc(<size_t>n*n,')
    data = data.replace('    cdef int clique_number\n', '    cdef int clique_number = 0\n')
    (copied / 'mcqd.pyx').write_text(data, encoding='utf-8')
    shutil.copyfile(copied / 'mcqd.pyx', out / 'mcqd.pyx')

    def check(binary):
        imports = subprocess.check_output([tcbin / 'objdump.exe', '-p', binary], env=env).lower()
        if b'msys-2.0.dll' in imports or b'cygwin1.dll' in imports:
            raise RuntimeError('Unexpected dependency on POSIX emulation')
        print(hashlib.sha256(binary.read_bytes()).hexdigest(), binary.name, flush=True)
    check(dll)
    directives = ('auto_pickle=False,autotestdict=False,binding=True,'
                  'c_api_binop_methods=True,cdivision=True,cpow=True,'
                  'embedsignature=True,fast_getattr=True')
    def extension(name):
        mod = 'sage.graphs.' + name
        relative = Path(*mod.split('.')).with_suffix('.pyx')
        code = dest / (relative.stem + '.cpp')
        pyd = stage / 'lib/python3.14/site-packages' / relative.with_suffix('.cp314-mingw_x86_64_ucrt_gnu.pyd')
        cwd = dest / 'src' if name == 'mcqd' else src
        run(tcbin / 'python.exe', '-I', '-B', '-c',
            "import sys; sys.path.insert(0,sys.argv.pop(1)); "
            "from Cython.Compiler.Main import setuptools_main; "
            "sys.path.pop(0); setuptools_main()",
            site, '-3', '--cplus', '--module-name', mod, '-I', src,
            '--embed-positions', '-X', directives, '-o', code, relative, cwd=cwd)
        includes = [prefix / 'include', toolchain / 'include/python3.14', site / 'cysignals',
                    site / 'memory_allocator', src, src / relative.parent, src / 'sage/cpython']
        libs = [runtime / 'bin/libpython3.14.dll']
        if name == 'bliss':
            libs += [prefix / 'lib/libbliss.dll.a']
        run(tcbin / 'g++.exe', '-std=gnu++17', '-O2', '-g0', '-DNDEBUG',
            '-fno-strict-aliasing', '-shared', '-Wl,--no-insert-timestamp', '-s',
            *['-I' + str(p) for p in includes], code, *libs, '-o', pyd)
        check(pyd)
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        list(pool.map(extension, ['bliss', 'mcqd', 'graph_decompositions.tdlib']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--runtime', type=Path, default=None)
    parser.add_argument('--toolchain', type=Path, default=Path('work/ucrt/ucrt64'))
    parser.add_argument('--dest', type=Path, default=Path('work/graphs'))
    build(**{k: v.resolve() for k, v in vars(component_args(parser)).items()})
