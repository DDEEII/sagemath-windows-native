/* SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Win64 replacement for the private dgs_misc.h helpers. UCRT rand() has
 * only 15 bits. The POSIX fallback also shifts unsigned long by 44, which
 * is undefined on LLP64. Keep the upstream GMP sampler and its seed intact.
 */
#pragma once
#if !defined(_WIN64) || defined(DGS_MISC__H)
#error "This header must precede DGS on Win64"
#endif
#define DGS_MISC__H
#ifndef _CRT_RAND_S
#define _CRT_RAND_S
#endif
#include <assert.h>
#include <limits.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#if UINT_MAX != UINT32_MAX || ULONG_MAX != UINT32_MAX
#error "Expected the Win64 LLP64 data model"
#endif

#define __DGS_LIKELY(x) __builtin_expect(!!(x), 1)
#define __DGS_UNLIKELY(x) __builtin_expect(!!(x), 0)

static inline void dgs_die(const char *format, ...)
{
    va_list args;
    va_start(args, format);
    vfprintf(stderr, format, args);
    va_end(args);
    fputc('\n', stderr);
    abort();
}

static inline unsigned int sage_dgs_word(void)
{
    unsigned int word;
    if (rand_s(&word) != 0)
        dgs_die("DGS: Windows random number generation failed");
    return word;
}

static inline unsigned long _dgs_randomb_libc(size_t bits)
{
    if (bits > 32)
        dgs_die("DGS: invalid bit count");
    return bits ? sage_dgs_word() >> (32 - bits) : 0;
}

static inline unsigned long _dgs_randomm_libc(unsigned long n)
{
    if (!n)
        dgs_die("DGS: invalid sampling bound");
    /* Reject 2^32 mod n initial values, leaving a multiple of n outcomes. */
    const unsigned long threshold = (0UL - n) % n;
    unsigned long draw;
    do {
        draw = sage_dgs_word();
    } while (draw < threshold);
    return draw % n;
}

static inline double drand48(void)
{
    const uint64_t high = sage_dgs_word();
    const uint64_t low = sage_dgs_word() & 0xffffU;
    return (double)((high << 16) | low) * 0x1p-48;
}
