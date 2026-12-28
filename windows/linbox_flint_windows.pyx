# SPDX-License-Identifier: GPL-2.0-or-later
"""Native FLINT backend for the Windows dense integer matrix bridge.

The bundled LinBox code can corrupt the Windows heap for minpoly, rank
and determinant, even on a 2 by 2 matrix. Keep the five Cython entry
points declared in Sage's linbox_flint_interface.pxd. On Windows these
entry points work directly on Sage's FLINT matrices. Explicit requests
for the dense LinBox path also use FLINT here. Sparse matrices are
unaffected. The caller checks dimensions and manages sig_on/sig_off.
"""
from sage.libs.flint.types cimport fmpz_t, fmpz_mat_t, fmpz_poly_t
from sage.libs.flint.fmpz_mat cimport (
    fmpz_mat_mul, fmpz_mat_charpoly, fmpz_mat_minpoly,
    fmpz_mat_rank, fmpz_mat_det
)


cdef void linbox_fmpz_mat_mul(fmpz_mat_t C, fmpz_mat_t A, fmpz_mat_t B) noexcept:
    fmpz_mat_mul(C, A, B)


cdef void linbox_fmpz_mat_charpoly(fmpz_poly_t cp, fmpz_mat_t A) noexcept:
    fmpz_mat_charpoly(cp, A)


cdef void linbox_fmpz_mat_minpoly(fmpz_poly_t mp, fmpz_mat_t A) noexcept:
    fmpz_mat_minpoly(mp, A)


cdef size_t linbox_fmpz_mat_rank(fmpz_mat_t A) noexcept:
    return <size_t>fmpz_mat_rank(A)


cdef void linbox_fmpz_mat_det(fmpz_t det, fmpz_mat_t A) noexcept:
    fmpz_mat_det(det, A)
