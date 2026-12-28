"""Preserve the complete pointer value on Windows LLP64."""


def patch(text):
    old = '% <long>self._func'
    if text.count(old) != 1:
        raise ValueError(f"Check the pointer conversion near {old!r}")
    return text.replace(old, '% <size_t>self._func')
