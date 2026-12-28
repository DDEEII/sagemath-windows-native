"""Check Maxima package lookup, Unicode cache paths and local help via ECL."""
from pathlib import Path
import os
import sys

cache = Path.cwd() / '临时 计算 🎓'
cache.mkdir(exist_ok=True)
os.environ['MAXIMA_USERDIR'] = cache.as_posix()
from sage.all import SR, sin, cos, pi, integral, solve
from sage.interfaces.maxima_lib import maxima, _maxima_share_packages, maxima_objdir

assert Path(maxima_objdir).resolve().is_relative_to(cache.resolve()), maxima_objdir
assert 'linearalgebra' in _maxima_share_packages
assert Path(sys.prefix, 'share', 'info', 'maxima-index.lisp').exists()
x = SR.var('x')
assert integral(sin(x), x, algorithm='maxima') == -cos(x)
assert integral(sin(x), x, 0, pi, algorithm='maxima') == 2
assert (sin(x)**2 + cos(x)**2).simplify_trig() == 1
assert sorted(r.rhs() for r in solve(x**2 - 5*x + 6 == 0, x)) == [2, 3]
assert maxima.eval('describe("integrate",exact)').strip() == "true"
assert 'Function: integrate' in maxima.help('integrate')
print('Maxima integration, equations, package lookup, local help and Unicode cache OK')
