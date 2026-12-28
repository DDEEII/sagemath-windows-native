"""Rotate a full unsigned hash word in the path algebra polynomial helper."""
from pathlib import Path


def patch(text: str) -> str:
    include = 'include "algebra_elements.pxi"'
    if text.count(include) != 1:
        raise ValueError("Review the quiver polynomial include")
    return text.replace(include, "from libc.limits cimport CHAR_BIT\n" + include)


def patch_includes(base: Path) -> list[Path]:
    path = base / "sage/quivers/algebra_elements.pxi"
    text = path.read_text(encoding="utf-8")
    old = """    cdef Py_hash_t out = 0
    while T != NULL:
        out = out<<7 | (out>>(sizeof(long)-7))
        out += term_hash(T)
        T = T.nxt
    return out"""
    new = """    cdef size_t out = 0
    while T != NULL:
        out = (out << 7) | (out >> (sizeof(size_t) * CHAR_BIT - 7))
        out += <size_t>term_hash(T)
        T = T.nxt
    return <Py_hash_t>out"""
    if text.count(old) != 1:
        raise ValueError("Review the rotation in quiver poly_hash")
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
    return [path]
