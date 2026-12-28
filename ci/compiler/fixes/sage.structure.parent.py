"""Preserve the complete pointer value on Windows LLP64."""


def patch(text):
    old = 'hex(<long><void*>self.x), hex(<long><void*>self.y)'
    if text.count(old) != 1:
        raise ValueError(f"Check the pointer conversion near {old!r}")
    return text.replace(old, 'hex(<size_t><void*>self.x), hex(<size_t><void*>self.y)')
