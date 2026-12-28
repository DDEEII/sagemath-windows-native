from math import prod
from random import Random
import pytest

def test_large_moduli_and_signed_residues():
    from sage.arith.multi_modular import MultiModularBasis
    from sage.arith.misc import previous_prime
    rng = Random(23)
    primes = [3037000493]
    for i in range(5):
        primes.append(int(previous_prime(primes[-1])))
    for moduli in [primes[:i] for i in range(1, 7)] + [primes[::-1], [3, 5, *primes]]:
        mm = MultiModularBasis(moduli)
        product = prod(moduli)
        assert mm.prod() == product
        assert list(mm) == moduli
        half = product//2
        for n in [0, -1, 1, half, -half] + [rng.randint(-half,half) for _ in range(1000)]:
            residues = [n % p for p in moduli]
            assert mm.crt(residues) == n
            assert mm.crt([r-p for r,p in zip(residues,moduli)]) == n


@pytest.mark.parametrize('d',[3,4,5,6,7,8,10,12])
def test_cyclotomic_identity_and_product(d):
    from sage.matrix.constructor import matrix, identity_matrix
    from sage.rings.number_field.number_field import CyclotomicField
    K = CyclotomicField(d)
    z = K.gen()
    I = identity_matrix(K,4)
    assert I*I == I
    a = matrix(K,3,7,lambda i,j: (2**53 + i - 7*j) * z**(i+j) / (i+j+1))
    b = matrix(K,7,2,lambda i,j: (-2**37 + 3*i + j) * z**(i*j) / (3*i+j+1))
    expected = a._multiply_classical(b)
    assert a*b == expected
    c = matrix(K,3,2)
    c.set_to_product(a,b)
    assert c == expected
