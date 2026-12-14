-- Santé Plus : sécurité SQL de la base santeplus_primary
USE `santeplus_primary`;

-- Journal d'audit en ajout seul
DROP TRIGGER IF EXISTS trg_audit_no_update;
DROP TRIGGER IF EXISTS trg_audit_no_delete;
CREATE TRIGGER trg_audit_no_update BEFORE UPDATE ON audit_evenement FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Journal d''audit protégé : modification interdite';
CREATE TRIGGER trg_audit_no_delete BEFORE DELETE ON audit_evenement FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Journal d''audit protégé : suppression interdite';

-- Vues restreintes
CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_patient_identite_minimale AS SELECT p.identifiant, p.nom, p.prenom, p.date_naissance, p.sexe, p.telephone, s.nom AS site_dernier_acte, p.date_dernier_acte FROM patient p LEFT JOIN site s ON s.id = p.dernier_site_id WHERE p.actif = 1;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_patient_soins AS SELECT p.identifiant, p.nom, p.prenom, p.date_naissance, p.sexe, p.groupe_sanguin, (SELECT GROUP_CONCAT(a.libelle SEPARATOR ', ') FROM antecedent a WHERE a.patient_id = p.id AND a.type = 'allergie') AS allergies, (SELECT CONCAT(h.service, ' ch.', h.chambre, ' lit ', h.lit) FROM hospitalisation h WHERE h.patient_id = p.id AND h.statut = 'en_cours' LIMIT 1) AS sejour_en_cours FROM patient p WHERE p.actif = 1;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_dossier_consultations AS SELECT c.id, p.identifiant, c.date_heure, c.motif, c.diagnostic, c.conclusion, CONCAT(u.first_name, ' ', u.last_name) AS medecin, s.nom AS site FROM consultation c JOIN patient p ON p.id = c.patient_id JOIN personnel u ON u.id = c.medecin_id JOIN site s ON s.id = c.site_id;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_facturation AS SELECT f.numero, f.date_emission, f.statut, f.montant_total, f.montant_paye, p.identifiant, p.nom, p.prenom, s.nom AS site FROM facture f JOIN patient p ON p.id = f.patient_id JOIN site s ON s.id = f.site_id;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_audit_facturation AS SELECT horodatage, username, site_code, action, object_id, patient_identifiant, resultat, details FROM audit_evenement WHERE object_type IN ('facture', 'paiement');
CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_indicateurs_sites AS SELECT s.code, s.nom, s.capacite_lits, (SELECT COUNT(*) FROM patient p WHERE p.site_creation_id = s.id) AS patients_enregistres, (SELECT COUNT(*) FROM consultation c WHERE c.site_id = s.id AND c.date_heure >= NOW() - INTERVAL 30 DAY) AS consultations_30j, (SELECT COUNT(*) FROM hospitalisation h WHERE h.site_id = s.id AND h.statut = 'en_cours') AS lits_occupes, (SELECT COALESCE(SUM(pa.montant), 0) FROM paiement pa WHERE pa.site_id = s.id AND pa.date_paiement >= DATE_FORMAT(NOW(), '%Y-%m-01')) AS encaissements_mois FROM site s;

-- Rôles
CREATE ROLE IF NOT EXISTS sp_role_medecin;
CREATE ROLE IF NOT EXISTS sp_role_infirmier;
CREATE ROLE IF NOT EXISTS sp_role_caissier;
CREATE ROLE IF NOT EXISTS sp_role_admin;
CREATE ROLE IF NOT EXISTS sp_role_direction;
CREATE ROLE IF NOT EXISTS sp_role_application;

-- Privilèges (GRANT / REVOKE)
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`antecedent` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`auth_group` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`auth_group_permissions` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`auth_permission` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`consultation` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`django_content_type` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`django_migrations` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`examen` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`facture` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`hospitalisation` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`ligne_facture` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`paiement` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`patient` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`personnel` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`personnel_groups` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`personnel_user_permissions` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`prescription` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`prestation` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`replication_journal` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`site` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`soin_infirmier` TO sp_role_application;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.`type_examen` TO sp_role_application;
GRANT SELECT ON `santeplus_primary`.v_dossier_consultations TO sp_role_medecin;
GRANT SELECT ON `santeplus_primary`.v_patient_soins TO sp_role_medecin;
GRANT SELECT ON `santeplus_primary`.v_facturation TO sp_role_medecin;
GRANT SELECT, INSERT, UPDATE ON `santeplus_primary`.patient TO sp_role_medecin;
GRANT SELECT, INSERT ON `santeplus_primary`.antecedent TO sp_role_medecin;
GRANT SELECT, INSERT, UPDATE ON `santeplus_primary`.consultation TO sp_role_medecin;
GRANT SELECT, INSERT, UPDATE ON `santeplus_primary`.examen TO sp_role_medecin;
GRANT SELECT, INSERT, UPDATE ON `santeplus_primary`.prescription TO sp_role_medecin;
GRANT SELECT, INSERT, UPDATE ON `santeplus_primary`.hospitalisation TO sp_role_medecin;
GRANT SELECT ON `santeplus_primary`.soin_infirmier TO sp_role_medecin;
GRANT SELECT ON `santeplus_primary`.type_examen TO sp_role_medecin;
GRANT SELECT ON `santeplus_primary`.site TO sp_role_medecin;
GRANT SELECT ON `santeplus_primary`.v_patient_soins TO sp_role_infirmier;
GRANT SELECT ON `santeplus_primary`.v_dossier_consultations TO sp_role_infirmier;
GRANT SELECT ON `santeplus_primary`.examen TO sp_role_infirmier;
GRANT SELECT ON `santeplus_primary`.prescription TO sp_role_infirmier;
GRANT UPDATE (statut, date_cloture, cloture_par_id, motif_cloture, version, updated_at) ON `santeplus_primary`.prescription TO sp_role_infirmier;
GRANT SELECT ON `santeplus_primary`.hospitalisation TO sp_role_infirmier;
GRANT SELECT, INSERT ON `santeplus_primary`.soin_infirmier TO sp_role_infirmier;
GRANT SELECT ON `santeplus_primary`.type_examen TO sp_role_infirmier;
GRANT SELECT ON `santeplus_primary`.site TO sp_role_infirmier;
GRANT SELECT ON `santeplus_primary`.v_patient_identite_minimale TO sp_role_caissier;
GRANT SELECT ON `santeplus_primary`.v_facturation TO sp_role_caissier;
GRANT SELECT ON `santeplus_primary`.v_audit_facturation TO sp_role_caissier;
GRANT SELECT, INSERT, UPDATE ON `santeplus_primary`.facture TO sp_role_caissier;
GRANT SELECT, INSERT ON `santeplus_primary`.ligne_facture TO sp_role_caissier;
GRANT SELECT, INSERT ON `santeplus_primary`.paiement TO sp_role_caissier;
GRANT SELECT ON `santeplus_primary`.prestation TO sp_role_caissier;
GRANT SELECT ON `santeplus_primary`.site TO sp_role_caissier;
GRANT SELECT, INSERT, UPDATE ON `santeplus_primary`.personnel TO sp_role_admin;
GRANT SELECT, INSERT, UPDATE ON `santeplus_primary`.site TO sp_role_admin;
GRANT SELECT, INSERT, UPDATE ON `santeplus_primary`.type_examen TO sp_role_admin;
GRANT SELECT, INSERT, UPDATE ON `santeplus_primary`.prestation TO sp_role_admin;
GRANT SELECT ON `santeplus_primary`.audit_evenement TO sp_role_admin;
GRANT SELECT ON `santeplus_primary`.replication_journal TO sp_role_admin;
GRANT SELECT ON `santeplus_primary`.v_indicateurs_sites TO sp_role_direction;
GRANT SELECT ON `santeplus_primary`.audit_evenement TO sp_role_direction;
GRANT SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.audit_evenement TO sp_role_application;
REVOKE IF EXISTS UPDATE, DELETE ON `santeplus_primary`.audit_evenement FROM sp_role_application;
REVOKE IF EXISTS SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.consultation FROM sp_role_caissier;
REVOKE IF EXISTS SELECT, INSERT, UPDATE, DELETE ON `santeplus_primary`.patient FROM sp_role_caissier;
REVOKE IF EXISTS UPDATE, DELETE ON `santeplus_primary`.audit_evenement FROM sp_role_admin;

-- Exemple de compte nominatif d'exploitation
-- CREATE USER 'prenom.nom'@'10.0.%' IDENTIFIED BY '<mot de passe robuste>' PASSWORD EXPIRE INTERVAL 90 DAY FAILED_LOGIN_ATTEMPTS 5 PASSWORD_LOCK_TIME 1;
-- GRANT sp_role_direction TO 'prenom.nom'@'10.0.%'; SET DEFAULT ROLE sp_role_direction TO 'prenom.nom'@'10.0.%';
