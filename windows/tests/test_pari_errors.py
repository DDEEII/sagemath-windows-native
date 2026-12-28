"""Windows native regression checks for PARI error recovery."""

import faulthandler
import signal
import unittest


class TestPariRecovery(unittest.TestCase):
    def test_native_errors(self):
        from cypari2 import Pari, PariError
        from cysignals.signals import sig_on_reset
        pari = Pari()
        original_faulthandler = faulthandler.is_enabled()
        original_abort = signal.getsignal(signal.SIGABRT)
        self.assertEqual(sig_on_reset(), 0)
        with self.assertRaises(PariError) as first:
            pari('1/0')
        error = first.exception
        self.assertEqual(error.errnum(), 31)
        self.assertIn('impossible inverse', error.errtext())
        self.assertEqual(error.errdata().type(), 't_ERROR')
        for i in range(250):
            with self.assertRaises(PariError):
                pari(1) / pari(0)
            with self.assertRaises(PariError):
                pari('1+*')
            with self.assertRaisesRegex(PariError, 'sample error'):
                pari('error("sample error")')
            with self.assertRaises(PariError):
                pari.polcyclo(-1)
            self.assertEqual(pari(i) * 2 + 1, 2 * i + 1)
            self.assertEqual(sig_on_reset(), 0)
        self.assertEqual(error.errdata().type(), 't_ERROR')
        self.assertEqual(faulthandler.is_enabled(), original_faulthandler)
        self.assertEqual(signal.getsignal(signal.SIGABRT), original_abort)

    def test_nested_error(self):
        from cypari2 import Pari, PariError
        from cysignals.signals import sig_on_reset
        pari = Pari()

        def fail():
            raise ValueError('nested callback failed')

        inner = pari(fail)

        def outer():
            with self.assertRaisesRegex(ValueError, 'nested callback failed'):
                inner()
            return pari(6) * 7

        nested = pari(outer)
        callback = pari(lambda: pari('1/0'))
        for _ in range(100):
            self.assertEqual(nested(), 42)
            with self.assertRaises(PariError):
                callback()
            self.assertEqual(pari('2+3'), 5)
            self.assertEqual(sig_on_reset(), 0)

    def test_stack_reallocation(self):
        from cypari2 import Pari, PariError
        pari = Pari()
        size = pari.stacksize()
        limit = pari.stacksizemax()
        try:
            pari.allocatemem(2_000_000, 2_000_000, silent=True)
            with self.assertRaisesRegex(PariError, 'stack overflows'):
                pari.vector(500_000)
            self.assertEqual(pari(2) ** 10, 1024)
            pari.allocatemem(8_000_000, 8_000_000, silent=True)
            self.assertEqual(len(pari.vector(500_000)), 500_000)
        finally:
            pari.allocatemem(size, limit, silent=True)


if __name__ == '__main__':
    unittest.main()
