"""Run independent, bounded SageMath checks with just Windows and the supplied runtime.

Example (from the checkout workspace)
    python outputs/sage/windows/verify.py outputs/SageMath-win64 --output work/accept/result.json
The runner accepts a directory, python.bat, sage.bat or its native Python executable.
It needs only the Python standard library. Results and subprocess logs are written
to the output directory. Any failing or timed-out check makes the runner exit 1.
"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import time

CASES = {
    "exact": """
q = QQ(1) / 3 + QQ(1) / 6
assert q == QQ(1)/2 and q.parent() is QQ
assert factorial(30) == 265252859812191058636308480000000
assert binomial(60, 30) == 118264581564861424
print(q, factorial(30))
""",
    "symbolic": """
x = var('x')
expr = sin(x) * exp(x)
assert diff(expr, x).expand() == (exp(x)*(sin(x)+cos(x))).expand()
assert (sin(x)**2 + cos(x)**2).simplify_trig() == 1
assert (factorial(x).to_gamma() - gamma(x+1)).simplify_full() == 0
print(diff(expr, x), factorial(x).to_gamma())
""",
    "maxima_integral": """
x = var('x')
from sage.interfaces.maxima_lib import maxima_lib
v = integral(sin(x), x, 0, pi, algorithm='maxima')
assert v == 2, v
assert maxima_lib('integrate(t^2,t,0,3)').sage() == 9
print(v, integral(x**3, x))
""",
    "equations": """
x = var('x')
roots = solve(x**2-5*x+6 == 0, x)
assert sorted(r.rhs() for r in roots) == [2,3], roots
print(roots)
""",
    "real_intervals": """
F = RealField(160)
assert abs(F(2).sqrt()**2 - 2) < F(2)**(-150)
box = RealIntervalField(120)
sq = box(2).sqrt()**2
assert 2 in sq and sq.absolute_diameter() < F(2)**(-110), sq
assert RIF(-1,1).min(RIF(-100,0)).endpoints() == (-100,0)
print(sq)
""",
    "linear_algebra": """
A = matrix(QQ, [[2,1],[1,1]])
assert A.det() == 1 and A.inverse() == matrix(QQ, [[1,-1],[-1,2]])
b = vector(QQ, [5,3])
assert A.solve_right(b) == vector(QQ, [2,1])
print(A.inverse(), A.solve_right(b))
""",
    "matrix_mod2": """
A = matrix(GF(2), [[1,1,0],[1,0,1],[0,1,1]])
assert A.rank() == 2
assert A**2 == matrix(GF(2), [[0,1,1],[1,0,1],[1,1,0]])
assert type(A).__module__ == 'sage.matrix.matrix_mod2_dense', type(A)
print(type(A), A.rank())
""",
    "matrix_gf2e": """
F = GF(4, name='a')
a = F.gen()
A = matrix(F, [[a,1],[1,a]])
assert type(A).__module__ == 'sage.matrix.matrix_gf2e_dense', type(A)
assert A.rank() == 2
assert A*A == diagonal_matrix(F, [a,a]), A*A
assert A*A.inverse() == identity_matrix(F, 2)
print(type(A), A.rank())
""",
    "gap": """
from sage.libs.gap.libgap import libgap
G = SymmetricGroup(4)
assert G.order() == 24 and len(G.list()) == 24
assert libgap.Size(libgap.SymmetricGroup(5)).sage() == 120
print(libgap.eval('GAPInfo.Version'), G.order())
""",
    "plot": """
from pathlib import Path
from PIL import Image
x = var('x')
p = plot(sin(x), (x, -pi, pi), color='blue')
path = Path('sine.png').resolve()
p.save(str(path), figsize=[4,3], dpi=90)
with Image.open(path) as im:
    assert im.format == 'PNG' and min(im.size) > 160, im.size
    assert im.convert('RGB').getextrema()[0][0] < 128
    print(im.format, im.size, path.stat().st_size)
""",
    "singular": """
R = PolynomialRing(QQ, names=('u','v'), order='lex', implementation='singular')
u,v = R.gens()
I = R.ideal([u-v, v**2-1])
basis = I.groebner_basis(algorithm='libsingular:std')
assert len(basis) == 2 and (u-v) in basis and (v**2-1) in basis, basis
print(type(R), basis)
""",
    "polynomial_hash": """
R = PolynomialRing(QQ, names=('u','v'), order='lex', implementation='singular')
u,v = R.gens()
assert len({u+v,v+u,u*v}) == 2
assert hash(R(3)) == hash(QQ(3))
S = PolynomialRing(QQ, names=("u","v"), implementation="generic")
s,t = S.gens()
assert hash(s+t) == hash(u+v)
assert hash(s) == hash(u) == hash(PolynomialRing(QQ, "u").gen())
print(hash(u+v), hash(u*v))
""",
    "pari": """
from sage.libs.pari import pari
assert int(pari('sum(k=1,10,k^2)')) == 385
assert int(pari('matdet([1,2;3,4])')) == -2
print(pari('version()'), pari('sum(k=1,10,k^2)'))
""",
    "graphs": """
G = graphs.CycleGraph(6)
assert G.order() == G.size() == 6 and G.is_bipartite()
assert G.distance(0,3) == 3 and G.chromatic_number() == 2
print(G, G.diameter())
""",
    "linear_program": """
p = MixedIntegerLinearProgram(maximization=True, solver='GLPK')
z = p.new_variable(nonnegative=True)
p.add_constraint(z[0] + z[1] <= 4)
p.add_constraint(z[0] <= 2)
p.set_objective(3*z[0]+2*z[1])
value = p.solve()
assert abs(value-10) < 1e-8, value
print(value, p.get_values(z))
""",
    "numpy_scipy": """
import numpy
from scipy.integrate import quad
a = numpy.array([[1.,2.],[3.,4.]])
assert abs(numpy.linalg.det(a)+2) < 1e-12
v, err = quad(lambda t:t*t, 0., 1.)
assert abs(v-1./3.) < 1e-12
print(numpy.linalg.det(a), v)
""",
}
PRELUDE = '''import sys, os, struct, platform
from pathlib import Path
assert sys.platform == 'win32' and struct.calcsize('P') == 8
import sage, sage.version, sage.config
assert sage.config.VERSION == sage.version.version
assert Path(sage.__file__).resolve().is_relative_to(Path(os.environ["SAGE_LOCAL"]).resolve())
print('SAGE_VERSION', sage.version.version, flush=True)
print('HOST', sys.platform, platform.machine(), platform.python_version(), flush=True)
from sage.all import *
'''
END = "\nprint('WINDOWS_TEST_OK', flush=True)\n"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path)
    parser.add_argument('--output', type=Path, default=Path('result.json'))
    parser.add_argument('--timeout', type=int, default=90)
    parser.add_argument('--jobs', type=int, choices=[1,2], default=2)
    parser.add_argument('--only', choices=CASES, nargs='+')
    parser.add_argument('--expect-version', default=None)
    parser.add_argument('--source', type=Path, help='Check against this Sage checkout')
    args = parser.parse_args()
    if args.source:
        from sage_version import source_info
        expected = source_info(args.source)['sage_version']
        if args.expect_version and args.expect_version != expected:
            parser.error('--expect-version differs from --source')
        args.expect_version = expected
    target = args.target.resolve()
    if target.is_dir():
        target = target/'python.bat'
    if not target.is_file():
        parser.error('No launcher at ' + str(target))
    root = target.parent if target.suffix.lower() == '.bat' else target.parent.parent
    out = args.output.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    windows = Path(os.environ['SystemRoot'])
    runner = windows/'System32/cmd.exe'
    cases = args.only or list(CASES)
    def run(name):
        wd = out.parent/(out.stem+'-logs')/name
        wd.mkdir(parents=True,exist_ok=True)
        env = {k:v for k,v in os.environ.items() if k.upper() in {
            'SYSTEMROOT','WINDIR','SYSTEMDRIVE','COMSPEC','PATHEXT','OS',
            'PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','COMPUTERNAME','USERNAME'}}
        env.update(PATH=os.pathsep.join(map(str,[windows/'System32',windows])),
                   SAGE_ROOT=str(root), SAGE_LOCAL=str(root), PYTHONNOUSERSITE='1',
                   PYTHONFAULTHANDLER='1',PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',
                   PYTHONUNBUFFERED='1', MPLBACKEND='Agg', OPENBLAS_NUM_THREADS='1',
                   OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', BLIS_NUM_THREADS='1')
        for k,sub in [('USERPROFILE','home'),('HOME','home'),('TEMP','tmp'),('TMP','tmp'),
                      ('DOT_SAGE','dot_sage'),('MPLCONFIGDIR','mpl'),('IPYTHONDIR','ipython'),
                      ('LOCALAPPDATA','home/AppData/Local'), ('APPDATA','home/AppData/Roaming'),
                      ('XDG_CACHE_HOME','cache'), ('MAXIMA_USERDIR','maxima')]:
            folder = wd/sub
            folder.mkdir(parents=True,exist_ok=True)
            env[k] = folder.as_posix() if k=="MAXIMA_USERDIR" else str(folder)
        source = wd/'check.py'
        source.write_text(PRELUDE+CASES[name]+END,encoding='utf-8')
        if target.suffix.lower()=='.bat':
            cmd = [str(runner),'/d','/c','call',str(target),'check.py']
        else:
            cmd = [str(target),'check.py']
        start = time.perf_counter()
        status='failed'
        with (wd/'log.txt').open('wb') as log:
            proc=subprocess.Popen(cmd,cwd=wd,env=env,stdout=log,stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                proc.wait(timeout=args.timeout)
            except subprocess.TimeoutExpired:
                status='timeout'
                if proc.poll() is None:
                    subprocess.run([windows/'System32/taskkill.exe','/PID',str(proc.pid),'/T','/F'],
                                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait(timeout=10)
        text=(wd/'log.txt').read_text(encoding='utf-8',errors='replace')
        version=next((x.split(' ',1)[1] for x in text.splitlines() if x.startswith('SAGE_VERSION ')),None)
        if proc.returncode==0 and 'WINDOWS_TEST_OK' in text.splitlines() and version:
            status='passed' if not args.expect_version or version==args.expect_version else 'wrong_version'
        result=dict(case=name,status=status,exit_code=proc.returncode,version=version,
                    seconds=round(time.perf_counter()-start,3),log=str((wd/'log.txt').relative_to(out.parent)),
                    output=text.strip()[-1800:])
        print(f"{name}: {status} ({result['seconds']} s, exit {proc.returncode})",flush=True)
        return result
    results=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures=[pool.submit(run,k) for k in cases]
        for task in concurrent.futures.as_completed(futures):
            results.append(task.result())
            results.sort(key=lambda r: cases.index(r['case']))
            count=sum(r['status']=='passed' for r in results)
            report=dict(target=target.name,expected_version=args.expect_version,total=len(cases),passed=count,
                        failed=len(results)-count,pending=len(cases)-len(results),checks=results)
            out.write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    return int(count!=len(cases))

if __name__=='__main__':
    sys.exit(main())
