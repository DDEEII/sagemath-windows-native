/* SPDX-License-Identifier: GPL-2.0-or-later
 * Use the private non-TLS PARI DLL for gp, keeping cypari2's DLL in bin. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

enum { LIMIT = 32768 };
static wchar_t root[LIMIT], target[LIMIT], cmd[LIMIT], directory[LIMIT], path[LIMIT];

static int error(const wchar_t *what, DWORD code)
{
    fwprintf(stderr, L"gp: %ls (Windows error %lu)\n", what, code);
    return 1;
}

static BOOL WINAPI on_console_event(DWORD type)
{
    /* The child receives console signals directly. Wait for its exit. */
    return type == CTRL_C_EVENT || type == CTRL_BREAK_EVENT;
}

int wmain(void)
{
    DWORD n = GetModuleFileNameW(NULL, root, LIMIT);
    if (!n || n >= LIMIT)
        return error(L"cannot find executable", GetLastError());
    for (int i = 0; i < 2; ++i) {
        wchar_t *p = wcsrchr(root, L'\\');
        if (!p)
            return error(L"cannot locate Sage installation", ERROR_BAD_PATHNAME);
        *p = 0;
    }
    if (swprintf(target, LIMIT, L"%ls\\libexec\\pari-gp\\gp.exe", root) < 0)
        return error(L"installation path too long", ERROR_FILENAME_EXCED_RANGE);

    /* Local libpari.dll loads first. The shared GMP DLL lives in bin. */
    int prefix = swprintf(path, LIMIT, L"%ls\\bin", root);
    if (prefix < 0 || prefix >= LIMIT - 2)
        return error(L"installation path too long", ERROR_FILENAME_EXCED_RANGE);
    n = GetEnvironmentVariableW(L"PATH", path + prefix + 1, LIMIT - prefix - 1);
    if (n >= (DWORD)(LIMIT - prefix - 1))
        return error(L"PATH too long", ERROR_BUFFER_OVERFLOW);
    if (n)
        path[prefix] = L';';
    if (!SetEnvironmentVariableW(L"PATH", path))
        return error(L"cannot set PATH", GetLastError());

    n = GetEnvironmentVariableW(L"PARI_DATADIR", directory, LIMIT);
    if (n >= LIMIT || (!n && swprintf(directory, LIMIT, L"%ls\\share\\pari", root) < 0))
        return error(L"data directory too long", ERROR_FILENAME_EXCED_RANGE);
    for (wchar_t *p = directory; *p; ++p) {
        if (*p == L'"')
            return error(L"invalid PARI_DATADIR", ERROR_BAD_PATHNAME);
        if (*p == L'\\')
            *p = L'/';
    }

    /* The program name follows Windows' special argv[0] quoting rules.
     * Forward the remainder verbatim, including all quotes and backslashes. */
    const wchar_t *tail = GetCommandLineW();
    int quoted = 0;
    while (*tail && (quoted || (*tail != L' ' && *tail != L'\t'))) {
        if (*tail == L'"')
            quoted = !quoted;
        ++tail;
    }
    if (swprintf(cmd, LIMIT, L"\"%ls\" --default \"datadir=%ls\"%ls",
                 target, directory, tail) < 0)
        return error(L"command line too long", ERROR_BUFFER_OVERFLOW);

    STARTUPINFOW startup = {0};
    PROCESS_INFORMATION child;
    startup.cb = sizeof(startup);
    startup.dwFlags = STARTF_USESTDHANDLES;
    startup.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    startup.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    startup.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    SetConsoleCtrlHandler(on_console_event, TRUE);
    if (!CreateProcessW(target, cmd, NULL, NULL, TRUE, 0, NULL, NULL, &startup, &child))
        return error(L"cannot run libexec\\pari-gp\\gp.exe", GetLastError());
    CloseHandle(child.hThread);
    DWORD status;
    if (WaitForSingleObject(child.hProcess, INFINITE) != WAIT_OBJECT_0 ||
        !GetExitCodeProcess(child.hProcess, &status))
        return error(L"cannot obtain exit status", GetLastError());
    CloseHandle(child.hProcess);
    return (int)status;
}
