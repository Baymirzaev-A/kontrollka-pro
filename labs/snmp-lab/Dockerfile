FROM quay.io/frrouting/frr:containerlab-10.7.1
RUN apk add --no-cache net-snmp lldpd iproute2
COPY snmpd.conf /etc/snmp/snmpd.conf