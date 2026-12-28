from pathlib import Path
import sys
local_prefix = Path(__file__).resolve().parent / 'prefix'
root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else (local_prefix if local_prefix.exists() else Path(sys.prefix))
site = root / 'lib/python3.14/site-packages'
sys.path.insert(0,str(site))
from sage.all import MixedIntegerLinearProgram
from sage.numerical.backends.scip_backend import SCIPBackend
import pyscipopt
from pyscipopt import Model
assert Path(pyscipopt.__file__).resolve().is_relative_to(site)
m=Model('native')
print('PySCIPOpt',pyscipopt.__version__, 'SCIP', m.getMajorVersion(), m.getMinorVersion(), m.getTechVersion(),flush=True)
m.hideOutput()
x=m.addVar(name='x',vtype='I')
m.addCons(2*x<=7)
m.setObjective(x,'maximize')
m.optimize()
assert m.getStatus()=='optimal' and abs(m.getObjVal()-3)<1e-9
print('SCIP integer solution',m.getObjVal(),flush=True)
p=MixedIntegerLinearProgram(maximization=True,solver='SCIP')
x=p.new_variable(nonnegative=True,integer=True)
p.add_constraint(2*x[0]+x[1]<=7)
p.add_constraint(x[1]<=2)
p.set_objective(3*x[0]+x[1])
value=p.solve()
print('Sage SCIP',value,p.get_values(x),flush=True)
assert abs(value-10)<1e-8 and isinstance(p.get_backend(), SCIPBackend)
print('SCIP validation OK')
