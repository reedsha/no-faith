#include <arpa/inet.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

int main(int argc, char **argv) {
    const char *ip = argc > 1 ? argv[1] : "172.50.10.1";
    int start = argc > 2 ? atoi(argv[2]) : 1;
    int end = argc > 3 ? atoi(argv[3]) : 20000;
    unsigned char mav_hb[] = {0xfe,0x09,0x00,0xff,0xbe,0x00,0x00,0x00,0x00,0x00,0x06,0x08,0xc0,0x00,0x03,0x91,0x45};
    for (int p = start; p <= end; p++) {
        int s = socket(AF_INET, SOCK_DGRAM, 0);
        struct sockaddr_in a;
        memset(&a, 0, sizeof(a));
        a.sin_family = AF_INET;
        a.sin_port = htons(p);
        inet_aton(ip, &a.sin_addr);
        connect(s, (struct sockaddr*)&a, sizeof(a));
        send(s, mav_hb, sizeof(mav_hb), 0);
        usleep(300);
        unsigned char buf[256];
        int r = recv(s, buf, sizeof(buf), MSG_DONTWAIT);
        if (r > 0) {
            printf("OPEN_REPLY port %d len=%d hex=%02x%02x%02x%02x\n", p, r, buf[0], buf[1], buf[2], buf[3]);
        } else if (r < 0 && errno != ECONNREFUSED) {
            // Try second send/recv to catch async ICMP unreachable
            send(s, mav_hb, sizeof(mav_hb), 0);
            usleep(600);
            r = recv(s, buf, sizeof(buf), MSG_DONTWAIT);
            if (r > 0) {
                printf("OPEN_REPLY2 port %d len=%d hex=%02x%02x%02x%02x\n", p, r, buf[0], buf[1], buf[2], buf[3]);
            } else if (errno != ECONNREFUSED) {
                printf("OPEN_OR_SILENT port %d errno=%d\n", p, errno);
            }
        }
        close(s);
    }
    return 0;
}
