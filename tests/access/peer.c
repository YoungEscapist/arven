/* Credential check shared by both endpoints in the test guest. */
#define _GNU_SOURCE
#include <sys/socket.h>

int nx_peer_uid(int fd) {
    struct ucred peer = {0};
    socklen_t size = sizeof(peer);
    if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &size) ||
        size != sizeof(peer) || peer.pid <= 0 || peer.uid > 65534)
        return -1;
    return (int)peer.uid;
}
