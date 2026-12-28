"""Build the Singular 4.4.1 interpreter and kernel DLL for Windows UCRT64.

Run build_ginac.py and build_polynomials.py first. This creates a separate
build tree, recompiles all 121 upstream translation units, and links against
the native Factory, libpolys, omalloc and numerical dependencies in --runtime.
The executable and resource DLL are built by their companion scripts.
"""

# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
from sage_version import component_args
import argparse
import concurrent.futures as cf
import hashlib
import os
import re
import subprocess as sp

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--source", type=Path, help="Sage checkout (accepted for the common build driver)"
)
parser.add_argument("--jobs", type=int, default=5)
for key, default in dict(
    runtime=None,
    toolchain="work/ucrt/ucrt64",
    dest="work/singular-core",
    ginac="work/ginac",
    poly="work/poly",
).items():
    parser.add_argument("--" + key, type=Path, default=Path(default) if default is not None else None)
args = component_args(parser)
root = args.dest.resolve()
root.mkdir(exist_ok=True, parents=True)
ginac = args.ginac.resolve()
sg = ginac / "Singular"
version = sp.check_output(["git", "-C", sg, "rev-parse", "HEAD"], text=True).strip()
if version != "fc93f43aefd9c6fa6a606ce46eb9f34864d8baee":
    raise ValueError(f"Expected Singular 4.4.1, found {version}")
tc = args.toolchain.resolve() / "bin"
bindir = args.runtime.resolve() / "bin"
inc = root / "include"
src = root / "src"
obj = root / "obj"
obj.mkdir(exist_ok=True)
env = dict(os.environ, PATH=os.pathsep.join([str(tc), os.environ["PATH"]]))


def _section(s, begin, end, replacement):
    i = s.index(begin)
    j = s.index(end, i + len(begin))
    return s[:i] + replacement + s[j:]


def patch_links(path, s):
    if path == "Singular/links/ssiLink.cc":
        s = _section(
            s,
            "#include <netdb.h>",
            "#define SSI_VERSION",
            "#include <io.h>\n#include <fcntl.h>\n\n",
        )
        s = _section(
            s,
            "BOOLEAN ssiOpen(",
            "static BOOLEAN ssiPrepClose(",
            r"""BOOLEAN ssiOpen(si_link l, short flag, leftv)
{
  if (l==NULL) return TRUE;
  if (FE_OPT_NO_SHELL_FLAG) { WerrorS("no links allowed"); return TRUE; }
  if (strcmp(l->mode,"fork")==0 || strcmp(l->mode,"tcp")==0 || strcmp(l->mode,"connect")==0)
  {
    Werror("ssi:%s is unavailable on Windows; use an SSI file",l->mode);
    return TRUE;
  }
  if (flag & SI_LINK_OPEN)
    flag = strcmp(l->mode,"r")==0 ? SI_LINK_READ : SI_LINK_WRITE;
  const char *mode = flag == SI_LINK_READ ? "r" : (strcmp(l->mode,"w")==0 ? "w" : "a");
  const char *filename = l->name;
  if (flag != SI_LINK_READ && filename[0]=='>')
  {
    ++filename;
    if (*filename=='>') { ++filename; mode="a"; }
    else mode="w";
  }
  if (*filename=='\0') { WerrorS("SSI requires a file name on Windows"); return TRUE; }

  // SSI stores string sizes and raw GMP values. CRLF translation and
  // treating a Ctrl-Z byte as EOF both corrupt length-prefixed input.
  char binary_mode[] = {mode[0], 'b', 0};
  FILE *fp = myfopen(filename,binary_mode);
  if (!fp) { Werror("cannot open SSI file %s (%d)",filename,errno); return TRUE; }
  ssiInfo *d = (ssiInfo*)omAlloc0(sizeof(ssiInfo));
  if (flag == SI_LINK_READ)
  {
    int fd = _dup(_fileno(fp));
    fclose(fp);
    if (fd < 0)
    {
      omFreeSize(d,sizeof(*d));
      Werror("cannot open SSI stream %s (%d)",filename,errno);
      return TRUE;
    }
    d->f_read = s_open(fd);
    d->fd_read = fd;
  }
  else
  {
    d->f_write = fp;
    d->fd_write = _fileno(fp);
    fprintf(fp,"98 %d %d %u %u\n",SSI_VERSION,MAX_TOK,si_opt_1,si_opt_2);
  }
  if (l->data!=NULL) omFreeSize(l->data,sizeof(ssiInfo));
  l->data=d;
  omFreeBinAddr(l->mode);
  l->mode = omStrDup(mode);
  SI_LINK_SET_OPEN_P(l,flag);
  return FALSE;
}

""",
        )
        s = _section(
            s,
            '      if (((strcmp(l->mode,"tcp")==0)',
            "      omFreeSize((ADDRESS)d,(sizeof *d));",
            "",
        )
        s = _section(
            s,
            '  if (((strcmp(l->mode,"fork")==0)',
            '  else if (strcmp(request, "write") == 0)',
            r"""  if (strcmp(request,"read")==0)
  {
    if (!SI_LINK_R_OPEN_P(l) || !d->f_read || s_iseof(d->f_read)) return "not ready";
    if (s_isready(d->f_read)) return "ready";
    int c;
    do { c=s_getc(d->f_read); } while (c>=0 && c<=' ');
    if (c<0) return "not ready";
    s_ungetc(c,d->f_read);
    return "ready";
  }
""",
        )
        s = _section(
            s,
            "int slStatusSsiL(",
            "void sig_chld_hdl(int)",
            r"""int slStatusSsiL(lists, int, BOOLEAN *)
{
  WerrorS("SSI process and socket polling is unavailable on Windows");
  return -2;
}

int ssiBatch(const char *, const char *)
{
  WerrorS("SSI socket batch mode is unavailable on Windows");
  return 1;
}

int ssiReservePort(int)
{
  WerrorS("SSI socket links are unavailable on Windows");
  return 0;
}

si_link ssiCommandLink()
{
  WerrorS("SSI socket links are unavailable on Windows");
  return NULL;
}

""",
        )
        s = s.replace(
            "              ssiClose(l);\n            }\n            res->rtyp=DEF_CMD;",
            "              ssiClose(l);\n              res->rtyp=DEF_CMD;\n              return res;\n            }\n            res->rtyp=DEF_CMD;",
        )
        s = s.replace(
            "  if ((d->r!=NULL)\n  && (currRing!=d->r)",
            "  if ((res!=NULL)\n  && (d->r!=NULL)\n  && (currRing!=d->r)",
        )
        s = s.replace("    h->CleanUp();", "    if (!h) return TRUE;\n    h->CleanUp();")
        s = s.replace("(char *)(long)ssiReadInt(d)", "(char *)(intptr_t)ssiReadInt(d)")
        s = s.replace("ssiWriteInt(d,(int)(long)dd)", "ssiWriteInt(d,(int)(intptr_t)dd)")
        return s
    if path == "Singular/links/pipeLink.cc":
        return _pipe(s)
    return s


def _pipe(s):
    s = _section(
        s,
        "typedef struct",
        "si_link_extension slInitPipeExtension(",
        r"""#define WIN32_LEAN_AND_MEAN
#define BOOLEAN WIN32_API_BOOLEAN
#include <windows.h>
#undef BOOLEAN
#include <string>

struct pipeInfo
{
  HANDLE process;
  HANDLE rd;
  HANDLE wr;
};

static void pipeRelease(HANDLE &h)
{
  if (h && h != INVALID_HANDLE_VALUE) CloseHandle(h);
  h = NULL;
}

static BOOLEAN pipeOpen(si_link l, short, leftv)
{
  if (FE_OPT_NO_SHELL_FLAG) { WerrorS("no links allowed"); return TRUE; }
  if (!l->name || !*l->name) { WerrorS("pipe command missing"); return TRUE; }
  int size=MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,l->name,-1,NULL,0);
  if (!size) { WerrorS("invalid UTF-8 pipe command"); return TRUE; }
  std::wstring command(size,L'\0');
  MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,l->name,-1,&command[0],size);
  command.resize(size-1);
  wchar_t sysdir[MAX_PATH];
  UINT len=GetSystemDirectoryW(sysdir,MAX_PATH);
  if (!len || len>=MAX_PATH) { WerrorS("cannot locate Windows command interpreter"); return TRUE; }
  std::wstring shell=std::wstring(sysdir)+L"\\cmd.exe";
  std::wstring args=L"\""+shell+L"\" /d /s /c \""+command+L"\"";
  SECURITY_ATTRIBUTES sa={sizeof(sa),NULL,TRUE};
  STARTUPINFOEXW si={};
  si.StartupInfo.cb=sizeof(si);
  si.StartupInfo.dwFlags=STARTF_USESTDHANDLES;
  PROCESS_INFORMATION pi={};
  HANDLE rd=NULL, wr=NULL, child[3]={};
  SIZE_T bytes=0;
  bool attrs=false, ok=false;
  DWORD last=0;
  do
  {
    if (!CreatePipe(&child[0],&wr,&sa,0) || !SetHandleInformation(wr,HANDLE_FLAG_INHERIT,0)
      || !CreatePipe(&rd,&child[1],&sa,0) || !SetHandleInformation(rd,HANDLE_FLAG_INHERIT,0)) break;
    if (!DuplicateHandle(GetCurrentProcess(),GetStdHandle(STD_ERROR_HANDLE),
                         GetCurrentProcess(),&child[2],0,TRUE,DUPLICATE_SAME_ACCESS))
      child[2]=CreateFileW(L"NUL",GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE,
                          &sa,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
    if (!child[2] || child[2]==INVALID_HANDLE_VALUE) break;
    si.StartupInfo.hStdInput=child[0];
    si.StartupInfo.hStdOutput=child[1];
    si.StartupInfo.hStdError=child[2];
    InitializeProcThreadAttributeList(NULL,1,0,&bytes);
    si.lpAttributeList=(LPPROC_THREAD_ATTRIBUTE_LIST)omAlloc(bytes);
    if (!InitializeProcThreadAttributeList(si.lpAttributeList,1,0,&bytes)) break;
    attrs=true;
    if (!UpdateProcThreadAttribute(si.lpAttributeList,0,PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                   child,sizeof(child),NULL,NULL)) break;
    ok=CreateProcessW(shell.c_str(),&args[0],NULL,NULL,TRUE,
                      EXTENDED_STARTUPINFO_PRESENT|CREATE_NO_WINDOW,NULL,NULL,&si.StartupInfo,&pi);
  } while (false);
  last=GetLastError();
  if (attrs) DeleteProcThreadAttributeList(si.lpAttributeList);
  if (si.lpAttributeList) omFree(si.lpAttributeList);
  for (HANDLE &h : child) pipeRelease(h);
  if (!ok)
  {
    pipeRelease(rd);
    pipeRelease(wr);
    Werror("cannot create Windows pipe process (%lu)",last);
    return TRUE;
  }
  pipeRelease(pi.hThread);
  l->data=new pipeInfo{pi.hProcess,rd,wr};
  SI_LINK_SET_RW_OPEN_P(l);
  return FALSE;
}

static BOOLEAN pipeClose(si_link l)
{
  pipeInfo *d=(pipeInfo*)l->data;
  if (d)
  {
    pipeRelease(d->wr);
    pipeRelease(d->rd);
    // Closing the write end delivers EOF. Avoid blocking on a child
    // whose application continues to run after consuming its input.
    WaitForSingleObject(d->process,200);
    pipeRelease(d->process);
    delete d;
    l->data=NULL;
  }
  SI_LINK_SET_CLOSE_P(l);
  return FALSE;
}

static leftv pipeRead1(si_link l)
{
  pipeInfo *d=(pipeInfo*)l->data;
  if (!d || !d->rd) return NULL;
  std::string line;
  char ch;
  DWORD n;
  for (;;)
  {
    if (!ReadFile(d->rd,&ch,1,&n,NULL) || !n)
    {
      pipeClose(l);
      if (line.empty()) return NULL;
      break;
    }
    if (ch=='\n') break;
    line+=ch;
  }
  if (!line.empty() && line.back()=='\r') line.pop_back();
  leftv res=(leftv)omAlloc0Bin(sleftv_bin);
  res->rtyp=STRING_CMD;
  res->data=omStrDup(line.c_str());
  return res;
}

static BOOLEAN pipeWrite(si_link l, leftv data)
{
  pipeInfo *d=(pipeInfo*)l->data;
  if (!d || !d->wr) return TRUE;
  for (;data;data=data->next)
  {
    char *raw=data->String();
    if (!raw) { WerrorS("cannot convert to string"); return TRUE; }
    std::string line(raw);
    omFree(raw);
    line+='\n';
    for (size_t pos=0;pos<line.size();)
    {
      DWORD n=0;
      DWORD count=(DWORD)((line.size()-pos)>65536 ? 65536 : line.size()-pos);
      if (!WriteFile(d->wr,line.data()+pos,count,&n,NULL) || !n)
      {
        Werror("Windows pipe write failed (%lu)",GetLastError());
        return TRUE;
      }
      pos+=n;
    }
  }
  return FALSE;
}

static const char* slStatusPipe(si_link l, const char* request)
{
  pipeInfo *d=(pipeInfo*)l->data;
  if (!d) return "not open";
  if (strcmp(request,"read")==0)
  {
    DWORD count=0;
    if (!PeekNamedPipe(d->rd,NULL,0,NULL,&count,NULL))
      return GetLastError()==ERROR_BROKEN_PIPE ? "eof" : "error";
    return count ? "ready" : "not ready";
  }
  if (strcmp(request,"write")==0)
    return d->wr && WaitForSingleObject(d->process,0)==WAIT_TIMEOUT ? "ready" : "not ready";
  return "unknown status request";
}

""",
    )
    return s.replace('#include "pipeLink.h"', '#include "Singular/links/pipeLink.h"').replace(
        "s->Kill=pipeKill;", "s->Kill=pipeClose;"
    )


def save(path, s):
    if path.is_file() and path.read_text(encoding="latin-1") == s:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(s, encoding="latin-1", newline="\n")


# A map, ideal and matrix must agree on their array dimensions. Windows
# gives sizeof(long)==4 and sizeof(void*)==8, so the LP64 overlay of rank
# and preimage would overwrite nrows and read ncols from uninitialized
# padding. Preserve the libpolys ABI. Store the two halves of the name
# pointer in rank and trailing padding, respectively, with common nrows and
# ncols. Recompile the one out-of-line map copy helper from maps.cc locally.
def fixmap(s):
    s = re.sub(r"->preimage\s*=\s*([^=;][^;]*);", r"->set_preimage(\1);", s)
    s = s.replace("->preimage", "->get_preimage()")
    return s


def patch_native(path, s):
    if path == "singular/singularconfig.h":
        s += """
#define HAVE_VSNPRINTF 1
#define PTHREAD_CFLAGS "-pthread"
#define PTHREAD_LIBS "-lwinpthread"
#define S_UNAME "x86_64-w64-mingw32"
#define LIBEXEC_DIR "../libexec/singular/MOD"
#define SI_BUILTINMODULES_ADD(add)
#define AC_CONFIGURE_ARGS "native Windows, UCRT64, --disable-omalloc"
#define CC "gcc"
#define CXX "g++"
#define CFLAGS "-O1"
#define CXXFLAGS "-O1 -std=gnu++17 -fpermissive"
#define DEFS ""
#define CPPFLAGS ""
#define LDFLAGS "-Wl,--export-all-symbols"
#define LIBS "readline gmp flint factory polys omalloc singular_resources ntl mpfr winpthread"
"""
    if path == "Singular/cntrlc.cc":
        s = s.replace("#if 0\n  si_hdl_typ retval=signal", "#if 1\n  si_hdl_typ retval=signal")
        s = (
            "\n".join(
                line for line in s.splitlines() if "SIGCHLD" not in line and "SIGPIPE" not in line
            )
            + "\n"
        )
    if path == "Singular/sdb.cc":
        s = s.replace("#include <sys/wait.h>", "")
        s = s.replace("#include <unistd.h>", "#include <process.h>\n#include <unistd.h>")
        s = s.replace('editor="vi";', 'editor="notepad.exe";')
        start = s.index("    int pid=fork();")
        end = s.index('    FILE* fp=fopen(filename,"r");', start)
        s = (
            s[:start]
            + """    if (_spawnlp(_P_WAIT,editor,editor,filename,NULL)<0) {
      Print("cannot exec %s\\n",editor);
    }
"""
            + s[end:]
        )
    if path == "Singular/claptmpl.cc":
        s = "#define NOSTREAMIO 1\n" + s
    if path == "Singular/extra.cc":
        s = re.sub(
            r"struct itimerval t,o;.*?return FALSE;",
            r'WerrorS("process-time alarm is unavailable under Windows"); return TRUE;',
            s,
            flags=re.S,
        )
    if path == "kernel/oswrapper/feread.cc":
        s = s.replace("rl_completion_func_t *", "CPPFunction *").replace(
            "char *fn=ttyname(fileno(stdin));",
            'const char *fn=isatty(fileno(stdin))?"CONOUT$":NULL;',
        )
        s = s.replace("for (int i=l-1;i>=0;i--) line[i]=line[i]&127;", "/* retain UTF-8 bytes */")
    if path == "kernel/oswrapper/timer.cc":
        s = s.replace("#include <sys/resource.h>", "")
        s = s.replace(
            "STATIC_VAR struct rusage t_rec;",
            """#define WIN32_LEAN_AND_MEAN
#define BOOLEAN WIN_BOOLEAN
#include <processthreadsapi.h>
#undef BOOLEAN
static int64 cpu_us() {
  FILETIME start,end,system,user;
  if (!GetProcessTimes(GetCurrentProcess(),&start,&end,&system,&user)) return 0;
  ULARGE_INTEGER a,b;
  a.LowPart=system.dwLowDateTime; a.HighPart=system.dwHighDateTime;
  b.LowPart=user.dwLowDateTime; b.HighPart=user.dwHighDateTime;
  return (a.QuadPart+b.QuadPart)/10;
}""",
        )
        s = re.sub(
            r"getrusage\(RUSAGE_SELF,&t_rec\);\s*(siStartTime|curr)\s*=[^;]*;\s*getrusage\(RUSAGE_CHILDREN,&t_rec\);\s*\1\s*\+=[^;]*;",
            r"\1 = cpu_us();",
            s,
        )
    if path == "kernel/oswrapper/rlimit.c":
        s = s.replace("#include <sys/resource.h>", "")
    if path == "singular/Singular/links/simpleipc.h":
        s = s.replace("#define USE_SEM_INIT 0", "#define USE_SEM_INIT 1")
    if path == "Singular/links/semaphore.c":
        s = s.replace("sem_init(sem, 1, count)", "sem_init(sem, 0, count)")
    return s


def patch(path, s):
    s = patch_native(path, s)
    # Keep the previously exported inline methods even with optimization.
    if path == "singular/kernel/numeric/mpr_base.h":
        for name in ("~resMatrixBase()", "ideal getMatrix()", "number getDetAt("):
            s = s.replace("virtual " + name, "__attribute__((used)) virtual " + name)
    if path == "singular/Singular/lists.h":
        s = s.replace(
            "INLINE_THIS void slists::Init(", "__attribute__((used)) INLINE_THIS void slists::Init("
        )
    if path == "singular/kernel/GBEngine/kInline.h":
        for name in (
            "long sTObject::pFDeg() const",
            "poly sLObject::LmExtractAndIter()",
            "void sLObject::SetShortExpVector()",
            "long sLObject::pLDeg()",
            "void sLObject::Delete()",
        ):
            s = s.replace("KINLINE " + name, "__attribute__((used)) KINLINE " + name)
    if path in ("Singular/links/slInit_Static.cc", "Singular/links/sing_dbm.cc"):
        s = "#define PIC 1\n" + s
    if path == "singular/kernel/mod2.h":
        s = s.replace("#define HAVE_VSPACE 1", "/* no fork() on Windows */")
    if path == "singular/reporter/si_signals.h":
        s = re.sub(r"^#include <sys/(wait|select|uio|socket)\.h>$", "", s, flags=re.M)
        s = re.sub(
            r"SI_EINTR_SAVE_FUNC\(int, select,.*?(?=SI_EINTR_SAVE_FUNC\(ssize_t,  read)",
            "",
            s,
            flags=re.S,
        )
        s = re.sub(r"SI_EINTR_SAVE_FUNC\(int, accept,.*?(?=#if 0)", "", s, flags=re.S)
        s = re.sub(
            r"SI_EINTR_SAVE_FUNC\(int, lstat,.*?(?=#ifdef HAVE_SIGINTERRUPT)",
            "#define si_lstat si_stat\n",
            s,
            flags=re.S,
        )
    if path == "singular/polys/simpleideals.h":
        s = s.replace(
            "  char *preimage;\n  int nrows;\n  int ncols;\n};",
            """  uint32_t preimage_lo;
  int nrows;
  int ncols;
  uint32_t preimage_hi;
  char *get_preimage() const {
      return reinterpret_cast<char*>((uintptr_t(preimage_hi)<<32) | preimage_lo);
  }
  void set_preimage(char *name) {
      uintptr_t p = reinterpret_cast<uintptr_t>(name);
      preimage_lo = uint32_t(p);
      preimage_hi = uint32_t(p >> 32);
  }
};
static_assert(sizeof(sip_smap)==sizeof(sip_sideal));
static_assert(offsetof(sip_smap,ncols)==offsetof(sip_sideal,ncols));
static_assert(offsetof(sip_smap,nrows)==offsetof(sip_sideal,nrows));""",
        )
    if path == "singular/Singular/feOpt.h":
        s = s.replace("((long)(feOptSpec", "((intptr_t)(feOptSpec")
    if path == "Singular/subexpr.cc":
        ma = (sg / "libpolys/polys/monomials/maps.cc").read_text(encoding="latin-1")
        s = ma[: ma.index("/*2\n* return the image of var")].replace(
            "map maCopy(", "static map sage_maCopy("
        ) + s.replace("maCopy(", "sage_maCopy(")
    if path == "Singular/ipassign.cc":
        s = s.replace(
            "char *pr=((map)olm)->preimage;",
            "char *pr=map_assign ? ((map)olm)->preimage : nullptr;",
        )
    if path == "kernel/oswrapper/feread.cc":
        s = (
            s.replace("#undef USE_READLINE4", "#define USE_READLINE4 1")
            .replace("#include <sys/file.h>", "")
            .replace("int write_history ();", "int write_history (const char*);")
        )
    if path == "Singular/fevoices.cc":
        s = s.replace('feFopen(fname,"r",NULL,TRUE)', 'feFopen(fname,"rb",NULL,TRUE)')
    if path == "Singular/iplib.cc":
        s = s.replace(
            'feFopen( newlib, "r", libnamebuf, tellerror )',
            'feFopen( newlib, "rb", libnamebuf, tellerror )',
        )
    return patch_links(path, fixmap(s))


def prepare():
    old = args.poly.resolve() / "include"
    if not (old / "singular/singularconfig.h").is_file():
        raise FileNotFoundError("Run build_polynomials.py first")
    for h in old.rglob("*.h"):
        path = h.relative_to(old)
        if path.parts[0] == "sage":
            continue
        save(inc / path, patch(path.as_posix(), h.read_text(encoding="latin-1")))
    for p in (sg / "Singular").glob("*.inc"):
        save(inc / "singular/Singular" / p.name, p.read_text(encoding="latin-1"))
    files = []
    for directory in [sg / "Singular", *sorted((sg / "kernel").rglob("Makefile.am"))]:
        if directory.is_file():
            directory = directory.parent
        if directory.name == "sample":
            continue
        mk = (directory / "Makefile.am").read_text().replace("\\\n", " ")
        for line in mk.splitlines():
            if not re.match(r"(SOURCES|lib\w+_la_SOURCES)\s*=", line):
                continue
            for name in re.findall(r"[\w/]+\.(?:cc|cpp|c)\b", line):
                p = (directory / name).relative_to(sg)
                files.append(p)
                save(src / p, patch(p.as_posix(), (sg / p).read_text(encoding="latin-1")))
    return files


def compile_one(p):
    lib = p.parts[0] == "Singular"
    cpp = p.suffix != ".c"
    cmd = [
        tc / ("g++.exe" if cpp else "gcc.exe"),
        "-std=gnu++17" if cpp else "-std=gnu17",
        "-O1",
        "-g0",
        "-fno-delete-null-pointer-checks",
        "-fno-strict-aliasing",
        "-fwrapv",
        "-fmax-errors=15",
        "-DNDEBUG",
        "-DSING_NDEBUG",
        "-DOM_NDEBUG",
        '-DVERSION="4.4.1"',
        '-DVERSION_DATE="Jan 2025"',
        "-DHAVE_READLINE",
        "-DHAVE_UNISTD_H",
        "-DHAVE_FCNTL_H",
        "-DHAVE_GETOPT_H",
        "-DHAVE_GETOPT_LONG",
        "-DHAVE_ATEXIT",
        "-DHAVE_PTHREAD",
        "-DHAVE_DBM",
        "-DHAVE_MPFR_H",
        "-DHAVE_LIBMPFR",
        "-DHAVE_FLINT",
        "-DHAVE_NTL",
        "-DHAVE_LIBNTL",
        "-DHAVE_MALLOC_H",
        "-DHAVE_SYS_STAT_H",
        "-DHAVE_SYS_TIME_H",
        "-DHAVE_STRING_H",
        "-DHAVE_STDINT_H",
        "-DHAVE_LIMITS_H",
        "-DHAVE_CTYPE_H",
    ]
    if cpp:
        cmd += ["-fpermissive"]
    if lib:
        cmd += ["-DLIBSINGULAR"]
    cmd += [
        "-I" + str(path)
        for path in (
            inc,
            inc / "singular",
            inc / "singular" / p.parent,
            inc / "singular/Singular",
            inc / "singular/kernel",
            ginac / "include",
            sg,
        )
    ]
    o = obj / (p.name + ".o")
    log = obj / (p.name + ".log")
    with log.open("wb") as stream:
        rc = sp.run(
            cmd + ["-c", src / p, "-o", o], env=env, stdout=stream, stderr=sp.STDOUT
        ).returncode
    if rc:
        o.unlink(missing_ok=True)
        lines = log.read_text(encoding="latin-1").splitlines()
        print(
            p.name,
            next((line.split("error: ")[-1] for line in lines if "error:" in line), "?"),
            flush=True,
        )
    return rc == 0


def link(files):
    objs = [obj / (p.name + ".o") for p in files]
    libs = [
        bindir / i
        for i in (
            "libgmp-10.dll",
            "libflint-24.dll",
            "libfactory-4-4-1.dll",
            "libpolys-4-4-1.dll",
            "libomalloc-0-9-6.dll",
            "libsingular_resources-4-4-1.dll",
            "libntl-45.dll",
            "libreadline8.dll",
            "libmpfr-6.dll",
            "libwinpthread-1.dll",
        )
    ]
    with (root / "link.log").open("wb") as f:
        rc = sp.run(
            [
                tc / "g++.exe",
                "-shared",
                "-Wl,--no-insert-timestamp",
                "-Wl,--export-all-symbols",
                *objs,
                *libs,
                "-o",
                root / "libSingular-4-4-1.dll",
            ],
            env=env,
            stdout=f,
            stderr=sp.STDOUT,
        ).returncode
    if rc:
        raise RuntimeError(f"Singular link failed, see {root / 'link.log'}")


def exports(binary):
    desc = sp.check_output([tc / "objdump.exe", "-p", binary], env=env).decode("latin-1")
    if "cygwin1.dll" in desc.lower() or "msys-2.0.dll" in desc.lower():
        raise ValueError(f"Unexpected compatibility layer in {binary}")
    return set(re.findall(r"\+base\[\s*\d+\]\s+\w+\s+([^\s]+)", desc))


files = prepare()
if len(files) != 121 or len(set(p.name for p in files)) != len(files):
    raise RuntimeError("Unexpected Singular source file list")
with cf.ThreadPoolExecutor(args.jobs) as pool:
    success = list(pool.map(compile_one, files))
if not all(success):
    raise RuntimeError(f"{success.count(False)} Singular compilations failed, see {obj}")
print(f"{len(files)} Singular translation units compiled.", flush=True)
link(files)
binary = root / "libSingular-4-4-1.dll"
existing = exports(bindir / binary.name)
rebuilt = exports(binary)
if len(existing) < 2714 or existing - rebuilt:
    raise RuntimeError(f"Incompatible Singular export table: {sorted(existing - rebuilt)}")
print(f"{len(rebuilt)} exported symbols, all {len(existing)} prior symbols preserved.")
print(hashlib.sha256(binary.read_bytes()).hexdigest(), binary)
