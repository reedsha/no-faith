/*
 * tty_bridge.c - Bidirectional UART (/dev/ttyS2 <-> Drone :10005/:10001) bridge
 * with local loopback (127.0.0.1) + optional LAN/DHCP telemetry teeing.
 */
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

static int open_uart(const char *dev) {
    int fd = open(dev, O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (fd < 0) return -1;
    struct termios tio;
    if (tcgetattr(fd, &tio) < 0) {
        close(fd);
        return -1;
    }
    cfmakeraw(&tio);
    cfsetispeed(&tio, B57600);
    cfsetospeed(&tio, B57600);
    tio.c_cflag = (tio.c_cflag & ~CSIZE) | CS8 | CLOCAL | CREAD;
    tio.c_cflag &= ~(PARENB | CSTOPB | CRTSCTS);
    tio.c_cc[VMIN] = 1;
    tio.c_cc[VTIME] = 0;
    if (tcsetattr(fd, TCSANOW, &tio) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

static int bind_udp(const char *ip, unsigned short port) {
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) return -1;
    int one = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port);
    if (ip && ip[0]) {
        inet_aton(ip, &addr.sin_addr);
        if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) == 0) return fd;
    }
    addr.sin_addr.s_addr = INADDR_ANY;
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

static void init_sockaddr(struct sockaddr_in *out, const char *ip, unsigned short port) {
    memset(out, 0, sizeof(*out));
    out->sin_family = AF_INET;
    out->sin_port = htons(port);
    inet_aton(ip, &out->sin_addr);
}

static void refresh_lease_ip(char *lease_ip, size_t cap) {
    FILE *fp = fopen("/tmp/dnsmasq.leases", "r");
    lease_ip[0] = '\0';
    if (!fp) return;
    char line[256];
    /* Pick the last non-empty lease IP if dnsmasq is active. */
    while (fgets(line, sizeof(line), fp)) {
        char ts[32], mac[32], ip[64];
        if (sscanf(line, "%31s %31s %63s", ts, mac, ip) == 3) {
            snprintf(lease_ip, cap, "%s", ip);
        }
    }
    fclose(fp);
}

static void send_tee(
    int tfd,
    const unsigned char *buf,
    int len,
    unsigned short port,
    const char *static_tee_ip,
    const char *lease_ip
) {
    if (tfd < 0 || len <= 0) return;
    struct sockaddr_in dst;
    init_sockaddr(&dst, "127.0.0.1", port);
    sendto(tfd, buf, len, 0, (struct sockaddr *)&dst, sizeof(dst));

    if (static_tee_ip && static_tee_ip[0] && strcmp(static_tee_ip, "127.0.0.1") != 0) {
        init_sockaddr(&dst, static_tee_ip, port);
        sendto(tfd, buf, len, 0, (struct sockaddr *)&dst, sizeof(dst));
    }
    if (lease_ip && lease_ip[0] &&
        strcmp(lease_ip, "127.0.0.1") != 0 &&
        (!static_tee_ip || strcmp(lease_ip, static_tee_ip) != 0)) {
        init_sockaddr(&dst, lease_ip, port);
        sendto(tfd, buf, len, 0, (struct sockaddr *)&dst, sizeof(dst));
    }
}

int main(int argc, char **argv) {
    const char *drone_ip = argc > 1 ? argv[1] : "172.50.10.1";
    const char *tee_ip = (argc > 2 && argv[2][0] && strcmp(argv[2], "-") != 0) ? argv[2] : "";

    int ufd = open_uart("/dev/ttyS2");
    if (ufd < 0) {
        perror("open /dev/ttyS2");
        return 1;
    }

    int sfd = bind_udp("172.50.10.254", 10005);
    if (sfd < 0) {
        perror("bind 10005");
        return 1;
    }
    int rfd = bind_udp("172.50.10.254", 10001);
    if (rfd < 0) {
        perror("bind 10001");
        return 1;
    }
    int ifd = bind_udp(NULL, 14552);
    int tfd = socket(AF_INET, SOCK_DGRAM, 0);

    struct sockaddr_in drone_addr;
    init_sockaddr(&drone_addr, drone_ip, 10005);

    unsigned char sbuf[1024];
    int slen = 0;
    char lease_ip[64] = "";
    time_t last_lease_check = 0;

    for (;;) {
        time_t now = time(NULL);
        if (now - last_lease_check >= 2) {
            refresh_lease_ip(lease_ip, sizeof(lease_ip));
            last_lease_check = now;
        }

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

        struct timeval tv = {0, 20000};
        int rc = select(maxfd + 1, &rfds, NULL, NULL, &tv);
        if (rc < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (rc == 0 && slen > 0) {
            sendto(sfd, sbuf, slen, 0, (struct sockaddr *)&drone_addr, sizeof(drone_addr));
            send_tee(tfd, sbuf, slen, 14551, tee_ip, lease_ip);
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
                        send_tee(tfd, sbuf, skip, 14551, tee_ip, lease_ip);
                        memmove(sbuf, sbuf + skip, slen - skip);
                        slen -= skip;
                        continue;
                    }
                    sendto(sfd, sbuf, pkt_len, 0, (struct sockaddr *)&drone_addr, sizeof(drone_addr));
                    send_tee(tfd, sbuf, pkt_len, 14551, tee_ip, lease_ip);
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
                send_tee(tfd, rbuf, n, 14550, tee_ip, lease_ip);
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
