/*
 * usb_tunnel.c - Single-cable USB multiplexer (FMUX v1) for the C-Fly Faith Mini
 * Remote Controller (Allwinner V3s).
 *
 * Carries faith_httpd HTTP + WebSocket traffic over:
 *   - Android Open Accessory (AOA) bulk endpoints on USB port 1-1.1
 *   - iPhone usbmuxd TCP relay on /var/run/usbmuxd -> device port 23456
 *   - Optional --tcp-peer HOST:PORT for automated host-side testing
 *
 * Explicitly ignores the internal Wi-Fi radio (1-1.2, 0bda:b812), USB hub
 * (1a40:0101), and RTL8153 Ethernet dongle (0bda:8153) so existing dev and
 * drone radio links stay untouched.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/usbdevice_fs.h>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

/* ---------------- FMUX v1 Protocol Constants ---------------- */

#define FMUX_MAGIC_0      0x46 /* 'F' */
#define FMUX_MAGIC_1      0x4D /* 'M' */
#define FMUX_HDR_LEN      8
#define FMUX_MAX_PAYLOAD  16000
#define FMUX_MAX_FRAME    (FMUX_HDR_LEN + FMUX_MAX_PAYLOAD)

#define FMUX_TYPE_OPEN    1
#define FMUX_TYPE_DATA    2
#define FMUX_TYPE_CLOSE   3
#define FMUX_TYPE_PING    4
#define FMUX_TYPE_PONG    5

#define MAX_STREAMS       32

/* Android Open Accessory (AOA) constants */
#define AOA_VID           0x18d1
#define AOA_PID_ACCESSORY 0x2d00
#define AOA_PID_ADB       0x2d01

#define AOA_GET_PROTOCOL    51
#define AOA_SEND_STRING     52
#define AOA_START_ACCESSORY 53

#define AOA_STR_MANUFACTURER "NoFaith"
#define AOA_STR_MODEL        "FaithMini"
#define AOA_STR_DESCRIPTION  "Faith Mini Off-LAN Remote"
#define AOA_STR_VERSION      "1.0"
#define AOA_STR_URI          "https://github.com/reedsha/no-faith"
#define AOA_STR_SERIAL       "FAITH-V3S-01"

/* ---------------- Global Config ---------------- */

typedef struct {
    char target_host[128];
    int target_port;
    char usb_port[64];
    char usbmux_sock[256];
    int ios_port;
    char tcp_peer_host[128];
    int tcp_peer_port;
} Config;

static Config g_cfg = {
    .target_host = "127.0.0.1",
    .target_port = 8080,
    .usb_port = "1-1.1",
    .usbmux_sock = "/var/run/usbmuxd",
    .ios_port = 23456,
    .tcp_peer_host = "",
    .tcp_peer_port = 0,
};

static volatile int g_running = 1;

static void handle_sig(int sig) {
    (void)sig;
    g_running = 0;
}

static double mono_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static int parse_host_port(const char *arg, char *host, size_t hcap, int *port) {
    const char *colon = strrchr(arg, ':');
    if (!colon || colon == arg || !colon[1]) return -1;
    size_t hlen = (size_t)(colon - arg);
    if (hlen >= hcap) return -1;
    memcpy(host, arg, hlen);
    host[hlen] = '\0';
    int p = atoi(colon + 1);
    if (p <= 0 || p > 65535) return -1;
    *port = p;
    return 0;
}

static void log_msg(const char *tag, const char *msg) {
    fprintf(stderr, "[usb_tunnel:%s] %s\n", tag, msg);
    fflush(stderr);
}

/* ---------------- Transport Abstraction ---------------- */

typedef struct Transport {
    void *ctx;
    /* Return >0 bytes read, 0 on temporary timeout (retry), -1 on EOF/error. */
    ssize_t (*read_fn)(void *ctx, uint8_t *buf, size_t cap);
    /* Return 0 on full write, -1 on error. */
    int (*write_fn)(void *ctx, const uint8_t *buf, size_t len);
    void (*close_fn)(void *ctx);
} Transport;

/* --- Generic stream socket transport (usbmuxd / --tcp-peer) --- */

typedef struct {
    int fd;
} FdTransportCtx;

static ssize_t fd_read_fn(void *ctx, uint8_t *buf, size_t cap) {
    FdTransportCtx *c = (FdTransportCtx *)ctx;
    struct pollfd pfd = { .fd = c->fd, .events = POLLIN };
    int rc = poll(&pfd, 1, 500);
    if (rc == 0) return 0; /* timeout */
    if (rc < 0) return (errno == EINTR) ? 0 : -1;
    if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) {
        if (!(pfd.revents & POLLIN)) return -1;
    }
    ssize_t n = recv(c->fd, buf, cap, 0);
    if (n == 0) return -1;
    if (n < 0) return (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) ? 0 : -1;
    return n;
}

static int fd_write_fn(void *ctx, const uint8_t *buf, size_t len) {
    FdTransportCtx *c = (FdTransportCtx *)ctx;
    size_t sent = 0;
    while (sent < len && g_running) {
        ssize_t n = send(c->fd, buf + sent, len - sent, MSG_NOSIGNAL);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (n == 0) return -1;
        sent += (size_t)n;
    }
    return sent == len ? 0 : -1;
}

static void fd_close_fn(void *ctx) {
    FdTransportCtx *c = (FdTransportCtx *)ctx;
    if (c->fd >= 0) {
        shutdown(c->fd, SHUT_RDWR);
        close(c->fd);
        c->fd = -1;
    }
}

/* --- Linux usbdevfs bulk transport (Android AOA) --- */

typedef struct {
    int fd;
    int iface;
    unsigned int ep_in;
    unsigned int ep_out;
} UsbTransportCtx;

static ssize_t usb_read_fn(void *ctx, uint8_t *buf, size_t cap) {
    UsbTransportCtx *c = (UsbTransportCtx *)ctx;
    if (cap > 16384) cap = 16384;
    struct usbdevfs_bulktransfer bt;
    memset(&bt, 0, sizeof(bt));
    bt.ep = c->ep_in;
    bt.len = (unsigned int)cap;
    bt.timeout = 500;
    bt.data = buf;
    int n = ioctl(c->fd, USBDEVFS_BULK, &bt);
    if (n >= 0) return (ssize_t)n;
    if (errno == ETIMEDOUT || errno == EINTR || errno == EAGAIN) return 0;
    return -1;
}

static int usb_write_fn(void *ctx, const uint8_t *buf, size_t len) {
    UsbTransportCtx *c = (UsbTransportCtx *)ctx;
    size_t sent = 0;
    while (sent < len && g_running) {
        size_t chunk = len - sent;
        if (chunk > 16384) chunk = 16384;
        struct usbdevfs_bulktransfer bt;
        memset(&bt, 0, sizeof(bt));
        bt.ep = c->ep_out;
        bt.len = (unsigned int)chunk;
        bt.timeout = 2000;
        bt.data = (void *)(buf + sent);
        int n = ioctl(c->fd, USBDEVFS_BULK, &bt);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        sent += (size_t)n;
    }
    return sent == len ? 0 : -1;
}

static void usb_close_fn(void *ctx) {
    UsbTransportCtx *c = (UsbTransportCtx *)ctx;
    if (c->fd >= 0) {
        ioctl(c->fd, USBDEVFS_RELEASEINTERFACE, &c->iface);
        close(c->fd);
        c->fd = -1;
    }
}

/* ---------------- Target TCP Connection Helper ---------------- */

static int connect_target_tcp(const char *host, int port) {
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((uint16_t)port);
    if (inet_pton(AF_INET, host, &addr.sin_addr) != 1) {
        struct hostent *he = gethostbyname(host);
        if (!he || !he->h_addr_list[0]) return -1;
        memcpy(&addr.sin_addr, he->h_addr_list[0], sizeof(addr.sin_addr));
    }
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    int one = 1;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

/* ---------------- FMUX v1 Session Engine ---------------- */

typedef struct {
    int active;
    uint16_t stream_id;
    int sock_fd;
} FmuxStream;

typedef struct {
    Transport *tr;
    pthread_mutex_t tx_lock;
    pthread_mutex_t streams_lock;
    pthread_cond_t readers_done_cond;
    FmuxStream streams[MAX_STREAMS];
    int active_readers;
    volatile int alive;
    double last_rx;
    double last_ping;
    const char *label;
} FmuxSession;

typedef struct {
    FmuxSession *sess;
    uint16_t stream_id;
    int sock_fd;
} StreamReaderArg;

static int fmux_send_frame(FmuxSession *s, uint8_t type, uint16_t stream_id,
                           const uint8_t *payload, uint16_t len) {
    if (!s->alive || len > FMUX_MAX_PAYLOAD) return -1;
    uint8_t frame[FMUX_MAX_FRAME];
    frame[0] = FMUX_MAGIC_0;
    frame[1] = FMUX_MAGIC_1;
    frame[2] = type;
    frame[3] = 0;
    frame[4] = (uint8_t)((stream_id >> 8) & 0xff);
    frame[5] = (uint8_t)(stream_id & 0xff);
    frame[6] = (uint8_t)((len >> 8) & 0xff);
    frame[7] = (uint8_t)(len & 0xff);
    if (len > 0 && payload) {
        memcpy(frame + FMUX_HDR_LEN, payload, len);
    }
    pthread_mutex_lock(&s->tx_lock);
    int rc = s->tr->write_fn(s->tr->ctx, frame, (size_t)(FMUX_HDR_LEN + len));
    pthread_mutex_unlock(&s->tx_lock);
    if (rc < 0) s->alive = 0;
    return rc;
}

static void fmux_close_stream(FmuxSession *s, uint16_t stream_id, int send_close) {
    int fd_to_shut = -1;
    pthread_mutex_lock(&s->streams_lock);
    for (int i = 0; i < MAX_STREAMS; i++) {
        if (s->streams[i].active && s->streams[i].stream_id == stream_id) {
            fd_to_shut = s->streams[i].sock_fd;
            s->streams[i].active = 0;
            s->streams[i].sock_fd = -1;
            break;
        }
    }
    pthread_mutex_unlock(&s->streams_lock);

    if (fd_to_shut >= 0) {
        shutdown(fd_to_shut, SHUT_RDWR);
    }
    if (send_close && s->alive) {
        fmux_send_frame(s, FMUX_TYPE_CLOSE, stream_id, NULL, 0);
    }
}

static void *stream_reader_thread(void *arg) {
    StreamReaderArg *a = (StreamReaderArg *)arg;
    FmuxSession *s = a->sess;
    uint16_t sid = a->stream_id;
    int sock_fd = a->sock_fd;
    free(a);

    uint8_t buf[FMUX_MAX_PAYLOAD];
    while (s->alive && g_running) {
        ssize_t n = recv(sock_fd, buf, sizeof(buf), 0);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) continue;
            break;
        }
        if (fmux_send_frame(s, FMUX_TYPE_DATA, sid, buf, (uint16_t)n) < 0) {
            break;
        }
    }

    int still_active = 0;
    pthread_mutex_lock(&s->streams_lock);
    for (int i = 0; i < MAX_STREAMS; i++) {
        if (s->streams[i].active && s->streams[i].stream_id == sid) {
            s->streams[i].active = 0;
            s->streams[i].sock_fd = -1;
            still_active = 1;
            break;
        }
    }
    pthread_mutex_unlock(&s->streams_lock);

    close(sock_fd);
    if (still_active && s->alive) {
        fmux_send_frame(s, FMUX_TYPE_CLOSE, sid, NULL, 0);
    }

    pthread_mutex_lock(&s->streams_lock);
    s->active_readers--;
    if (s->active_readers == 0) {
        pthread_cond_signal(&s->readers_done_cond);
    }
    pthread_mutex_unlock(&s->streams_lock);
    return NULL;
}

static void fmux_handle_open(FmuxSession *s, uint16_t stream_id) {
    /* Close duplicate if reused. */
    fmux_close_stream(s, stream_id, 0);

    int sock_fd = connect_target_tcp(g_cfg.target_host, g_cfg.target_port);
    if (sock_fd < 0) {
        fmux_send_frame(s, FMUX_TYPE_CLOSE, stream_id, NULL, 0);
        return;
    }

    int slot = -1;
    pthread_mutex_lock(&s->streams_lock);
    for (int i = 0; i < MAX_STREAMS; i++) {
        if (!s->streams[i].active) {
            slot = i;
            s->streams[i].active = 1;
            s->streams[i].stream_id = stream_id;
            s->streams[i].sock_fd = sock_fd;
            s->active_readers++;
            break;
        }
    }
    pthread_mutex_unlock(&s->streams_lock);

    if (slot < 0) {
        close(sock_fd);
        fmux_send_frame(s, FMUX_TYPE_CLOSE, stream_id, NULL, 0);
        return;
    }

    StreamReaderArg *a = malloc(sizeof(StreamReaderArg));
    if (!a) {
        pthread_mutex_lock(&s->streams_lock);
        s->streams[slot].active = 0;
        s->streams[slot].sock_fd = -1;
        s->active_readers--;
        if (s->active_readers == 0) pthread_cond_signal(&s->readers_done_cond);
        pthread_mutex_unlock(&s->streams_lock);
        close(sock_fd);
        fmux_send_frame(s, FMUX_TYPE_CLOSE, stream_id, NULL, 0);
        return;
    }
    a->sess = s;
    a->stream_id = stream_id;
    a->sock_fd = sock_fd;

    pthread_t th;
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    pthread_attr_setstacksize(&attr, 128 * 1024);
    if (pthread_create(&th, &attr, stream_reader_thread, a) != 0) {
        pthread_attr_destroy(&attr);
        free(a);
        pthread_mutex_lock(&s->streams_lock);
        s->streams[slot].active = 0;
        s->streams[slot].sock_fd = -1;
        s->active_readers--;
        if (s->active_readers == 0) pthread_cond_signal(&s->readers_done_cond);
        pthread_mutex_unlock(&s->streams_lock);
        close(sock_fd);
        fmux_send_frame(s, FMUX_TYPE_CLOSE, stream_id, NULL, 0);
        return;
    }
    pthread_attr_destroy(&attr);
}

static void fmux_handle_data(FmuxSession *s, uint16_t stream_id,
                             const uint8_t *payload, uint16_t len) {
    int sock_fd = -1;
    pthread_mutex_lock(&s->streams_lock);
    for (int i = 0; i < MAX_STREAMS; i++) {
        if (s->streams[i].active && s->streams[i].stream_id == stream_id) {
            sock_fd = s->streams[i].sock_fd;
            break;
        }
    }
    pthread_mutex_unlock(&s->streams_lock);

    if (sock_fd < 0) return;

    size_t sent = 0;
    while (sent < len && s->alive && g_running) {
        ssize_t n = send(sock_fd, payload + sent, len - sent, MSG_NOSIGNAL);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) continue;
            fmux_close_stream(s, stream_id, 1);
            return;
        }
        sent += (size_t)n;
    }
}

static void run_fmux_session(Transport *tr, const char *label) {
    FmuxSession s;
    memset(&s, 0, sizeof(s));
    s.tr = tr;
    s.alive = 1;
    s.label = label;
    s.last_rx = mono_sec();
    s.last_ping = mono_sec();
    pthread_mutex_init(&s.tx_lock, NULL);
    pthread_mutex_init(&s.streams_lock, NULL);
    pthread_cond_init(&s.readers_done_cond, NULL);

    log_msg(label, "FMUX session started");

    uint8_t rxbuf[32768];
    size_t rxlen = 0;

    while (s.alive && g_running) {
        /* Try to parse complete frames already in rxbuf. */
        while (rxlen >= FMUX_HDR_LEN) {
            if (rxbuf[0] != FMUX_MAGIC_0 || rxbuf[1] != FMUX_MAGIC_1) {
                /* Re-sync on magic bytes. */
                size_t drop = 1;
                while (drop < rxlen && rxbuf[drop] != FMUX_MAGIC_0) drop++;
                memmove(rxbuf, rxbuf + drop, rxlen - drop);
                rxlen -= drop;
                continue;
            }
            uint8_t type = rxbuf[2];
            uint16_t sid = (uint16_t)(((uint16_t)rxbuf[4] << 8) | rxbuf[5]);
            uint16_t plen = (uint16_t)(((uint16_t)rxbuf[6] << 8) | rxbuf[7]);
            if (plen > FMUX_MAX_PAYLOAD) {
                /* Invalid length: advance past magic to resync. */
                memmove(rxbuf, rxbuf + 2, rxlen - 2);
                rxlen -= 2;
                continue;
            }
            size_t total = FMUX_HDR_LEN + (size_t)plen;
            if (rxlen < total) break;

            const uint8_t *payload = rxbuf + FMUX_HDR_LEN;
            s.last_rx = mono_sec();
            switch (type) {
                case FMUX_TYPE_OPEN:
                    if (sid > 0) fmux_handle_open(&s, sid);
                    break;
                case FMUX_TYPE_DATA:
                    if (sid > 0 && plen > 0) fmux_handle_data(&s, sid, payload, plen);
                    break;
                case FMUX_TYPE_CLOSE:
                    if (sid > 0) fmux_close_stream(&s, sid, 0);
                    break;
                case FMUX_TYPE_PING:
                    fmux_send_frame(&s, FMUX_TYPE_PONG, 0, payload, plen);
                    break;
                case FMUX_TYPE_PONG:
                    break;
                default:
                    break;
            }
            memmove(rxbuf, rxbuf + total, rxlen - total);
            rxlen -= total;
        }

        if (!s.alive || !g_running) break;

        size_t space = sizeof(rxbuf) - rxlen;
        if (space == 0) {
            rxlen = 0;
            space = sizeof(rxbuf);
        }
        if (space > 16384) space = 16384;

        ssize_t n = tr->read_fn(tr->ctx, rxbuf + rxlen, space);
        if (n < 0) {
            s.alive = 0;
            break;
        }
        if (n > 0) {
            rxlen += (size_t)n;
            s.last_rx = mono_sec();
        } else {
            double now = mono_sec();
            if (now - s.last_ping >= 3.0) {
                s.last_ping = now;
                if (fmux_send_frame(&s, FMUX_TYPE_PING, 0, NULL, 0) < 0) {
                    break;
                }
            }
        }
    }

    s.alive = 0;

    /* Shut down every active stream socket so reader threads exit cleanly. */
    pthread_mutex_lock(&s.streams_lock);
    for (int i = 0; i < MAX_STREAMS; i++) {
        if (s.streams[i].active) {
            int fd = s.streams[i].sock_fd;
            s.streams[i].active = 0;
            s.streams[i].sock_fd = -1;
            if (fd >= 0) shutdown(fd, SHUT_RDWR);
        }
    }
    while (s.active_readers > 0) {
        pthread_cond_wait(&s.readers_done_cond, &s.streams_lock);
    }
    pthread_mutex_unlock(&s.streams_lock);

    tr->close_fn(tr->ctx);
    pthread_cond_destroy(&s.readers_done_cond);
    pthread_mutex_destroy(&s.streams_lock);
    pthread_mutex_destroy(&s.tx_lock);

    log_msg(label, "FMUX session ended");
}

/* ---------------- Sysfs & Android AOA Helpers ---------------- */

static int read_sysfs_str(const char *path, char *out, size_t cap) {
    FILE *fp = fopen(path, "r");
    if (!fp) return -1;
    if (!fgets(out, (int)cap, fp)) {
        fclose(fp);
        return -1;
    }
    fclose(fp);
    size_t l = strlen(out);
    while (l > 0 && (out[l - 1] == '\n' || out[l - 1] == '\r' || out[l - 1] == ' ')) {
        out[--l] = '\0';
    }
    return 0;
}

static int read_sysfs_hex(const char *path, unsigned int *val) {
    char buf[64];
    if (read_sysfs_str(path, buf, sizeof(buf)) < 0) return -1;
    return sscanf(buf, "%x", val) == 1 ? 0 : -1;
}

static int read_sysfs_dec(const char *path, unsigned int *val) {
    char buf[64];
    if (read_sysfs_str(path, buf, sizeof(buf)) < 0) return -1;
    return sscanf(buf, "%u", val) == 1 ? 0 : -1;
}

static int is_allowed_usb_port(const char *name) {
    if (!g_cfg.usb_port[0] || strcmp(g_cfg.usb_port, "none") == 0) return 0;
    if (strchr(name, ':') != NULL) return 0; /* skip interface entries */
    size_t plen = strlen(g_cfg.usb_port);
    if (strcmp(name, g_cfg.usb_port) == 0) return 1;
    if (strncmp(name, g_cfg.usb_port, plen) == 0 && name[plen] == '.') return 1;
    return 0;
}

static int find_aoa_endpoints(const char *dev_name, int *out_iface,
                              unsigned int *out_ep_in, unsigned int *out_ep_out) {
    char path[512];
    snprintf(path, sizeof(path), "/sys/bus/usb/devices/%s/descriptors", dev_name);
    int fd = open(path, O_RDONLY);
    if (fd < 0) return -1;
    uint8_t desc[4096];
    ssize_t n = read(fd, desc, sizeof(desc));
    close(fd);
    if (n <= 0) return -1;

    int cur_iface = -1;
    int match_iface = 0;
    unsigned int ep_in = 0, ep_out = 0;
    ssize_t i = 0;
    while (i + 2 <= n) {
        uint8_t len = desc[i];
        uint8_t dtype = desc[i + 1];
        if (len < 2 || i + len > n) break;
        if (dtype == 0x04 && len >= 9) {
            /* Interface descriptor */
            if (match_iface && ep_in && ep_out) break;
            cur_iface = desc[i + 2];
            uint8_t cls = desc[i + 5];
            uint8_t sub = desc[i + 6];
            match_iface = (cls == 0xFF && sub == 0xFF);
            ep_in = 0;
            ep_out = 0;
        } else if (dtype == 0x05 && len >= 7 && match_iface) {
            /* Endpoint descriptor */
            uint8_t ep_addr = desc[i + 2];
            uint8_t attr = desc[i + 3];
            if ((attr & 0x03) == 0x02) { /* bulk */
                if (ep_addr & 0x80) ep_in = ep_addr;
                else ep_out = ep_addr;
            }
        }
        i += len;
    }

    if (match_iface && cur_iface >= 0 && ep_in && ep_out) {
        *out_iface = cur_iface;
        *out_ep_in = ep_in;
        *out_ep_out = ep_out;
        return 0;
    }
    return -1;
}

static int aoa_ctrl_send_string(int fd, uint16_t index, const char *str) {
    struct usbdevfs_ctrltransfer ct;
    memset(&ct, 0, sizeof(ct));
    ct.bRequestType = 0x40;
    ct.bRequest = AOA_SEND_STRING;
    ct.wValue = 0;
    ct.wIndex = index;
    ct.wLength = (uint16_t)(strlen(str) + 1);
    ct.timeout = 1000;
    ct.data = (void *)str;
    return ioctl(fd, USBDEVFS_CONTROL, &ct);
}

static int try_switch_android_aoa(unsigned int busnum, unsigned int devnum) {
    char devpath[128];
    snprintf(devpath, sizeof(devpath), "/dev/bus/usb/%03u/%03u", busnum, devnum);
    int fd = open(devpath, O_RDWR);
    if (fd < 0) return -1;

    uint16_t proto = 0;
    struct usbdevfs_ctrltransfer ct;
    memset(&ct, 0, sizeof(ct));
    ct.bRequestType = 0xC0;
    ct.bRequest = AOA_GET_PROTOCOL;
    ct.wValue = 0;
    ct.wIndex = 0;
    ct.wLength = 2;
    ct.timeout = 1000;
    ct.data = &proto;

    int rc = ioctl(fd, USBDEVFS_CONTROL, &ct);
    if (rc < 2 || proto < 1) {
        close(fd);
        return -1;
    }

    if (aoa_ctrl_send_string(fd, 0, AOA_STR_MANUFACTURER) < 0 ||
        aoa_ctrl_send_string(fd, 1, AOA_STR_MODEL) < 0 ||
        aoa_ctrl_send_string(fd, 2, AOA_STR_DESCRIPTION) < 0 ||
        aoa_ctrl_send_string(fd, 3, AOA_STR_VERSION) < 0 ||
        aoa_ctrl_send_string(fd, 4, AOA_STR_URI) < 0 ||
        aoa_ctrl_send_string(fd, 5, AOA_STR_SERIAL) < 0) {
        close(fd);
        return -1;
    }

    memset(&ct, 0, sizeof(ct));
    ct.bRequestType = 0x40;
    ct.bRequest = AOA_START_ACCESSORY;
    ct.wValue = 0;
    ct.wIndex = 0;
    ct.wLength = 0;
    ct.timeout = 1000;
    ct.data = NULL;
    rc = ioctl(fd, USBDEVFS_CONTROL, &ct);
    close(fd);
    return rc >= 0 ? 0 : -1;
}

static void *aoa_thread_fn(void *arg) {
    (void)arg;
    unsigned int last_probed_bus = 0, last_probed_dev = 0;

    while (g_running) {
        DIR *dir = opendir("/sys/bus/usb/devices");
        if (!dir) {
            sleep(2);
            continue;
        }
        int found_any = 0;
        struct dirent *de;
        while ((de = readdir(dir)) != NULL && g_running) {
            if (!is_allowed_usb_port(de->d_name)) continue;
            found_any = 1;

            char path[512];
            unsigned int vid = 0, pid = 0, busnum = 0, devnum = 0;
            snprintf(path, sizeof(path), "/sys/bus/usb/devices/%s/idVendor", de->d_name);
            if (read_sysfs_hex(path, &vid) < 0) continue;
            snprintf(path, sizeof(path), "/sys/bus/usb/devices/%s/idProduct", de->d_name);
            if (read_sysfs_hex(path, &pid) < 0) continue;
            snprintf(path, sizeof(path), "/sys/bus/usb/devices/%s/busnum", de->d_name);
            if (read_sysfs_dec(path, &busnum) < 0) continue;
            snprintf(path, sizeof(path), "/sys/bus/usb/devices/%s/devnum", de->d_name);
            if (read_sysfs_dec(path, &devnum) < 0) continue;

            /* Explicitly skip hub, RTL8153 Ethernet, internal Wi-Fi, and Apple devices. */
            if ((vid == 0x1a40 && pid == 0x0101) ||
                (vid == 0x0bda && pid == 0x8153) ||
                (vid == 0x0bda && pid == 0xb812) ||
                vid == 0x05ac) {
                continue;
            }

            if (vid == AOA_VID && (pid == AOA_PID_ACCESSORY || pid == AOA_PID_ADB)) {
                int iface = -1;
                unsigned int ep_in = 0, ep_out = 0;
                if (find_aoa_endpoints(de->d_name, &iface, &ep_in, &ep_out) < 0) {
                    continue;
                }
                char devpath[128];
                snprintf(devpath, sizeof(devpath), "/dev/bus/usb/%03u/%03u", busnum, devnum);
                int fd = open(devpath, O_RDWR);
                if (fd < 0) continue;

                struct usbdevfs_ioctl cmd;
                cmd.ifno = iface;
                cmd.ioctl_code = USBDEVFS_DISCONNECT;
                cmd.data = NULL;
                ioctl(fd, USBDEVFS_IOCTL, &cmd); /* ignore error if unbound */

                if (ioctl(fd, USBDEVFS_CLAIMINTERFACE, &iface) < 0) {
                    close(fd);
                    continue;
                }

                UsbTransportCtx uctx = {
                    .fd = fd,
                    .iface = iface,
                    .ep_in = ep_in,
                    .ep_out = ep_out,
                };
                Transport tr = {
                    .ctx = &uctx,
                    .read_fn = usb_read_fn,
                    .write_fn = usb_write_fn,
                    .close_fn = usb_close_fn,
                };
                closedir(dir);
                dir = NULL;
                run_fmux_session(&tr, "aoa");
                last_probed_bus = 0;
                last_probed_dev = 0;
                break;
            }

            if (busnum != last_probed_bus || devnum != last_probed_dev) {
                last_probed_bus = busnum;
                last_probed_dev = devnum;
                if (try_switch_android_aoa(busnum, devnum) == 0) {
                    log_msg("aoa", "Sent AOA switch request; waiting for re-enumeration");
                    closedir(dir);
                    dir = NULL;
                    usleep(1500000);
                    break;
                }
            }
        }
        if (dir) closedir(dir);
        if (!found_any) {
            last_probed_bus = 0;
            last_probed_dev = 0;
        }
        usleep(1500000);
    }
    return NULL;
}

/* ---------------- iPhone usbmuxd Helpers ---------------- */

static int connect_usbmux_sock(const char *path) {
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    struct sockaddr_un un;
    memset(&un, 0, sizeof(un));
    un.sun_family = AF_UNIX;
    if (strlen(path) >= sizeof(un.sun_path)) {
        close(fd);
        return -1;
    }
    strcpy(un.sun_path, path);
    if (connect(fd, (struct sockaddr *)&un, sizeof(un)) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

static int recv_exact_timeout(int fd, uint8_t *buf, size_t len, int timeout_ms) {
    size_t got = 0;
    while (got < len && g_running) {
        struct pollfd pfd = { .fd = fd, .events = POLLIN };
        int rc = poll(&pfd, 1, timeout_ms);
        if (rc <= 0) return -1;
        ssize_t n = recv(fd, buf + got, len - got, 0);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) continue;
            return -1;
        }
        got += (size_t)n;
    }
    return got == len ? 0 : -1;
}

static int usbmux_send_plist(int fd, uint32_t tag, const char *xml) {
    uint32_t xlen = (uint32_t)strlen(xml);
    uint32_t total = 16 + xlen;
    uint32_t hdr[4];
    /* usbmuxd header is little-endian: length, version=1, message=8 (PLIST), tag */
    hdr[0] = htole32(total);
    hdr[1] = htole32(1);
    hdr[2] = htole32(8);
    hdr[3] = htole32(tag);

    if (send(fd, hdr, sizeof(hdr), MSG_NOSIGNAL) != (ssize_t)sizeof(hdr)) return -1;
    size_t sent = 0;
    while (sent < xlen) {
        ssize_t n = send(fd, xml + sent, xlen - sent, MSG_NOSIGNAL);
        if (n <= 0) return -1;
        sent += (size_t)n;
    }
    return 0;
}

static char *usbmux_recv_plist(int fd, int timeout_ms) {
    uint32_t hdr[4];
    if (recv_exact_timeout(fd, (uint8_t *)hdr, sizeof(hdr), timeout_ms) < 0) return NULL;
    uint32_t total = le32toh(hdr[0]);
    if (total < 16 || total > 65536) return NULL;
    size_t plen = total - 16;
    char *body = malloc(plen + 1);
    if (!body) return NULL;
    if (plen > 0 && recv_exact_timeout(fd, (uint8_t *)body, plen, timeout_ms) < 0) {
        free(body);
        return NULL;
    }
    body[plen] = '\0';
    return body;
}

static int plist_extract_int(const char *xml, const char *key, int *out_val) {
    char pat[128];
    snprintf(pat, sizeof(pat), "<key>%s</key>", key);
    const char *p = strstr(xml, pat);
    if (!p) return -1;
    p += strlen(pat);
    const char *itag = strstr(p, "<integer>");
    if (!itag) return -1;
    itag += 9;
    *out_val = atoi(itag);
    return 0;
}

static int usbmux_find_device_id(const char *sock_path, int *out_dev_id) {
    int fd = connect_usbmux_sock(sock_path);
    if (fd < 0) return -1;
    const char *req =
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
        "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" "
        "\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">"
        "<plist version=\"1.0\"><dict>"
        "<key>MessageType</key><string>ListDevices</string>"
        "<key>ClientVersionString</key><string>faith-usb-tunnel</string>"
        "<key>ProgName</key><string>usb_tunnel</string>"
        "</dict></plist>";
    if (usbmux_send_plist(fd, 1, req) < 0) {
        close(fd);
        return -1;
    }
    char *resp = usbmux_recv_plist(fd, 2000);
    close(fd);
    if (!resp) return -1;
    int rc = plist_extract_int(resp, "DeviceID", out_dev_id);
    free(resp);
    return rc;
}

static int usbmux_connect_device(const char *sock_path, int dev_id, int device_port) {
    int fd = connect_usbmux_sock(sock_path);
    if (fd < 0) return -1;
    int net_port = (int)htons((uint16_t)device_port);
    char req[512];
    snprintf(req, sizeof(req),
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
        "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" "
        "\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">"
        "<plist version=\"1.0\"><dict>"
        "<key>MessageType</key><string>Connect</string>"
        "<key>ClientVersionString</key><string>faith-usb-tunnel</string>"
        "<key>ProgName</key><string>usb_tunnel</string>"
        "<key>DeviceID</key><integer>%d</integer>"
        "<key>PortNumber</key><integer>%d</integer>"
        "</dict></plist>",
        dev_id, net_port
    );
    if (usbmux_send_plist(fd, 2, req) < 0) {
        close(fd);
        return -1;
    }
    char *resp = usbmux_recv_plist(fd, 2000);
    if (!resp) {
        close(fd);
        return -1;
    }
    int num = -1;
    int ok = (plist_extract_int(resp, "Number", &num) == 0 && num == 0);
    free(resp);
    if (!ok) {
        close(fd);
        return -1;
    }
    return fd;
}

static void *usbmux_thread_fn(void *arg) {
    (void)arg;
    while (g_running) {
        int dev_id = -1;
        if (usbmux_find_device_id(g_cfg.usbmux_sock, &dev_id) == 0 && dev_id > 0) {
            int fd = usbmux_connect_device(g_cfg.usbmux_sock, dev_id, g_cfg.ios_port);
            if (fd >= 0) {
                FdTransportCtx fctx = { .fd = fd };
                Transport tr = {
                    .ctx = &fctx,
                    .read_fn = fd_read_fn,
                    .write_fn = fd_write_fn,
                    .close_fn = fd_close_fn,
                };
                run_fmux_session(&tr, "usbmux");
            }
        }
        usleep(1200000);
    }
    return NULL;
}

/* ---------------- Optional TCP Peer Test Mode ---------------- */

static void *tcp_peer_thread_fn(void *arg) {
    (void)arg;
    while (g_running) {
        int fd = connect_target_tcp(g_cfg.tcp_peer_host, g_cfg.tcp_peer_port);
        if (fd >= 0) {
            FdTransportCtx fctx = { .fd = fd };
            Transport tr = {
                .ctx = &fctx,
                .read_fn = fd_read_fn,
                .write_fn = fd_write_fn,
                .close_fn = fd_close_fn,
            };
            run_fmux_session(&tr, "tcp-peer");
        }
        usleep(300000);
    }
    return NULL;
}

/* ---------------- Main ---------------- */

int main(int argc, char **argv) {
    signal(SIGPIPE, SIG_IGN);
    signal(SIGINT, handle_sig);
    signal(SIGTERM, handle_sig);

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--target") == 0 && i + 1 < argc) {
            if (parse_host_port(argv[++i], g_cfg.target_host,
                                sizeof(g_cfg.target_host), &g_cfg.target_port) < 0) {
                fprintf(stderr, "Invalid --target HOST:PORT\n");
                return 1;
            }
        } else if (strcmp(argv[i], "--usb-port") == 0 && i + 1 < argc) {
            snprintf(g_cfg.usb_port, sizeof(g_cfg.usb_port), "%s", argv[++i]);
        } else if (strcmp(argv[i], "--usbmux-sock") == 0 && i + 1 < argc) {
            snprintf(g_cfg.usbmux_sock, sizeof(g_cfg.usbmux_sock), "%s", argv[++i]);
        } else if (strcmp(argv[i], "--ios-port") == 0 && i + 1 < argc) {
            g_cfg.ios_port = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--tcp-peer") == 0 && i + 1 < argc) {
            if (parse_host_port(argv[++i], g_cfg.tcp_peer_host,
                                sizeof(g_cfg.tcp_peer_host), &g_cfg.tcp_peer_port) < 0) {
                fprintf(stderr, "Invalid --tcp-peer HOST:PORT\n");
                return 1;
            }
        } else if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) {
            printf("Usage: usb_tunnel [--target HOST:PORT] [--usb-port PORT|none] "
                   "[--usbmux-sock PATH|none] [--ios-port PORT] [--tcp-peer HOST:PORT]\n");
            return 0;
        }
    }

    fprintf(stderr,
            "[usb_tunnel] target=%s:%d usb_port=%s usbmux=%s ios_port=%d tcp_peer=%s:%d\n",
            g_cfg.target_host, g_cfg.target_port, g_cfg.usb_port,
            g_cfg.usbmux_sock, g_cfg.ios_port, g_cfg.tcp_peer_host, g_cfg.tcp_peer_port);

    pthread_t th_aoa, th_mux, th_tcp;
    int run_aoa = (g_cfg.usb_port[0] && strcmp(g_cfg.usb_port, "none") != 0);
    int run_mux = (g_cfg.usbmux_sock[0] && strcmp(g_cfg.usbmux_sock, "none") != 0);
    int run_tcp = (g_cfg.tcp_peer_host[0] && g_cfg.tcp_peer_port > 0);

    if (run_aoa) pthread_create(&th_aoa, NULL, aoa_thread_fn, NULL);
    if (run_mux) pthread_create(&th_mux, NULL, usbmux_thread_fn, NULL);
    if (run_tcp) pthread_create(&th_tcp, NULL, tcp_peer_thread_fn, NULL);

    if (run_aoa) pthread_join(th_aoa, NULL);
    if (run_mux) pthread_join(th_mux, NULL);
    if (run_tcp) pthread_join(th_tcp, NULL);
    return 0;
}
