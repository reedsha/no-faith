#!/bin/sh
exec >/tmp/watch.log 2>&1
HOST_IP="192.168.1.167"
BRIDGE_IP="192.168.1.250"
DRONE_IP="172.50.10.1"
REMOTE_IP="172.50.10.254"
TEE_IP_FILE="/tmp/tty_tee_ip"

log() {
  echo "[$(cut -d' ' -f1 /proc/uptime 2>/dev/null || echo 0)] $*"
}

sleep 8

stop_stock_proxy() {
  killall dnsmasq usb_daemon proxyserver 2>/dev/null
  sleep 1
  killall -9 dnsmasq usb_daemon proxyserver 2>/dev/null
}

ensure_core_daemons() {
  if ! ps | grep -q "[t]ty_bridge"; then
    if [ -x /root/bridge/tty_bridge ]; then
      (/root/bridge/tty_bridge "$DRONE_IP" - </dev/null >/dev/null 2>>/tmp/tty_bridge.log &)
      log "started tty_bridge"
    fi
  fi
  if ! ps | grep -q "[f]aith_httpd"; then
    if [ -x /root/bridge/faith_httpd ]; then
      (/root/bridge/faith_httpd --drone-ip "$DRONE_IP" --port 8080 --bind-80-ip "$REMOTE_IP" --www /root/bridge/index.html --rtp-port 50002 </dev/null >/tmp/faith_httpd.log 2>&1 &)
      log "started faith_httpd"
    fi
  fi
  if ! ps | grep -q "[u]sbmuxd"; then
    if [ -x /usbproxy/depends/usbmuxd ]; then
      mkdir -p /var/lib/lockdown
      (LD_LIBRARY_PATH=/usbproxy/depends /usbproxy/depends/usbmuxd -p </dev/null >/dev/null 2>&1 &)
      log "started usbmuxd"
    fi
  fi
  if ! ps | grep -q "[u]sb_tunnel"; then
    if [ -x /root/bridge/usb_tunnel ]; then
      (/root/bridge/usb_tunnel --target 127.0.0.1:8080 --usb-port 1-1.1 --ios-port 23456 </dev/null >/tmp/usb_tunnel.log 2>&1 &)
      log "started usb_tunnel"
    fi
  fi
}

add_eth_to_bridge() {
  for i in eth1 eth2 usb1; do
    if [ -d "/sys/class/net/$i" ] && [ ! -d "/sys/class/net/br0/brif/$i" ]; then
      ifconfig "$i" up 2>/dev/null
      brctl stp br0 off 2>/dev/null
      brctl setfd br0 0 2>/dev/null
      brctl addif br0 "$i" 2>/dev/null
      log "added $i to br0"
    fi
  done
}

start_network_relays() {
  killall socat 2>/dev/null
  sleep 1
  killall -9 socat 2>/dev/null
  if [ "$1" = "router" ]; then
    echo "$HOST_IP" > "$TEE_IP_FILE"
    (socat TCP-LISTEN:7878,bind="$BRIDGE_IP",fork,reuseaddr TCP:"$DRONE_IP":7878 </dev/null >/dev/null 2>&1 &)
    (socat TCP-LISTEN:80,bind="$BRIDGE_IP",fork,reuseaddr TCP:"$DRONE_IP":80 </dev/null >/dev/null 2>&1 &)
    (socat TCP-LISTEN:554,bind="$BRIDGE_IP",fork,reuseaddr TCP:"$DRONE_IP":554 </dev/null >/dev/null 2>&1 &)
    (socat -u UDP4-RECV:50000,bind="$REMOTE_IP",reuseaddr UDP4-SENDTO:"$HOST_IP":50000 </dev/null >/dev/null 2>&1 &)
  else
    rm -f "$TEE_IP_FILE"
  fi
}

configure_link_mode() {
  # Stop only dnsmasq before probing so only an external router DHCP server answers.
  # Never kill tty_bridge or faith_httpd here: flight link must stay uninterrupted.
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
  log "eth1 carrier=$(cat /sys/class/net/eth1/carrier 2>/dev/null || echo none) after ${c}s"
  sleep 1

  # Non-destructive DHCP probe: router present => LAN dev mode; no router => direct point-to-point DHCP server
  if udhcpc -i br0 -n -q -t 5 -T 2 -s /bin/true; then
    log "Mode: router LAN ($BRIDGE_IP)"
    ifconfig br0:1 "$BRIDGE_IP" netmask 255.255.255.0 up
    start_network_relays router
  else
    log "Mode: direct point-to-point ($REMOTE_IP DHCP)"
    ip addr del "$BRIDGE_IP/24" dev br0 2>/dev/null || ifconfig br0:1 0.0.0.0 2>/dev/null
    sleep 1
    if [ -f /root/bridge/dnsmasq.conf ]; then
      dnsmasq -C /root/bridge/dnsmasq.conf
    fi
    start_network_relays direct
  fi
}

rm -f "$TEE_IP_FILE"
stop_stock_proxy
ensure_core_daemons
log "standalone flight bridge ready"

RTL_LOADED=0
PREV_CARRIER="0"
while true; do
  ensure_core_daemons
  if [ "$RTL_LOADED" = "0" ]; then
    for d in /sys/bus/usb/devices/*; do
      [ -f "$d/idVendor" ] || continue
      v=$(cat "$d/idVendor" 2>/dev/null)
      p=$(cat "$d/idProduct" 2>/dev/null)
      if [ "$v" = "0bda" ] && [ "$p" = "8153" ]; then
        log "RTL8153 detected at $d"
        lsmod | grep -q "^r8153_cdc " || insmod /root/bridge/r8153_cdc.ko
        log "insmod rc=$?"
        sleep 1
        RTL_LOADED=1
        break
      fi
    done
  fi
  add_eth_to_bridge
  CUR_CARRIER=$(cat /sys/class/net/eth1/carrier 2>/dev/null || echo 0)
  if [ "$PREV_CARRIER" = "0" ] && [ "$CUR_CARRIER" = "1" ]; then
    log "Ethernet link up (eth1 carrier 0->1) -> probing mode"
    configure_link_mode
    CUR_CARRIER=$(cat /sys/class/net/eth1/carrier 2>/dev/null || echo 0)
  elif [ "$PREV_CARRIER" = "1" ] && [ "$CUR_CARRIER" = "0" ]; then
    log "Ethernet link down (eth1 carrier 1->0)"
  fi
  PREV_CARRIER="$CUR_CARRIER"
  sleep 2
done
