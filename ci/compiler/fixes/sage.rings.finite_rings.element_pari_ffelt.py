"""Scope PARI's private Win64 type macros to the private header."""


def patch(text: str) -> str:
    old = "from cypari2.paripriv cimport *"
    if text.count(old) != 1 or text.count("set_uel(f, i + 2, x[i])") != 1:
        raise ValueError("Review the PARI FFELT private declarations and word access")
    # cypari.h already restored the UCRT types before the private include.
    # paripriv.h in our Windows overlay pops the five macro definitions.
    # The uel macro is expanded later and must use the PARI word typedef.
    return text.replace(old, '''cdef extern from *:
    """
    #pragma push_macro("long")
    #pragma push_macro("ulong")
    #pragma push_macro("labs")
    #pragma push_macro("LONG_MAX")
    #pragma push_macro("ULONG_MAX")
    #define long long long
    #define ulong pari_ulong
    #define labs llabs
    #include "pari/paripriv.h"
    #undef uel
    #define uel(a, i) (((pari_ulong *)(a))[i])
    _Static_assert(sizeof(long) == 4 && sizeof(pari_ulong) == 8,
                   "Unexpected PARI FFELT word width");
    """
    int t_FF_FpXQ, t_FF_Flxq, t_FF_F2xq''')
