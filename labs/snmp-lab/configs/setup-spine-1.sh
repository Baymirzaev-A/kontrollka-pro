#!/bin/bash
set -e
ip link set lo up
ip addr replace 10.0.0.1/32 dev lo
ip link set eth2 mtu 9100 up
ip addr replace 192.168.1.0/31 dev eth2
echo "admin:${LAB_SSH_PASSWORD:-admin}" | chpasswd
mkdir -p /var/agentx
/usr/sbin/snmpd -Lf /var/log/snmpd.log -p /run/snmpd.pid
sleep 1
# LLDP только на data-портах: eth0 (mgmt) не должен светиться в топологии
/usr/sbin/lldpd -x -I eth2