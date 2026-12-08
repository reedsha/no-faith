#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <termios.h>
#include <unistd.h>

static int open_uart(const char *dev) {
    int fd = open(dev, O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (fd < 0) return -1;
    struct termios tio;
    if (tcgetattr(fd, &tio) < 0) { close(fd); return -1; }
    cfmakeraw(&tio);
    cfsetispeed(&tio, B57600);
    cfsetospeed(&tio, B57600);
    tio.c_cflag = (tio.c_cflag & ~CSIZE) | CS8 | CLOCAL | CREAD;
    tio.c_cflag &= ~(PARENB | CSTOPB | CRTSCTS);
    tio.c_cc[VMIN] = 1;
    tio.c_cc[VTIME] = 0;
    if (tcsetattr(fd, TCSANOW, &tio) < 0) { close(fd); return -1; }
    return fd;
}

int main(int argc, char **argv) {
    const char *drone_ip = argc > 1 ? argv[1] : "172.50.10.1";
    const char *tee_ip = argc > 2 ? argv[2] : "192.168.1.172";

    int ufd = open_uart("/dev/ttyS2");
    if (ufd < 0) { perror("open /dev/ttyS2"); return 1; }

    int sfd = socket(AF_INET, SOCK_DGRAM, 0);
    if (sfd < 0) { perror("socket"); return 1; }
    int one = 1;
    setsockopt(sfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));

    struct sockaddr_in local_addr;
    memset(&local_addr, 0, sizeof(local_addr));
    local_addr.sin_family = AF_INET;
    local_addr.sin_port = htons(10005);
    inet_aton("172.50.10.254", &local_addr.sin_addr);
    if (bind(sfd, (struct sockaddr *)&local_addr, sizeof(local_addr)) < 0) {
        local_addr.sin_addr.s_addr = INADDR_ANY;
        if (bind(sfd, (struct sockaddr *)&local_addr, sizeof(local_addr)) < 0) {
            perror("bind 10005");
            return 1;
        }
    }

    int rfd = socket(AF_INET, SOCK_DGRAM, 0);
    if (rfd < 0) { perror("socket 10001"); return 1; }
    setsockopt(rfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in rx_addr;
    memset(&rx_addr, 0, sizeof(rx_addr));
    rx_addr.sin_family = AF_INET;
    rx_addr.sin_port = htons(10001);
    inet_aton("172.50.10.254", &rx_addr.sin_addr);
    if (bind(rfd, (struct sockaddr *)&rx_addr, sizeof(rx_addr)) < 0) {
        rx_addr.sin_addr.s_addr = INADDR_ANY;
        if (bind(rfd, (struct sockaddr *)&rx_addr, sizeof(rx_addr)) < 0) {
            perror("bind 10001");
            return 1;
        }
    }

    struct sockaddr_in drone_addr, tee_rx, tee_tx;
    memset(&drone_addr, 0, sizeof(drone_addr));
    drone_addr.sin_family = AF_INET;
    drone_addr.sin_port = htons(10005);
    inet_aton(drone_ip, &drone_addr.sin_addr);

    memset(&tee_rx, 0, sizeof(tee_rx));
    tee_rx.sin_family = AF_INET;
    tee_rx.sin_port = htons(14550);
    inet_aton(tee_ip, &tee_rx.sin_addr);

    memset(&tee_tx, 0, sizeof(tee_tx));
    tee_tx.sin_family = AF_INET;
    tee_tx.sin_port = htons(14551);
    inet_aton(tee_ip, &tee_tx.sin_addr);

    int ifd = socket(AF_INET, SOCK_DGRAM, 0);
    if (ifd >= 0) {
        setsockopt(ifd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
        struct sockaddr_in inj_addr;
        memset(&inj_addr, 0, sizeof(inj_addr));
        inj_addr.sin_family = AF_INET;
        inj_addr.sin_port = htons(14552);
        inj_addr.sin_addr.s_addr = INADDR_ANY;
        if (bind(ifd, (struct sockaddr *)&inj_addr, sizeof(inj_addr)) < 0) {
            close(ifd);
            ifd = -1;
        }
    }

    int tfd = socket(AF_INET, SOCK_DGRAM, 0);

    unsigned char sbuf[1024];
    int slen = 0;

    for (;;) {
        fd_set rfds;
        FD_ZERO(&rfds);
        FD_SET(ufd, &rfds);
        FD_SET(sfd, &rfds);
        FD_SET(rfd, &rfds);
        if (ifd >= 0) FD_SET(ifd, &rfds);
        int maxfd = ufd;
        if (sfd > maxfd) maxfd = sfd;
        if (rfd > maxfd) maxfd = rfd;
        if (ifd > maxfd) maxfd = ifd;
        maxfd += 1;
        struct timeval tv = {0, 20000};
        int rc = select(maxfd, &rfds, NULL, NULL, &tv);
        if (rc < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (rc == 0 && slen > 0) {
            sendto(sfd, sbuf, slen, 0, (struct sockaddr *)&drone_addr, sizeof(drone_addr));
            if (tfd >= 0) sendto(tfd, sbuf, slen, 0, (struct sockaddr *)&tee_tx, sizeof(tee_tx));
            slen = 0;
        }
        if (FD_ISSET(ufd, &rfds)) {
            unsigned char tmp[256];
            int n = read(ufd, tmp, sizeof(tmp));
            if (n > 0) {
                if (slen + n > (int)sizeof(sbuf)) slen = 0;
                memcpy(sbuf + slen, tmp, n);
                slen += n;
                while (slen >= 2) {
                    int pkt_len = 0;
                    if (sbuf[0] == 0xfe) {
                        int need = 8 + sbuf[1];
                        if (slen >= need) pkt_len = need;
                        else break;
                    } else if (sbuf[0] == 0xae && sbuf[1] == 0x19) {
                        if (slen >= 30) pkt_len = 30;
                        else break;
                    } else {
                        int skip = 1;
                        while (skip < slen && sbuf[skip] != 0xfe && sbuf[skip] != 0xae) skip++;
                        sendto(sfd, sbuf, skip, 0, (struct sockaddr *)&drone_addr, sizeof(drone_addr));
                        if (tfd >= 0) sendto(tfd, sbuf, skip, 0, (struct sockaddr *)&tee_tx, sizeof(tee_tx));
                        memmove(sbuf, sbuf + skip, slen - skip);
                        slen -= skip;
                        continue;
                    }
                    sendto(sfd, sbuf, pkt_len, 0, (struct sockaddr *)&drone_addr, sizeof(drone_addr));
                    if (tfd >= 0) sendto(tfd, sbuf, pkt_len, 0, (struct sockaddr *)&tee_tx, sizeof(tee_tx));
                    memmove(sbuf, sbuf + pkt_len, slen - pkt_len);
                    slen -= pkt_len;
                }
            }
        }
        int rx_fds[2] = {sfd, rfd};
        for (int idx = 0; idx < 2; idx++) {
            int cur_fd = rx_fds[idx];
            if (!FD_ISSET(cur_fd, &rfds)) continue;
            unsigned char rbuf[1024];
            struct sockaddr_in from;
            socklen_t flen = sizeof(from);
            int n = recvfrom(cur_fd, rbuf, sizeof(rbuf), 0, (struct sockaddr *)&from, &flen);
            if (n > 0) {
                ssize_t w = write(ufd, rbuf, n);
                (void)w;
                if (tfd >= 0) sendto(tfd, rbuf, n, 0, (struct sockaddr *)&tee_rx, sizeof(tee_rx));
            }
        }
        if (ifd >= 0 && FD_ISSET(ifd, &rfds)) {
            unsigned char ibuf[1024];
            struct sockaddr_in from;
            socklen_t flen = sizeof(from);
            int n = recvfrom(ifd, ibuf, sizeof(ibuf), 0, (struct sockaddr *)&from, &flen);
            if (n > 0) {
                sendto(sfd, ibuf, n, 0, (struct sockaddr *)&drone_addr, sizeof(drone_addr));
            }
        }
    }
    return 0;
}
