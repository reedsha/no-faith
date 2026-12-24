/*
 * faith_httpd.c - Self-hosted offline HTTP + WebSocket H.264/telemetry/media
 * gateway for the C-Fly Faith Mini Remote Controller (Allwinner V3s).
 *
 * Bridges directly to the Drone (172.50.10.1) and local tty_bridge telemetry
 * (127.0.0.1:14550/14551) so iPhone, Android, and laptop browsers work with
 * zero home router, zero login, and zero CPU video transcoding.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define MAX_WS_CLIENTS 4
#define MAX_STATUSTEXT 8
#define NAL_BUF_CAP (512 * 1024)

typedef struct {
    char drone_ip[64];
    int http_port;
    char bind_80_ip[64];
    char www_path[256];
    int rtp_port;
    char telem_bind[64];
    int amba_port;
    int media_port;
    int rtsp_port;
    int telem_port_flight;
    int telem_port_remote;
} AppConfig;

static AppConfig g_cfg = {
    .drone_ip = "172.50.10.1",
    .http_port = 8080,
    .bind_80_ip = "172.50.10.254",
    .www_path = "/root/bridge/index.html",
    .rtp_port = 50002,
    .telem_bind = "127.0.0.1",
    .amba_port = 7878,
    .media_port = 80,
    .rtsp_port = 554,
    .telem_port_flight = 14550,
    .telem_port_remote = 14551,
};

static volatile int g_running = 1;

/* ---------------- Time & String Utilities ---------------- */

static double mono_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static void json_escape(const char *in, char *out, size_t cap) {
    size_t j = 0;
    for (size_t i = 0; in && in[i] && j + 7 < cap; i++) {
        unsigned char c = (unsigned char)in[i];
        if (c == '"' || c == '\\') {
            out[j++] = '\\';
            out[j++] = (char)c;
        } else if (c == '\n') {
            out[j++] = '\\';
            out[j++] = 'n';
        } else if (c == '\r') {
            out[j++] = '\\';
            out[j++] = 'r';
        } else if (c == '\t') {
            out[j++] = '\\';
            out[j++] = 't';
        } else if (c < 0x20) {
            j += (size_t)snprintf(out + j, cap - j, "\\u%04x", c);
        } else {
            out[j++] = (char)c;
        }
    }
    out[j] = '\0';
}

static int hex_val(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static void url_decode(const char *src, char *dst, size_t cap) {
    size_t j = 0;
    for (size_t i = 0; src[i] && j + 1 < cap; i++) {
        if (src[i] == '%' && hex_val(src[i + 1]) >= 0 && hex_val(src[i + 2]) >= 0) {
            dst[j++] = (char)((hex_val(src[i + 1]) << 4) | hex_val(src[i + 2]));
            i += 2;
        } else if (src[i] == '+') {
            dst[j++] = ' ';
        } else {
            dst[j++] = src[i];
        }
    }
    dst[j] = '\0';
}

static int sanitize_remote_path(const char *raw, char *out, size_t cap) {
    char decoded[512];
    if (!raw || !raw[0]) {
        snprintf(out, cap, "/SD/");
        return 0;
    }
    url_decode(raw, decoded, sizeof(decoded));
    if (decoded[0] != '/') return -1;
    for (size_t i = 0; decoded[i]; i++) {
        unsigned char c = (unsigned char)decoded[i];
        if (c < 0x20 || c == 0x7f || c == '\\') return -1;
    }
    if (strstr(decoded, "..") != NULL) return -1;
    if (strlen(decoded) + 1 > cap) return -1;
    snprintf(out, cap, "%s", decoded);
    return 0;
}

/* ---------------- SHA-1 & Base64 (RFC 6455 + SDP SPS/PPS) ---------------- */

typedef struct {
    uint32_t state[5];
    uint64_t count;
    uint8_t buf[64];
} Sha1Ctx;

static uint32_t rol32(uint32_t v, int n) { return (v << n) | (v >> (32 - n)); }

static void sha1_transform(uint32_t state[5], const uint8_t block[64]) {
    uint32_t w[80];
    for (int i = 0; i < 16; i++) {
        w[i] = ((uint32_t)block[i * 4] << 24) | ((uint32_t)block[i * 4 + 1] << 16) |
               ((uint32_t)block[i * 4 + 2] << 8) | (uint32_t)block[i * 4 + 3];
    }
    for (int i = 16; i < 80; i++) {
        w[i] = rol32(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
    }
    uint32_t a = state[0], b = state[1], c = state[2], d = state[3], e = state[4];
    for (int i = 0; i < 80; i++) {
        uint32_t f, k;
        if (i < 20) { f = (b & c) | ((~b) & d); k = 0x5A827999; }
        else if (i < 40) { f = b ^ c ^ d; k = 0x6ED9EBA1; }
        else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8F1BBCDC; }
        else { f = b ^ c ^ d; k = 0xCA62C1D6; }
        uint32_t tmp = rol32(a, 5) + f + e + k + w[i];
        e = d; d = c; c = rol32(b, 30); b = a; a = tmp;
    }
    state[0] += a; state[1] += b; state[2] += c; state[3] += d; state[4] += e;
}

static void sha1_digest(const uint8_t *data, size_t len, uint8_t out[20]) {
    Sha1Ctx ctx;
    ctx.state[0] = 0x67452301;
    ctx.state[1] = 0xEFCDAB89;
    ctx.state[2] = 0x98BADCFE;
    ctx.state[3] = 0x10325476;
    ctx.state[4] = 0xC3D2E1F0;
    ctx.count = 0;
    size_t i = 0;
    while (i + 64 <= len) {
        sha1_transform(ctx.state, data + i);
        i += 64;
    }
    uint8_t pad[128];
    memset(pad, 0, sizeof(pad));
    size_t rem = len - i;
    memcpy(pad, data + i, rem);
    pad[rem] = 0x80;
    size_t total_blocks = (rem + 9 <= 64) ? 64 : 128;
    uint64_t bits = (uint64_t)len * 8;
    for (int b = 0; b < 8; b++) {
        pad[total_blocks - 1 - b] = (uint8_t)((bits >> (b * 8)) & 0xff);
    }
    sha1_transform(ctx.state, pad);
    if (total_blocks == 128) sha1_transform(ctx.state, pad + 64);
    for (int k = 0; k < 5; k++) {
        out[k * 4] = (uint8_t)(ctx.state[k] >> 24);
        out[k * 4 + 1] = (uint8_t)(ctx.state[k] >> 16);
        out[k * 4 + 2] = (uint8_t)(ctx.state[k] >> 8);
        out[k * 4 + 3] = (uint8_t)(ctx.state[k]);
    }
}

static void base64_encode(const uint8_t *in, size_t len, char *out) {
    static const char tbl[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t j = 0;
    for (size_t i = 0; i < len; i += 3) {
        uint32_t v = ((uint32_t)in[i]) << 16;
        if (i + 1 < len) v |= ((uint32_t)in[i + 1]) << 8;
        if (i + 2 < len) v |= (uint32_t)in[i + 2];
        out[j++] = tbl[(v >> 18) & 0x3f];
        out[j++] = tbl[(v >> 12) & 0x3f];
        out[j++] = (i + 1 < len) ? tbl[(v >> 6) & 0x3f] : '=';
        out[j++] = (i + 2 < len) ? tbl[v & 0x3f] : '=';
    }
    out[j] = '\0';
}

static int base64_decode(const char *in, size_t in_len, uint8_t *out, size_t cap) {
    static const int8_t rev[256] = {
        ['A']=0,['B']=1,['C']=2,['D']=3,['E']=4,['F']=5,['G']=6,['H']=7,
        ['I']=8,['J']=9,['K']=10,['L']=11,['M']=12,['N']=13,['O']=14,['P']=15,
        ['Q']=16,['R']=17,['S']=18,['T']=19,['U']=20,['V']=21,['W']=22,['X']=23,
        ['Y']=24,['Z']=25,['a']=26,['b']=27,['c']=28,['d']=29,['e']=30,['f']=31,
        ['g']=32,['h']=33,['i']=34,['j']=35,['k']=36,['l']=37,['m']=38,['n']=39,
        ['o']=40,['p']=41,['q']=42,['r']=43,['s']=44,['t']=45,['u']=46,['v']=47,
        ['w']=48,['x']=49,['y']=50,['z']=51,['0']=52,['1']=53,['2']=54,['3']=55,
        ['4']=56,['5']=57,['6']=58,['7']=59,['8']=60,['9']=61,['+']=62,['/']=63,
    };
    uint32_t val = 0;
    int valb = -8;
    size_t n = 0;
    for (size_t i = 0; i < in_len; i++) {
        unsigned char c = (unsigned char)in[i];
        if (c == '=' || isspace(c)) continue;
        if (c != 'A' && rev[c] == 0) return -1;
        val = (val << 6) + (uint32_t)rev[c];
        valb += 6;
        if (valb >= 0) {
            if (n >= cap) return -1;
            out[n++] = (uint8_t)((val >> valb) & 0xff);
            valb -= 8;
        }
    }
    return (int)n;
}

/* ---------------- Socket Helpers ---------------- */

static int connect_tcp_timeout(const char *ip, int port, int timeout_ms) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    int flags = fcntl(fd, F_GETFL, 0);
    fcntl(fd, F_SETFL, flags | O_NONBLOCK);

    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((uint16_t)port);
    if (inet_aton(ip, &addr.sin_addr) == 0) {
        close(fd);
        errno = EINVAL;
        return -1;
    }
    int rc = connect(fd, (struct sockaddr *)&addr, sizeof(addr));
    if (rc < 0 && errno != EINPROGRESS) {
        int err = errno;
        close(fd);
        errno = err;
        return -1;
    }
    if (rc != 0) {
        fd_set wfds;
        FD_ZERO(&wfds);
        FD_SET(fd, &wfds);
        struct timeval tv = {timeout_ms / 1000, (timeout_ms % 1000) * 1000};
        rc = select(fd + 1, NULL, &wfds, NULL, &tv);
        if (rc <= 0) {
            close(fd);
            errno = (rc == 0) ? ETIMEDOUT : errno;
            return -1;
        }
        int so_err = 0;
        socklen_t slen = sizeof(so_err);
        getsockopt(fd, SOL_SOCKET, SO_ERROR, &so_err, &slen);
        if (so_err != 0) {
            close(fd);
            errno = so_err;
            return -1;
        }
    }
    fcntl(fd, F_SETFL, flags);
    struct timeval iotv = {timeout_ms / 1000, (timeout_ms % 1000) * 1000};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &iotv, sizeof(iotv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &iotv, sizeof(iotv));
    return fd;
}

static int send_all(int fd, const void *buf, size_t len) {
    const uint8_t *p = (const uint8_t *)buf;
    size_t sent = 0;
    while (sent < len) {
        ssize_t n = send(fd, p + sent, len - sent, MSG_NOSIGNAL);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) continue;
            return -1;
        }
        sent += (size_t)n;
    }
    return 0;
}

static int create_listen_socket(const char *ip, int port) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    int one = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((uint16_t)port);
    if (ip && ip[0]) inet_aton(ip, &addr.sin_addr);
    else addr.sin_addr.s_addr = INADDR_ANY;
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        close(fd);
        return -1;
    }
    if (listen(fd, 16) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

/* ---------------- HTTP Response Helpers ---------------- */

static void send_http_response(
    int fd,
    int status,
    const char *status_text,
    const char *content_type,
    const void *body,
    size_t len,
    const char *extra_hdrs
) {
    char hdr[1024];
    int n = snprintf(
        hdr,
        sizeof(hdr),
        "HTTP/1.1 %d %s\r\n"
        "Content-Type: %s\r\n"
        "Content-Length: %zu\r\n"
        "Cache-Control: no-store\r\n"
        "Access-Control-Allow-Origin: *\r\n"
        "X-Content-Type-Options: nosniff\r\n"
        "Connection: close\r\n"
        "%s\r\n",
        status,
        status_text,
        content_type,
        len,
        extra_hdrs ? extra_hdrs : ""
    );
    if (n > 0 && send_all(fd, hdr, (size_t)n) == 0 && len > 0) {
        send_all(fd, body, len);
    }
}

static void send_json_str(int fd, int status, const char *json) {
    const char *st = status == 200 ? "OK" : status == 400 ? "Bad Request" :
                     status == 403 ? "Forbidden" : status == 404 ? "Not Found" :
                     status == 502 ? "Bad Gateway" : "Error";
    send_http_response(fd, status, st, "application/json; charset=utf-8", json, strlen(json), NULL);
}

static void send_api_error(
    int fd,
    int status,
    const char *code,
    const char *msg,
    const char *hint,
    const char *stage
) {
    char emsg[512], ehint[512], buf[1400];
    json_escape(msg, emsg, sizeof(emsg));
    json_escape(hint ? hint : "", ehint, sizeof(ehint));
    snprintf(
        buf,
        sizeof(buf),
        "{\"ok\":false,\"error\":\"%s\",\"error_code\":\"%s\",\"stage\":\"%s\",\"hint\":\"%s\"}",
        emsg,
        code,
        stage ? stage : "server",
        ehint
    );
    send_json_str(fd, status, buf);
}

/* ---------------- Read-Only Telemetry (UDP 14550/14551) ---------------- */

typedef struct {
    int severity;
    char text[64];
    int count;
    double updated_at;
} StatusMsg;

typedef struct {
    pthread_mutex_t lock;
    int has_flight;
    int sysid;
    int compid;
    int seq;
    uint32_t custom_mode;
    int veh_type;
    int autopilot;
    int base_mode;
    int sys_status;
    int armed;
    double flight_at;

    int has_remote;
    int rem_sysid;
    int rem_compid;
    int rem_seq;
    uint16_t channels[10];
    double remote_at;

    StatusMsg msgs[MAX_STATUSTEXT];
    int msg_count;
} TelemetryState;

static TelemetryState g_telem = {.lock = PTHREAD_MUTEX_INITIALIZER};

typedef struct {
    uint8_t buf[300];
    int state; /* 0=seek 0xfe, 1=hdr, 2=payload */
    int len;
    int need;
} MavParser;

static const char *severity_name(int sev) {
    switch (sev) {
        case 0: return "EMERGENCY";
        case 1: return "ALERT";
        case 2: return "CRITICAL";
        case 3: return "ERROR";
        case 4: return "WARNING";
        case 5: return "NOTICE";
        case 6: return "INFO";
        case 7: return "DEBUG";
        default: return "UNKNOWN";
    }
}

static void record_statustext(int sev, const char *raw, int len) {
    char text[64];
    int n = len < 63 ? len : 63;
    int out = 0;
    for (int i = 0; i < n; i++) {
        char c = raw[i];
        if (c == '\0') break;
        text[out++] = (c >= 32 && c < 127) ? c : ' ';
    }
    while (out > 0 && text[out - 1] == ' ') out--;
    text[out] = '\0';
    if (out == 0) return;

    double now = mono_sec();
    for (int i = 0; i < g_telem.msg_count; i++) {
        if (g_telem.msgs[i].severity == sev && strcmp(g_telem.msgs[i].text, text) == 0) {
            g_telem.msgs[i].count++;
            g_telem.msgs[i].updated_at = now;
            if (i > 0) {
                StatusMsg tmp = g_telem.msgs[i];
                memmove(&g_telem.msgs[1], &g_telem.msgs[0], (size_t)i * sizeof(StatusMsg));
                g_telem.msgs[0] = tmp;
            }
            return;
        }
    }
    if (g_telem.msg_count < MAX_STATUSTEXT) g_telem.msg_count++;
    if (g_telem.msg_count > 1) {
        memmove(&g_telem.msgs[1], &g_telem.msgs[0], (size_t)(g_telem.msg_count - 1) * sizeof(StatusMsg));
    }
    g_telem.msgs[0].severity = sev;
    snprintf(g_telem.msgs[0].text, sizeof(g_telem.msgs[0].text), "%s", text);
    g_telem.msgs[0].count = 1;
    g_telem.msgs[0].updated_at = now;
}

static void handle_mav_frame(const uint8_t *f, int source_port) {
    uint8_t len = f[1];
    uint8_t seq = f[2];
    uint8_t sysid = f[3];
    uint8_t compid = f[4];
    uint8_t msgid = f[5];
    const uint8_t *p = f + 6;
    double now = mono_sec();

    pthread_mutex_lock(&g_telem.lock);
    if (source_port == 14550) {
        if (msgid == 0 && len == 9) {
            uint32_t cm = (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
                          ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
            g_telem.has_flight = 1;
            g_telem.sysid = sysid;
            g_telem.compid = compid;
            g_telem.seq = seq;
            g_telem.custom_mode = cm;
            g_telem.veh_type = p[4];
            g_telem.autopilot = p[5];
            g_telem.base_mode = p[6];
            g_telem.sys_status = p[7];
            g_telem.armed = (p[6] & 0x80) ? 1 : 0;
            g_telem.flight_at = now;
        } else if (msgid == 253 && len >= 2) {
            record_statustext(p[0], (const char *)(p + 1), len - 1);
        }
    } else if (source_port == 14551) {
        if (msgid == 69 && len == 22 && sysid == 255) {
            int valid = 1;
            uint16_t ch[10];
            for (int i = 0; i < 10; i++) {
                ch[i] = (uint16_t)p[i * 2] | ((uint16_t)p[i * 2 + 1] << 8);
                if (ch[i] < 800 || ch[i] > 2200) valid = 0;
            }
            if (valid) {
                g_telem.has_remote = 1;
                g_telem.rem_sysid = sysid;
                g_telem.rem_compid = compid;
                g_telem.rem_seq = seq;
                memcpy(g_telem.channels, ch, sizeof(ch));
                g_telem.remote_at = now;
            }
        }
    }
    pthread_mutex_unlock(&g_telem.lock);
}

static void feed_mav_bytes(MavParser *mp, const uint8_t *data, int n, int port) {
    for (int i = 0; i < n; i++) {
        uint8_t b = data[i];
        if (mp->state == 0) {
            if (b == 0xfe) {
                mp->buf[0] = b;
                mp->len = 1;
                mp->state = 1;
            }
        } else if (mp->state == 1) {
            mp->buf[mp->len++] = b;
            if (mp->len == 6) {
                mp->need = 8 + mp->buf[1];
                mp->state = 2;
            }
        } else {
            mp->buf[mp->len++] = b;
            if (mp->len >= mp->need) {
                handle_mav_frame(mp->buf, port);
                mp->state = 0;
                mp->len = 0;
            }
        }
    }
}

static void *telemetry_thread(void *arg) {
    (void)arg;
    int fd0 = socket(AF_INET, SOCK_DGRAM, 0);
    int fd1 = socket(AF_INET, SOCK_DGRAM, 0);
    int one = 1;
    setsockopt(fd0, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    setsockopt(fd1, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));

    struct sockaddr_in a0, a1;
    memset(&a0, 0, sizeof(a0));
    a0.sin_family = AF_INET;
    a0.sin_port = htons((uint16_t)g_cfg.telem_port_flight);
    inet_aton(g_cfg.telem_bind, &a0.sin_addr);
    a1 = a0;
    a1.sin_port = htons((uint16_t)g_cfg.telem_port_remote);

    if (bind(fd0, (struct sockaddr *)&a0, sizeof(a0)) < 0 ||
        bind(fd1, (struct sockaddr *)&a1, sizeof(a1)) < 0) {
        if (fd0 >= 0) close(fd0);
        if (fd1 >= 0) close(fd1);
        return NULL;
    }

    MavParser p0 = {.state = 0}, p1 = {.state = 0};
    while (g_running) {
        fd_set rfds;
        FD_ZERO(&rfds);
        FD_SET(fd0, &rfds);
        FD_SET(fd1, &rfds);
        int maxfd = (fd0 > fd1 ? fd0 : fd1) + 1;
        struct timeval tv = {0, 250000};
        int rc = select(maxfd, &rfds, NULL, NULL, &tv);
        if (rc <= 0) continue;
        uint8_t buf[1024];
        if (FD_ISSET(fd0, &rfds)) {
            ssize_t n = recvfrom(fd0, buf, sizeof(buf), 0, NULL, NULL);
            if (n > 0) feed_mav_bytes(&p0, buf, (int)n, 14550);
        }
        if (FD_ISSET(fd1, &rfds)) {
            ssize_t n = recvfrom(fd1, buf, sizeof(buf), 0, NULL, NULL);
            if (n > 0) feed_mav_bytes(&p1, buf, (int)n, 14551);
        }
    }
    close(fd0);
    close(fd1);
    return NULL;
}

static void handle_api_telemetry(int client_fd) {
    char out[4096];
    double now = mono_sec();

    pthread_mutex_lock(&g_telem.lock);
    int fl_ok = g_telem.has_flight && (now - g_telem.flight_at <= 3.0);
    int rm_ok = g_telem.has_remote && (now - g_telem.remote_at <= 2.0);
    double fl_age = g_telem.has_flight ? (now - g_telem.flight_at) : -1.0;
    double rm_age = g_telem.has_remote ? (now - g_telem.remote_at) : -1.0;

    const char *status_str = "waiting";
    const char *msg = "Listening for flight and physical remote packets.";
    if (fl_ok && rm_ok) {
        status_str = "live";
        msg = "Both drone and physical remote packets are arriving.";
    } else if (fl_ok || rm_ok) {
        status_str = "partial";
        msg = fl_ok ? "Drone heartbeat active; remote channel packets absent."
                    : "Physical remote active; drone heartbeat absent.";
    } else if (g_telem.has_flight || g_telem.has_remote) {
        status_str = "stale";
        msg = "Telemetry packets stopped arriving; showing last-known values.";
    }

    char flight_json[384];
    if (g_telem.has_flight) {
        snprintf(
            flight_json,
            sizeof(flight_json),
            "{\"sysid\":%d,\"compid\":%d,\"sequence\":%d,\"custom_mode\":%u,"
            "\"type\":%d,\"autopilot\":%d,\"base_mode\":%d,\"system_status\":%d,"
            "\"armed\":%s,\"vehicle_type\":\"%s\",\"autopilot_name\":\"%s\","
            "\"connected\":%s,\"age_seconds\":%.2f}",
            g_telem.sysid, g_telem.compid, g_telem.seq, g_telem.custom_mode,
            g_telem.veh_type, g_telem.autopilot, g_telem.base_mode, g_telem.sys_status,
            g_telem.armed ? "true" : "false",
            g_telem.veh_type == 2 ? "Quadrotor" : "Aircraft",
            g_telem.autopilot == 3 ? "ArduPilot" : "Autopilot",
            fl_ok ? "true" : "false",
            fl_age
        );
    } else {
        snprintf(flight_json, sizeof(flight_json), "{\"connected\":false}");
    }

    char remote_json[512];
    if (g_telem.has_remote) {
        snprintf(
            remote_json,
            sizeof(remote_json),
            "{\"sysid\":%d,\"compid\":%d,\"sequence\":%d,\"connected\":%s,\"age_seconds\":%.2f,"
            "\"channels\":{\"ch0\":%u,\"ch1\":%u,\"ch2\":%u,\"ch3\":%u,\"ch4\":%u,"
            "\"ch5\":%u,\"ch6\":%u,\"ch7\":%u,\"ch8\":%u,\"ch9\":%u}}",
            g_telem.rem_sysid, g_telem.rem_compid, g_telem.rem_seq,
            rm_ok ? "true" : "false", rm_age,
            g_telem.channels[0], g_telem.channels[1], g_telem.channels[2], g_telem.channels[3],
            g_telem.channels[4], g_telem.channels[5], g_telem.channels[6], g_telem.channels[7],
            g_telem.channels[8], g_telem.channels[9]
        );
    } else {
        snprintf(remote_json, sizeof(remote_json), "{\"connected\":false,\"channels\":{}}");
    }

    char msgs_json[1536];
    size_t mp = 0;
    mp += (size_t)snprintf(msgs_json + mp, sizeof(msgs_json) - mp, "[");
    for (int i = 0; i < g_telem.msg_count && mp + 160 < sizeof(msgs_json); i++) {
        char etxt[128];
        json_escape(g_telem.msgs[i].text, etxt, sizeof(etxt));
        mp += (size_t)snprintf(
            msgs_json + mp,
            sizeof(msgs_json) - mp,
            "%s{\"severity\":%d,\"severity_name\":\"%s\",\"text\":\"%s\",\"count\":%d,\"age_seconds\":%.2f}",
            i > 0 ? "," : "",
            g_telem.msgs[i].severity,
            severity_name(g_telem.msgs[i].severity),
            etxt,
            g_telem.msgs[i].count,
            now - g_telem.msgs[i].updated_at
        );
    }
    snprintf(msgs_json + mp, sizeof(msgs_json) - mp, "]");
    pthread_mutex_unlock(&g_telem.lock);

    snprintf(
        out,
        sizeof(out),
        "{\"ok\":true,\"enabled\":true,\"mock\":false,\"telemetry_status\":\"%s\","
        "\"message\":\"%s\",\"flight\":%s,\"remote\":%s,\"messages\":%s,\"errors\":[]}",
        status_str, msg, flight_json, remote_json, msgs_json
    );
    send_json_str(client_fd, 200, out);
}

/* ---------------- Ambarella TCP :7878 Client ---------------- */

static int json_get_int(const char *obj, const char *key, int *out) {
    char pat[64];
    snprintf(pat, sizeof(pat), "\"%s\"", key);
    const char *p = strstr(obj, pat);
    if (!p) return -1;
    p = strchr(p + strlen(pat), ':');
    if (!p) return -1;
    p++;
    while (*p == ' ' || *p == '\t') p++;
    if (!isdigit((unsigned char)*p) && *p != '-') return -1;
    *out = atoi(p);
    return 0;
}

static int json_get_str(const char *obj, const char *key, char *out, size_t cap) {
    char pat[64];
    snprintf(pat, sizeof(pat), "\"%s\"", key);
    const char *p = strstr(obj, pat);
    if (!p) return -1;
    p = strchr(p + strlen(pat), ':');
    if (!p) return -1;
    p++;
    while (*p == ' ' || *p == '\t') p++;
    if (*p != '"') return -1;
    p++;
    size_t j = 0;
    while (*p && *p != '"' && j + 1 < cap) {
        if (*p == '\\' && p[1]) p++;
        out[j++] = *p++;
    }
    out[j] = '\0';
    return 0;
}

typedef struct {
    int fd;
    char buf[4096];
    size_t len;
} AmbaSock;

static int amba_next_obj(AmbaSock *as, char *obj, size_t cap) {
    for (;;) {
        size_t start = 0;
        while (start < as->len && as->buf[start] != '{') start++;
        if (start > 0) {
            memmove(as->buf, as->buf + start, as->len - start);
            as->len -= start;
        }
        int depth = 0, in_str = 0, esc = 0;
        for (size_t i = 0; i < as->len; i++) {
            char c = as->buf[i];
            if (in_str) {
                if (esc) esc = 0;
                else if (c == '\\') esc = 1;
                else if (c == '"') in_str = 0;
            } else {
                if (c == '"') in_str = 1;
                else if (c == '{') depth++;
                else if (c == '}') {
                    depth--;
                    if (depth == 0) {
                        size_t olen = i + 1;
                        if (olen >= cap) return -1;
                        memcpy(obj, as->buf, olen);
                        obj[olen] = '\0';
                        memmove(as->buf, as->buf + olen, as->len - olen);
                        as->len -= olen;
                        return 0;
                    }
                }
            }
        }
        if (as->len >= sizeof(as->buf) - 1) return -1;
        ssize_t n = recv(as->fd, as->buf + as->len, sizeof(as->buf) - 1 - as->len, 0);
        if (n <= 0) return -1;
        as->len += (size_t)n;
        as->buf[as->len] = '\0';
    }
}

static int amba_request(AmbaSock *as, const char *req_json, int expected_id, char *reply, size_t cap) {
    if (send_all(as->fd, req_json, strlen(req_json)) < 0) return -1;
    for (int tries = 0; tries < 8; tries++) {
        if (amba_next_obj(as, reply, cap) < 0) return -1;
        int mid = -1;
        if (json_get_int(reply, "msg_id", &mid) == 0 && mid == expected_id) {
            return 0;
        }
    }
    return -1;
}

static void handle_api_status(int client_fd) {
    int fd = connect_tcp_timeout(g_cfg.drone_ip, g_cfg.amba_port, 1500);
    if (fd < 0) {
        const char *code = (errno == ECONNREFUSED) ? "camera_connection_refused" :
                           (errno == ETIMEDOUT) ? "camera_unreachable" : "camera_unreachable";
        send_api_error(
            client_fd,
            502,
            code,
            errno == ECONNREFUSED ? "The drone camera port refused the connection."
                                  : "The drone camera control port could not be reached.",
            "Confirm the drone is powered on and linked with the Remote (LED3 & LED4 green).",
            "camera_control"
        );
        return;
    }

    AmbaSock as = {.fd = fd, .len = 0};
    char reply[1024];
    int token = 0;
    if (amba_request(&as, "{\"msg_id\":257,\"token\":0}", 257, reply, sizeof(reply)) < 0 ||
        json_get_int(reply, "param", &token) < 0 || token <= 0) {
        close(fd);
        send_api_error(
            client_fd,
            502,
            "camera_session_failed",
            "The drone camera did not return a control token.",
            "Wait 30 seconds after drone power-on for Ambarella services to boot, then retry.",
            "camera_control"
        );
        return;
    }

    char req[256];
    int free_kb = -1, total_kb = -1;
    char res_str[128] = "";
    int has_res = 0;

    snprintf(req, sizeof(req), "{\"msg_id\":5,\"token\":%d,\"type\":\"free\"}", token);
    if (amba_request(&as, req, 5, reply, sizeof(reply)) == 0) {
        if (json_get_int(reply, "free", &free_kb) < 0) json_get_int(reply, "param", &free_kb);
        if (total_kb < 0) json_get_int(reply, "total", &total_kb);
    }
    snprintf(req, sizeof(req), "{\"msg_id\":5,\"token\":%d,\"type\":\"total\"}", token);
    if (amba_request(&as, req, 5, reply, sizeof(reply)) == 0) {
        if (json_get_int(reply, "total", &total_kb) < 0) json_get_int(reply, "param", &total_kb);
        if (free_kb < 0) json_get_int(reply, "free", &free_kb);
    }
    snprintf(req, sizeof(req), "{\"msg_id\":1,\"token\":%d,\"type\":\"video_resolution\"}", token);
    if (amba_request(&as, req, 1, reply, sizeof(reply)) == 0) {
        if (json_get_str(reply, "param", res_str, sizeof(res_str)) == 0) has_res = 1;
    }
    close(fd);

    char eres[256], free_s[32], total_s[32], res_json[320], present_s[16];
    if (has_res) {
        json_escape(res_str, eres, sizeof(eres));
        snprintf(res_json, sizeof(res_json), "\"%s\"", eres);
    } else {
        snprintf(res_json, sizeof(res_json), "null");
    }
    if (free_kb >= 0) snprintf(free_s, sizeof(free_s), "%d", free_kb);
    else snprintf(free_s, sizeof(free_s), "null");
    if (total_kb >= 0) snprintf(total_s, sizeof(total_s), "%d", total_kb);
    else snprintf(total_s, sizeof(total_s), "null");
    if (total_kb > 0) snprintf(present_s, sizeof(present_s), "true");
    else if (total_kb == 0) snprintf(present_s, sizeof(present_s), "false");
    else snprintf(present_s, sizeof(present_s), "null");

    char out[1200];
    snprintf(
        out,
        sizeof(out),
        "{\"ok\":true,\"mock\":false,\"drone_ip\":\"%s\",\"token\":%d,"
        "\"camera\":{\"video_resolution\":%s},"
        "\"storage\":{\"present\":%s,\"free_kb\":%s,\"total_kb\":%s},"
        "\"capabilities\":{\"live_video\":true,\"media\":true,\"telemetry\":true,"
        "\"local_recording\":false,\"browser_recording\":true,"
        "\"sd_photo\":false,\"sd_recording\":false,\"settings_write\":false},"
        "\"warnings\":[]}",
        g_cfg.drone_ip, token, res_json, present_s, free_s, total_s
    );
    send_json_str(client_fd, 200, out);
}

/* ---------------- Cherokee HTTP :80 Media Proxy ---------------- */

static void handle_api_media_list(int client_fd, const char *raw_path) {
    char path[512];
    if (sanitize_remote_path(raw_path, path, sizeof(path)) < 0) {
        send_api_error(client_fd, 400, "invalid_media_path",
                       "Invalid drone media path.", "Choose a folder inside /SD/ or /FL/.", "media");
        return;
    }
    if (path[strlen(path) - 1] != '/') {
        size_t l = strlen(path);
        if (l + 2 < sizeof(path)) { path[l] = '/'; path[l + 1] = '\0'; }
    }

    int fd = connect_tcp_timeout(g_cfg.drone_ip, g_cfg.media_port, 2500);
    if (fd < 0) {
        send_api_error(client_fd, 502, "media_unreachable",
                       "Could not reach the drone media server.", "Check drone power and Wi-Fi link.", "media");
        return;
    }
    char req[700];
    int rn = snprintf(req, sizeof(req), "GET %s HTTP/1.0\r\nHost: %s\r\n\r\n", path, g_cfg.drone_ip);
    if (send_all(fd, req, (size_t)rn) < 0) {
        close(fd);
        send_api_error(client_fd, 502, "media_unreachable", "Failed sending media request.", NULL, "media");
        return;
    }

    size_t cap = 65536, len = 0;
    char *html = malloc(cap);
    if (!html) { close(fd); return; }
    for (;;) {
        if (len + 4096 >= cap) {
            if (cap >= 512 * 1024) break;
            cap *= 2;
            char *nh = realloc(html, cap);
            if (!nh) break;
            html = nh;
        }
        ssize_t n = recv(fd, html + len, cap - 1 - len, 0);
        if (n <= 0) break;
        len += (size_t)n;
    }
    close(fd);
    html[len] = '\0';

    char *body = strstr(html, "\r\n\r\n");
    if (!body) {
        free(html);
        send_api_error(client_fd, 502, "media_http_error", "Malformed media reply.", NULL, "media");
        return;
    }
    int status_code = 200;
    sscanf(html, "HTTP/%*d.%*d %d", &status_code);
    if (status_code == 404) {
        free(html);
        send_api_error(client_fd, 404, "media_not_found",
                       "That folder was not found on the drone.", "Check if a microSD card is inserted.", "media");
        return;
    }
    body += 4;

    /* Parse Cherokee <tr> rows into JSON entries */
    size_t jcap = 65536, jlen = 0;
    char *json = malloc(jcap);
    if (!json) { free(html); return; }
    char epath[512];
    json_escape(path, epath, sizeof(epath));
    jlen += (size_t)snprintf(json, jcap, "{\"ok\":true,\"path\":\"%s\",\"entries\":[", epath);

    int first = 1;
    char *cur = body;
    while ((cur = strstr(cur, "<tr")) != NULL) {
        char *tr_end = strstr(cur, "</tr>");
        if (!tr_end) break;
        char *href = strstr(cur, "href=\"");
        if (href && href < tr_end) {
            href += 6;
            char *href_end = strchr(href, '"');
            if (href_end && href_end < tr_end) {
                size_t hlen = (size_t)(href_end - href);
                char name[256];
                if (hlen > 0 && hlen < sizeof(name)) {
                    memcpy(name, href, hlen);
                    name[hlen] = '\0';
                    if (strcmp(name, "../") != 0 && strcmp(name, "./") != 0 &&
                        name[0] != '?' && name[0] != '/') {
                        int is_dir = (name[hlen - 1] == '/');
                        char full[800], ename[300], efull[1024];
                        snprintf(full, sizeof(full), "%s%s", path, name);
                        if (is_dir) name[hlen - 1] = '\0';
                        char size_txt[64] = "";
                        char *sp = strstr(href_end, "class=\"size\"");
                        if (sp && sp < tr_end) {
                            char *s1 = strstr(sp, ">");
                            if (s1) {
                                s1 = strstr(s1 + 1, ">");
                                if (s1 && s1 < tr_end) {
                                    s1++;
                                    char *s2 = strchr(s1, '<');
                                    if (s2 && s2 < tr_end) {
                                        size_t sl = (size_t)(s2 - s1);
                                        if (sl < sizeof(size_txt)) {
                                            memcpy(size_txt, s1, sl);
                                            size_txt[sl] = '\0';
                                        }
                                    }
                                }
                            }
                        }
                        json_escape(name, ename, sizeof(ename));
                        json_escape(full, efull, sizeof(efull));
                        if (jlen + 1024 < jcap) {
                            jlen += (size_t)snprintf(
                                json + jlen,
                                jcap - jlen,
                                "%s{\"name\":\"%s\",\"path\":\"%s\",\"is_dir\":%s,\"size_label\":\"%s\"}",
                                first ? "" : ",",
                                ename,
                                efull,
                                is_dir ? "true" : "false",
                                size_txt
                            );
                            first = 0;
                        }
                    }
                }
            }
        }
        cur = tr_end + 5;
    }
    snprintf(json + jlen, jcap - jlen, "]}");
    free(html);
    send_json_str(client_fd, 200, json);
    free(json);
}

static void handle_api_media_file(int client_fd, const char *raw_path, const char *range_hdr, int inline_mode) {
    char path[512];
    if (sanitize_remote_path(raw_path, path, sizeof(path)) < 0) {
        send_api_error(client_fd, 400, "invalid_media_path", "Invalid media path.", NULL, "media");
        return;
    }
    int fd = connect_tcp_timeout(g_cfg.drone_ip, g_cfg.media_port, 3000);
    if (fd < 0) {
        send_api_error(client_fd, 502, "media_unreachable", "Could not reach drone media server.", NULL, "media");
        return;
    }
    char req[768];
    int rn = snprintf(
        req,
        sizeof(req),
        "GET %s HTTP/1.0\r\nHost: %s\r\n%s%s%s\r\n",
        path,
        g_cfg.drone_ip,
        (inline_mode && range_hdr && range_hdr[0]) ? "Range: " : "",
        (inline_mode && range_hdr && range_hdr[0]) ? range_hdr : "",
        (inline_mode && range_hdr && range_hdr[0]) ? "\r\n" : ""
    );
    if (send_all(fd, req, (size_t)rn) < 0) {
        close(fd);
        send_api_error(client_fd, 502, "media_unreachable", "Failed media file transfer.", NULL, "media");
        return;
    }

    char hbuf[4096];
    size_t hlen = 0;
    char *hend = NULL;
    while (hlen + 1 < sizeof(hbuf)) {
        ssize_t n = recv(fd, hbuf + hlen, sizeof(hbuf) - 1 - hlen, 0);
        if (n <= 0) break;
        hlen += (size_t)n;
        hbuf[hlen] = '\0';
        hend = strstr(hbuf, "\r\n\r\n");
        if (hend) break;
    }
    if (!hend) {
        close(fd);
        send_api_error(client_fd, 502, "media_http_error", "Malformed file response.", NULL, "media");
        return;
    }
    int status_code = 200;
    sscanf(hbuf, "HTTP/%*d.%*d %d", &status_code);
    if (status_code == 404) {
        close(fd);
        send_api_error(client_fd, 404, "media_not_found", "File not found on drone.", NULL, "media");
        return;
    }

    const char *base = strrchr(path, '/');
    base = base ? base + 1 : path;
    char ctype[128] = "application/octet-stream";
    char clen[64] = "", crange[128] = "";
    *hend = '\0';
    for (char *ln = hbuf; ln; ) {
        char *nl = strstr(ln, "\r\n");
        if (nl) *nl = '\0';
        if (strncasecmp(ln, "Content-Type:", 13) == 0) {
            const char *v = ln + 13;
            while (*v == ' ') v++;
            snprintf(ctype, sizeof(ctype), "%s", v);
        } else if (strncasecmp(ln, "Content-Length:", 15) == 0) {
            const char *v = ln + 15;
            while (*v == ' ') v++;
            snprintf(clen, sizeof(clen), "%s", v);
        } else if (strncasecmp(ln, "Content-Range:", 14) == 0) {
            const char *v = ln + 14;
            while (*v == ' ') v++;
            snprintf(crange, sizeof(crange), "%s", v);
        }
        ln = nl ? nl + 2 : NULL;
    }

    char resp_hdr[1024];
    int outn = snprintf(
        resp_hdr,
        sizeof(resp_hdr),
        "HTTP/1.1 %d %s\r\n"
        "Content-Type: %s\r\n"
        "Content-Disposition: %s; filename=\"%s\"\r\n"
        "Accept-Ranges: bytes\r\n"
        "Cache-Control: no-store\r\n"
        "Access-Control-Allow-Origin: *\r\n"
        "Connection: close\r\n"
        "%s%s%s"
        "%s%s%s\r\n",
        status_code,
        status_code == 206 ? "Partial Content" : "OK",
        ctype,
        inline_mode ? "inline" : "attachment",
        base[0] ? base : "download.bin",
        clen[0] ? "Content-Length: " : "", clen, clen[0] ? "\r\n" : "",
        crange[0] ? "Content-Range: " : "", crange, crange[0] ? "\r\n" : ""
    );
    if (send_all(client_fd, resp_hdr, (size_t)outn) == 0) {
        size_t rem = hlen - (size_t)((hend + 4) - hbuf);
        if (rem > 0) send_all(client_fd, hend + 4, rem);
        uint8_t chunk[16384];
        for (;;) {
            ssize_t n = recv(fd, chunk, sizeof(chunk), 0);
            if (n <= 0) break;
            if (send_all(client_fd, chunk, (size_t)n) < 0) break;
        }
    }
    close(fd);
}

/* ---------------- WebSocket + RTSP/RTP H.264 Relay ---------------- */

typedef struct {
    int fds[MAX_WS_CLIENTS];
    int count;
    pthread_mutex_t lock;
    pthread_t thread;
    int thread_running;
    uint8_t sps[256];
    int sps_len;
    uint8_t pps[256];
    int pps_len;
} VideoHub;

static VideoHub g_video = {.lock = PTHREAD_MUTEX_INITIALIZER};

static int ws_send_binary(int fd, const uint8_t *data, size_t len) {
    uint8_t hdr[10];
    size_t hlen = 0;
    hdr[0] = 0x82; /* FIN + binary */
    if (len < 126) {
        hdr[1] = (uint8_t)len;
        hlen = 2;
    } else if (len <= 0xffff) {
        hdr[1] = 126;
        hdr[2] = (uint8_t)(len >> 8);
        hdr[3] = (uint8_t)(len & 0xff);
        hlen = 4;
    } else {
        hdr[1] = 127;
        for (int i = 0; i < 8; i++) {
            hdr[2 + i] = (uint8_t)(((uint64_t)len >> ((7 - i) * 8)) & 0xff);
        }
        hlen = 10;
    }
    if (send_all(fd, hdr, hlen) < 0) return -1;
    if (len > 0 && send_all(fd, data, len) < 0) return -1;
    return 0;
}

static void ws_prune_closed_locked(void) {
    for (int i = 0; i < g_video.count; ) {
        int fd = g_video.fds[i];
        uint8_t peek[16];
        ssize_t r = recv(fd, peek, sizeof(peek), MSG_DONTWAIT);
        if (r == 0 || (r > 0 && (peek[0] & 0x0f) == 0x08)) {
            close(fd);
            g_video.fds[i] = g_video.fds[--g_video.count];
            continue;
        }
        i++;
    }
}

static void ws_broadcast_nal(const uint8_t *nal, size_t len) {
    static uint8_t frame_buf[NAL_BUF_CAP + 4];
    if (len == 0 || len > NAL_BUF_CAP) return;
    frame_buf[0] = 0x00;
    frame_buf[1] = 0x00;
    frame_buf[2] = 0x00;
    frame_buf[3] = 0x01;
    memcpy(frame_buf + 4, nal, len);

    pthread_mutex_lock(&g_video.lock);
    uint8_t ntype = nal[0] & 0x1f;
    if (ntype == 7 && len <= sizeof(g_video.sps)) {
        memcpy(g_video.sps, nal, len);
        g_video.sps_len = (int)len;
    } else if (ntype == 8 && len <= sizeof(g_video.pps)) {
        memcpy(g_video.pps, nal, len);
        g_video.pps_len = (int)len;
    }
    ws_prune_closed_locked();
    for (int i = 0; i < g_video.count; ) {
        int fd = g_video.fds[i];
        if (ws_send_binary(fd, frame_buf, len + 4) < 0) {
            close(fd);
            g_video.fds[i] = g_video.fds[--g_video.count];
            continue;
        }
        i++;
    }
    pthread_mutex_unlock(&g_video.lock);
}

static void parse_sprop(const char *sdp) {
    const char *p = strstr(sdp, "sprop-parameter-sets=");
    if (!p) return;
    p += 21;
    char copy[512];
    size_t i = 0;
    while (p[i] && p[i] != '\r' && p[i] != '\n' && p[i] != ';' && i + 1 < sizeof(copy)) {
        copy[i] = p[i];
        i++;
    }
    copy[i] = '\0';
    char *comma = strchr(copy, ',');
    pthread_mutex_lock(&g_video.lock);
    if (comma) {
        *comma = '\0';
        int n1 = base64_decode(copy, strlen(copy), g_video.sps, sizeof(g_video.sps));
        int n2 = base64_decode(comma + 1, strlen(comma + 1), g_video.pps, sizeof(g_video.pps));
        if (n1 > 0) g_video.sps_len = n1;
        if (n2 > 0) g_video.pps_len = n2;
    }
    pthread_mutex_unlock(&g_video.lock);
}

static void *video_rtsp_thread(void *arg) {
    (void)arg;
    while (g_running) {
        pthread_mutex_lock(&g_video.lock);
        int active = g_video.count;
        pthread_mutex_unlock(&g_video.lock);
        if (active == 0) break;

        int rtp_sock = socket(AF_INET, SOCK_DGRAM, 0);
        if (rtp_sock < 0) { usleep(500000); continue; }
        int one = 1;
        setsockopt(rtp_sock, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
        int rcvbuf = 262144;
        setsockopt(rtp_sock, SOL_SOCKET, SO_RCVBUF, &rcvbuf, sizeof(rcvbuf));
        struct sockaddr_in raddr;
        memset(&raddr, 0, sizeof(raddr));
        raddr.sin_family = AF_INET;
        raddr.sin_port = htons((uint16_t)g_cfg.rtp_port);
        raddr.sin_addr.s_addr = INADDR_ANY;
        if (bind(rtp_sock, (struct sockaddr *)&raddr, sizeof(raddr)) < 0) {
            close(rtp_sock);
            usleep(500000);
            continue;
        }
        struct timeval tv = {0, 250000};
        setsockopt(rtp_sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));

        int rtsp = connect_tcp_timeout(g_cfg.drone_ip, g_cfg.rtsp_port, 2500);
        if (rtsp < 0) {
            close(rtp_sock);
            usleep(700000);
            continue;
        }

        char req[512], resp[4096], session_id[128] = "";
        int ok = 0;
        snprintf(req, sizeof(req),
                 "DESCRIBE rtsp://%s:%d/live RTSP/1.0\r\nCSeq: 1\r\nAccept: application/sdp\r\n\r\n",
                 g_cfg.drone_ip, g_cfg.rtsp_port);
        if (send_all(rtsp, req, strlen(req)) == 0) {
            ssize_t n = recv(rtsp, resp, sizeof(resp) - 1, 0);
            if (n > 0) {
                resp[n] = '\0';
                parse_sprop(resp);
                snprintf(req, sizeof(req),
                         "SETUP rtsp://%s:%d/live/track1 RTSP/1.0\r\nCSeq: 2\r\n"
                         "Transport: RTP/AVP;unicast;client_port=%d-%d\r\n\r\n",
                         g_cfg.drone_ip, g_cfg.rtsp_port, g_cfg.rtp_port, g_cfg.rtp_port + 1);
                if (send_all(rtsp, req, strlen(req)) == 0) {
                    n = recv(rtsp, resp, sizeof(resp) - 1, 0);
                    if (n > 0) {
                        resp[n] = '\0';
                        char *sp = strcasestr(resp, "Session:");
                        if (sp) {
                            sp += 8;
                            while (*sp == ' ') sp++;
                            size_t si = 0;
                            while (sp[si] && sp[si] != '\r' && sp[si] != '\n' && sp[si] != ';' && si + 1 < sizeof(session_id)) {
                                session_id[si] = sp[si];
                                si++;
                            }
                            session_id[si] = '\0';
                            snprintf(req, sizeof(req),
                                     "PLAY rtsp://%s:%d/live RTSP/1.0\r\nCSeq: 3\r\nSession: %s\r\n\r\n",
                                     g_cfg.drone_ip, g_cfg.rtsp_port, session_id);
                            if (send_all(rtsp, req, strlen(req)) == 0) {
                                n = recv(rtsp, resp, sizeof(resp) - 1, 0);
                                if (n > 0) ok = 1;
                            }
                        }
                    }
                }
            }
        }

        if (ok) {
            /* Send cached SPS/PPS immediately if available */
            uint8_t sps[256], pps[256];
            int sl = 0, pl = 0;
            pthread_mutex_lock(&g_video.lock);
            if (g_video.sps_len > 0) { memcpy(sps, g_video.sps, (size_t)g_video.sps_len); sl = g_video.sps_len; }
            if (g_video.pps_len > 0) { memcpy(pps, g_video.pps, (size_t)g_video.pps_len); pl = g_video.pps_len; }
            pthread_mutex_unlock(&g_video.lock);
            if (sl > 0) ws_broadcast_nal(sps, (size_t)sl);
            if (pl > 0) ws_broadcast_nal(pps, (size_t)pl);

            uint8_t *fu = malloc(NAL_BUF_CAP);
            size_t fu_len = 0;
            int fu_active = 0;
            int timeouts = 0;

            while (g_running && fu) {
                pthread_mutex_lock(&g_video.lock);
                ws_prune_closed_locked();
                active = g_video.count;
                pthread_mutex_unlock(&g_video.lock);
                if (active == 0) break;

                uint8_t pkt[2048];
                ssize_t pn = recv(rtp_sock, pkt, sizeof(pkt), 0);
                if (pn < 0) {
                    if (errno == EAGAIN || errno == EWOULDBLOCK) {
                        if (++timeouts >= 20) break; /* 5s silence -> reconnect RTSP */
                        continue;
                    }
                    break;
                }
                timeouts = 0;
                if (pn < 13 || (pkt[0] & 0xc0) != 0x80) continue;

                size_t hdr = 12 + (size_t)(pkt[0] & 0x0f) * 4;
                if (pkt[0] & 0x10) {
                    if (hdr + 4 > (size_t)pn) continue;
                    uint16_t ext = ((uint16_t)pkt[hdr + 2] << 8) | pkt[hdr + 3];
                    hdr += 4 + (size_t)ext * 4;
                }
                size_t pad = (pkt[0] & 0x20) ? pkt[pn - 1] : 0;
                if (hdr + pad >= (size_t)pn) continue;

                const uint8_t *pay = pkt + hdr;
                size_t plen = (size_t)pn - hdr - pad;
                uint8_t ntype = pay[0] & 0x1f;

                if (ntype >= 1 && ntype <= 23) {
                    fu_active = 0;
                    ws_broadcast_nal(pay, plen);
                } else if (ntype == 24) { /* STAP-A */
                    fu_active = 0;
                    size_t off = 1;
                    while (off + 2 <= plen) {
                        uint16_t ul = ((uint16_t)pay[off] << 8) | pay[off + 1];
                        off += 2;
                        if (off + ul > plen) break;
                        ws_broadcast_nal(pay + off, ul);
                        off += ul;
                    }
                } else if (ntype == 28 && plen >= 2) { /* FU-A */
                    uint8_t fu_ind = pay[0], fu_hdr = pay[1];
                    int s_bit = (fu_hdr & 0x80) != 0;
                    int e_bit = (fu_hdr & 0x40) != 0;
                    if (s_bit) {
                        fu[0] = (fu_ind & 0xe0) | (fu_hdr & 0x1f);
                        fu_len = 1;
                        fu_active = 1;
                    }
                    if (fu_active) {
                        size_t chunk = plen - 2;
                        if (fu_len + chunk <= NAL_BUF_CAP) {
                            memcpy(fu + fu_len, pay + 2, chunk);
                            fu_len += chunk;
                            if (e_bit) {
                                ws_broadcast_nal(fu, fu_len);
                                fu_active = 0;
                            }
                        } else {
                            fu_active = 0;
                        }
                    }
                }
            }
            free(fu);
        }

        if (session_id[0]) {
            snprintf(req, sizeof(req),
                     "TEARDOWN rtsp://%s:%d/live RTSP/1.0\r\nCSeq: 4\r\nSession: %s\r\n\r\n",
                     g_cfg.drone_ip, g_cfg.rtsp_port, session_id);
            send_all(rtsp, req, strlen(req));
        }
        close(rtsp);
        close(rtp_sock);
    }

    pthread_mutex_lock(&g_video.lock);
    g_video.thread_running = 0;
    pthread_mutex_unlock(&g_video.lock);
    return NULL;
}

static int handle_ws_video(int client_fd, const char *ws_key) {
    char combined[256], accept_b64[64], resp[256];
    uint8_t digest[20];
    snprintf(combined, sizeof(combined), "%s258EAFA5-E914-47DA-95CA-C5AB0DC85B11", ws_key);
    sha1_digest((const uint8_t *)combined, strlen(combined), digest);
    base64_encode(digest, 20, accept_b64);

    int rn = snprintf(
        resp,
        sizeof(resp),
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        "Sec-WebSocket-Accept: %s\r\n\r\n",
        accept_b64
    );
    if (send_all(client_fd, resp, (size_t)rn) < 0) return -1;

    int one = 1;
    setsockopt(client_fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));

    pthread_mutex_lock(&g_video.lock);
    if (g_video.count >= MAX_WS_CLIENTS) {
        close(g_video.fds[0]);
        memmove(&g_video.fds[0], &g_video.fds[1], (MAX_WS_CLIENTS - 1) * sizeof(int));
        g_video.count = MAX_WS_CLIENTS - 1;
    }
    g_video.fds[g_video.count++] = client_fd;
    if (g_video.sps_len > 0) {
        uint8_t tmp[260];
        tmp[0] = 0; tmp[1] = 0; tmp[2] = 0; tmp[3] = 1;
        memcpy(tmp + 4, g_video.sps, (size_t)g_video.sps_len);
        ws_send_binary(client_fd, tmp, (size_t)g_video.sps_len + 4);
    }
    if (g_video.pps_len > 0) {
        uint8_t tmp[260];
        tmp[0] = 0; tmp[1] = 0; tmp[2] = 0; tmp[3] = 1;
        memcpy(tmp + 4, g_video.pps, (size_t)g_video.pps_len);
        ws_send_binary(client_fd, tmp, (size_t)g_video.pps_len + 4);
    }
    if (!g_video.thread_running) {
        g_video.thread_running = 1;
        pthread_attr_t attr;
        pthread_attr_init(&attr);
        pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
        pthread_attr_setstacksize(&attr, 256 * 1024);
        pthread_create(&g_video.thread, &attr, video_rtsp_thread, NULL);
        pthread_attr_destroy(&attr);
    }
    pthread_mutex_unlock(&g_video.lock);
    return 1; /* keep fd open in VideoHub */
}

/* ---------------- HTTP Request Dispatcher ---------------- */

static const char *FALLBACK_HTML =
    "<!doctype html><html><body style='background:#0b1220;color:#eef2ff;font-family:sans-serif;padding:24px'>"
    "<h2>Faith Mini Remote Gateway</h2><p>UI file not found at configured www_path.</p></body></html>";

static void handle_index(int client_fd) {
    FILE *fp = fopen(g_cfg.www_path, "rb");
    if (!fp) {
        send_http_response(client_fd, 200, "OK", "text/html; charset=utf-8",
                           FALLBACK_HTML, strlen(FALLBACK_HTML), NULL);
        return;
    }
    struct stat st;
    if (fstat(fileno(fp), &st) == 0 && st.st_size > 0 && st.st_size < 1024 * 1024) {
        char *buf = malloc((size_t)st.st_size);
        if (buf && fread(buf, 1, (size_t)st.st_size, fp) == (size_t)st.st_size) {
            send_http_response(client_fd, 200, "OK", "text/html; charset=utf-8",
                               buf, (size_t)st.st_size, NULL);
            free(buf);
            fclose(fp);
            return;
        }
        free(buf);
    }
    fclose(fp);
    send_http_response(client_fd, 200, "OK", "text/html; charset=utf-8",
                       FALLBACK_HTML, strlen(FALLBACK_HTML), NULL);
}

static void extract_query_param(const char *query, const char *key, char *out, size_t cap) {
    out[0] = '\0';
    if (!query) return;
    size_t klen = strlen(key);
    const char *p = query;
    while (*p) {
        const char *amp = strchr(p, '&');
        size_t plen = amp ? (size_t)(amp - p) : strlen(p);
        if (plen > klen + 1 && strncmp(p, key, klen) == 0 && p[klen] == '=') {
            size_t vlen = plen - (klen + 1);
            if (vlen >= cap) vlen = cap - 1;
            memcpy(out, p + klen + 1, vlen);
            out[vlen] = '\0';
            return;
        }
        p = amp ? amp + 1 : p + plen;
    }
}

static void *client_thread(void *arg) {
    int fd = (int)(intptr_t)arg;
    struct timeval tv = {4, 0};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    char buf[4096];
    size_t len = 0;
    char *hend = NULL;
    while (len + 1 < sizeof(buf)) {
        ssize_t n = recv(fd, buf + len, sizeof(buf) - 1 - len, 0);
        if (n <= 0) break;
        len += (size_t)n;
        buf[len] = '\0';
        hend = strstr(buf, "\r\n\r\n");
        if (hend) break;
    }
    if (!hend) { close(fd); return NULL; }
    *hend = '\0';

    char method[16] = "", target[1024] = "";
    sscanf(buf, "%15s %1023s", method, target);

    char ws_key[128] = "", range_hdr[128] = "";
    for (char *ln = buf; ln; ) {
        char *nl = strstr(ln, "\r\n");
        if (nl) *nl = '\0';
        if (strncasecmp(ln, "Sec-WebSocket-Key:", 18) == 0) {
            const char *v = ln + 18;
            while (*v == ' ') v++;
            snprintf(ws_key, sizeof(ws_key), "%s", v);
        } else if (strncasecmp(ln, "Range:", 6) == 0) {
            const char *v = ln + 6;
            while (*v == ' ') v++;
            snprintf(range_hdr, sizeof(range_hdr), "%s", v);
        }
        ln = nl ? nl + 2 : NULL;
    }

    char *q = strchr(target, '?');
    const char *query = NULL;
    if (q) { *q = '\0'; query = q + 1; }

    int keep_open = 0;
    if (strcmp(method, "OPTIONS") == 0) {
        send_http_response(
            fd,
            204,
            "No Content",
            "text/plain",
            "",
            0,
            "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
            "Access-Control-Allow-Headers: Content-Type, Range\r\n"
        );
    } else if (strcmp(method, "GET") == 0) {
        if (strcmp(target, "/") == 0 || strcmp(target, "/index.html") == 0) {
            handle_index(fd);
        } else if (strcmp(target, "/api/status") == 0) {
            handle_api_status(fd);
        } else if (strcmp(target, "/api/telemetry") == 0) {
            handle_api_telemetry(fd);
        } else if (strcmp(target, "/api/media") == 0) {
            char mpath[512];
            extract_query_param(query, "path", mpath, sizeof(mpath));
            handle_api_media_list(fd, mpath);
        } else if (strcmp(target, "/api/media/content") == 0) {
            char mpath[512];
            extract_query_param(query, "path", mpath, sizeof(mpath));
            handle_api_media_file(fd, mpath, range_hdr, 1);
        } else if (strcmp(target, "/api/media/download") == 0) {
            char mpath[512];
            extract_query_param(query, "path", mpath, sizeof(mpath));
            handle_api_media_file(fd, mpath, NULL, 0);
        } else if (strcmp(target, "/ws/video") == 0 && ws_key[0]) {
            if (handle_ws_video(fd, ws_key) > 0) keep_open = 1;
        } else {
            send_api_error(fd, 404, "api_not_found", "Unknown API route.", NULL, "app_server");
        }
    } else if (strcmp(method, "POST") == 0) {
        if (strcmp(target, "/api/photo") == 0 ||
            strcmp(target, "/api/record/start") == 0 ||
            strcmp(target, "/api/record/stop") == 0) {
            send_api_error(
                fd,
                403,
                "sd_capture_unverified",
                "MicroSD photo/video capture is disabled until verified with a microSD card.",
                "No capture command was sent to the drone.",
                "microsd_capture"
            );
        } else if (strcmp(target, "/api/settings") == 0) {
            send_api_error(
                fd,
                403,
                "settings_write_unverified",
                "Camera setting writes are disabled until verified on live hardware.",
                "No setting command was sent to the drone.",
                "settings_write"
            );
        } else {
            send_api_error(fd, 404, "api_not_found", "Unknown POST route.", NULL, "app_server");
        }
    } else {
        send_api_error(fd, 400, "unsupported_method", "Unsupported HTTP method.", NULL, "app_server");
    }

    if (!keep_open) close(fd);
    return NULL;
}

int main(int argc, char **argv) {
    for (int i = 1; i + 1 < argc; i++) {
        if (strcmp(argv[i], "--drone-ip") == 0) snprintf(g_cfg.drone_ip, sizeof(g_cfg.drone_ip), "%s", argv[++i]);
        else if (strcmp(argv[i], "--port") == 0) g_cfg.http_port = atoi(argv[++i]);
        else if (strcmp(argv[i], "--bind-80-ip") == 0) snprintf(g_cfg.bind_80_ip, sizeof(g_cfg.bind_80_ip), "%s", argv[++i]);
        else if (strcmp(argv[i], "--www") == 0) snprintf(g_cfg.www_path, sizeof(g_cfg.www_path), "%s", argv[++i]);
        else if (strcmp(argv[i], "--rtp-port") == 0) g_cfg.rtp_port = atoi(argv[++i]);
        else if (strcmp(argv[i], "--telem-bind") == 0) snprintf(g_cfg.telem_bind, sizeof(g_cfg.telem_bind), "%s", argv[++i]);
        else if (strcmp(argv[i], "--amba-port") == 0) g_cfg.amba_port = atoi(argv[++i]);
        else if (strcmp(argv[i], "--media-port") == 0) g_cfg.media_port = atoi(argv[++i]);
        else if (strcmp(argv[i], "--rtsp-port") == 0) g_cfg.rtsp_port = atoi(argv[++i]);
        else if (strcmp(argv[i], "--telem-port-flight") == 0) g_cfg.telem_port_flight = atoi(argv[++i]);
        else if (strcmp(argv[i], "--telem-port-remote") == 0) g_cfg.telem_port_remote = atoi(argv[++i]);
    }
    signal(SIGPIPE, SIG_IGN);

    int lfd = create_listen_socket(NULL, g_cfg.http_port);
    if (lfd < 0) {
        perror("listen http_port");
        return 1;
    }
    int lfd80 = -1;
    if (g_cfg.bind_80_ip[0] && strcmp(g_cfg.bind_80_ip, "-") != 0) {
        lfd80 = create_listen_socket(g_cfg.bind_80_ip, 80);
    }

    pthread_t t_th;
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    pthread_attr_setstacksize(&attr, 128 * 1024);
    pthread_create(&t_th, &attr, telemetry_thread, NULL);
    pthread_attr_destroy(&attr);

    fprintf(stderr, "faith_httpd listening on :%d%s (drone=%s, rtp=%d)\n",
            g_cfg.http_port, lfd80 >= 0 ? " + :80" : "", g_cfg.drone_ip, g_cfg.rtp_port);

    while (g_running) {
        fd_set rfds;
        FD_ZERO(&rfds);
        FD_SET(lfd, &rfds);
        int maxfd = lfd;
        if (lfd80 >= 0) {
            FD_SET(lfd80, &rfds);
            if (lfd80 > maxfd) maxfd = lfd80;
        }
        struct timeval tv = {1, 0};
        int rc = select(maxfd + 1, &rfds, NULL, NULL, &tv);
        if (rc <= 0) continue;

        int fds[2] = {lfd, lfd80};
        for (int i = 0; i < 2; i++) {
            if (fds[i] < 0 || !FD_ISSET(fds[i], &rfds)) continue;
            int cfd = accept(fds[i], NULL, NULL);
            if (cfd < 0) continue;
            pthread_t c_th;
            pthread_attr_t cattr;
            pthread_attr_init(&cattr);
            pthread_attr_setdetachstate(&cattr, PTHREAD_CREATE_DETACHED);
            pthread_attr_setstacksize(&cattr, 256 * 1024);
            if (pthread_create(&c_th, &cattr, client_thread, (void *)(intptr_t)cfd) != 0) {
                close(cfd);
            }
            pthread_attr_destroy(&cattr);
        }
    }
    close(lfd);
    if (lfd80 >= 0) close(lfd80);
    return 0;
}
