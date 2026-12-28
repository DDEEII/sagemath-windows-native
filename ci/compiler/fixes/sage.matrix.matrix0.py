"""Use Python's hash width in all five matrix hash implementations on LLP64."""
from pathlib import Path


def replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"Review matrix hash declarations for {old!r}")
    return text.replace(old, new)


def patch_pxd(text: str) -> str:
    return replace_once(text, "get_hash_constants(self, long C[5])",
                        "get_hash_constants(self, Py_hash_t C[5])")


def patch_caller(text: str) -> str:
    text = replace_once(text, "cdef long C[5]", "cdef Py_hash_t C[5]")
    return replace_once(text, "cdef long k, l", "cdef Py_hash_t k, l")


def patch(text: str) -> str:
    text = patch_caller(patch_pxd(text))
    # Row multipliers sum to the mixing constant modulo 2**hash_width.
    # The triangular number and dimension products must use that width too.
    for expr in ("m = self._nrows", "n = self._ncols", "mm = (m // 2) * ((m - 1) | 1)"):
        text = replace_once(text, "cdef long " + expr, "cdef Py_ssize_t " + expr)
    return text


def patch_includes(base: Path) -> list[Path]:
    # The two floating-point modular matrix extensions share the template.
    # All callers must allocate the same Py_hash_t[5] as matrix0 writes.
    folder = base / "sage/matrix"
    paths = [folder / name for name in ("matrix_sparse.pyx", "matrix_mod2_dense.pyx",
                                        "matrix_modn_dense_template.pxi")]
    for path in paths:
        text = patch_caller(path.read_text(encoding="utf-8"))
        path.write_text(text, encoding="utf-8", newline="\n")
    return paths
