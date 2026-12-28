"""Stage native graph generation programs and Windows adaptations for Sage.

Run alongside build_graphs.py from the workspace. In the runtime's sage/config.py
set SAGE_NAUTY_BINS_PREFIX = 'nauty-' and merge the stage tree into the runtime.
"""
import argparse
import concurrent.futures
import hashlib
import os
from pathlib import Path
from sage_version import SOURCE, component_args
import re
import shutil
import subprocess
from build_graphs import PACKAGES, get_package

GENERATORS = {
    'nauty-2.9.3-1': '22e049c343759ed77a5159cae7aeee8a487bde95f0c906fcd467e81012710d8f',
    'buckygen-1.1-1': '8569083d0ee6d217566f874c566b2bc5cac6bf58a9245397462cffa60f2df73a',
    'benzene-20130630-1': 'a6ae4f508746799ed6b264673c32157f23183d8267185423ccf7152f901c1953',
    'plantri-5.8-1': '44b3d62f03182c93f78aae7188da5203398672111f83f137429838c1e164eeb9',
}


def adapt(path):
    data = path.read_text(encoding='utf-8')
    # Pass a list directly to CreateProcess so a path need not be quoted
    # according to POSIX shell rules. Preserve options given as integers.
    data = data.replace('f" {options}", shell=True,', '" {0}".format(options), shell=True,')
    data, count = re.subn(r"""shlex\.quote\((\w+_path)\) \+ ['"] \{0\}['"]\.format\((\w+)\),\s*shell=True,""",
                          r'[\1, *shlex.split(str(\2))],', data)
    expected = 3 if path.name in ('graph_generators.py', 'digraph_generators.py') else 1
    # Accept both the pristine release and an already ported checkout.
    if count not in (0, expected) or data.count('subprocess.Popen([') != expected:
        raise ValueError(f'Unexpected generator code in {path}, replaced {count} calls')
    if path.name == 'graph_generators.py':
        data = data.replace("command = shlex.quote(Buckygen().absolute_filename())\n        command += ' -' + ('I' if ipr else '') + 'd {0}d'.format(order)",
                            "command = [Buckygen().absolute_filename(), '-Id' if ipr else '-d', f'{order}d']")
        data = data.replace("command = shlex.quote(Benzene().absolute_filename())\n        command += (' b' if benzenoids else '') + ' {0} p'.format(hexagon_count)",
                            "command = [Benzene().absolute_filename(), *(['b'] if benzenoids else []), str(hexagon_count), 'p']")
        data = data.replace("command = '{} {}'.format(shlex.quote(Plantri().absolute_filename()),\n                                 options)",
                            "command = [Plantri().absolute_filename(), *shlex.split(str(options))]")
        data = data.replace('subprocess.Popen(command, shell=True,', 'subprocess.Popen(command,')
        data = data.replace('        import shlex\n        command = [B', '        command = [B')
    if path.name == 'digraph_generators.py':
        data = data.replace('for b in s[:-1]:', r"for b in s.rstrip('\r\n'):")
    if path.name == 'hypergraph_generators.py':
        data = data.replace("G = Graph(s[:-1], format='graph6')", r"G = Graph(s.rstrip(b'\r\n'), format='graph6')")
    if 'shlex.quote(' in data or 'shell=True' in data:
        raise ValueError(f'Unexpected remaining shell invocation in {path}')
    return data


def adapt_shortg(source):
    path = source / 'shortg.c'
    original = path.read_text(encoding='latin-1')
    data = original.replace('#if (HAVE_PIPE==0) || (HAVE_WAIT==0) || (HAVE_FORK==0)', '#if 0')
    a = data.index('static pid_t\nbeginsort(')
    b = data.index('static void\ntosort(', a)
    data = data[:a] + ('FILE *sage_sort_open(const char *);\n'
                       'FILE *sage_sort_finish(FILE *,const char *,int,int);\n\n') + data[b:]
    a = data.index('    sortpid = beginsort(')
    b = data.index('    numread = 0;', a)
    data = data[:a] + '    sortin = sage_sort_open(Tswitch ? tempdir : NULL);\n\n' + data[b:]
    data = data.replace('    fclose(sortin);', '    sortout = sage_sort_finish(sortin,Zarg,dswitch || vswitch,kswitch);')
    data = data.replace('    pid_t sortpid;', '').replace('    int status,loops;', '    int loops;')
    data = data[:data.index('     /* check that the subprocess exitted')] + '    exit(0);\n}\n'
    data = data.replace('begin sort in a subprocess', 'prepare native external merge sort')
    data = data.replace('sort subprocess.  The default is usually /tmp.', 'native sorter.  The default is the Windows temp folder.')
    path.write_text(data, encoding='latin-1')



def build_nauty(prefix, stage, tcbin, dest, env):
    # The MSYS2 2.9.3-1 executable files are libtool build-tree wrappers.
    # Compile their real entry points from Sage's pinned upstream release
    # and link the MSYS2 archive variants used in nauty's makefile.in.
    import tarfile
    import urllib.request
    archive = dest / 'cache/nauty2_9_3.tar.gz'
    digest = '9fc4edae04f88a0f5883985be3b39cf7f898fd6cc96e96b9ee25452743cc1b5b'
    if not archive.exists():
        if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
            raise RuntimeError(f"Offline cache missing or invalid: {archive}")
        with urllib.request.urlopen('https://pallini.di.uniroma1.it/nauty2_9_3.tar.gz', timeout=60) as response:
            archive.write_bytes(response.read())
    if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
        raise RuntimeError('Unexpected nauty source checksum')
    source = dest / 'native-nauty'
    source.mkdir(exist_ok=True)
    with tarfile.open(archive, 'r:gz') as tar:
        for member in tar:
            name = Path(member.name)
            if member.isfile() and name.parent.as_posix() == 'nauty2_9_3' and name.suffix in ('.h', '.c'):
                (source / name.name).write_bytes(tar.extractfile(member).read())
    for header in (prefix / 'include/nauty').glob('*.h'):
        shutil.copyfile(header, source / header.name)

    adapt_shortg(source)

    def program(name):
        base = {'genbgL':'genbg', 'gengL':'geng', 'countg':'testg', 'pickg':'testg'}.get(name, name)
        variant = ''
        args = []
        if name in ('genbg','geng','watercluster2'):
            variant, args = 'W1', ['-DMAXN=WORDSIZE', '-DWORDSIZE=32']
        elif name == 'gentourng':
            variant, args = 'W1', ['-DMAXN=24', '-DWORDSIZE=32']
        elif name in ('genbgL','gengL'):
            variant, args = 'L1', ['-DMAXN=WORDSIZE', '-DWORDSIZE=64']
            if name == 'genbgL':
                args += ['-DMAXN1=30']
        elif name == 'genquarticg':
            variant, args = 'L1', ['-DWORDSIZE=64']
        elif name == 'genposetg':
            variant, args = 'S1', ['-DMAXN=WORDSIZE', '-DWORDSIZE=16']
        elif name == 'genktreeg':
            variant, args = '1', ['-DMAXN=WORDSIZE']
        elif name == 'cubhamg':
            # Large local arrays exceed the default MinGW PE stack reserve.
            args = ['-Wl,--stack,67108864']
        elif name == 'planarg':
            args = ['planarity.c']
        elif name == 'shortg':
            args = [Path(__file__).resolve().with_name('shortg_windows.c')]
        elif name == 'uniqg':
            args = ['nausha.c']
        exe = stage / 'bin' / ('nauty-' + name + '.exe')
        cmd = [tcbin / 'gcc.exe', '-std=gnu17', '-O2', '-g0', '-s', '-Wl,--no-insert-timestamp',
               base+'.c', *args, prefix / 'lib' / ('libnauty' + variant + '.a'), '-o', exe]
        result = subprocess.run(cmd, cwd=source, env=env, capture_output=True)
        if result.returncode:
            print(name, result.stderr.decode(errors='replace')[:1300], flush=True)
            return name
        return None

    names = [e.stem for e in sorted((prefix / 'bin').glob('*.exe')) if e.stem not in ('buckygen','benzene','plantri','fullgen')]
    names.append('shortg')
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        failures = list(filter(None,pool.map(program, names)))
    if failures:
        raise RuntimeError('Compilation failed for ' + ', '.join(failures))



def build_planar(stage, tcbin, dest, env):
    # The UCRT translates byte 10 to CRLF on text-mode streams. This
    # corrupts planar_code vertex numbers. Set stdout binary at startup.
    import tarfile
    import urllib.request
    import zipfile
    refs = [
        ('plantri58.tar.gz','e78a944116fec9f2c9f5e484206276cc2b0043bae803e9815f4b2683614629b8',
         'https://users.cecs.anu.edu.au/~bdm/plantri/plantri58.tar.gz'),
        ('buckygen-1.1.zip','c151b33078913bed7f72977821d246c6dda5e01b64a53d963b5f95b65852e634',
         'https://caagt.ugent.be/buckygen/buckygen-1.1.zip'),
    ]
    for name, digest, url in refs:
        archive = dest / 'cache' / name
        if not archive.exists():
            if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
                raise RuntimeError(f"Offline cache missing or invalid: {archive}")
            with urllib.request.urlopen(url,timeout=60) as response:
                archive.write_bytes(response.read())
        if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
            raise RuntimeError('Unexpected source checksum: ' + name)
        if archive.suffix == '.zip':
            with zipfile.ZipFile(archive) as z:
                z.extractall(dest, members=['buckygen-1.1/buckygen.c','buckygen-1.1/splay.c'])
        else:
            with tarfile.open(archive, 'r:gz') as tar:
                tar.extractall(dest, filter='data')
    init = dest / 'binary_stdout.h'
    init.write_text('#include <stdio.h>\n#include <fcntl.h>\n#include <io.h>\n'
                    'static void __attribute__((constructor)) sage_binary_out(void) {\n'
                    '    _setmode(_fileno(stdout), _O_BINARY);\n}\n', encoding='ascii')
    def one(name):
        src = dest / ('buckygen-1.1' if name == 'buckygen' else 'plantri58')
        path = src / (name + '.c')
        path.write_bytes(path.read_bytes().replace(b'#define CPUTIME 1', b'#define CPUTIME 0'))
        subprocess.run([tcbin / 'gcc.exe', '-std=gnu17', '-O2', '-g0', '-s', '-Wl,--no-insert-timestamp',
                        '-DNOTIMES', '-include', init, path, '-o', stage / 'bin' / (name + '.exe')],
                       cwd=src, env=env, check=True)
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        list(pool.map(one,['buckygen','plantri','fullgen']))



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
    (out / 'generators').mkdir(exist_ok=True, parents=True)
    (stage / 'bin').mkdir(exist_ok=True, parents=True)
    PACKAGES.update(GENERATORS)
    # Extract into the shared ucrt64/bin directory in a stable order.
    for package in GENERATORS:
        get_package(dest, package)
    shutil.copytree(prefix / 'share/licenses', stage / 'share/licenses', dirs_exist_ok=True)
    shutil.copyfile(prefix / 'bin/benzene.exe', stage / 'bin/benzene.exe')
    build_planar(stage, tcbin, dest, env)
    build_nauty(prefix, stage, tcbin, dest, env)
    for name in ('graph_generators.py', 'digraph_generators.py', 'hypergraph_generators.py', 'generators/trees.pyx'):
        (out / name).write_text(adapt(src / 'sage/graphs' / name), encoding='utf-8', newline='\n')

    directives = ('auto_pickle=False,autotestdict=False,binding=True,'
                  'c_api_binop_methods=True,cdivision=True,cpow=True,'
                  'embedsignature=True,fast_getattr=True')
    code = dest / 'trees.c'
    pyd = out / 'generators/trees.cp314-mingw_x86_64_ucrt_gnu.pyd'
    subprocess.run([tcbin / 'python.exe', '-I', '-B', '-c',
                    "import sys; sys.path.insert(0,sys.argv.pop(1)); "
                    "from Cython.Compiler.Main import setuptools_main; "
                    "sys.path.pop(0); setuptools_main()",
                    site, '-3', '--module-name', 'sage.graphs.generators.trees', '-I', src,
                    '--embed-positions', '-X', directives, '-o', code, 'sage/graphs/generators/trees.pyx'],
                    cwd=out.parent.parent, env=env, check=True)
    includes = [toolchain / 'include/python3.14', site / 'cysignals', site / 'memory_allocator',
                src, src / 'sage/cpython', src / 'sage/data_structures', src / 'sage/ext']
    subprocess.run([tcbin / 'gcc.exe', '-std=gnu17', '-O2', '-g0', '-DNDEBUG',
                    '-fno-strict-aliasing', '-shared', '-Wl,--no-insert-timestamp', '-s',
                    *['-I' + str(p) for p in includes], code, runtime / 'bin/libpython3.14.dll',
                    runtime / 'bin/libgmp-10.dll', '-o', pyd], env=env, cwd=src, check=True)
    for file in [pyd, *sorted((stage / 'bin').glob('*.exe'))]:
        imports = subprocess.check_output([tcbin / 'objdump.exe', '-p', file], env=env).lower()
        if b'msys-2.0.dll' in imports or b'cygwin1.dll' in imports:
            raise RuntimeError('Unexpected dependency on POSIX emulation')
        print(hashlib.sha256(file.read_bytes()).hexdigest(), file.name, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--runtime', type=Path, default=None)
    parser.add_argument('--toolchain', type=Path, default=Path('work/ucrt/ucrt64'))
    parser.add_argument('--dest', type=Path, default=Path('work/graphs/nauty'))
    build(**{k: v.resolve() for k, v in vars(component_args(parser)).items()})
