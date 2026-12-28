"""Use a full FLINT limb for nmod_poly moduli and coefficients on LLP64."""

from pathlib import Path


def replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"Review FLINT modular polynomial layout near {old!r}")
    return text.replace(old, new)


def patch_pxd(text: str) -> str:
    # The Cython class layout and get_cparent() are shared with consumers.
    return replace_once(text, "ctypedef unsigned long cparent",
                        "from sage.libs.gmp.types cimport mp_limb_t\nctypedef mp_limb_t cparent")


def patch(text: str) -> str:
    # Keep the signed lengths, power-truncation signature and degree arguments
    # unchanged. The Windows ABI issue here concerns the ring and its residues.
    for old, new in (
        ("return <unsigned long>(parent.modulus())", "return <cparent>(parent.modulus())"),
        ("cdef unsigned long c = nmod_poly_get_coeff_ui(&self.x, i)",
         "cdef cparent c = nmod_poly_get_coeff_ui(&self.x, i)"),
        ("cdef long c\n        K = self._parent.base_ring()",
         "cdef cparent c\n        K = self._parent.base_ring()"),
        ("cdef unsigned long leadcoeff, modulus", "cdef cparent leadcoeff, modulus"),
        ("celement_set_ui(&r.x, int(x), (<Polynomial_template>self)._cparent)",
         "celement_set_ui(&r.x, int(x) % int(r._cparent), r._cparent)"),
    ):
        text = replace_once(text, old, new)
    return text


def patch_includes(base: Path) -> list[Path]:
    # This linkage file is included only by polynomial_zmod_flint.pyx.
    path = base / "sage/libs/flint/nmod_poly_linkage.pxi"
    text = path.read_text(encoding="utf-8")
    # The template passes arbitrary Python integers. Reduce before casting,
    # including negatives and values larger than a single FLINT limb.
    text = replace_once(text, "celement_set_si(nmod_poly_t res, long i, unsigned long n)",
                        "celement_set_si(nmod_poly_t res, object i, unsigned long n)")
    text = replace_once(text, "    while i < 0:\n        i += n\n    nmod_poly_zero(res)",
                        "    i = i % int(n)\n    nmod_poly_zero(res)")
    for old, count in (
        ("unsigned long n)", 29), ("unsigned long i, unsigned long n)", 1),
        ("<unsigned long>i", 2), ("<unsigned long>c", 1),
        ("unsigned long rcoeff, lcoeff", 1), ("unsigned long leadcoeff =", 2),
        ("unsigned long modulus =", 2),
    ):
        if text.count(old) != count:
            raise ValueError(f"Review FLINT nmod linkage near {old!r}")
    # Match only declarations of word arguments and residues. Leave the
    # coefficient-copy loop index untouched.
    if text.count("unsigned long") != 39 or text.count("cdef unsigned long i\n") != 1:
        raise ValueError("Unexpected FLINT nmod_poly limb declarations")
    text = text.replace("unsigned long", "cparent").replace("cdef cparent i\n", "cdef unsigned long i\n")
    path.write_text(text, encoding="utf-8", newline="\n")
    return [path]
