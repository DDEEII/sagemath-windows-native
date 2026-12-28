"""Build PySCIPOpt 6.4.0 for Sage's Windows x64 UCRT64 Python 3.14 runtime.

Use a host Python 3.12+ with zstandard and a UCRT64 GCC/Python development prefix.
  python outputs/sage/windows/build_scip.py --ucrt work/ucrt/ucrt64 --dest work/scip
Artifacts are staged below DEST/prefix. Merge that tree into the Sage runtime.
Only the Python adapter is rebuilt. The SCIP shared library and its private
dependencies are the upstream project's native Windows release binaries.
"""
import argparse, base64, csv, hashlib, io, json, os, shutil, subprocess, tarfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile
import zstandard

WHEEL = 'pyscipopt-6.4.0-cp314-cp314-win_amd64.whl'
SOURCE = 'pyscipopt-6.4.0.tar.gz'
SCIP = 'scip-10.1.1.tar.gz'
NUMPY = 'mingw-w64-ucrt-x86_64-python-numpy-2.5.5-1-any.pkg.tar.zst'
VC = 'vc14_runtime-14.52.37029-h0e191be_46.conda'
SOURCES = {
    WHEEL: ('https://files.pythonhosted.org/packages/7c/76/edefd67ba07ffc886642720e7946b353424c24e262e6af18fca50d756fba/'+WHEEL,
            '138944c8e94b5b1773576d87053b7d5dfeb0924fa871b14d7e5c562fbacc1fb6'),
    SOURCE: ('https://files.pythonhosted.org/packages/79/47/126c6d6766aa05cd619fc96d97f151f786bb6215774502359a77875b0f60/'+SOURCE,
             '54cb851d5be5eeab9b965f473fbaa0b7ea4f73eeeb5b40144094a175b0df858f'),
    SCIP: ('https://codeload.github.com/scipopt/scip/tar.gz/refs/tags/v10.1.1',
           'e766826408f2a653b67943804914429c2ac883a68e1a014d6aef3bf755433599'),
    NUMPY: ('https://repo.msys2.org/mingw/ucrt64/'+NUMPY,
            'a78a71e2c1c105df94e4e1da58faeadbc3249210ef96b9ef5edd36eb24c7edaa'),
    VC: ('https://conda.anaconda.org/conda-forge/win-64/'+VC,
         '8291fefd950b3cab8770327ce3db243bb9c6cbe9a4fb9e635dd260bb2bb514d7')
}
CONFIG = """#pragma once
#define SCIP_BUILD_TYPE "Release"
#define SCIP_VERSION_MAJOR 10
#define SCIP_VERSION_MINOR 1
#define SCIP_VERSION_PATCH 1
#define SCIP_VERSION_API 156
#define SCIP_NO_SIGACTION
#define TPI_NONE
#define SCIP_NO_STRTOK_R
#define SCIP_ROUNDING_MS
"""
def fetch(folder):
    for name, (url, expected) in SOURCES.items():
        p = folder/name
        if not p.exists():
            if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
                raise RuntimeError(f"Offline cache missing or invalid: {p}")
            with urlopen(url, timeout=100) as source, p.open('wb') as out:
                shutil.copyfileobj(source, out)
        if hashlib.sha256(p.read_bytes()).hexdigest() != expected:
            raise RuntimeError(f'Integrity error in {p}')
    (folder/'sources.json').write_text(json.dumps(SOURCES,indent=2)+'\n')

def stream_zstd(stream, mappings):
    with zstandard.ZstdDecompressor().stream_reader(stream) as reader, tarfile.open(fileobj=reader,mode='r|') as tf:
        for member in tf:
            if member.isfile() and member.name in mappings:
                target=mappings[member.name]
                target.parent.mkdir(exist_ok=True,parents=True)
                target.write_bytes(tf.extractfile(member).read())

def build(d, ucrt):
    for name in (SOURCE, SCIP):
        with tarfile.open(d/name) as tf:
            for entry in tf:
                if not entry.isfile():
                    continue
                if '/src/' in entry.name or entry.name.endswith('/LICENSE'):
                    tf.extract(entry,d,filter='data')
    with (d/NUMPY).open('rb') as stream, zstandard.ZstdDecompressor().stream_reader(stream) as reader, tarfile.open(fileobj=reader,mode='r|') as tf:
        for member in tf:
            if member.isfile() and member.name.startswith('ucrt64/lib/python3.14/site-packages/numpy/_core/include/'):
                tf.extract(member,d,filter='data')
    scip=d/'scip-10.1.1/src'
    (scip/'scip/config.h').write_text(CONFIG,encoding='ascii')
    (scip/'scip/scip_export.h').write_text('#define SCIP_EXPORT __declspec(dllimport)\n',encoding='ascii')
    np=d/'ucrt64/lib/python3.14/site-packages/numpy/_core/include'
    gcc=ucrt/'bin/gcc.exe'
    env=os.environ.copy()
    env['PATH']=str(ucrt/'bin')+os.pathsep+env['PATH']
    env['TMP']=env['TEMP']=str(d)
    subprocess.run([gcc,'-c','-Og','-g0','-fno-strict-aliasing','-fwrapv','-Wa,-mbig-obj',
                    '-I'+str(ucrt/'include/python3.14'),'-I'+str(np),'-I'+str(scip),
                    'pyscipopt-6.4.0/src/pyscipopt/scip.c','-o','scip.o'],cwd=d,env=env,check=True)
    # The DLL export table uses its original name libscip.dll.
    subprocess.run([gcc,'-shared','scip.o',d/'prefix/lib/python3.14/site-packages/pyscipopt.libs/libscip.dll',
                    ucrt/'lib/libpython3.14.dll.a','-o','scip.cp314-mingw_x86_64_ucrt_gnu.pyd'],cwd=d,env=env,check=True)

def prepare(d):
    site=d/'prefix/lib/python3.14/site-packages'
    libs=site/'pyscipopt.libs'
    meta=site/'pyscipopt-6.4.0.dist-info'
    licenses=meta/'licenses'
    licenses.mkdir(parents=True,exist_ok=True)
    with ZipFile(d/WHEEL) as z:
        for f in z.namelist():
            if f.endswith(('.pyd','/','/DELVEWHEEL','/RECORD','/WHEEL')):
                continue
            p=site/f
            if p.name.startswith('libscip-') and p.suffix=='.dll':
                p=p.with_name('libscip.dll')
            if not p.resolve().is_relative_to(site):
                raise ValueError(f)
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(z.read(f))
    # Retain the directory handle while the solver is loaded.
    init=site/'pyscipopt/__init__.py'
    init.write_text(init.read_text(encoding='utf8').replace('        os.add_dll_directory(libs_dir)',
                '        global _scip_dll_dir\n        _scip_dll_dir = os.add_dll_directory(libs_dir)'),encoding='utf8')
    with ZipFile(d/VC) as conda:
        for name in conda.namelist():
            if name.endswith('.tar.zst'):
                with conda.open(name) as stream:
                    stream_zstd(stream,{'vcruntime140.dll':libs/'vcruntime140.dll',
                                'vcruntime140_1.dll':libs/'vcruntime140_1.dll',
                                'info/licenses/LICENSE.TXT':licenses/'VC-runtime-LICENSE.txt'})
    (meta/'DELVEWHEEL').unlink(missing_ok=True)
    (meta/'WHEEL').write_text('Wheel-Version: 1.0\nGenerator: Sage Windows UCRT64 local build\nRoot-Is-Purelib: false\nTag: cp314-cp314-mingw_x86_64_ucrt_gnu\n')
    (meta/'WINDOWS-SOURCES.json').write_text(json.dumps(SOURCES,indent=2)+'\n')
    return site,meta

def finish(d,site,meta):
    shutil.copy2(d/'scip-10.1.1/LICENSE',meta/'licenses/SCIP-LICENSE.txt')
    shutil.copy2(d/'scip.cp314-mingw_x86_64_ucrt_gnu.pyd',site/'pyscipopt')
    for f in [site/'pyscipopt.libs/vcruntime140.dll', site/'pyscipopt.libs/vcruntime140_1.dll', meta/'licenses/VC-runtime-LICENSE.txt']:
        if not f.exists():
            raise FileNotFoundError(f)
    record=meta/'RECORD'
    with record.open('w',newline='',encoding='utf8') as out:
        writer=csv.writer(out)
        for folder in (site/'pyscipopt',site/'pyscipopt.libs',meta):
            for p in sorted(folder.rglob('*')):
                if p.is_file() and p!=record and '__pycache__' not in p.parts:
                    h=base64.urlsafe_b64encode(hashlib.sha256(p.read_bytes()).digest()).decode().rstrip('=')
                    writer.writerow([p.relative_to(site).as_posix(),'sha256='+h,p.stat().st_size])
        writer.writerow([record.relative_to(site).as_posix(),'',''])
    print('Assembled',site)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--ucrt',type=Path,default=Path('work/ucrt/ucrt64'))
    ap.add_argument('--dest',type=Path,default=Path('work/scip'))
    ap.add_argument('--repackage',action='store_true',help='Reuse a previously built local PySCIPOpt adapter.')
    opts=ap.parse_args()
    folder=opts.dest.resolve()
    folder.mkdir(parents=True,exist_ok=True)
    fetch(folder)
    site,meta=prepare(folder)
    if not opts.repackage:
        build(folder,opts.ucrt.resolve())
    finish(folder,site,meta)
