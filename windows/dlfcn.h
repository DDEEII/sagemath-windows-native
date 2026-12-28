#pragma once
#define WIN32_LEAN_AND_MEAN
#define BOOLEAN WIN32_BOOLEAN
#include <windows.h>
#undef BOOLEAN
#include <vector>
#define RTLD_LAZY 0
#define RTLD_GLOBAL 0
static inline void *dlopen(const char *file, int) {
    const int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, file, -1, nullptr, 0);
    if (n == 0) return nullptr;
    std::vector<wchar_t> path(n);
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, file, -1, path.data(), n)) return nullptr;
    return reinterpret_cast<void *>(LoadLibraryW(path.data()));
}
static inline char *dlerror() {
    static char message[] = "Unable to load Singular from its Unicode path";
    return message;
}
static inline int dlclose(void *module) { return FreeLibrary(reinterpret_cast<HMODULE>(module)) ? 0 : -1; }
