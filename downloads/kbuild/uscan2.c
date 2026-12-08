#include <arpa/inet.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

int main(void) {
    int ports[] = {
        3020, 5000, 5001, 5555, 6000, 6666, 6789, 7000, 7777, 7878,
        8000, 8080, 8800, 8808, 8888, 9000, 9001, 9999,
        10000, 10001, 10002, 10005, 10006, 12345, 14550, 14551, 14555, 20000
    };
    unsigned char mav_hb[] = {0xfe,0x09,0x00,0xff,0xbe,0x00,0x00,0x00,0x00,0x00,0x06,0x08,0xc0,0x00,0x03,0x91,0x45};
    int n = sizeof(ports)/sizeof(ports[0]);
    for (int i = 0; i < n; i++) {
        int p = ports[i];
        int s = socket(AF_INET, SOCK_DGRAM, 0);
        struct sockaddr_in a;
        memset(&a, 0, sizeof(a));
        a.sin_family = AF_INET;
        a.sin_port = htons(p);
        inet_aton("172.50.10.1", &a.sin_addr);
        connect(s, (struct sockaddr*)&a, sizeof(a));
        send(s, mav_hb, sizeof(mav_hb), 0);
        usleep(30000);
        unsigned char buf[256];
        int r = recv(s, buf, sizeof(buf), MSG_DONTWAIT);
        if (r > 0) {
            printf("REPLY port %d len=%d\n", p, r);
        } else if (errno == ECONNREFUSED) {
            printf("CLOSED port %d\n", p);
        } else {
            printf("OPEN_SILENT port %d errno=%d\n", p, errno);
        }
        close(s);
    }
    return 0;
}
