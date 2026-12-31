/* Credential check shared by both endpoints in the test guest. */
#define _GNU_SOURCE
#include <sys/socket.h>
#ifdef NX_TEST_ACTION
#include <poll.h>

#ifdef NX_TEST_SERVICE
#include <fcntl.h>
#include <unistd.h>

int nx_system_manager(int fd);

// Confirm the two exclusive descriptors inherited from the manager before
// Rust takes ownership. Neither descriptor should survive a later exec.
int nx_managed_fds(void) {
    int listening = 0, type = 0;
    socklen_t size = sizeof(int);
    return getppid() == 1 && nx_system_manager(3)
        && !getsockopt(3, SOL_SOCKET, SO_TYPE, &type, &size)
        && size == sizeof(int) && type == SOCK_STREAM
        && !getsockopt(4, SOL_SOCKET, SO_ACCEPTCONN, &listening, &size)
        && size == sizeof(int) && listening
        && !getsockopt(4, SOL_SOCKET, SO_TYPE, &type, &size)
        && size == sizeof(int) && type == SOCK_STREAM
        && !fcntl(3, F_SETFD, FD_CLOEXEC) && !fcntl(4, F_SETFD, FD_CLOEXEC);
}
#endif

int nx_system_manager(int fd) {
    struct ucred peer = {0};
    socklen_t size = sizeof(peer);
    return !getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &size) &&
           size == sizeof(peer) && peer.pid == 1 && peer.uid == 0 && peer.gid == 0;
}

// Normal clients half-close the write side at the end of the password.
// A fully closed peer also reports POLLHUP and must not trigger the unit.
int nx_peer_open(int fd) {
    struct pollfd p = {.fd = fd, .events = 0};
    return poll(&p, 1, 0) == 0;
}
#endif

int nx_peer_uid(int fd) {
    struct ucred peer = {0};
    socklen_t size = sizeof(peer);
    if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &size) ||
        size != sizeof(peer) || peer.pid <= 0 || peer.uid > 65534)
        return -1;
    return (int)peer.uid;
}
