"""Exercise Sage's public ideal operations through the native Singular DLL."""
def test_primary_decomposition():
    from functools import reduce
    from sage.all import QQ, ZZ, GF, PolynomialRing
    for base in (QQ, GF(127), ZZ):
        R = PolynomialRing(base, names=('x', 'y'))
        x, y = R.gens()
        I = R.ideal([x*y, x**2])
        for algorithm in (('sy','gtz') if base is not ZZ else ('sy',)):
            components = I.primary_decomposition(algorithm)
            assert len(components) == 2
            assert reduce(lambda A, B: A.intersection(B), components) == I
        if base is not ZZ:
            assert I.radical() == R.ideal([x])
            primes = I.associated_primes()
            assert len(primes) == 2
            assert R.ideal([x]) in primes and R.ideal([x,y]) in primes
    R = PolynomialRing(QQ, names=('x','y','z'), order='lex')
    x, y, z = R.gens()
    I = R.ideal([(z**2 + 1) * (z**3 + 2)**2, y - z**2])
    for algorithm in ('sy','gtz'):
        components = I.primary_decomposition(algorithm)
        assert len(components) == 2
        assert reduce(lambda A, B: A.intersection(B), components) == I


if __name__ == '__main__':
    test_primary_decomposition()
    print('Sage primary decomposition, intersections, radicals and associated primes passed')
