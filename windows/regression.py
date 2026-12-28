"""Run the Windows port checks with isolated homes and only the bundled binaries."""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

TESTS = Path(__file__).resolve().with_name('tests')
PYTEST = {'test_llp64', 'test_cvxpy_backend'}


def run(name, rt, out):
    home = out/name
    home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PATH=os.pathsep.join(map(str, [
        rt/'bin', rt/'lib', Path(os.environ['SystemRoot'])/'System32', os.environ['SystemRoot']])),
        PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', PYTHONUTF8='1',
        PYTHONFAULTHANDLER='1', OPENBLAS_NUM_THREADS='1', SAGE_NUM_THREADS='2',
        OMP_NUM_THREADS='1', PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', MPLBACKEND='Agg')
    for key in ('PYTHONPATH', 'PYTHONHOME', 'SAGE_ROOT', 'SAGE_LOCAL', 'SAGE_SRC'):
        env.pop(key, None)
    for key in ('HOME','USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','DOT_SAGE',
                'MAXIMA_USERDIR','MPLCONFIGDIR','IPYTHONDIR','XDG_CACHE_HOME',
                'JUPYTER_CONFIG_DIR','JUPYTER_DATA_DIR','JUPYTER_RUNTIME_DIR'):
        path = home / ('home' if key in ['HOME','USERPROFILE'] else key.lower())
        path.mkdir(exist_ok=True)
        env[key] = path.as_posix() if key == 'MAXIMA_USERDIR' else str(path)
    script = TESTS/(name + '.py')
    cmd = [rt/'sage.exe', '--python', '-B', '-P']
    if name == 'verify_launcher':
        cmd = [sys.executable, '-B', script, rt, '--interrupt']
    elif name in PYTEST:
        cmd += ['-m', 'pytest', '-q', '--import-mode=importlib', '-p', 'no:cacheprovider', script]
    elif name in ('jupyterlab', 'notebook'):
        cmd += [TESTS/'webcheck.py', name]
    else:
        cmd += [script]
    start = time.monotonic()
    with (home/'result.log').open('wb') as log:
        proc = subprocess.Popen(cmd, cwd=home, env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT)
        try:
            code = proc.wait(timeout=400)
        except subprocess.TimeoutExpired:
            subprocess.run(['taskkill.exe','/PID',str(proc.pid),'/T','/F'],env=env,timeout=10)
            code = 'timeout'
    record = dict(test=name, passed=code == 0, exit_code=code, seconds=round(time.monotonic()-start,2))
    print(record,flush=True)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime',type=Path)
    parser.add_argument('--output',type=Path,default=Path('work/regression/results.json'))
    parser.add_argument('--jobs',type=int,default=2)
    parser.add_argument('--only',nargs='+')
    args = parser.parse_args()
    output = args.output.resolve()
    output.parent.mkdir(exist_ok=True,parents=True)
    names = sorted(p.stem for p in TESTS.glob('*.py') if p.stem not in {'test_ctrl_c', 'webcheck'})
    names += ['jupyterlab','notebook']
    if args.only:
        if set(args.only)-set(names):
            parser.error('Unknown test name')
        names = args.only
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = []
        futures = [pool.submit(run,n,args.runtime.resolve(),output.parent) for n in names]
        for f in concurrent.futures.as_completed(futures):
            results.append(f.result())
            report = dict(cases=sorted(results,key=lambda x:x['test']),passed=sum(r['passed'] for r in results),
                          total=len(names),pending=len(names)-len(results))
            output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    return int(report['passed'] != report['total'])


if __name__ == '__main__':
    sys.exit(main())
