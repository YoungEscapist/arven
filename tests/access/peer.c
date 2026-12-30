/* Credential check shared by both endpoints in the test guest. */
#define _GNU_SOURCE
#include <sys/socket.h>
#ifdef NX_TEST_ACTION
#include <poll.h>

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
