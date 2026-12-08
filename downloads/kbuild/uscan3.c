#include <arpa/inet.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

int main(int argc, char **argv) {
    unsigned char mav_hb[] = {0xfe,0x09,0x00,0xff,0xbe,0x00,0x00,0x00,0x00,0x00,0x06,0x08,0xc0,0x00,0x03,0x91,0x45};
    for (int i = 1; i < argc; i++) {
        int p = atoi(argv[i]);
        int s = socket(AF_INET, SOCK_DGRAM, 0);
        struct sockaddr_in a;
        memset(&a, 0, sizeof(a));
        a.sin_family = AF_INET;
        a.sin_port = htons(p);
        inet_aton("172.50.10.1", &a.sin_addr);
        connect(s, (struct sockaddr*)&a, sizeof(a));
        send(s, mav_hb, sizeof(mav_hb), 0);
        usleep(40000);
        unsigned char buf[256];
        int r = recv(s, buf, sizeof(buf), MSG_DONTWAIT);
        if (r > 0) printf("REPLY port %d len=%d\n", p, r);
        else if (errno == ECONNREFUSED) printf("CLOSED port %d\n", p);
        else printf("OPEN_SILENT port %d errno=%d\n", p, errno);
        close(s);
        usleep(100000);
    }
    return 0;
}
