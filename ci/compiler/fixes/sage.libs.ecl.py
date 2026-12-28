"""Use ECL's Win32 console and exception handlers when embedding ecl.dll."""

from pathlib import Path


CONSOLE_HANDLERS = """#include <signal.h>
#include <windows.h>

/* ecl.dll registers its handler in cl_boot(). It would otherwise queue
 * Ctrl+C for Lisp even while Python is running outside of an ECL call.
 * Windows invokes handlers on a separate thread in reverse install order. */
static volatile LONG sage_ecl_depth;

static BOOL WINAPI sage_ecl_console_event(DWORD code)
{
    if (code != CTRL_C_EVENT && code != CTRL_BREAK_EVENT)
        return FALSE;
    if (InterlockedCompareExchange(&sage_ecl_depth, 0, 0) != 0)
        return FALSE; /* ECL's handler catches the interrupt. */

    /* Query the current UCRT handler each time. GAP and other extensions
     * can temporarily replace the cysignals handler. Calling it directly
     * avoids the one-shot reset of the UCRT's raise(SIGINT). */
    __p_sig_fn_t handler = signal(SIGINT, SIG_GET);
    if (handler == SIG_ERR || handler == SIG_DFL)
        return FALSE;
    if (handler != SIG_IGN)
        handler(SIGINT);
    return TRUE;
}

static inline int install_sage_console_handler(void)
{
    return SetConsoleCtrlHandler(sage_ecl_console_event, TRUE) || !GetConsoleCP();
}

static inline void set_ecl_signal_handler(void)
{
    InterlockedIncrement(&sage_ecl_depth);
}

static inline void unset_ecl_signal_handler(void)
{
    InterlockedDecrement(&sage_ecl_depth);
}

"""


def patch(text: str) -> str:
    def replace(old, new, count=1):
        nonlocal text
        if text.count(old) != count:
            raise ValueError(f"Unexpected ECL source at {old[:70]!r}")
        text = text.replace(old, new)

    replace(
        """from libc.stdlib cimport abort
from libc.signal cimport SIGINT, SIGBUS, SIGFPE, SIGSEGV
from libc.signal cimport raise_ as signal_raise
from posix.signal cimport sigaction, sigaction_t""",
        """from libc.signal cimport SIGINT, SIG_DFL, SIG_ERR, SIG_IGN, signal, sighandler_t
from libc.signal cimport raise_ as signal_raise
from cpython.exc cimport PyErr_CheckSignals
cdef extern from "<signal.h>":
    sighandler_t SIG_GET""",
    )
    replace(
        """    void set_ecl_signal_handler()
    void unset_ecl_signal_handler()
    cdef sigaction_t ecl_sigint_handler
    cdef sigaction_t ecl_sigbus_handler
    cdef sigaction_t ecl_sigfpe_handler
    cdef sigaction_t ecl_sigsegv_handler
""", """    void set_ecl_signal_handler()
    void unset_ecl_signal_handler()
    int install_sage_console_handler()
""")
    replace(
        """    # Raise a SIGINT *now*.  Since we are outside of sig_on() at this
    # point, this SIGINT will not be seen yet.
    signal_raise(SIGINT)
    # An ordinary KeyboardInterrupt should be raised by sig_on()
    # since sig_on() is called before anything else.  This
    # will catch the pending SIGINT.
    sig_on()
    set_ecl_signal_handler()
    # We should never get here.
    abort()""",
        """    # UCRT resets a signal handler to SIG_DFL after raise(). Restore
    # the original handler so a second interrupt does not exit the process.
    cdef sighandler_t previous = signal(SIGINT, SIG_GET)
    if previous == SIG_ERR:
        raise RuntimeError("Could not query SIGINT handler")
    if previous == SIG_DFL or previous == SIG_IGN:
        raise RuntimeError("No SIGINT handler installed")
    try:
        if signal_raise(SIGINT) != 0:
            raise RuntimeError("Could not raise SIGINT")
    finally:
        signal(SIGINT, previous)
    sig_on()
    sig_off()
    PyErr_CheckSignals()
    raise RuntimeError("Pending interrupt was not delivered")""",
    )
    replace("    cdef sigaction_t sage_action[32]\n    cdef int i\n", "")
    replace(
        """    # get all the signal handlers before initializing Sage so we can
    # put them back afterwards.
    for i in range(1, 32):
        sigaction(i, NULL, &sage_action[i])

    # initialize ECL
    ecl_set_option(ECL_OPT_SIGNAL_HANDLING_THREAD, 0)
    safe_cl_boot(1, &argv)

    # save signal handler from ECL
    sigaction(SIGINT, NULL, &ecl_sigint_handler)
    sigaction(SIGBUS, NULL, &ecl_sigbus_handler)
    sigaction(SIGFPE, NULL, &ecl_sigfpe_handler)
    sigaction(SIGSEGV, NULL, &ecl_sigsegv_handler)

    # and put the Sage signal handlers back
    for i in range(1, 32):
        sigaction(i, &sage_action[i], NULL)""",
        """    # Win32 ECL installs its own console control handler and exception
    # filter during boot. Windows does not provide POSIX sigaction or SIGBUS.
    ecl_set_option(ECL_OPT_SIGNAL_HANDLING_THREAD, 0)
    safe_cl_boot(1, &argv)
    if not install_sage_console_handler():
        raise OSError("Cannot register the Sage console interrupt handler")""",
    )
    return text


def patch_includes(base: Path) -> list[Path]:
    header = base / "sage/libs/eclsig.h"
    text = header.read_text(encoding="utf-8")
    first = "#include <signal.h>"
    last = "#if ECL_VERSION_NUMBER < 230909"
    if text.count(first) != 1 or text.count(last) != 1:
        raise ValueError("Unexpected signal wrapper boundaries in eclsig.h")
    start, stop = text.index(first), text.index(last)
    block = text[start:stop]
    if block.count("static struct sigaction ") != 8 or block.count("sigaction(") != 8:
        raise ValueError("Unexpected POSIX signal wrappers in eclsig.h")
    header.write_text(text[:start] + CONSOLE_HANDLERS + text[stop:], encoding="utf-8", newline="\n")
    return [header]
