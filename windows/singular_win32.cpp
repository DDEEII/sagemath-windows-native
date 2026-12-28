// SPDX-License-Identifier: GPL-2.0-or-later
/* Windows console and script I/O for Singular 4.4.1. */
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <io.h>
#include <fcntl.h>
#include <clocale>
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX 1
#include <windows.h>

static char exepath[4 * 32768];
static char bindir[4 * 32768];
static char prefix[4 * 32768];
static char libdir[4 * 32768];

extern "C" char *sage_singular_location()
{
    wchar_t path[32768];
    DWORD bytes = GetModuleFileNameW(NULL, path, 32768);
    if (bytes == 0 || bytes >= 32768) return nullptr;
    setlocale(LC_CTYPE, ".UTF8");
    // Singular seeks to ftell() on every read, including nested scripts
    // loaded via <"file". Use byte offsets independently of line endings.
    if (_set_fmode(_O_BINARY) != 0) return nullptr;
    if (!WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, path, -1,
                             exepath, sizeof(exepath), NULL, NULL)) return nullptr;
    for (char *s = exepath; *s; ++s) if (*s == '\\') *s = '/';
    strcpy(bindir, exepath);
    char *slash = strrchr(bindir, '/');
    if (!slash) return nullptr;
    *slash = 0;
    strcpy(prefix, bindir);
    slash = strrchr(prefix, '/');
    if (!slash) return nullptr;
    *slash = 0;
    const int n = snprintf(libdir, sizeof(libdir), "%s/share/singular/LIB", prefix);
    if (n <= 0 || size_t(n) >= sizeof(libdir)) return nullptr;
    if (_putenv_s("SINGULAR_EXECUTABLE", exepath) ||
        _putenv_s("SINGULAR_BIN_DIR", bindir) ||
        _putenv_s("SINGULAR_DEFAULT_DIR", prefix)) return nullptr;
    if (!getenv("SINGULARPATH") && _putenv_s("SINGULARPATH", libdir)) return nullptr;
    return exepath;
}

extern "C" char *sage_singular_pipe_read(const char *, char *buffer, int size)
{
    fflush(stdout);
    return fgets(buffer, size, stdin);
}

extern "C" void sage_singular_binary_file(FILE *stream)
{
    if (stream && stream != stdin) _setmode(_fileno(stream), _O_BINARY);
}
