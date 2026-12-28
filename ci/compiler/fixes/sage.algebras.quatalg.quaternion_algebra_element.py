"""Restore canonical number-field coefficients after conversion from FLINT."""


def patch(text: str) -> str:
    # A quaternion stores one denominator for all four coordinates. NTL
    # number-field equality assumes each returned coordinate is reduced.
    old = "        mpz_to_ZZ(&item._denominator, self.d)\n"
    if text.count(old) != 1:
        raise ValueError("Review the quaternion to number-field conversion")
    return text.replace(old, old + "        item._reduce_c_()\n")
