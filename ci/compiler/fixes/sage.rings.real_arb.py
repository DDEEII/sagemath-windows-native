"""Box FLINT's exact precision as a signed limb on Win64."""


def patch(text: str) -> str:
    # ARF_PREC_EXACT expands to WORD_MAX. The generated FLINT declarations
    # describe this macro as a C long, which would truncate it before boxing.
    declaration = "from sage.libs.flint.flint cimport flint_free"
    old = "        return ARF_PREC_EXACT\n"
    if text.count(declaration) != 1 or text.count(old) != 1:
        raise ValueError("Review FLINT precision in RealBallField.maximal_accuracy")
    text = text.replace(declaration, declaration + "\nfrom sage.libs.flint.types cimport slong")
    return text.replace(old, "        return <slong>ARF_PREC_EXACT\n")
