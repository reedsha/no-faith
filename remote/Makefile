CC_ARM ?= arm-linux-gnueabihf-gcc
CC_HOST ?= gcc
CFLAGS = -Wall -Wextra -O2 -Os -pthread

all: build/tty_bridge build/faith_httpd build/usb_tunnel

build/tty_bridge: tty_bridge.c
	@mkdir -p build
	$(CC_ARM) $(CFLAGS) -static -s -o $@ $<

build/faith_httpd: faith_httpd.c
	@mkdir -p build
	$(CC_ARM) $(CFLAGS) -static -s -o $@ $<

build/usb_tunnel: usb_tunnel.c
	@mkdir -p build
	$(CC_ARM) $(CFLAGS) -static -s -o $@ $<

host: faith_httpd.c usb_tunnel.c
	@mkdir -p build
	$(CC_HOST) $(CFLAGS) -o build/faith_httpd_host faith_httpd.c
	$(CC_HOST) $(CFLAGS) -o build/usb_tunnel_host usb_tunnel.c

clean:
	rm -rf build
