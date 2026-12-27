#!/bin/sh
# The micro-VM guests' network links (docs/sandboxing.md § Micro-VM isolation), made as ROOT at
# container start so the engine, running as the image's own user, opens one without any privilege:
# N taps owned by that user, one /30 each in 192.168.250.0/24 (slot i: guest .4i+2 behind gateway
# .4i+1, the addresses launch.py computes), NAT out, DNS forwarded through each gateway.
# A guest reaches what a jailed util reaches — the internet and this host's other containers —
# and nothing on THIS container but DNS, and no other guest. Rules live in chains of their own,
# emptied and refilled on every start, so a restart never stacks a second copy.
set -eu
user="$(cat /etc/rsched-user)"
N=${RSCHED_VM_TAPS:-6}
listen=""
i=0
while [ "$i" -lt "$N" ]; do
  tap="rsvm$i"
  gw="192.168.250.$((4 * i + 1))"
  ip link show "$tap" >/dev/null 2>&1 || ip tuntap add dev "$tap" mode tap user "$user"
  ip addr replace "$gw/30" dev "$tap"
  ip link set "$tap" up
  listen="$listen --listen-address=$gw"
  i=$((i + 1))
done
for chain in RSVM-FWD RSVM-IN; do
  iptables -N "$chain" 2>/dev/null || iptables -F "$chain"
done
iptables -C FORWARD -j RSVM-FWD 2>/dev/null || iptables -I FORWARD -j RSVM-FWD
iptables -C INPUT -i rsvm+ -j RSVM-IN 2>/dev/null || iptables -I INPUT -i rsvm+ -j RSVM-IN
iptables -A RSVM-FWD -o rsvm+ -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
iptables -A RSVM-FWD -o rsvm+ -j DROP
iptables -A RSVM-FWD -i rsvm+ -j ACCEPT
iptables -A RSVM-IN -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
iptables -A RSVM-IN -p udp --dport 53 -j ACCEPT
iptables -A RSVM-IN -p tcp --dport 53 -j ACCEPT
iptables -A RSVM-IN -j DROP
iptables -t nat -C POSTROUTING -s 192.168.250.0/24 ! -o rsvm+ -j MASQUERADE 2>/dev/null \
  || iptables -t nat -A POSTROUTING -s 192.168.250.0/24 ! -o rsvm+ -j MASQUERADE
# shellcheck disable=SC2086 — one --listen-address per tap
dnsmasq --resolv-file=/etc/resolv.conf --no-hosts --bind-interfaces $listen --user=nobody \
  --pid-file=/run/rsched-vm-dnsmasq.pid
echo "rsched-vm: $N guest link(s) ready"
