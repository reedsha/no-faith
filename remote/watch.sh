#!/bin/sh
exec >/tmp/watch.log 2>&1
HOST_IP="192.168.1.172"
BRIDGE_IP="192.168.1.250"
DRONE_IP="172.50.10.1"
REMOTE_IP="172.50.10.254"

sleep 8

add_eth_to_bridge() {
  brctl stp br0 off 2>/dev/null
  brctl setfd br0 0 2>/dev/null
  for i in eth1 eth2 usb1; do
    if [ -d "/sys/class/net/$i" ]; then
      ifconfig "$i" up 2>/dev/null
      brctl addif br0 "$i" 2>/dev/null
    fi
  done
}

start_common_daemons() {
  killall socat tty_bridge faith_httpd 2>/dev/null
  sleep 1
  killall -9 socat tty_bridge faith_httpd 2>/dev/null
  if [ "$1" = "router" ]; then
    [ -x /root/bridge/tty_bridge ] && (/root/bridge/tty_bridge "$DRONE_IP" "$HOST_IP" </dev/null >/dev/null 2>&1 &)
    (socat TCP-LISTEN:7878,bind="$BRIDGE_IP",fork,reuseaddr TCP:"$DRONE_IP":7878 </dev/null >/dev/null 2>&1 &)
    (socat TCP-LISTEN:80,bind="$BRIDGE_IP",fork,reuseaddr TCP:"$DRONE_IP":80 </dev/null >/dev/null 2>&1 &)
    (socat TCP-LISTEN:554,bind="$BRIDGE_IP",fork,reuseaddr TCP:"$DRONE_IP":554 </dev/null >/dev/null 2>&1 &)
    (socat -u UDP4-RECV:50000,bind="$REMOTE_IP",reuseaddr UDP4-SENDTO:"$HOST_IP":50000 </dev/null >/dev/null 2>&1 &)
  else
    [ -x /root/bridge/tty_bridge ] && (/root/bridge/tty_bridge "$DRONE_IP" - </dev/null >/dev/null 2>&1 &)
  fi
  if [ -x /root/bridge/faith_httpd ]; then
    (/root/bridge/faith_httpd --drone-ip "$DRONE_IP" --port 8080 --bind-80-ip "$REMOTE_IP" --www /root/bridge/index.html --rtp-port 50002 </dev/null >/tmp/faith_httpd.log 2>&1 &)
  fi
}

configure_link_mode() {
  # Stop any local dnsmasq before probing so only an external router DHCP server answers
  killall dnsmasq 2>/dev/null
  # Wait up to 10s for eth1 to appear, join br0, and achieve carrier=1
  c=0
  while [ "$c" -lt 10 ]; do
    add_eth_to_bridge
    if [ "$(cat /sys/class/net/eth1/carrier 2>/dev/null)" = "1" ]; then
      break
    fi
    sleep 1
    c=$((c + 1))
  done
  echo "eth1 carrier=$(cat /sys/class/net/eth1/carrier 2>/dev/null || echo none) after ${c}s"
  sleep 1

  # Non-destructive DHCP probe: router present => LAN dev mode; no router => direct point-to-point DHCP server
  if udhcpc -i br0 -n -q -t 5 -T 2 -s /bin/true; then
    echo "Mode: router LAN ($BRIDGE_IP)"
    ifconfig br0:1 "$BRIDGE_IP" netmask 255.255.255.0 up
    start_common_daemons router
  else
    echo "Mode: direct point-to-point ($REMOTE_IP DHCP)"
    ip addr del "$BRIDGE_IP/24" dev br0 2>/dev/null || ifconfig br0:1 0.0.0.0 2>/dev/null
    sleep 1
    if [ -f /root/bridge/dnsmasq.conf ]; then
      dnsmasq -C /root/bridge/dnsmasq.conf
    fi
    start_common_daemons direct
  fi
}

DONE=0
PREV_CARRIER="0"
while true; do
  if [ "$DONE" = "0" ]; then
    for d in /sys/bus/usb/devices/*; do
      [ -f "$d/idVendor" ] || continue
      v=$(cat "$d/idVendor" 2>/dev/null)
      p=$(cat "$d/idProduct" 2>/dev/null)
      if [ "$v" = "0bda" ] && [ "$p" = "8153" ]; then
        echo "RTL8153 detected at $d"
        killall dnsmasq usb_daemon proxyserver usbmuxd 2>/dev/null
        sleep 1
        killall -9 dnsmasq usb_daemon proxyserver usbmuxd 2>/dev/null
        lsmod | grep -q "^r8153_cdc " || insmod /root/bridge/r8153_cdc.ko
        echo "insmod rc=$?"
        sleep 1
        configure_link_mode
        PREV_CARRIER=$(cat /sys/class/net/eth1/carrier 2>/dev/null || echo 0)
        DONE=1
        echo "bridge started"
        break
      fi
    done
  else
    add_eth_to_bridge
    CUR_CARRIER=$(cat /sys/class/net/eth1/carrier 2>/dev/null || echo 0)
    if [ "$PREV_CARRIER" = "0" ] && [ "$CUR_CARRIER" = "1" ]; then
      echo "Ethernet link re-attached -> re-probing mode"
      configure_link_mode
    fi
    PREV_CARRIER="$CUR_CARRIER"
  fi
  sleep 2
done
