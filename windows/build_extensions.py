"""Rebuild the interval and symbolic extensions with Sage's Cython directives."""
import argparse, os, subprocess
from pathlib import Path
from sage_version import SOURCE, component_args

def build(source, runtime, toolchain, dest, ginac, modules):
    src = source / 'src'
    site = runtime / 'lib/python3.14/site-packages'
    b = runtime / 'bin'
    t = toolchain / 'bin'
    dest.mkdir(exist_ok=True,parents=True)
    env = {**os.environ, 'PATH': os.pathsep.join([str(t), os.environ['PATH']])}
    env.pop('PYTHONHOME', None)
    env.pop('PYTHONPATH', None)
    includes = [ginac/'include',toolchain/'include/python3.14',site/'cysignals',site/'gmpy2',src]
    includes += [src/'sage'/p for p in ['cpython','ext','libs/flint','libs/gmp','libs/gsl','libs/ntl','rings','rings/finite_rings','symbolic','symbolic/ginac']]
    directives = ('auto_pickle=False,autotestdict=False,binding=True,'
                  'c_api_binop_methods=True,cdivision=True,cpow=True,'
                  'embedsignature=True,fast_getattr=True')
    for name, cxx, deps in [('symbolic.expression',True,['libfactory-4-4-1.dll','libflint-24.dll','libgsl-28.dll']),
                            ('numerical.backends.cvxpy_backend',False,[]),
                            ('interfaces.process',False,[]), ('rings.real_mpfi',False,['libmpfr-6.dll','libmpfi-0.dll'])]:
        if modules and name not in modules: continue
        stem = name.split('.')[-1]
        code = dest / (stem + ('.cpp' if cxx else '.c'))
        pyd = dest / (stem + '.cp314-mingw_x86_64_ucrt_gnu.pyd')
        print('Generating',name,flush=True)
        subprocess.run([t/'python.exe','-I','-B','-c',
                        "import sys;sys.path.insert(0,sys.argv.pop(1));from Cython.Compiler.Main import setuptools_main;sys.path.pop(0);setuptools_main()",
                        site,'-3',*(['--cplus'] if cxx else []),'--module-name','sage.'+name,
                        '-I','.', '--embed-positions','-X',directives,'-o',code,'sage/'+name.replace('.','/')+'.pyx'],
                       cwd=src,env=env,check=True)
        print('Compiling',name,flush=True)
        archive = ['-Wl,--whole-archive',ginac/'libpynac.a','-Wl,--no-whole-archive'] if cxx else []
        subprocess.run([t/('g++.exe' if cxx else 'gcc.exe'),'-std=c++17' if cxx else '-std=c17',
                        '-O1','-g0','-DNDEBUG','-Wa,-mbig-obj','-fno-strict-aliasing','-shared','-s',
                        '-Wl,--no-insert-timestamp',*['-I'+str(i) for i in includes], code,*archive,
                        *[b/d for d in deps+['libgmp-10.dll','libpython3.14.dll']], '-o',pyd],
                        cwd=src,env=env,check=True)
        print('Built',pyd,flush=True)

if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name, default in dict(source=SOURCE,runtime=None,
                              toolchain='work/ucrt/ucrt64',dest='work/extensions',ginac='work/ginac').items():
        p.add_argument('--'+name,type=Path,default=Path(default) if default is not None else None)
    p.add_argument('modules',nargs='*')
    a=vars(component_args(p))
    build(**{k:v.resolve() if isinstance(v,Path) else v for k,v in a.items()})
