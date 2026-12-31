/* LD_PRELOAD shim for the LOCAL mirror engine only.
 * The engine caches replay.dat's size at open time (FileReadStream::eof is
 * pos >= size), so it would stop at the end of the actions written so far.
 * For the path ".../currently-playing/replay.dat" this shim:
 *   - reports a huge regular-file size via __xstat/__lxstat/stat
 *   - opens the pipe named by $MIRROR_PIPE instead, so fread blocks until
 *     the network client has delivered the next tick's actions.
 * Nothing else is changed: the engine simulates exactly the actions the
 * server broadcast to every client. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static int is_replay(const char *p) {
    if (!p) return 0;
    const char *suf = "currently-playing/replay.dat";
    size_t n = strlen(p), m = strlen(suf);
    return n >= m && strcmp(p + n - m, suf) == 0;
}
static void fake(struct stat *st) {
    st->st_mode = (st->st_mode & ~S_IFMT) | S_IFREG;
    st->st_size = (off_t)1 << 60;
}
int __xstat(int ver, const char *path, struct stat *st) {
    static int (*real)(int, const char *, struct stat *);
    if (!real) real = dlsym(RTLD_NEXT, "__xstat");
    int r = real(ver, path, st);
    if (r == 0 && is_replay(path)) fake(st);
    return r;
}
int __lxstat(int ver, const char *path, struct stat *st) {
    static int (*real)(int, const char *, struct stat *);
    if (!real) real = dlsym(RTLD_NEXT, "__lxstat");
    int r = real(ver, path, st);
    if (r == 0 && is_replay(path)) fake(st);
    return r;
}
static FILE *redirect(const char *path, const char *mode, FILE *(*real)(const char *, const char *)) {
    /* only read-only opens go to the pipe; a write-open of a fifo would block
       forever waiting for a reader */
    if (is_replay(path) && getenv("MIRROR_PIPE")) {
        if (mode && mode[0] == 'r' && !strchr(mode, '+')) {
            fprintf(stderr, "[replaypipe] %s (%s) -> %s\n", path, mode, getenv("MIRROR_PIPE"));
            return real(getenv("MIRROR_PIPE"), mode);
        }
        fprintf(stderr, "[replaypipe] passthrough %s (%s)\n", path, mode ? mode : "?");
    }
    return real(path, mode);
}
FILE *fopen(const char *path, const char *mode) {
    static FILE *(*real)(const char *, const char *);
    if (!real) real = dlsym(RTLD_NEXT, "fopen");
    return redirect(path, mode, real);
}
FILE *fopen64(const char *path, const char *mode) {
    static FILE *(*real)(const char *, const char *);
    if (!real) real = dlsym(RTLD_NEXT, "fopen64");
    return redirect(path, mode, real);
}

/* ---------------------------------------------------------------------------------------
 * Replay-mode quirk (local mirror only): after loading, the replay engine has a "previously
 * connected" local player recorded (Game+0xa0) but no connected player (Game+0x80). The
 * first PlayerJoinGame in the stream then auto-connects the local viewer to the joining
 * player (InputActionHandler::playerJoinGame, ~line 5094), and Game::connectToPlayer throws
 * "Game::connectToPlayer: Different player already connected" unless that player happens to
 * be the recorded one (it was for our first tests, player #1 "Claude", but not for a new
 * player or any other name).  We drop that one check (jne at connectToPlayer+0x26): the
 * local viewer is simply attached to the joining player, as in the working case.
 * The local viewer is not part of the game state (the CRC run stays clean).
 * Only applied to the factorio executable and only if the bytes match 2.1.26 linux64
 * (sha256 41db83b3...). Disable with MIRROR_NO_JOIN_PATCH=1. */
#include <link.h>
#include <sys/mman.h>
#include <stdint.h>
#include <unistd.h>
static int first_base(struct dl_phdr_info *info, size_t size, void *data) {
    (void)size;
    *(uintptr_t *)data = (uintptr_t)info->dlpi_addr;
    return 1;                       /* first entry = the main program */
}
__attribute__((constructor)) static void patch_join(void) {
    if (getenv("MIRROR_NO_JOIN_PATCH")) return;
    char exe[512];
    ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
    if (n < 8) return;
    exe[n] = 0;
    if (strcmp(exe + n - 8, "factorio") != 0) return;     /* only the engine itself */
    uintptr_t base = 0;
    dl_iterate_phdr(first_base, &base);
    unsigned char *p = (unsigned char *)(base + 0x158df23);
    static const unsigned char want[] = {0x48, 0x39, 0xd8, 0x0f, 0x85, 0x38, 0x01, 0x00, 0x00};
    if (memcmp(p, want, sizeof want) != 0) {
        fprintf(stderr, "[replaypipe] join patch: bytes differ, not applied\n");
        return;
    }
    long pg = sysconf(_SC_PAGESIZE);
    uintptr_t page = (uintptr_t)p & ~(uintptr_t)(pg - 1);
    if (mprotect((void *)page, pg * 2, PROT_READ | PROT_WRITE | PROT_EXEC) != 0) {
        fprintf(stderr, "[replaypipe] join patch: mprotect failed\n");
        return;
    }
    memset(p + 3, 0x90, 6);          /* jne -> 6 x nop */
    mprotect((void *)page, pg * 2, PROT_READ | PROT_EXEC);
    fprintf(stderr, "[replaypipe] join patch applied at %p\n", (void *)p);
}
