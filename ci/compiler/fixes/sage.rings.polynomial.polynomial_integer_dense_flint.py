"""Use NTL's limb API in the FLINT bridge on Win64.

FLINT's NTL-interface.h assumes the NTL ZZ header consists of two slongs.
On Win64 NTL uses two 32-bit longs and FLINT uses 64-bit slongs. Accessing
that header directly would corrupt both the size and the first limb.
"""
from pathlib import Path


HEADER = """#ifndef SAGE_FLINT_NTL_WRAP_H
#define SAGE_FLINT_NTL_WRAP_H
#include <climits>
#include <stdexcept>
#include <NTL/ZZX.h>
#include <NTL/ZZ_limbs.h>
#include "flint_wrap.h"

static_assert(NTL_ZZ_NBITS == GMP_NUMB_BITS, "Incompatible GMP and NTL limb widths");

static inline void fmpz_set_ZZ(fmpz_t out, const NTL::ZZ& in)
{
    if (NTL::IsZero(in)) {
        fmpz_zero(out);
        return;
    }
    mpz_t view;
    mpz_roinit_n(view, NTL::ZZ_limbs_get(in), NTL::sign(in) * in.size());
    fmpz_set_mpz(out, view);
}

static inline void fmpz_get_ZZ(NTL::ZZ& out, const fmpz_t in)
{
    if (fmpz_is_zero(in)) {
        NTL::clear(out);
        return;
    }
    mpz_t view;
    flint_mpz_init_set_readonly(view, in);
    NTL::ZZ_limbs_set(out, mpz_limbs_read(view), mpz_size(view));
    if (mpz_sgn(view) < 0)
        NTL::negate(out, out);
    flint_mpz_clear_readonly(view);
}

static inline void fmpz_poly_get_ZZX(NTL::ZZX& out, const fmpz_poly_t in)
{
    const auto n = fmpz_poly_length(in);
    if (n > LONG_MAX)
        throw std::overflow_error("Polynomial length exceeds NTL's Win64 limit");
    out.SetLength(static_cast<long>(n));
    for (long i = 0; i < n; ++i)
        fmpz_get_ZZ(out[i], in->coeffs + i);
}

static inline void fmpz_poly_set_ZZX(fmpz_poly_t out, const NTL::ZZX& in)
{
    const long n = NTL::deg(in) + 1;
    fmpz_poly_fit_length(out, n);
    _fmpz_poly_set_length(out, n);
    for (long i = 0; i < n; ++i)
        fmpz_set_ZZ(out->coeffs + i, in[i]);
}
#endif
"""


def patch_includes(base: Path) -> list[Path]:
    # This declaration is shared with quaternion_algebra_element.
    folder = base / "sage/libs/flint"
    declarations = folder / "ntl_interface.pxd"
    header = folder / "flint_ntl_wrap.h"
    text = declarations.read_text(encoding="utf-8")
    old = 'cdef extern from "flint_ntl_wrap.h":'
    if text.count(old) != 1 or text.count("    void fmpz_") != 4:
        raise ValueError("Review the FLINT/NTL conversions in ntl_interface.pxd")
    text = text.replace(old, 'cdef extern from "sage/libs/flint/flint_ntl_wrap.h":')
    text = text.replace("flint/NTL-interface.h", "sage/libs/flint/flint_ntl_wrap.h")
    lines = [line + " except +" if line.startswith("    void fmpz_") else line
             for line in text.splitlines()]
    declarations.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    header.write_text(HEADER, encoding="utf-8", newline="\n")
    return [declarations, header]
