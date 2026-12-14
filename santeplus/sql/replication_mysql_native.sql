-- Santé Plus : réplication native MySQL 8 (déploiement sur deux serveurs distincts, Douala → Yaoundé)
-- Le prototype applique une réplication logique applicative sur une seule instance ;
-- en production, la même topologie primaire/réplique s'appuie sur la réplication GTID ci-dessous.

-- my.cnf du primaire (Douala)
--   [mysqld]
--   server_id = 1
--   log_bin = mysql-bin
--   binlog_format = ROW
--   gtid_mode = ON
--   enforce_gtid_consistency = ON
--   auto_increment_increment = 2
--   auto_increment_offset = 1
--   require_secure_transport = ON

-- my.cnf de la réplique (Yaoundé)
--   [mysqld]
--   server_id = 2
--   log_bin = mysql-bin
--   gtid_mode = ON
--   enforce_gtid_consistency = ON
--   auto_increment_increment = 2
--   auto_increment_offset = 2
--   read_only = ON
--   super_read_only = ON
--   relay_log_recovery = ON

-- Sur le primaire : compte technique dédié, limité au flux de réplication et chiffré
CREATE USER IF NOT EXISTS 'sp_replication'@'10.20.%' IDENTIFIED BY '<mot de passe robuste>' REQUIRE SSL;
GRANT REPLICATION SLAVE ON *.* TO 'sp_replication'@'10.20.%';

-- Sur la réplique : initialisation depuis une sauvegarde cohérente puis démarrage
CHANGE REPLICATION SOURCE TO
  SOURCE_HOST = 'db-douala.santeplus.local',
  SOURCE_PORT = 3306,
  SOURCE_USER = 'sp_replication',
  SOURCE_PASSWORD = '<mot de passe robuste>',
  SOURCE_AUTO_POSITION = 1,
  SOURCE_SSL = 1;
START REPLICA;

-- Supervision (retard, erreurs, état des fils d'exécution)
SHOW REPLICA STATUS\G
SELECT CHANNEL_NAME, SERVICE_STATE, LAST_ERROR_NUMBER, LAST_ERROR_MESSAGE
FROM performance_schema.replication_applier_status_by_worker;

-- Bascule contrôlée (primaire indisponible)
STOP REPLICA;
RESET REPLICA ALL;
SET GLOBAL super_read_only = OFF;
SET GLOBAL read_only = OFF;

-- Retour à la normale : l'ancien primaire devient réplique du nouveau primaire, puis bascule inverse planifiée
-- CHANGE REPLICATION SOURCE TO SOURCE_HOST = 'db-yaounde.santeplus.local', SOURCE_AUTO_POSITION = 1, ...;
