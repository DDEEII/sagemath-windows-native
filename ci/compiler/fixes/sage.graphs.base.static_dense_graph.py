"""Pass a GMP limb, rather than a 32-bit bit count, to _bitset_len on LLP64."""


def patch(text):
    old = "    cdef mp_bitcnt_t c\n"
    new = "    cdef mp_limb_t c\n"
    if old not in text and new not in text:
        raise ValueError("Check the neighborhood mask in static_dense_graph")
    return text.replace(old, new)
