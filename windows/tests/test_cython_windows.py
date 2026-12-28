"""Exercise the integrated Cython compiler and the Sage CLI on Windows."""

from contextlib import chdir
from importlib.machinery import EXTENSION_SUFFIXES
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import numpy as np
from sage.all import PolynomialRing, QQ, ZZ
from sage.misc import cython as cy
from sage.misc._cython_windows import compiler_root
from sage.repl.load import load as sage_load
from sage.repl.user_globals import set_globals


def compile_test(name, source, check, expected):
    value = check(cy.compile_and_load(source))
    assert value == expected, (value, expected)
    print("PASS", name, value, flush=True)


def extensions():
    assert cy.compile_and_load("def f(int n): return n*n").f(7) == 49
    print("PASS C", flush=True)
    compile_test(
        "cpp",
        """# distutils: language = c++
from libcpp.vector cimport vector
def f(int n):
    cdef vector[int] v
    for i in range(n): v.push_back(i)
    return v.size(),v[n-1]""",
        lambda m: m.f(13),
        (13, 12),
    )
    compile_test(
        "Integer",
        """from sage.rings.integer cimport Integer
from sage.libs.gmp.mpz cimport mpz_cmp_ui
def f(Integer n): return mpz_cmp_ui(n.value, 37)==0""",
        lambda m: m.f(ZZ(37)),
        True,
    )
    sing = cy.compile_and_load("""#clang C++
from sage.rings.polynomial.multi_polynomial_libsingular cimport MPolynomial_libsingular
from sage.libs.singular.polynomial cimport singular_polynomial_pow
def square(MPolynomial_libsingular p):
    singular_polynomial_pow(&p._poly, p._poly, 2, p._parent_ring)
""")
    x, y = PolynomialRing(QQ, "x,y").gens()
    f = x + y
    sing.square(f)
    assert f == (x + y) ** 2
    print("PASS Singular", f, flush=True)
    x = PolynomialRing(QQ, "x").gen()
    compile_test(
        "flint",
        """from sage.rings.rational cimport Rational
from sage.rings.polynomial.polynomial_rational_flint cimport Polynomial_rational_flint
from sage.libs.flint.fmpq_poly cimport fmpq_poly_length
from sage.libs.flint.fmpq_poly_sage cimport fmpq_poly_get_coeff_mpq, fmpq_poly_set_coeff_mpq
def evaluate_at_power_of_gen(Polynomial_rational_flint f, unsigned long n):
    assert n >= 1
    cdef Polynomial_rational_flint res = f._new()
    cdef unsigned long k
    cdef Rational z = Rational(0)
    for k in range(fmpq_poly_length(f._poly)):
        fmpq_poly_get_coeff_mpq(z.value, f._poly, k)
        fmpq_poly_set_coeff_mpq(res._poly, n*k, z.value)
    return res""",
        lambda m: str(m.evaluate_at_power_of_gen(x**3 + x - 7, 5)),
        "x^15 + x^5 - 7",
    )
    compile_test(
        "OpenMP",
        """# distutils: extra_compile_args = OPENMP_CFLAGS
# distutils: extra_link_args = OPENMP_LDFLAGS
from cython.parallel cimport prange
def f():
    cdef int i
    cdef int total = 0
    for i in prange(30, num_threads=4, nogil=True):
        total += i
    return total""",
        lambda m: m.f(),
        435,
    )
    compile_test(
        "cached function",
        "from sage.misc.cachefunc cimport cache_key\ndef f():return cache_key(2)",
        lambda m: m.f(),
        2,
    )
    compile_test(
        "NumPy",
        """cimport numpy as np
def f(np.ndarray[np.int64_t, ndim=1] x):
    return x[0] + x[1]
""",
        lambda m: m.f(np.array([12, 13], dtype=np.int64)),
        25,
    )
    set_globals(globals())
    assert cy.cython_lambda("double x, double y", "x*x+y*y")(2, 3) == 13
    print("PASS lambda", flush=True)


def local_files():
    spyx = Path.cwd() / "示例 文件.spyx"
    spyx.write_text("def sq(int n): return n*n", encoding="utf8")
    g = {}
    sage_load(str(spyx), g)
    print("spyx", g["sq"](8), flush=True)
    assert g["sq"](8) == 64
    assert cy.cython_import(str(spyx), use_cache=True).sq(3) == 9
    spyx.write_text("def sq(int n): return 1+n*n", encoding="utf8")
    assert cy.cython_import(str(spyx)).sq(3) == 10
    assert cy.cython_import(str(spyx), use_cache=True).sq(3) == 10
    print("PASS reload and cache", flush=True)
    with tempfile.TemporaryDirectory() as d, chdir(d):
        Path("helper.pxd").write_text(
            "cdef inline int the_answer(): return 42", encoding="utf8"
        )
        Path("local.pyx").write_text(
            "# distutils: language = c++\nfrom helper cimport the_answer\ndef f(): return the_answer()",
            encoding="utf8",
        )
        n, _ = cy.cython(
            "local.pyx", create_local_c_file=True, create_local_so_file=True
        )
        assert (
            n == "local"
            and Path("local.cpp").is_file()
            and Path("local.html").is_file()
        )
        assert any(Path("local" + suffix).is_file() for suffix in EXTENSION_SUFFIXES)
    print("PASS local C++ / pyd / HTML and helper.pxd", flush=True)
    for code, marker in [
        ("foo = bar\n", "undeclared name"),
        ("cdef extern from 'no_such_header_file': pass", "no_such_header_file"),
    ]:
        try:
            cy.compile_and_load(code)
        except RuntimeError as exc:
            assert marker in str(exc), repr(exc)
        else:
            raise AssertionError(code)
    print("PASS Cython and compiler diagnostics", flush=True)


def cli():
    script = Path.cwd() / "命令行 测试.spyx"
    script.write_text(
        "def f(int n): return n*n\nprint('CLI OK',f(23))", encoding="utf-8"
    )
    temp = Path(tempfile.gettempdir())
    before = set(temp.glob("sage-spyx-*"))
    p = subprocess.run(
        [Path(sys.prefix) / "sage.exe", script],
        capture_output=True,
        timeout=100,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
    )
    assert p.returncode == 0 and "CLI OK 529" in p.stdout, (
        p.returncode,
        p.stdout,
        p.stderr,
    )
    assert "Exception ignored" not in p.stderr and "Traceback" not in p.stderr, p.stderr
    for _ in range(120):
        leftover = set(temp.glob("sage-spyx-*")) - before
        if not leftover:
            break
        time.sleep(0.1)
    assert not leftover, leftover
    print("PASS CLI and locked DLL cleanup", flush=True)


if __name__ == "__main__":
    os.environ.pop("SAGE_UCRT64", None)
    root = Path(sys.prefix) / "tools/ucrt64"
    assert compiler_root().samefile(root), compiler_root()
    with tempfile.TemporaryDirectory(prefix="sage-cython-tests-") as d, chdir(d):
        extensions()
        local_files()
        cli()
