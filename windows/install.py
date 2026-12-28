"""Deploy Windows changes from the selected Sage source into a dedicated, unpacked portable prefix.

Run after compile_native.py. The runtime must be closed during installation.
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

from bootstrap import ensure
import patch_singular_tasks
import prepare_gap_docs
import patch_gap_time
import patch_gap_text
import stage_cython
import stage_cython_extra
import relocate_scripts
from build_polynomials import MODULES

from compile_native import STEPS
from refresh_metadata import SUFFIX, distribution, write_metadata
from sage_version import HERE, RUNTIME_RECORD, SITE, SOURCE, STAGE_RECORD, default_runtime, source_info

BUNDLES = ('graphs/stage', 'graphs/nauty/stage', 'meataxe/stage', 'optional/prefix',
           'spawn/stage', 'scip/prefix', 'cvxpy/prefix')
MODULE_PATHS = {
    'pari_errors/convert_sage_real_mpfr': 'libs/pari',
    'extensions/process': 'interfaces', 'matrices/matrix_mod2_dense': 'matrix',
    'matrices/matrix_gf2e_dense': 'matrix', 'extensions/real_mpfi': 'rings',
    'matrices/multi_modular': 'arith',
    'extensions/cvxpy_backend': 'numerical/backends',
    'extensions/expression': 'symbolic', 'padics/padic_relaxed_element': 'rings/padics',
    'padics/sage_ostools': 'misc', 'pbori/pbori': 'rings/polynomial/pbori',
    'launcher/singular': 'libs/singular', 'minpoly/linbox_flint_interface': 'libs/linbox',
    **{'eclib/'+x: 'libs/eclib' for x in ('mat', 'homspace', 'mwrank', 'newforms')},
    **{'poly/patched/'+x: 'rings/polynomial' for x in MODULES},
}
TOOLS = ('launcher/sage.exe', 'launcher/gap.exe', 'launcher/gap-real.exe',
         'launcher/python-utf8.exe', 'launcher/Singular.exe', 'eclfix/libec-14.dll',
         'launcher/libsingular_resources-4-4-1.dll', 'singular-core/libSingular-4-4-1.dll')
PARI_MODULES = tuple('pari_errors/' + name + SUFFIX for name in ('handle_error', 'closure'))


def copy(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.is_file() or src.stat().st_size != dest.stat().st_size or src.read_bytes() != dest.read_bytes():
        shutil.copy2(src, dest)
    return str(dest)


def install(rt, work, toolchain, offline, toolchain_cache=None, source=SOURCE):
    identity = source_info(source)
    stage = work / STAGE_RECORD
    if not stage.is_file():
        raise ValueError(f"Missing {stage}. Run compile_native.py before installation.")
    state = json.loads(stage.read_bytes())
    if state.get("source") != identity or state.get("components") != sorted(STEPS):
        raise ValueError(f"Incomplete or mismatched {stage}. Run compile_native.py for this source.")
    sage_source = source / 'src/sage'
    site = rt / SITE
    distribution(site, identity)
    sage = site / 'sage'
    if not (site/'cypari2').is_dir() or not (rt/'bin/libpython3.14.dll').is_file():
        raise ValueError('Expected a dedicated Sage UCRT64 3.14 prefix')
    for f in [*BUNDLES, *TOOLS, *PARI_MODULES, *(k+SUFFIX for k in MODULE_PATHS)]:
        if not (work/f).exists():
            raise FileNotFoundError(work/f)
    wheel = work / 'parallel/cloudpickle-3.1.3-py3-none-any.whl'
    url = 'https://files.pythonhosted.org/packages/a4/42/3b121b42b114919ffc6195a81c1c7065a465f62f46477fbdb87a07699e51/'
    ensure(wheel, '1654f4f18e416447210a63c5c25a135d65a292156aa5fa519dfa4baf7726dddb',
           22399, [url+wheel.name], offline)
    # Do not leave a full-build marker behind after a partial reinstall.
    (rt / RUNTIME_RECORD).unlink(missing_ok=True)
    with zipfile.ZipFile(wheel) as z:
        z.extractall(site)
    ignore = shutil.ignore_patterns('__pycache__', '*.pyc')
    for bundle in BUNDLES:
        shutil.copytree(work/bundle, rt, ignore=ignore, dirs_exist_ok=True, copy_function=lambda a,b:copy(Path(a),Path(b)))
    for name, folder in MODULE_PATHS.items():
        binary = work / (name+SUFFIX)
        copy(binary, sage/folder/binary.name)
    for name in TOOLS:
        copy(work/name, rt/'bin'/Path(name).name)
    for name in PARI_MODULES:
        copy(work/name, site/'cypari2'/Path(name).name)
    copy(work/'launcher/sage.exe', rt/'sage.exe')
    for name in ('sage.bat','python.bat','SageMath-Windows.ipynb'):
        copy(HERE/name, rt/name)
    copy(HERE/'sitecustomize.py', site/'sitecustomize.py')
    # Replace the complete installed Python source, including headers and all
    # Cython inputs. Leave generated interpreter wrappers in place.
    for p in sage_source.rglob('*'):
        if p.suffix not in ('.py','.pyi','.pyx','.pxi','.pxd','.h') or not p.is_file():
            continue
        rel = p.relative_to(sage_source)
        if rel.parts[:2] == ('tests','type_checking'):
            continue
        copy(p, sage/rel)
    copy(HERE/'config.py', sage/'config.py')
    (sage/'__init__.py').write_text('"""SageMath for native Windows."""\n', encoding='utf-8')
    copy(sage_source/'ext_data/gap/kernel-info.g', sage/'ext_data/gap/kernel-info.g')
    copy(source/'conftest.py', sage/'conftest.py')
    copy(HERE/'linbox_flint_windows.pyx', sage/'libs/linbox/linbox_flint_interface.pyx')
    for name in ('README-portable.txt',
                 'share/gap/pkg/gauss/bin/x86_64-pc-cygwin-default64-kv11/gauss.so.cygwin.bak'):
        (rt/name).unlink(missing_ok=True)
    for name in ('_pydevd_bundle/pydevd_cython', '_pydevd_frame_eval/pydevd_frame_evaluator'):
        (site/'debugpy/_vendored/pydevd'/(name+'.cp39-win_amd64.pyd')).unlink(missing_ok=True)
    if not (sage_source/'symbolic/gamma_products.py').exists():
        (sage/'symbolic/gamma_products.py').unlink(missing_ok=True)
    for p in (rt/'lib/python3.14').rglob('*.pyc'):
        if p.parent.name == '__pycache__' and p.resolve().is_relative_to(rt):
            p.unlink()
    lib = rt/'share/singular/LIB'
    patch_singular_tasks.apply(lib,lib)
    prepare_gap_docs.install(rt, work/'gap', offline)
    patch_gap_time.install(rt)
    patch_gap_text.install(rt)
    stage_cython.stage(toolchain, rt/'tools/ucrt64', work/'cvxpy'/stage_cython.NUMPY_WHEEL,
                       cache=toolchain_cache)
    stage_cython_extra.stage(work, rt/'tools/ucrt64', source)
    lisp = 'load-linearalgebra-lisp-files.lisp'
    copy(HERE/lisp,rt/'share/maxima/5.49.0/share/linearalgebra'/lisp)
    for name in ['python3.14','openssl','libffi','bzip2','sqlite','xz','zstd','mpdecimal','libwinpthread','expat','ncurses']:
        sub = Path('share/licenses')/name
        if (toolchain/sub).is_dir():
            shutil.copytree(toolchain/sub,rt/sub,dirs_exist_ok=True)
    copy(source/'COPYING.txt', rt/'share/licenses/sagemath/COPYING.txt')
    copy(HERE/'PORT-LICENSE.txt', rt/'share/licenses/sagemath-windows-build/LICENSE.txt')
    if (HERE/'README.zh-CN.md').exists():
        copy(HERE/'README.zh-CN.md', rt/'README.zh-CN.md')
    subprocess.run([sys.executable,'-B',HERE/'install_jupyter.py','--runtime',rt,
                    '--staging',work/'notebook',*(['--offline'] if offline else [])],check=True)
    for name in ('pythoncom314.dll','pywintypes314.dll'):
        copy(site/'pywin32_system32'/name, rt/'bin'/name)
    relocate_scripts.install(rt)
    write_metadata(rt, source, identity)
    print('Installed SageMath', identity['sage_version'], 'in', rt)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source',type=Path,default=SOURCE,help='Patched Sage checkout')
    ap.add_argument('--runtime',type=Path)
    ap.add_argument('--work',type=Path,default=Path('work'))
    ap.add_argument('--toolchain',type=Path)
    ap.add_argument('--toolchain-cache', type=Path, help='Same archive directory as bootstrap.py --cache')
    ap.add_argument('--offline',action='store_true')
    args = ap.parse_args()
    install((args.runtime or default_runtime(args.source)).resolve(strict=True), args.work.resolve(),
            (args.toolchain or args.work/'ucrt/ucrt64').resolve(), args.offline, args.toolchain_cache, args.source.resolve())
