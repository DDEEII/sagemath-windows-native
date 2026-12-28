// GMP's C++ wrappers have no unsigned long long overload on Win64.
// SL2Z::mod takes size_t. Keep all 64 bits and GMP's signed remainder.
#pragma once
#include <cstddef>
#include <type_traits>
#include <gmpxx.h>

#if defined(_WIN64)
template<class T, std::enable_if_t<std::is_same_v<T, std::size_t>, int> = 0>
inline mpz_class operator%(const mpz_class& lhs, T rhs)
{
    mpz_class modulus, remainder;
    mpz_import(modulus.get_mpz_t(), 1, 1, sizeof(rhs), 0, 0, &rhs);
    mpz_tdiv_r(remainder.get_mpz_t(), lhs.get_mpz_t(), modulus.get_mpz_t());
    return remainder;
}

// FareySymbol::init_coset_reps compares a size_t to a rational upper bound.
template<class T, std::enable_if_t<std::is_same_v<T, std::size_t>, int> = 0>
inline bool operator<(T lhs, const mpq_class& rhs)
{
    mpz_class value;
    mpz_import(value.get_mpz_t(), 1, 1, sizeof(lhs), 0, 0, &lhs);
    return mpq_cmp_z(rhs.get_mpq_t(), value.get_mpz_t()) > 0;
}
#endif
