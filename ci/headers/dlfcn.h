#pragma once
#define WIN32_LEAN_AND_MEAN
#define BOOLEAN WIN32_BOOLEAN
#include <windows.h>
#undef BOOLEAN
#include <stdlib.h>
#define RTLD_LAZY 0
#define RTLD_GLOBAL 0
static inline void *dlopen(const char *file, int flags) {
    (void) flags;
    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, file, -1, NULL, 0);
    if (!n) return NULL;
    wchar_t *path = (wchar_t*)malloc(sizeof(wchar_t)*n);
    if (!path) return NULL;
    HMODULE handle = NULL;
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, file, -1, path, n))
        handle = LoadLibraryW(path);
    free(path);
    return (void*)handle;
}
static inline char *dlerror(void) {
    static char message[] = "Could not load requested native Windows library";
    return message;
}
static inline int dlclose(void *module) { return FreeLibrary((HMODULE)module) ? 0 : -1; }
