/*
 * Native sorting for nauty 2.9.3 shortg, in place of fork/exec of GNU sort.
 * The input and output format is the one used by shortg.c tosort/fromsort.
 * Binary merges bound temporary file usage to logarithmically many handles.
 */
#include <windows.h>
#include <io.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

static void sort_error(const char *reason) {
    fprintf(stderr, ">E shortg: %s\n", reason);
    exit(1);
}

static const char *requested_directory;
static FILE *temporary_stream(void) {
    char dir[MAX_PATH + 1], file[MAX_PATH + 1];
    const char *folder = requested_directory;
    if (!folder) {
        DWORD n = GetTempPathA(sizeof(dir), dir);
        if (n == 0 || n >= sizeof(dir)) sort_error("invalid TEMP directory");
        folder = dir;
    }
    if (strlen(folder) > MAX_PATH - 14)
        sort_error("temporary directory path is too long");
    for (int attempt = 0; attempt < 16; ++attempt) {
        if (!GetTempFileNameA(folder, "sgt", 0, file))
            sort_error("cannot create temporary sort file");
        HANDLE h = CreateFileA(file, GENERIC_READ | GENERIC_WRITE, 0, NULL,
                    OPEN_EXISTING, FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE |
                    FILE_FLAG_SEQUENTIAL_SCAN | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
        if (h == INVALID_HANDLE_VALUE) {
            DeleteFileA(file);
            continue;
        }
        int fd = _open_osfhandle((intptr_t)h, _O_RDWR | _O_BINARY);
        if (fd < 0) {
            CloseHandle(h);
            sort_error("cannot open temporary file");
        }
        FILE *f = _fdopen(fd, "w+b");
        if (f) return f;
        _close(fd);
        sort_error("cannot create temporary sort stream");
    }
    sort_error("cannot open temporary sort file");
    return NULL;
}

static int compare_index;
static int unique;
static int by_key(const char *a, const char *b) {
    size_t al = strcspn(a, " \t\n"), bl = strcspn(b, " \t\n");
    int val = memcmp(a, b, al < bl ? al : bl);
    if (val) return val;
    return (al > bl) - (al < bl);
}

static int compare(const char *a, const char *b) {
    int order = by_key(a, b);
    if (order || unique) return order;
    if (compare_index) {
        const char *ia = strchr(a, '\t'), *ib = strchr(b, '\t');
        if (ia && ib && (order = strcmp(ia, ib))) return order;
    }
    return strcmp(a, b);
}

static int order_pointers(const void *lhs, const void *rhs) {
    const char *a = *(const char *const *)lhs;
    const char *b = *(const char *const *)rhs;
    int order = compare(a, b);
    /* For sort -u -k1,1 take the first representative, as GNU sort does.
       The pointers reference records within one contiguous input buffer. */
    return order ? order : (a > b) - (a < b);
}

static void rewind_checked(FILE *f) {
    if (ferror(f) || fflush(f) || _fseeki64(f, 0, SEEK_SET))
        sort_error("temporary sort file could not be flushed");
}

static char *line_read(FILE *f) {
    size_t cap = 256, n = 0;
    char *line = malloc(cap);
    if (!line) sort_error("out of memory");
    int c;
    while ((c = getc(f)) != EOF) {
        if (n + 1 == cap) {
            cap *= 2;
            line = realloc(line, cap);
            if (!line) sort_error("out of memory");
        }
        line[n++] = (char)c;
        if (c == '\n') break;
    }
    if (ferror(f)) sort_error("temporary sort file read failed");
    if (!n) { free(line); return NULL; }
    line[n] = 0;
    return line;
}

static FILE *merge_runs(FILE *a, FILE *b) {
    if (!a) return b;
    if (!b) return a;
    FILE *output = temporary_stream();
    char *x = line_read(a), *y = line_read(b);
    while (x || y) {
        int v = x ? (y ? compare(x, y) : -1) : 1;
        if (fputs(v <= 0 ? x : y, output) < 0)
            sort_error("temporary sort file write failed");
        if (v <= 0) { free(x); x = line_read(a); }
        if (v > 0 || (!v && unique)) { free(y); y = line_read(b); }
    }
    fclose(a);
    fclose(b);
    rewind_checked(output);
    return output;
}

FILE *sage_sort_open(const char *directory) {
    requested_directory = directory;
    return temporary_stream();
}

FILE *sage_sort_finish(FILE *input, const char *limit, int vd, int keep) {
    size_t budget = 64ULL << 20;
    if (limit) {
        char *suffix;
        unsigned long long v = strtoull(limit, &suffix, 10);
        if (*suffix == '%') {
            MEMORYSTATUSEX state = {0};
            state.dwLength = sizeof(state);
            if (!GlobalMemoryStatusEx(&state)) sort_error("memory size unavailable");
            budget = (state.ullTotalPhys / 100) * (v > 100 ? 100 : v);
        } else {
            budget = v << (*suffix == 'G' ? 30 : *suffix == 'M' ? 20 : 10);
        }
    }
    if (budget < 1024) budget = 1024;
    unique = !vd;
    compare_index = vd && keep;
    rewind_checked(input);
    FILE *levels[64] = {0};
    for (;;) {
        char *chunk = NULL;
        size_t size = 0, cap = 0, count = 0;
        while (size + count * sizeof(char *) < budget) {
            char *s = line_read(input);
            if (!s) break;
            size_t n = strlen(s) + 1;
            if (size + n > cap) {
                cap = (size + n) * 2;
                chunk = realloc(chunk, cap);
                if (!chunk) sort_error("out of memory");
            }
            memcpy(chunk + size, s, n);
            free(s);
            size += n;
            ++count;
        }
        if (!count) break;
        char **rows = malloc(count * sizeof(*rows));
        if (!rows) sort_error("out of memory");
        char *cursor = chunk;
        for (size_t i = 0; i < count; i++) {
            rows[i] = cursor;
            cursor += strlen(cursor) + 1;
        }
        qsort(rows, count, sizeof(*rows), order_pointers);
        FILE *run = temporary_stream();
        for (size_t i = 0; i < count; i++)
            if (!unique || !i || by_key(rows[i-1], rows[i]))
                if (fputs(rows[i], run) < 0) sort_error("temporary sort file write failed");
        free(rows);
        free(chunk);
        rewind_checked(run);
        size_t level = 0;
        while (levels[level]) {
            run = merge_runs(levels[level], run);
            levels[level++] = NULL;
            if (level == 64) sort_error("too many sort runs");
        }
        levels[level] = run;
    }
    fclose(input);
    FILE *result = NULL;
    for (size_t i = 0; i < 64; i++) result = merge_runs(levels[i], result);
    return result ? result : temporary_stream();
}
