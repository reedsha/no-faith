#!/bin/sh
echo "=== GO.SH START ==="
killall dnsmasq usb_daemon proxyserver 2>/dev/null
cp /mnt/exUDISK/r8153_cdc.ko /tmp/r8153_cdc.ko
cp /mnt/exUDISK/r8152.ko /tmp/r8152.ko
cp /mnt/exUDISK/tty_bridge /tmp/tty_bridge
chmod +x /tmp/tty_bridge
lsmod | grep -q "^r8153_cdc " || insmod /tmp/r8153_cdc.ko
echo "INSMOD_RC=$?"
ifconfig br0:1 192.168.1.250 netmask 255.255.255.0 up
killall socat tty_bridge 2>/dev/null
(/tmp/tty_bridge 172.50.10.1 192.168.1.172 </dev/null >/dev/null 2>&1 &)
(socat TCP-LISTEN:7878,bind=192.168.1.250,fork,reuseaddr TCP:172.50.10.1:7878 </dev/null >/dev/null 2>&1 &)
(socat TCP-LISTEN:80,bind=192.168.1.250,fork,reuseaddr TCP:172.50.10.1:80 </dev/null >/dev/null 2>&1 &)
(socat TCP-LISTEN:554,bind=192.168.1.250,fork,reuseaddr TCP:172.50.10.1:554 </dev/null >/dev/null 2>&1 &)
(socat -u UDP4-RECV:50000,bind=172.50.10.254,reuseaddr UDP4-SENDTO:192.168.1.172:50000 </dev/null >/dev/null 2>&1 &)
(while true; do
  for i in eth1 eth2 usb1; do
    if [ -d "/sys/class/net/$i" ]; then
      ifconfig "$i" up 2>/dev/null
      brctl addif br0 "$i" 2>/dev/null
    fi
  done
  sleep 2
done) </dev/null >/dev/null 2>&1 &
lsmod
echo "=== GO.SH DONE ==="
