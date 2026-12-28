/* Native GAP front end for a relocatable Sage distribution.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

#define CAP 32768
static wchar_t command[CAP], exe[CAP], root[CAP];
static size_t count;
#include "quote.h"

static BOOL WINAPI console_event(DWORD code)
{
    return code == CTRL_C_EVENT || code == CTRL_BREAK_EVENT;
}

int wmain(int argc, wchar_t **argv)
{
    DWORD n = GetModuleFileNameW(NULL, exe, CAP);
    if (!n || n >= CAP)
        goto error;
    wchar_t *slash = wcsrchr(exe, L'\\');
    if (!slash || (size_t)(slash - exe) + sizeof(L"\\gap-real.exe") / sizeof(wchar_t) > CAP)
        goto error;
    wcscpy(slash + 1, L"gap-real.exe");
    wmemcpy(root, exe, slash - exe);
    slash = wcsrchr(root, L'\\');
    if (!slash || (size_t)(slash - root) + sizeof(L"/share/gap") / sizeof(wchar_t) > CAP)
        goto error;
    wcscpy(slash, L"/share/gap");
    for (wchar_t *c = root; *c; ++c)
        if (*c == L'\\')
            *c = L'/';
    if (!append_arg(exe) || !append_arg(L"-l") || !append_arg(root))
        goto error;
    /* Keep machine-readable queries independent of the caller's ~/.gap.
       The kernel returns its own version, ABI and actual root path. */
    if (argc == 3 && !wcscmp(argv[1], L"--systemfile")) {
        const wchar_t *name = argv[2] + wcslen(argv[2]);
        while (name != argv[2] && name[-1] != L'/' && name[-1] != L'\\')
            --name;
        if (!_wcsicmp(name, L"kernel-info.g") && !append_arg(L"-r"))
            goto error;
    }
    for (int i = 1; i < argc; ++i)
        if (!append_arg(argv[i]))
            goto error;
    command[count] = 0;

    STARTUPINFOW startup = { 0 };
    PROCESS_INFORMATION process = { 0 };
    startup.cb = sizeof(startup);
    SetConsoleCtrlHandler(console_event, TRUE);
    if (!CreateProcessW(exe, command, NULL, NULL, TRUE, 0,
                        NULL, NULL, &startup, &process)) {
        fprintf(stderr, "gap: cannot start gap-real.exe (Windows error %lu)\n", GetLastError());
        return 1;
    }
    CloseHandle(process.hThread);
    DWORD code;
    int success = WaitForSingleObject(process.hProcess, INFINITE) == WAIT_OBJECT_0
        && GetExitCodeProcess(process.hProcess, &code);
    CloseHandle(process.hProcess);
    if (!success) {
        fprintf(stderr, "gap: cannot read exit status (Windows error %lu)\n", GetLastError());
        return 1;
    }
    ExitProcess(code);
error:
    fputs("gap: invalid installation path or command line too long\n", stderr);
    return 1;
}
