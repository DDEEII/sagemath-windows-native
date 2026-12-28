"""Verify all native CVXPY solvers using small analytic examples."""
import sys
from pathlib import Path
import importlib.metadata
if len(sys.argv)>1:
    extra=Path(sys.argv[1]).resolve()/'lib/python3.14/site-packages'
    import os
    depdir=os.add_dll_directory(str(Path(sys.argv[1]).resolve()/'bin'))
    sys.path.insert(0,str(extra))
    import cvxopt
    cvxopt.__path__.insert(0,str(extra/'cvxopt'))
import sage.all
from cvxopt import amd, cholmod, dsdp, fftw, gsl, umfpack
import numpy as np
import scipy
import cvxpy as cp
import _cvxcore, _cvxpy_sparsecholesky
import osqp, scs, clarabel, highspy, ecos, cvxopt.glpk
print('Versions', sys.version, np.__version__, scipy.__version__, flush=True)
print('Installed:', cp.installed_solvers(),flush=True)
for m in ('cvxpy','clarabel','osqp','scs','ecos','highspy','joblib'):
    print(m,importlib.metadata.version(m), flush=True)
assert cp.__version__=='1.8.2'
solvers=['CLARABEL','SCS','OSQP','ECOS','HIGHS','GLPK','GLPK_MI','CVXOPT','SCIPY','ECOS_BB']
if 'SCIP' in cp.installed_solvers(): solvers.append('SCIP')
for solver in solvers:
    x=cp.Variable(2,integer=(solver in ('GLPK_MI','ECOS_BB')))
    prob=cp.Problem(cp.Minimize(x[0]+2*x[1]),[cp.sum(x)==3,x>=1])
    result=prob.solve(solver=solver)
    print(solver,'LP',prob.status,result,x.value,flush=True)
    assert np.isclose(result,4,atol=5.e-4) and np.allclose(x.value,[2,1],atol=5.e-4)
x=cp.Variable(2)
p=cp.Problem(cp.Minimize(cp.sum_squares(x-[3,5])),[x>=0,x<=4])
assert np.isclose(p.solve(),1) and np.allclose(x.value,[3,4])
print('Default QP',p.solver_stats.solver_name,p.status,x.value,flush=True)
assert np.isclose(p.solve(solver='SCS',use_indirect=True),1,atol=5.e-4)
print('SCS indirect',p.status,x.value,flush=True)


from cvxpy.utilities.linalg import sparse_cholesky
A=scipy.sparse.csc_matrix([[5.,2.],[2.,3.]])
sign,L,perm=sparse_cholesky(A)
assert sign==1 and np.allclose((L @ L.T).toarray()[np.ix_(perm,perm)],A.toarray())
print('Sparse Cholesky verified', flush=True)
from sage.numerical.mip import MixedIntegerLinearProgram
program=MixedIntegerLinearProgram(solver='CVXPY/HIGHS',maximization=True)
v=program.new_variable(nonnegative=True)
program.add_constraint(v[0]+v[1]<=6)
program.add_constraint(v[0]<=4)
program.set_objective(3*v[0]+v[1])
value=program.solve()
assert np.isclose(value,14)
print('Sage CVXPY/HIGHS optimum',value,flush=True)
