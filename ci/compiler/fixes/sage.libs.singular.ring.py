"""Hash a Singular ring pointer with the complete Windows pointer width."""


def patch(text):
    old = "return <long>(self._ring)"
    new = "return <Py_ssize_t>(self._ring)"
    if old not in text and new not in text:
        raise ValueError("Check the hash function in sage.libs.singular.ring")
    return text.replace(old, new).replace(
        "<void *>cexponent", "<void *><Py_ssize_t>cexponent"
    )
