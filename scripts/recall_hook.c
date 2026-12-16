/* POSIX hook client. No subprocess, network service, shell evaluation or note access. */
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

static long long now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static int ready(int fd, short events, long long end) {
    struct pollfd p = { .fd = fd, .events = events };
    long long left = end - now_ms();
    return left > 0 && poll(&p, 1, (int)left) > 0;
}

int main(void) {
    const long long end = now_ms() + 10;
    const char *home = getenv("HOME"), *state = getenv("MEMORY_USE_STATE_DIR");
    struct sockaddr_un addr = { .sun_family = AF_UNIX };
    if ((!home && !state) || getenv("MEMORY_USE_RECALL_OFF")) return 0;
    int n = snprintf(addr.sun_path, sizeof(addr.sun_path), "%s%s/recall/hint.sock",
                     state ? state : home, state ? "" : "/.local/state/memory-use");
    if (n < 1 || (size_t)n >= sizeof(addr.sun_path)) return 0;
    struct stat st;
    if (lstat(addr.sun_path, &st) || !S_ISSOCK(st.st_mode) || st.st_uid != geteuid()
        || (st.st_mode & 077)) return 0;
    signal(SIGPIPE, SIG_IGN);
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0 || fcntl(fd, F_SETFL, O_NONBLOCK) < 0) return 0;
    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0 && errno != EINPROGRESS) return 0;
    char input[131073], output[4096];
    size_t used = 0;
    for (;;) {
        if (!ready(0, POLLIN, end)) return 0;
        ssize_t r = read(0, input + used, sizeof(input)-used);
        if (r < 0 || used + (size_t)r >= sizeof(input)) return 0;
        if (!r) break;
        used += (size_t)r;
        if (input[used-1]=='\n') break;
    }
    size_t sent = 0;
    while (sent < used) {
        if (!ready(fd, POLLOUT, end)) return 0;
        ssize_t r = write(fd, input + sent, used-sent);
        if (r<=0) return 0;
        sent += (size_t)r;
    }
    shutdown(fd, SHUT_WR);
    used=0;
    while (used<sizeof(output)) {
        if (!ready(fd, POLLIN, end)) return 0;
        ssize_t r=read(fd,output+used,sizeof(output)-used);
        if (r<0) return 0;
        if (!r) {
            if (used && now_ms()<=end) (void)write(1,output,used);
            break;
        }
        used+=(size_t)r;
    }
    return 0;
}
