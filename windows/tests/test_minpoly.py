"""Regression cases for native SageMath dense linear algebra on Win64."""
from pathlib import Path
import sys
import warnings

if "--staged" in sys.argv:
    import sage.libs.linbox
    sage.libs.linbox.__path__.insert(0, str(Path(__file__).resolve().parent))

from sage.all import ZZ, QQ, matrix, identity_matrix, zero_matrix, minimal_polynomial
from sage.libs.linbox import linbox_flint_interface as bridge

if "--staged" in sys.argv:
    assert Path(bridge.__file__).parent == Path(__file__).resolve().parent
print(bridge.__file__, flush=True)
assert len(bridge.__pyx_capi__) == 5
A = matrix(ZZ, 2, [1, 2, 3, 4])
assert str(A.minpoly()) == 'x^2 - 5*x - 2'
assert str(minimal_polynomial(A, 'theta')) == 'theta^2 - 5*theta - 2'
assert str(A.minpoly('t', algorithm='linbox')) == 't^2 - 5*t - 2'
assert str((A.change_ring(QQ)/2).minpoly()) == 'x^2 - 5/2*x - 1/2'
assert str(identity_matrix(ZZ, 6).minpoly()) == 'x - 1'
assert str(zero_matrix(ZZ, 4).minpoly()) == 'x'
assert str(matrix(ZZ, 0).minpoly()) == '1'
assert str(matrix(ZZ, 1, [5]).minpoly('z')) == 'z - 5'
assert str(matrix(ZZ, 6, range(36)).minpoly()) == 'x^3 - 105*x^2 - 630*x'
assert str(matrix(ZZ, 6, [k*k for k in range(36)]).minpoly()) == 'x^4 - 2695*x^3 - 257964*x^2 + 1693440*x'
assert str(matrix(ZZ, [[5, 1, 0], [0, 5, 1], [0, 0, 5]]).minpoly()) == 'x^3 - 15*x^2 + 75*x - 125'
assert A._multiply_linbox(A) == A*A
assert A._rank_linbox() == 2
assert matrix(ZZ, 8, range(64)).rank() == 2
assert matrix(ZZ, 8, range(64)).rank(algorithm="linbox") == 2
assert matrix(ZZ, 3, 4, range(12))._rank_linbox() == 2
assert matrix(ZZ, 0, 3)._rank_linbox() == 0
assert matrix(ZZ, 4, 0)._rank_linbox() == 0
rect = matrix(ZZ, 2, 3, range(6))
assert rect._multiply_linbox(rect.transpose()) == rect * rect.transpose()
assert A.sparse_matrix().minpoly() == A.minpoly()
assert A.sparse_matrix().rank() == 2
large = ZZ(2)**170 + 81
assert str(matrix(ZZ, [[large, 0], [0, large]]).minpoly()) == 'x - ' + str(large)
with warnings.catch_warnings():
    warnings.simplefilter('ignore', DeprecationWarning)
    assert A._det_linbox() == -2
try:
    matrix(ZZ, 2, 3).minpoly()
except ArithmeticError:
    pass
else:
    raise AssertionError('non-square matrix accepted')
print('dense integer and rational corner cases OK', flush=True)
from random import Random
rng = Random(20261228)
for n in range(1, 9):
    for _ in range(7):
        B = matrix(ZZ, n, [rng.randrange(-40, 41) for i in range(n*n)])
        minimal = B.minpoly()
        generic = B.minpoly(algorithm='generic')
        assert minimal == generic, (minimal, generic, B)
        char = B.charpoly(algorithm='linbox')
        assert char == B.charpoly(algorithm='generic')
        assert not char % minimal
        assert B._rank_linbox() == B.change_ring(QQ).rank()
        assert B._multiply_linbox(B) == B*B
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            assert B._det_linbox() == (-1)**n * char[0]
print('56 dense matrix comparisons with generic algorithm OK', flush=True)
for _ in range(500):
    A._clear_cache()
    assert A.minpoly() == A.charpoly()
    assert A._rank_linbox() == 2
print('500 uncached minpoly/charpoly/rank iterations OK')
