"""Use a wide accumulator when measuring Eisenstein shift table lengths."""


def patch(text: str) -> str:
    old = "cdef unsigned long D = prime_pow.deg - 1"
    guard = "if sizeof(long) > 4 and D > 4294967295:"
    if text.count(old) != 1 or text.count(guard) != 2 or text.count("D = D >> 32") != 2:
        raise ValueError("Review ZZ_pX_Eis_init bit length computation")
    # Both 32-bit shifts must compile with a sufficiently wide left operand,
    # including when the branch can be optimized away on Windows.
    text = text.replace(old, "cdef unsigned long long D = prime_pow.deg - 1")
    return text.replace(guard, "if D > 4294967295ULL:")
