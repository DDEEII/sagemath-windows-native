"""Win64 regression tests for the Sage MPFR <-> PARI REAL conversion."""

import random
import unittest

from sage.all import RealField, RR, pari
from sage.functions.exp_integral import exponential_integral_1
from sage.libs.pari.convert_sage_real_mpfr import (
    new_gen_from_real_mpfr_element,
    set_real_mpfr_element_from_gen,
)


class TestPariMpfr(unittest.TestCase):
    def test_exact_roundtrips(self):
        rng = random.Random(20261228)
        for bits in (2, 8, 24, 31, 32, 33, 52, 53, 57, 63, 64, 65,
                     80, 100, 127, 128, 129, 192, 255, 256, 257, 511, 512, 1024):
            R = RealField(bits)
            positives = [R(1), R(40), R.pi(), R(1) / 3]
            for exp in (-1000, -257, -64, -1, 0, 1, 65, 257, 1000):
                k = rng.getrandbits(bits) | 1 | (1 << (bits - 1))
                positives.append(R(k) * R(2)**exp)
            for x in [R(0), *positives, *(-y for y in positives)]:
                with self.subTest(bits=bits, x=x):
                    g = x.__pari__()
                    self.assertEqual(g.type(), 't_REAL')
                    self.assertEqual(g.sign(), x.sign())
                    self.assertEqual(g.bitprecision(), 64 * ((bits + 63) // 64))
                    self.assertEqual(g.sage(), x)
                    self.assertEqual(R(g), x)
                    self.assertEqual(pari(g.sage()), g)

    def test_low_precision_zero(self):
        # PARI returns a zero REAL here whose mantissa need not be initialized.
        for _ in range(16):
            pari(2).eint1(4, precision=53)
            z = pari(40).eint1(5, precision=53)[0]
            self.assertEqual(z.sign(), 0)
            self.assertEqual(RR(z), 0)
            self.assertEqual(z.sage(), 0)
            self.assertEqual(exponential_integral_1(40, 5)[0], 0)

    def test_pari_to_sage(self):
        for i in range(100, 200):
            for sign in (-1, 1):
                g = sign * pari(i).sqrt(precision=512)
                with self.subTest(g=g):
                    self.assertEqual(g.sage().prec(), g.bitprecision())
                    self.assertEqual(pari(g.sage()), g)
                    self.assertEqual(RR(g), RR(g.sage()))

    def test_special_values(self):
        for x in (RR('NaN'), RR('+infinity'), RR('-infinity')):
            with self.assertRaises(ValueError):
                new_gen_from_real_mpfr_element(x)
        x = RR(42)
        self.assertFalse(set_real_mpfr_element_from_gen(x, pari(42)))
        self.assertEqual(x, 42)


if __name__ == '__main__':
    unittest.main()
