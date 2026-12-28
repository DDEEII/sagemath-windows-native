/*
 * Native launcher for an unpacked Windows x64 SageMath distribution.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

#define CAP 32768
static wchar_t location[CAP], interpreter[CAP], old_path[CAP], new_path[CAP];
static wchar_t command[CAP];
static size_t count;

/* This process shares the console and process group with the interpreter.
   Only the parent consumes the event. Python gets its own console event. */
static BOOL WINAPI console_event(DWORD code)
{
    return code == CTRL_C_EVENT || code == CTRL_BREAK_EVENT;
}

static int failure(const char *operation, DWORD error)
{
    fprintf(stderr, "sage: %s failed (Windows error %lu)\n", operation, error);
    return 1;
}

static int regular_file(const wchar_t *path)
{
    DWORD attr = GetFileAttributesW(path);
    return attr != INVALID_FILE_ATTRIBUTES && !(attr & FILE_ATTRIBUTE_DIRECTORY);
}

/* Use the executable path, never argv[0], the current directory or PATH. */
static int locate(void)
{
    DWORD length = GetModuleFileNameW(NULL, location, CAP);
    if (!length || length >= CAP)
        return 0;
    wchar_t *slash = wcsrchr(location, L'\\');
    if (!slash)
        return 0;
    *slash = 0;
    int written = swprintf(interpreter, CAP, L"%ls\\bin\\python-utf8.exe", location);
    if (written > 0 && written < CAP && regular_file(interpreter))
        return 1;
    slash = wcsrchr(location, L'\\');
    if (!slash || _wcsicmp(slash + 1, L"bin"))
        return 0;
    *slash = 0;
    written = swprintf(interpreter, CAP, L"%ls\\bin\\python-utf8.exe", location);
    return written > 0 && written < CAP && regular_file(interpreter);
}

#include "quote.h"

static int set_var(const wchar_t *key, const wchar_t *value)
{
    return SetEnvironmentVariableW(key, value)
        || (value == NULL && GetLastError() == ERROR_ENVVAR_NOT_FOUND);
}

int wmain(int argc, wchar_t **argv)
{
    if (!locate()) {
        fputs("sage: cannot locate bundled bin\\python-utf8.exe next to this installation\n", stderr);
        return 1;
    }
    DWORD n = GetEnvironmentVariableW(L"PATH", old_path, CAP);
    if (n >= CAP)
        return failure("reading PATH", ERROR_BUFFER_OVERFLOW);
    int written = swprintf(new_path, CAP, L"%ls\\bin;%ls\\lib%ls%ls",
                           location, location, n ? L";" : L"", old_path);
    if (written < 0 || written >= CAP)
        return failure("preparing PATH", ERROR_BUFFER_OVERFLOW);
    /* Keep the caller's directory from overriding packaged tools in
       shutil.which(), even when a local executable shares their name. */
    if (!set_var(L"NoDefaultCurrentDirectoryInExePath", L"1")
        || !set_var(L"PATH", new_path) || !set_var(L"PYTHONHOME", NULL)
        || !set_var(L"PYTHONPATH", NULL) || !set_var(L"PYTHONNOUSERSITE", L"1")
        || !set_var(L"PYTHONUTF8", L"1") || !set_var(L"PYTHONIOENCODING", L"utf-8"))
        return failure("setting environment", GetLastError());

    int python = argc > 1 && (!wcscmp(argv[1], L"--python") || !wcscmp(argv[1], L"-python"));
    if (!append_arg(interpreter) || (!python && (!append_arg(L"-P")
                   || !append_arg(L"-m") || !append_arg(L"sage.cli"))))
        return failure("preparing command", ERROR_BUFFER_OVERFLOW);
    for (int i = 1 + python; i < argc; ++i)
        if (!append_arg(argv[i]))
            return failure("preparing arguments", ERROR_BUFFER_OVERFLOW);
    command[count] = 0;

    STARTUPINFOW startup = { 0 };
    PROCESS_INFORMATION child = { 0 };
    startup.cb = sizeof(startup);
    /* Never use SetConsoleCtrlHandler(NULL, TRUE), which makes the child
       ignore Ctrl+C as well. A custom handler is not inherited. */
    SetConsoleCtrlHandler(console_event, TRUE);
    if (!CreateProcessW(interpreter, command, NULL, NULL, TRUE, 0,
                        NULL, NULL, &startup, &child))
        return failure("starting bundled Python", GetLastError());
    CloseHandle(child.hThread);
    DWORD status;
    if (WaitForSingleObject(child.hProcess, INFINITE) != WAIT_OBJECT_0
        || !GetExitCodeProcess(child.hProcess, &status)) {
        DWORD error = GetLastError();
        CloseHandle(child.hProcess);
        return failure("waiting for Python", error);
    }
    CloseHandle(child.hProcess);
    ExitProcess(status);
}
