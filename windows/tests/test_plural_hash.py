"""Native Windows regression coverage for PLURAL and polynomial subclasses."""
from sage.all import FreeAlgebra, QQ, ZZ, PolynomialRing, GF

def test_plural_hash():
    free = FreeAlgebra(QQ, 3, names=('u','v','w'))
    x, y, z = free.gens()
    ring = free.g_algebra(relations={y*x: -x*y}, order='lex')
    assert hash(ring) == id(ring)
    u, v, w = ring.gens()
    assert v*u == -u*v
    assert len({v*u, -u*v}) == 1
    assert {u*v + w: 17}[w - v*u] == 17
    plain = PolynomialRing(QQ, names=('u','v','w'), order='lex')
    a,b,c = plain.gens()
    for nc, commutative in [(u,a), (v,b), (w,c), (v*u,-a*b),
                            (u**2 + QQ(1)/2*v*w - 3, a**2 + QQ(1)/2*b*c - 3)]:
        assert hash(nc) == hash(commutative), (nc, commutative)
    for constant in [QQ(-1), QQ(0), QQ(1)/2, QQ(2**50+1), QQ(-1)/3]:
        assert ring(constant) == constant
        assert hash(ring(constant)) == hash(constant)
        assert {constant: 1}[ring(constant)] == 1

def test_polynomial_subclasses():
    for coeff in (ZZ, QQ, GF(2), GF(7), GF(9, name='a')):
        rings = [PolynomialRing(coeff, 'u', sparse=s) for s in (False, True)]
        rings.extend(PolynomialRing(coeff, names=('u','v'), implementation=i) for i in ('generic','singular'))
        if coeff.cardinality() == 9:
            rings.append(PolynomialRing(coeff, 'u', implementation='NTL'))
        for f in (lambda x: x, lambda x: x**3 - 3*x + 5, lambda x: -x**4, lambda x: x*0):
            expressions = [f(r.gen(0)) for r in rings]
            for p in expressions:
                for q in expressions:
                    if p == q:
                        assert hash(p) == hash(q), (p, type(p), q, type(q))
                        assert {p:10}[q] == 10

    R = PolynomialRing(QQ, 't')
    t = R.gen()
    sigma = R.hom([t+1])
    S = R['x',sigma]
    x = S.gen()
    assert x*t == (t+1)*x
    for c in [t,QQ(1)/2,QQ(2**50+1),t**3+QQ(1)/2]:
        assert S(c) == c
        assert hash(S(c)) == hash(c)
        assert {S(c): 9}[c] == 9

if __name__ == '__main__':
    test_plural_hash()
    test_polynomial_subclasses()
    print('PLURAL and subclass hash checks passed')
