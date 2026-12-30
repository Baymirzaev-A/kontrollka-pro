-- Регистрация узлов лабы в реестре kontrollka (psql внутри kontrollka_db)
INSERT INTO devices (name, host, device_type, port, description, purpose, snmp_version, snmp_community)
VALUES
  ('spine-1', '172.18.0.101', 'linux', 22, 'SNMP lab spine-1 (FRR+snmpd)', 'router', 'v2c', 'public'),
  ('spine-2', '172.18.0.102', 'linux', 22, 'SNMP lab spine-2 (FRR+snmpd)', 'router', 'v2c', 'public'),
  ('leaf-1',  '172.18.0.103', 'linux', 22, 'SNMP lab leaf-1 (FRR+snmpd)',  'switch', 'v2c', 'public')
ON CONFLICT (name) DO NOTHING;
SELECT id, name, host, snmp_version, snmp_community FROM devices ORDER BY id;