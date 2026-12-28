"""Regression checks for polynomial hashing under the Windows LLP64 ABI."""
from sage.all import LaurentPolynomialRing, PolynomialRing, QQ


def test_polynomial_hash():
    singular = PolynomialRing(QQ, names=('u', 'v'), order='lex', implementation='singular')
    u, v = singular.gens()
    base = singular.ideal([u - v, v**2 - 1]).groebner_basis(algorithm='libsingular:std')
    assert set(base) == {u - v, v**2 - 1}, base

    generic = PolynomialRing(QQ, names=('u', 'v'), order='lex', implementation='generic')
    a, b = generic.gens()
    univariate = PolynomialRing(QQ, 'u')
    x = univariate.gen()
    laurent = LaurentPolynomialRing(QQ, 'u')
    t = laurent.gen()
    multi_laurent = LaurentPolynomialRing(QQ, ('u', 'v'))
    q, _ = multi_laurent.gens()

    for p in (u, v, u**2 + 3*v**2 - 4*u*v, QQ(1)/2*u + v - 3, u-v,
              v**2 - 1, singular(0), singular(QQ(1)/2), singular(2**50+1), singular(-1)):
        assert hash(p) == hash(generic(p)) == hash(multi_laurent(p)), p
        if p.is_constant():
            assert hash(p) == hash(QQ(p.constant_coefficient())), p
    for p in (x, x**2 - 1, QQ(1)/2*x - 1, univariate(QQ(1)/2), univariate(-1)):
        assert hash(p) == hash(singular(p)) == hash(generic(p)) == hash(laurent(p)), p
    assert {a-b, b**2-1} == {u-v, v**2-1}
    assert len({u, v, u**2, v**2, u+v, v+u}) == 5
    assert hash(q**(-1)) == hash(t**(-1))
    assert hash(u) == hash(a) == hash(x) == hash(t) == hash(q)
    assert {u: 7}[x] == 7


if __name__ == '__main__':
    test_polynomial_hash()
    print('Polynomial hash checks passed')
