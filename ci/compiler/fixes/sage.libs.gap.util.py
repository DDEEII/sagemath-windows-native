"""Use libgap.dll's direct imports and UCRT's SIGINT in the Win64 extension."""


def patch(text: str) -> str:
    def replace(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError(f"Unexpected GAP utility source at {old[:70]!r}")
        text = text.replace(old, new)

    replace(
        """from libc.signal cimport sig_atomic_t, SIGALRM, SIGCHLD, SIGINT
from posix.dlfcn cimport dlopen, dlclose, dlerror, RTLD_LAZY, RTLD_GLOBAL
from posix.signal cimport sigaction, sigaction_t, sigemptyset""",
        "from libc.signal cimport sig_atomic_t, SIGINT, SIG_ERR, signal, sighandler_t",
    )
    replace("PyErr_Fetch, PyErr_Restore, PyErr_SetFromErrno", "PyErr_Fetch, PyErr_Restore")
    # The GAP front end emits UTF-8 even when the host Python disables UTF-8 mode.
    replace("                            text=True)", '                            encoding="utf-8")')
    replace(
        """cdef sigaction_t gap_sigint_sa
cdef sigaction_t sage_sigint_sa
cdef sigaction_t sage_sigalrm_sa""",
        """cdef sighandler_t previous_handler = SIG_ERR
cdef unsigned int interrupt_depth = 0""",
    )
    replace(
        '''    # Hack to ensure that all symbols provided by libgap are loaded into the
    # global symbol table
    # Note: we could use RTLD_NOLOAD and avoid the subsequent dlclose() but
    # this isn't portable

    cdef void* handle
    # reload the current module to force reload of libgap (see #33446)
    lib = str_to_bytes(__loader__.path, FS_ENCODING, "surrogateescape")
    handle = dlopen(lib, RTLD_GLOBAL|RTLD_LAZY)
    if handle is NULL:
        err = dlerror()
        raise RuntimeError(f"Could not reload gap library with RTLD_GLOBAL ({err})")
    dlclose(handle)''',
        "    # Windows resolves libgap.dll through the extension's import table.",
    )
    replace(
        """    # GAP still installs a SIGCHLD handler despite handleSignals=False
    # (https://github.com/gap-system/gap/issues/3380). Preserve the host's
    # complete signal action, including its mask and flags.
    cdef sigaction_t sigchld_sa
    if sigaction(SIGCHLD, NULL, &sigchld_sa) < 0:
        PyErr_SetFromErrno(OSError)
    try:
        GAP_Initialize(argc, argv, gasman_callback, error_handler,
                       handleSignals=False)
    finally:
        if sigaction(SIGCHLD, &sigchld_sa, NULL) < 0:
            PyErr_SetFromErrno(OSError)

    # Configure a SIGINT handler (which can be enabled by calling
    # gap_sig_on) to run InterruptExecStat. This is essentially GAP's
    # own SIGINT handler (but without the double-Ctrl-C behavior), and
    # is less crashy than when we mix cysignals with GAP code.
    global gap_sigint_sa
    gap_sigint_sa.sa_handler = gap_interrupt_asap
    sigemptyset(&(gap_sigint_sa.sa_mask))
    gap_sigint_sa.sa_flags = 0""",
        """    # The UCRT has no SIGCHLD.
    GAP_Initialize(argc, argv, gasman_callback, error_handler,
                   handleSignals=False)""",
    )
    replace(
        """    # Install our cooperative interrupt handler, typically for the duration of
    # some libgap commands. We install it for SIGALRM too so that the
    # doctest runner can use alarm() to interrupt it.
    global gap_sigint_sa
    global sage_sigint_sa
    global sage_sigalrm_sa
    sigaction(SIGINT, &gap_sigint_sa, &sage_sigint_sa)
    sigaction(SIGALRM, &gap_sigint_sa, &sage_sigalrm_sa)""",
        """    global interrupt_depth, previous_handler
    if interrupt_depth == 0:
        previous_handler = signal(SIGINT, gap_interrupt_asap)
    interrupt_depth += 1""",
    )
    replace(
        """    # Restore the Sage handlers that were saved & overwritten in
    # gap_sig_on(). Better make sure the two are paired correctly!
    global sage_sigint_sa
    global sage_sigalrm_sa
    sigaction(SIGINT, &sage_sigint_sa, NULL)
    sigaction(SIGALRM, &sage_sigalrm_sa, NULL)""",
        """    global interrupt_depth
    if interrupt_depth:
        interrupt_depth -= 1
        if interrupt_depth == 0 and previous_handler != SIG_ERR:
            signal(SIGINT, previous_handler)""",
    )
    replace(
        """            elif last_signum == SIGALRM:
                from cysignals.signals import AlarmInterrupt
                exc_type = <PyObject*>AlarmInterrupt
                exc_val_python = AlarmInterrupt()
                exc_val = <PyObject*>exc_val_python
""", "")
    # The native GAP kernel uses text-mode _open for ordinary files, including
    # raw workspaces. That expands LF when writing and stops at 0x1a when
    # reading. The native zlib stream is binary in both directions. Its name
    # must end in .gz even during the atomic save.
    replace(
        """    from sage.libs.gap.saved_workspace import workspace
    workspace, workspace_is_up_to_date = workspace()""",
        """    from sage.libs.gap.saved_workspace import timestamp
    from sage.interfaces.gap_workspace import gap_workspace_file
    workspace = gap_workspace_file('libgap') + '.gz'
    try:
        workspace_is_up_to_date = os.path.getmtime(workspace) >= timestamp()
    except OSError:
        workspace_is_up_to_date = False""",
    )
    replace(
        '''        from sage.misc.temporary_file import atomic_write
        with atomic_write(workspace) as f:
            f.close()
            gap_eval('SaveWorkspace("{0}")'.format(f.name))''',
        '''        import tempfile
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(workspace),
                                         suffix=".gz", delete=False) as f:
            temp_path = f.name
        try:
            filename = temp_path.replace(chr(92), "/")
            if gap_eval('SaveWorkspace("{0}")'.format(filename)) == GAP_True:
                os.replace(temp_path, workspace)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)''',
    )
    return text
