"""Rebuild the native eclib DLL without direct access to PARI TLS variables.

Run from the workspace root with the same UCRT toolchain and native runtime
as build_eclib.py. The output DLL goes into --dest, never into the runtime.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from sage_version import SOURCE, component_args
import argparse, configparser, hashlib, os, re, subprocess, tarfile, urllib.request

# Only call exported PARI functions. PARI for Win64 is built with 64-bit
# PARI integers, unlike C++ long (32 bits). No data or TLS imports.
PARI_FUNCTIONS = r"""
#include <cstdint>
#include <cstddef>
namespace pari_win64 {
using GEN = std::int64_t*;
using pari_sp = std::uintptr_t;
static_assert(sizeof(pari_sp) == 8, "64-bit UCRT runtime required");
extern "C" {
    pari_sp get_avma();
    void set_avma(pari_sp);
    void pari_init(std::size_t, std::uint64_t);
    GEN strtoi(const char*);
    GEN absi(GEN);
    GEN Z_factor(GEN);
    GEN gtovec(GEN);
    GEN compo(GEN, std::int64_t);
    char* GENtostr(GEN);
    void pari_free(void*);
    std::int64_t isprime(GEN);
    GEN stoi(std::int64_t);
    GEN mkvecn(std::int64_t, ...);
    GEN ellinit(GEN, GEN, std::int64_t);
    GEN ellap(GEN, GEN);
    std::int64_t itos(GEN);
}
}
using namespace pari_win64;
"""


def windows_pari_source(data):
    edits = [
        ('#include <pari/pari.h>', PARI_FUNCTIONS),
        ('if (!avma)', 'if (!get_avma())'),
        ('pari_sp av=avma;', 'pari_sp av=get_avma();'),
        ('avma=av;', 'set_avma(av);'),
        ('setsigne(x,1);', 'x = absi(x);'),
        ('x = gel(Z_factor(x),1);', 'x = compo(Z_factor(x),1);'),
        ('settyp(x,t_VEC);', 'x = gtovec(x);'),
        ('string ans(GENtostr(x));', 'char* raw = GENtostr(x);\n  string ans(raw);\n  pari_free(raw);'),
        ('itos(ellap(ellinit(ai, pp, 0), pp))', 'itos(pari_win64::ellap(ellinit(ai, pp, 0), pp))'),
    ]
    for old, new in edits:
        if old not in data:
            raise ValueError("Unexpected eclib PARI glue: " + old)
        data = data.replace(old, new)
    return data


def build(source, runtime, toolchain, dest, archive, jobs):
    wrap = configparser.ConfigParser()
    wrap.read(source / 'subprojects/eclib.wrap')
    ref = wrap['wrap-file']
    dest.mkdir(parents=True, exist_ok=True)
    archive = archive or dest / ref['source_filename']
    if not archive.exists():
        if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
            raise RuntimeError(f"Offline cache missing or invalid: {archive}")
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(urllib.request.urlopen(ref['source_url'], timeout=90).read())
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ref['source_hash']:
        raise ValueError('Invalid upstream eclib source archive')
    folder = dest / ref['directory'] / 'libsrc'
    with tarfile.open(archive) as t:
        for member in t:
            if not member.isfile() or not member.name.startswith(ref['directory'] + '/libsrc/'):
                continue
            path = (dest / member.name).resolve()
            if not path.is_relative_to(folder):
                raise ValueError(member.name)
            path.parent.mkdir(exist_ok=True, parents=True)
            content = t.extractfile(member).read()
            if path.name == 'parifact.cc':
                content = windows_pari_source(content.decode()).encode()
            if not path.is_file() or path.read_bytes() != content:
                path.write_bytes(content)
    names = []
    for line in (folder / 'Makefile.am').read_text().splitlines():
        if re.match(r'^(PROCS|QCURVES|QRANK|G0N)_DOTCCS = ', line):
            names.extend(line.partition('=')[2].split())
    if len(names) < 70:
        raise RuntimeError("eclib source list not found")
    out = dest / 'obj'
    out.mkdir(exist_ok=True)
    tcbin = toolchain / 'bin'
    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ['PATH']]))
    compiler = tcbin / 'g++.exe'
    flags = ['-std=gnu++17', '-O1', '-g0', '-DFLINT=1', '-DNDEBUG',
             '-DNOMINMAX', '-DVERSION="20250627"', '-fno-strict-aliasing',
             '-Wa,-mbig-obj', '-I' + str(folder)]
    def compile_one(name):
        obj = out / (name + '.o')
        path = folder / name
        if obj.is_file() and obj.stat().st_mtime_ns >= max(path.stat().st_mtime_ns, Path(__file__).stat().st_mtime_ns):
            return obj
        with (out / (name + '.log')).open('w') as log:
            p = subprocess.run([compiler, *flags, '-c', path, '-o', obj],
                               cwd=folder, env=env, stdout=log, stderr=subprocess.STDOUT)
        print(name, 'OK' if not p.returncode else 'FAILED', flush=True)
        return obj if not p.returncode else None
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        objs = list(pool.map(compile_one, names))
    if None in objs:
        raise RuntimeError('See obj/*.log for errors')
    dll = dest / 'libec-14.dll'
    libraries = [runtime / 'bin' / name for name in ('libflint-24.dll', 'libntl-45.dll',
                 'libgmp-10.dll', 'libmpfr-6.dll','libpari.dll')]
    subprocess.run([compiler, '-shared', '-Wl,--no-insert-timestamp', '-Wl,--export-all-symbols',
                    '-s', *objs, *libraries, '-o', dll], cwd=folder, check=True, env=env)
    metadata = subprocess.check_output([tcbin / 'objdump.exe', '-p', dll], env=env)
    if any(v in metadata.lower() for v in (b'cygwin1.dll', b'msys-2.0.dll')) or re.search(rb'\s(avma|pari_mainstack)\r?\n',metadata):
        raise RuntimeError('Unsupported imports')
    print(hashlib.sha256(dll.read_bytes()).hexdigest(), dll)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source', type=Path, default=SOURCE)
    ap.add_argument('--runtime', type=Path, default=None)
    ap.add_argument('--toolchain', type=Path, default=Path('work/ucrt/ucrt64'))
    ap.add_argument('--dest', type=Path, default=Path('work/eclfix'))
    ap.add_argument('--archive', type=Path, default=Path('work/eclib/eclib-20250627.tar.bz2'))
    ap.add_argument('--jobs', type=int, default=5)
    build(**{k:v.resolve() if isinstance(v,Path) else v for k,v in vars(component_args(ap)).items()})
