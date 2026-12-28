/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once

static int put_chars(wchar_t c, size_t n)
{
    if (n >= CAP - count)
        return 0;
    wmemset(command + count, c, n);
    count += n;
    return 1;
}

/* Quote one argument using the Windows C runtime rules. A run of n
   backslashes before a literal quote needs 2n+1 backslashes. Double
   trailing backslashes before the closing quote. No shell is involved. */
static int append_arg(const wchar_t *s)
{
    if (count && !put_chars(L' ', 1))
        return 0;
    if (*s && !wcspbrk(s, L" \t\n\r\"")) {
        size_t n = wcslen(s);
        if (n >= CAP - count)
            return 0;
        wmemcpy(command + count, s, n);
        count += n;
        return 1;
    }
    if (!put_chars(L'"', 1))
        return 0;
    while (1) {
        size_t n = 0;
        while (*s == L'\\') {
            n++;
            s++;
        }
        if (!*s)
            return put_chars(L'\\', 2 * n) && put_chars(L'"', 1);
        if (!put_chars(L'\\', *s == L'"' ? 2*n + 1 : n) || !put_chars(*s++, 1))
            return 0;
    }
}
