// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// send-line SOCKET LINE: write one line to a Unix socket. For AppRun's --record (#49), which must
// not start Python: the user is waiting to speak. Exit status 1 when nobody listens there.
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>

int main(int argc, char **argv)
{
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    struct timeval limit = {.tv_sec = 2};
    char line[64];
    int length, sock;

    if (argc != 3 || strlen(argv[1]) >= sizeof address.sun_path)
        return 2;
    strcpy(address.sun_path, argv[1]);
    length = snprintf(line, sizeof line, "%s\n", argv[2]);
    if (length < 0 || length >= (int)sizeof line)
        return 2;
    sock = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (sock < 0 || setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &limit, sizeof limit)
        || connect(sock, (struct sockaddr *)&address, sizeof address)
        || send(sock, line, length, MSG_NOSIGNAL) != length)
        return 1;
    return 0;
}
