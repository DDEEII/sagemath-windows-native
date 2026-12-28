"""Use the Win64 PARI GMP kernel's 64-bit, least-significant-first limbs."""


def patch(text: str) -> str:
    # The DLL uses src/kernel/gmp/int.h, where int_LSW(z) is z + 2.
    # The Windows build exposes the DLL API without the kernel inlines.
    # BITS_IN_LONG belongs to PARI. Windows C long is only 32 bits.
    replacements = (
        ("cdef unsigned long limbs = mpz_size(value)", "cdef size_t limbs = mpz_size(value)"),
        ("mpz_export(int_LSW(z), NULL, -1, sizeof(long), 0, 0, value)",
         "mpz_export(&z[2], NULL, -1, BITS_IN_LONG // 8, 0, 0, value)"),
        ("cdef long size = lgefint(g) - 2", "cdef size_t size = lgefint(g) - 2"),
        ("mpz_import(value, size, -1, sizeof(long), 0, 0, int_LSW(g))",
         "mpz_import(value, size, -1, BITS_IN_LONG // 8, 0, 0, &g[2])"),
    )
    for old, new in replacements:
        if text.count(old) != 1:
            raise ValueError(f"Review PARI GMP word layout for {old!r}")
        text = text.replace(old, new)
    return text
