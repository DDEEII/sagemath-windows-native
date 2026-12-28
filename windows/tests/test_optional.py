"""Run with portable Sage Python from the staged or installed runtime."""
from pathlib import Path
import sys
import importlib.util
prefix = Path(__file__).resolve().parent / "prefix"
class Overlay:
    def find_spec(self, fullname, path, target=None):
        if fullname in ("sage.libs.coxeter3.coxeter", "sage.libs.sirocco"):
            module = prefix / "lib/python3.14/site-packages" / Path(*fullname.split("."))
            pyd = next(module.parent.glob(module.name + ".*.pyd"))
            return importlib.util.spec_from_file_location(fullname, pyd)
if prefix.exists():
    sys.meta_path.insert(0, Overlay())

from sage.all import RR
from sage.libs.sirocco import contpath, contpath_mp
pol = list(map(RR, [0] * 8 + [1, 1, 0, 0, 1, 1] + [0] * 10))
for fn, args in ((contpath, ()), (contpath_mp, (53,))):
    path = fn(2, pol, RR(0), RR(0), *args)
    print(fn.__name__, path)
    assert path[0] == (0, 0, 0) and path[-1] == (1, -1, 0)
    assert all(abs(y + x*x) < 1e-14 and abs(z) < 1e-14 for x, y, z in path)
from sage.libs.coxeter3.coxeter import get_CoxGroup, String
assert repr(String("hello")) == "hello"
for t, n, order in (("A", 5, 720), ("B", 4, 384), ("E", 8, 696729600)):
    W = get_CoxGroup([t, n])
    print(W, W.order())
    assert W.order() == order
W = get_CoxGroup(["A", 2])
words = W.bruhat_interval([], [1, 2])
print(words, type(words[0]))
assert [list(w) for w in words] == [[], [1], [2], [1, 2]]
print("OK")

assert W([]).kazhdan_lusztig_polynomial([1,2,1]) == 1
assert W([1,2,1]).kazhdan_lusztig_polynomial([]) == 0
assert [list(w) for w in W] == [[], [1], [2], [1, 2], [2, 1], [1, 2, 1]]
print("Coxeter3 polynomials and iteration OK")
from math import factorial
for name, n, expected in (("A", 12, factorial(13)), ("B", 11, factorial(11) << 11), ("C", 11, factorial(11) << 11), ("D", 11, factorial(11) << 10)):
    W = get_CoxGroup([name, n])
    print(W, W.order())
    assert W.order() == expected
print("Win64 large-order tests OK")
