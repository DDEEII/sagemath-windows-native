"""Build CVXPY 1.8.2 and its native solvers for SageMath's Windows UCRT64 Python 3.14."""
import os,sys,subprocess,shutil,hashlib,tarfile,json,zipfile,urllib.request,concurrent.futures as cf,re,argparse
from pathlib import Path
from sage_version import component_args

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--dest',type=Path,default=Path('work/cvxpy'))
parser.add_argument('--runtime',type=Path,default=None)
parser.add_argument('--toolchain',type=Path,default=Path('work/ucrt/ucrt64'))
parser.add_argument('--skip-fetch',action='store_true')
parser.add_argument('--jobs',type=int,default=3)
parser.add_argument('tasks',nargs='*')
opt=component_args(parser)
here=opt.dest.resolve()
here.mkdir(exist_ok=True,parents=True)
base=opt.runtime.resolve()
tc=opt.toolchain.resolve()
tools=tc/'bin'
runtime=base/'bin'
site=here/'prefix/lib/python3.14/site-packages'
site.mkdir(exist_ok=True,parents=True)
src=here/'src'
suffix='.cp314-mingw_x86_64_ucrt_gnu.pyd'
inc=here/'ucrt64/include'
npinc=here/'headers/numpy/_core/include'
env=dict(os.environ,PATH=str(tools)+os.pathsep+os.environ['PATH'])
for k in ('PYTHONPATH','PYTHONHOME'):
    env.pop(k,None)

def fetch():
    # Source and development packages are pinned to the target ABI.
    # Never install an MSVC CPython 3.14 extension into the MinGW runtime.
    lock = Path(__file__).resolve().with_name('cvxpy_sources.json')
    manifest = json.loads(lock.read_text())
    def retrieve(item):
        name, (url, sha) = item
        package = here / name
        if not package.is_file() or hashlib.sha256(package.read_bytes()).hexdigest() != sha:
            if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
                raise RuntimeError(f"Offline cache missing or invalid: {package}")
            for attempt in range(3):
                try:
                    buf = urllib.request.urlopen(url,timeout=90).read()
                    if hashlib.sha256(buf).hexdigest() != sha:
                        raise ValueError('checksum mismatch: '+name)
                    package.write_bytes(buf)
                    break
                except OSError:
                    if attempt == 2:
                        raise
        return package
    with cf.ThreadPoolExecutor(5) as pool:
        for package in pool.map(retrieve,manifest.items()):
            print('verified',package.name,flush=True)
            if package.name.endswith('.tar.gz'):
                with tarfile.open(package) as tar:
                    tar.extractall(src, filter='data')
            elif package.name.endswith('.pkg.tar.zst'):
                # Windows' built-in BSD tar supports Zstandard packages.
                subprocess.run([str(Path(os.environ['SystemRoot'])/'System32/tar.exe'),
                                '-xf',package,'ucrt64/'],cwd=here,check=True)
            elif package.name.startswith('numpy-'):
                with zipfile.ZipFile(package) as wheel:
                    for entry in wheel.namelist():
                        if entry.startswith('numpy/_core/include/'):
                            wheel.extract(entry,here/'headers')

if not opt.skip_fetch:
    fetch()

def cvxopt_extras():
    # Supplement the CVXOPT 1.3.3 installation without replacing its base or
    # any of its installed extensions. GLPK is built below from source.
    pre=here/'ucrt64'
    bin_dir=here/'prefix/bin'
    licenses=here/'prefix/share/licenses'
    bin_dir.mkdir(exist_ok=True,parents=True)
    (site/'cvxopt').mkdir(exist_ok=True,parents=True)
    for name in ('amd','cholmod','umfpack','dsdp','gsl','fftw'):
        filename=name+suffix
        shutil.copyfile(pre/'lib/python3.14/site-packages/cvxopt'/filename,site/'cvxopt'/filename)
    for name in ('libcamd','libccolamd','libcholmod','libumfpack','libfftw3-3'):
        filename=name+'.dll'
        shutil.copyfile(pre/'bin'/filename,bin_dir/filename)
    for name in ('python-cvxopt','suitesparse'):
        shutil.copytree(pre/'share/licenses'/name,licenses/name,dirs_exist_ok=True)
    (licenses/'fftw').mkdir(exist_ok=True,parents=True)
    (licenses/'fftw'/'NOTICE.txt').write_text(
        'FFTW 3.3.11, Copyright Matteo Frigo and Massachusetts Institute of Technology.\n'
        'GPL version 2 or later. https://www.fftw.org/\n'
        'Source: https://www.fftw.org/fftw-3.3.11.tar.gz\n')
    shutil.copyfile(src/'fftw-3.3.11/COPYING',licenses/'fftw'/'COPYING')
    for f,to in [('amd/LICENSE.txt','AMD-LICENSE'),('qdldl/LICENSE','QDLDL-LICENSE')]:
        shutil.copyfile(src/'scs-3.2.11/scs_source/linsys/external'/f,site/'scs-3.2.11.dist-info/licenses'/to)


def install_python():
    # The PyPI CPython abi3 extension only requires CPython's stable API.
    # Use the matching forwarding DLL supplied by the MinGW runtime itself.
    with zipfile.ZipFile(here/'clarabel-0.11.1-cp39-abi3-win_amd64.whl') as whl:
        whl.extractall(site)
    shutil.copyfile(tools/'libpython3.dll',site/'clarabel/python3.dll')
    with zipfile.ZipFile(here/'joblib-1.5.3-py3-none-any.whl') as whl:
        whl.extractall(site)
    packages={'cvxpy-1.8.2':'cvxpy', 'ecos-2.0.14':'src/ecos', 'osqp-1.1.1':'src/osqp',
              'scs-3.2.11':'scs/py','highspy-1.16.1':'highspy/highspy'}
    for dist,sub in packages.items():
        name=dist.split('-')[0]
        basedir=src/dist
        meta=site/(dist+'.dist-info')
        (meta/'licenses').mkdir(exist_ok=True,parents=True)
        shutil.copyfile(basedir/'PKG-INFO',meta/'METADATA')
        for f in [*basedir.glob('LICEN*'),*basedir.glob('THIRD_PARTY_NOTICES*')]:
            if f.is_file():shutil.copyfile(f,meta/'licenses'/f.name)
        package=basedir/sub
        for f in package.rglob('*'):
            if not f.is_file() or f.suffix not in ('.py','.pyi','.jinja','.typed','.json','.npz','.txt','.csv','.npy','.dat','.mtx','.gz','.mat'): continue
            path=site/name/f.relative_to(package)
            path.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(f,path)
    with zipfile.ZipFile(here/'osqp-1.1.1-cp314-cp314-win_amd64.whl') as whl:
        for f in whl.namelist():
            if f.startswith('osqp/codegen/codegen_src/'):
                whl.extract(f,site)
    for f,to in [('osqp-1.0.0/LICENSE','OSQP-LICENSE'),('osqp-1.0.0/NOTICE','OSQP-NOTICE'),
                 ('qdldl-0.1.8/LICENSE','QDLDL-LICENSE')]:
        shutil.copyfile(src/f,site/'osqp-1.1.1.dist-info/licenses'/to)
    shutil.copyfile(src/'scs-3.2.11/scs_source/LICENSE.txt',site/'scs-3.2.11.dist-info/licenses/SCS-LICENSE')
install_python()

cvxopt_extras()

def extension(name, sources, includes=(), flags=(), libs=(), optlevel='-O1'):
    folder=here/'build'/name.replace('/','-')
    folder.mkdir(exist_ok=True,parents=True)
    pyd=site/(name+suffix)
    pyd.parent.mkdir(exist_ok=True,parents=True)
    cpp=any(p.suffix!='.c' for p in sources)
    includes=[tc/'include/python3.14',npinc,inc,*includes]
    with (folder/'build.log').open('w') as log:
        def run(*cmd):
            subprocess.run(cmd,cwd=folder,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
        objs=[]
        for i,p in enumerate(sources):
            c=p.suffix=='.c'
            obj=folder/(str(i)+'-'+p.stem+'.o')
            objs.append(obj)
            if obj.exists() and obj.stat().st_mtime > p.stat().st_mtime:continue
            run(tools/('gcc.exe' if c else 'g++.exe'),'-c', '-std=gnu17' if c else '-std=c++17',
                '-Wa,-mbig-obj',optlevel,'-g0','-DNDEBUG','-fno-strict-aliasing','-fwrapv',
                *flags,*['-I'+str(d) for d in includes],p,'-o',obj)
        run(tools/('g++.exe' if cpp else 'gcc.exe'),'-shared','-Wl,--no-insert-timestamp',
            '-s',*objs,runtime/'libpython3.14.dll',*[runtime/f for f in libs],'-o',pyd)
    print('ok',name,flush=True)

def cvx():
    root=src/'cvxpy-1.8.2/cvxpy/cvxcore'
    extension('_cvxcore',[root/'src/cvxcore.cpp',root/'src/LinOpOperations.cpp',
                          root/'src/Utils.cpp',root/'python/cvxcore_wrap.cxx'],
              [root/'src',root/'python',root/'include'])

def chol():
    extension('_cvxpy_sparsecholesky',[src/'cvxpy-1.8.2/cvxpy/utilities/cpp/sparsecholesky/main.cpp'],
              flags=['-DVERSION_INFO=0.0.1'])

def highs():
    extension('highspy/_core',[src/'highspy-1.16.1/highspy/highs_bindings.cpp'],
              [inc/'highs',src/'highspy-1.16.1/extern'],flags=['-ftemplate-depth=2048'],libs=['libhighs.dll'],optlevel='-O0')

def scs(direct=True):
    root=src/'scs-3.2.11'
    sysdir=root/'scs_source/linsys'
    linsys=sysdir/'cpu'/('direct' if direct else 'indirect')
    amd=sysdir/'external/amd'
    qd=sysdir/'external/qdldl'
    sources=[root/'scs/scspy.c',linsys/'private.c',sysdir/'scs_matrix.c',sysdir/'csparse.c',
             *sorted((root/'scs_source/src').glob('*.c'))]
    flags=['-DPYTHON','-DCTRLC=1','-DUSE_LAPACK=1','-DDLONG=1']
    if direct:
        sources+=[qd/'qdldl.c',*sorted(amd.glob('*.c'))]
    else:
        flags+=['-DPY_INDIRECT','-DINDIRECT=1']
    extension('scs/_scs_'+linsys.name,sources,[root/'scs',root/'scs_source/include',sysdir,linsys,amd,qd],
              flags,['libopenblas.dll'])
def ecos():
    root=src/'ecos-2.0.14'
    e=root/'ecos'
    extension('_ecos',[root/'src/ecosmodule.c',e/'external/ldl/src/ldl.c',
                       *sorted((e/'src').glob('*.c')),*sorted((e/'external/amd/src').glob('*.c')),
                       *sorted((e/'ecos_bb').glob('*.c'))],
              [e/'include',e/'external/amd/include',e/'external/ldl/include',e/'external/SuiteSparse_config'],
              ['-DPYTHON','-DDLONG','-DLDL_LONG','-DCTRLC=1'])
def osqp():
    root=src/'osqp-1.0.0'
    py=src/'osqp-1.1.1'
    qd=src/'qdldl-0.1.8'
    cfg=here/'osqpcfg'
    cfg.mkdir(exist_ok=True)
    (cfg/'bindings.cpp').write_text((py/'src/bindings.cpp.in').read_text().replace('@OSQP_EXT_MODULE_NAME@','ext_builtin'))
    for h in ['printing','memory']:
        shutil.copyfile(py/('cmake/'+h+'.h'),cfg/('osqp_py_'+h+'.h'))
    options='IS_WINDOWS OSQP_ALGEBRA_BUILTIN OSQP_CODEGEN OSQP_ENABLE_DERIVATIVES OSQP_ENABLE_PRINTING OSQP_ENABLE_PROFILING OSQP_ENABLE_INTERRUPT'
    (cfg/'osqp_configure.h').write_text('#pragma once\n'+''.join('#define '+x+'\n' for x in options.split())+
        '#define OSQP_CUSTOM_MEMORY "osqp_py_memory.h"\n#define OSQP_CUSTOM_PRINTING "osqp_py_printing.h"\n')
    for n in ['qdldl_types.h','qdldl_version.h']:
        t=(qd/'configure'/(n+'.in')).read_text()
        for k,v in {'INT_TYPE':'int','FLOAT_TYPE':'double','BOOL_TYPE':'unsigned char','INT_TYPE_MAX':'INT_MAX','VERSION_MAJOR':'0','VERSION_MINOR':'1','VERSION_PATCH':'8'}.items():
            t=t.replace('@QDLDL_'+k+'@',v)
        (cfg/n).write_text(re.sub('^#cmakedefine.*$','',t,flags=re.M))
    algebra=root/'algebra/builtin'
    common=root/'algebra/_common'
    linsys=common/'lin_sys/qdldl'
    amd=linsys/'amd'
    sources=[cfg/'bindings.cpp',qd/'src/qdldl.c',*sorted(algebra.glob('*.c')),
             *[common/(x+'.c') for x in ('csc_math','csc_utils','kkt')],linsys/'qdldl_interface.c',
             *sorted((amd/'src').glob('*.c')),
             *[root/'src'/(x+'.c') for x in ('auxil','codegen','derivative','error','interrupt_windows','osqp_api','polish','scaling','timing_windows','util')]]
    extension('osqp/ext_builtin',sources,[cfg,qd/'include',root/'include/public',root/'include/private',algebra,common,linsys,amd/'include'])

def glpk():
    extension('cvxopt/glpk',[src/'cvxopt-1.3.3/src/C/glpk.c'],libs=['libglpk-40.dll'])

tasks={'glpk':glpk,'cvx':cvx,'chol':chol,'highs':highs,'osqp':osqp,'scs':scs,'indirect':lambda:scs(False),'ecos':ecos}
def execute(task):
    try:
        tasks[task]()
        return True
    except subprocess.CalledProcessError as e:
        print('FAILED',task,e.returncode,flush=True)
        return False
with cf.ThreadPoolExecutor(opt.jobs) as pool:
    if not all(list(pool.map(execute,opt.tasks or tasks))):
        sys.exit(1)
