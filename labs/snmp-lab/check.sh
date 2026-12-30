#!/bin/bash
# Проверка результатов сбора DARIA: ClickHouse + Neo4j.
# Запуск на хосте с контейнерами kontrollka: bash check.sh
set -a
. "$(dirname "$0")/../../.env" 2>/dev/null
set +a
CH_PASS="${CLICKHOUSE_PASSWORD:-changeme}"
echo "=== CLICKHOUSE SNAPSHOTS ==="
docker exec kontrollka_clickhouse clickhouse-client --user kontrollka --password "$CH_PASS" --query "SELECT ip, vendor, interfaces_count, sysname, last_collected FROM kontrollka_metrics.device_snapshots ORDER BY last_collected DESC LIMIT 6 FORMAT PrettyCompact"
echo "=== LEAF-1 INTERFACES ==="
docker exec kontrollka_clickhouse clickhouse-client --user kontrollka --password "$CH_PASS" --query "SELECT interface_name, interface_index, interface_type, speed, admin_status, oper_status FROM kontrollka_metrics.interface_history WHERE device_ip='172.18.0.103' FORMAT PrettyCompact"
echo "=== NEO4J TOPOLOGY ==="
PASS=$(docker exec kontrollka_neo4j sh -c 'echo $NEO4J_AUTH' | cut -d/ -f2)
docker exec kontrollka_neo4j cypher-shell -u neo4j -p "$PASS" "MATCH (d:Device)-[r:CONNECTS_TO]->(n:Device) RETURN d.sysname AS src, r.local_port AS local_port, n.sysname AS dst, r.remote_port AS remote_port, r.protocol AS protocol ORDER BY src, local_port"
echo "=== GHOST NODES ==="
docker exec kontrollka_neo4j cypher-shell -u neo4j -p "$PASS" "MATCH (n:Device) WHERE n.unresolved = true RETURN n.ip AS ip, n.sysname AS sysname"