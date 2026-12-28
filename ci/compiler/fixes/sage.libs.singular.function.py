"""Preserve signed 32-bit Singular integer payloads in Win64 pointers."""


def patch(text):
    for old, new in (("<int><long>to_convert.data", "<int><Py_ssize_t>to_convert.data"),
                     ("<void*>val, INT_CMD", "<void*><Py_ssize_t>val, INT_CMD"),
                     ("<void*>_n, INT_CMD", "<void*><Py_ssize_t>_n, INT_CMD")):
        if text.count(old) != 1:
            raise ValueError(f"Check the Singular converter near {old!r}")
        text = text.replace(old, new)
    return text
