import secrets

import MySQLdb
from django.conf import settings
from django.db import connections

ROLES = ["sp_role_medecin", "sp_role_infirmier", "sp_role_caissier", "sp_role_admin", "sp_role_direction", "sp_role_application"]

TRIGGERS = [
    "DROP TRIGGER IF EXISTS trg_audit_no_update",
    "DROP TRIGGER IF EXISTS trg_audit_no_delete",
    "CREATE TRIGGER trg_audit_no_update BEFORE UPDATE ON audit_evenement FOR EACH ROW "
    "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Journal d''audit protégé : modification interdite'",
    "CREATE TRIGGER trg_audit_no_delete BEFORE DELETE ON audit_evenement FOR EACH ROW "
    "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Journal d''audit protégé : suppression interdite'",
]

VIEWS = [
    """CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_patient_identite_minimale AS
       SELECT p.identifiant, p.nom, p.prenom, p.date_naissance, p.sexe, p.telephone,
              s.nom AS site_dernier_acte, p.date_dernier_acte
       FROM patient p LEFT JOIN site s ON s.id = p.dernier_site_id
       WHERE p.actif = 1""",
    """CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_patient_soins AS
       SELECT p.identifiant, p.nom, p.prenom, p.date_naissance, p.sexe, p.groupe_sanguin,
              (SELECT GROUP_CONCAT(a.libelle SEPARATOR ', ') FROM antecedent a
                WHERE a.patient_id = p.id AND a.type = 'allergie') AS allergies,
              (SELECT CONCAT(h.service, ' ch.', h.chambre, ' lit ', h.lit) FROM hospitalisation h
                WHERE h.patient_id = p.id AND h.statut = 'en_cours' LIMIT 1) AS sejour_en_cours
       FROM patient p WHERE p.actif = 1""",
    """CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_dossier_consultations AS
       SELECT c.id, p.identifiant, c.date_heure, c.motif, c.diagnostic, c.conclusion,
              CONCAT(u.first_name, ' ', u.last_name) AS medecin, s.nom AS site
       FROM consultation c
       JOIN patient p ON p.id = c.patient_id
       JOIN personnel u ON u.id = c.medecin_id
       JOIN site s ON s.id = c.site_id""",
    """CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_facturation AS
       SELECT f.numero, f.date_emission, f.statut, f.montant_total, f.montant_paye,
              p.identifiant, p.nom, p.prenom, s.nom AS site
       FROM facture f JOIN patient p ON p.id = f.patient_id JOIN site s ON s.id = f.site_id""",
    """CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_audit_facturation AS
       SELECT horodatage, username, site_code, action, object_id, patient_identifiant, resultat, details
       FROM audit_evenement WHERE object_type IN ('facture', 'paiement')""",
    """CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_indicateurs_sites AS
       SELECT s.code, s.nom, s.capacite_lits,
              (SELECT COUNT(*) FROM patient p WHERE p.site_creation_id = s.id) AS patients_enregistres,
              (SELECT COUNT(*) FROM consultation c WHERE c.site_id = s.id
                 AND c.date_heure >= NOW() - INTERVAL 30 DAY) AS consultations_30j,
              (SELECT COUNT(*) FROM hospitalisation h WHERE h.site_id = s.id AND h.statut = 'en_cours') AS lits_occupes,
              (SELECT COALESCE(SUM(pa.montant), 0) FROM paiement pa WHERE pa.site_id = s.id
                 AND pa.date_paiement >= DATE_FORMAT(NOW(), '%Y-%m-01')) AS encaissements_mois
       FROM site s""",
]


def grants(db, tables):
    q = f"`{db}`"
    application = [
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {q}.`{t}` TO sp_role_application" for t in tables if t != "audit_evenement"
    ]
    return application + [
        f"GRANT SELECT ON {q}.v_dossier_consultations TO sp_role_medecin",
        f"GRANT SELECT ON {q}.v_patient_soins TO sp_role_medecin",
        f"GRANT SELECT ON {q}.v_facturation TO sp_role_medecin",
        f"GRANT SELECT, INSERT, UPDATE ON {q}.patient TO sp_role_medecin",
        f"GRANT SELECT, INSERT ON {q}.antecedent TO sp_role_medecin",
        f"GRANT SELECT, INSERT, UPDATE ON {q}.consultation TO sp_role_medecin",
        f"GRANT SELECT, INSERT, UPDATE ON {q}.examen TO sp_role_medecin",
        f"GRANT SELECT, INSERT, UPDATE ON {q}.prescription TO sp_role_medecin",
        f"GRANT SELECT, INSERT, UPDATE ON {q}.hospitalisation TO sp_role_medecin",
        f"GRANT SELECT ON {q}.soin_infirmier TO sp_role_medecin",
        f"GRANT SELECT ON {q}.type_examen TO sp_role_medecin",
        f"GRANT SELECT ON {q}.site TO sp_role_medecin",

        f"GRANT SELECT ON {q}.v_patient_soins TO sp_role_infirmier",
        f"GRANT SELECT ON {q}.v_dossier_consultations TO sp_role_infirmier",
        f"GRANT SELECT ON {q}.examen TO sp_role_infirmier",
        f"GRANT SELECT ON {q}.prescription TO sp_role_infirmier",
        f"GRANT UPDATE (statut, date_cloture, cloture_par_id, motif_cloture, version, updated_at) ON {q}.prescription TO sp_role_infirmier",
        f"GRANT SELECT ON {q}.hospitalisation TO sp_role_infirmier",
        f"GRANT SELECT, INSERT ON {q}.soin_infirmier TO sp_role_infirmier",
        f"GRANT SELECT ON {q}.type_examen TO sp_role_infirmier",
        f"GRANT SELECT ON {q}.site TO sp_role_infirmier",

        f"GRANT SELECT ON {q}.v_patient_identite_minimale TO sp_role_caissier",
        f"GRANT SELECT ON {q}.v_facturation TO sp_role_caissier",
        f"GRANT SELECT ON {q}.v_audit_facturation TO sp_role_caissier",
        f"GRANT SELECT, INSERT, UPDATE ON {q}.facture TO sp_role_caissier",
        f"GRANT SELECT, INSERT ON {q}.ligne_facture TO sp_role_caissier",
        f"GRANT SELECT, INSERT ON {q}.paiement TO sp_role_caissier",
        f"GRANT SELECT ON {q}.prestation TO sp_role_caissier",
        f"GRANT SELECT ON {q}.site TO sp_role_caissier",

        f"GRANT SELECT, INSERT, UPDATE ON {q}.personnel TO sp_role_admin",
        f"GRANT SELECT, INSERT, UPDATE ON {q}.site TO sp_role_admin",
        f"GRANT SELECT, INSERT, UPDATE ON {q}.type_examen TO sp_role_admin",
        f"GRANT SELECT, INSERT, UPDATE ON {q}.prestation TO sp_role_admin",
        f"GRANT SELECT ON {q}.audit_evenement TO sp_role_admin",
        f"GRANT SELECT ON {q}.replication_journal TO sp_role_admin",

        f"GRANT SELECT ON {q}.v_indicateurs_sites TO sp_role_direction",
        f"GRANT SELECT ON {q}.audit_evenement TO sp_role_direction",

        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {q}.audit_evenement TO sp_role_application",
        f"REVOKE IF EXISTS UPDATE, DELETE ON {q}.audit_evenement FROM sp_role_application",
        f"REVOKE IF EXISTS SELECT, INSERT, UPDATE, DELETE ON {q}.consultation FROM sp_role_caissier",
        f"REVOKE IF EXISTS SELECT, INSERT, UPDATE, DELETE ON {q}.patient FROM sp_role_caissier",
        f"REVOKE IF EXISTS UPDATE, DELETE ON {q}.audit_evenement FROM sp_role_admin",
    ]


def apply_schema_objects(alias):
    with connections[alias].cursor() as cursor:
        for statement in TRIGGERS + VIEWS:
            cursor.execute(statement)


def apply_roles():
    statements = [f"CREATE ROLE IF NOT EXISTS {role}" for role in ROLES]
    statements += [f"REVOKE ALL PRIVILEGES, GRANT OPTION FROM {role}" for role in ROLES]
    schemas = ["default"] if settings.NATIVE_REPLICATION else ["default", "replica"]
    with connections["default"].cursor() as cursor:
        for alias in schemas:
            db = settings.DATABASES[alias]["NAME"]
            cursor.execute(
                "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'",
                [db],
            )
            statements += grants(db, [row[0] for row in cursor.fetchall()])
        for statement in statements:
            cursor.execute(statement)
    return len(statements)


TESTS = [
    ("sp_role_medecin", "Lire les consultations", "SELECT COUNT(*) FROM consultation", True),
    ("sp_role_medecin", "Lire les paiements", "SELECT COUNT(*) FROM paiement", False),
    ("sp_role_medecin", "Lire le journal d'audit brut", "SELECT COUNT(*) FROM audit_evenement", False),
    ("sp_role_infirmier", "Lire la vue de soins", "SELECT COUNT(*) FROM v_patient_soins", True),
    ("sp_role_infirmier", "Mettre à jour le statut d'une prescription", "UPDATE prescription SET statut = statut WHERE id = 0", True),
    ("sp_role_infirmier", "Modifier le médicament prescrit", "UPDATE prescription SET medicament = medicament WHERE id = 0", False),
    ("sp_role_infirmier", "Lire les factures", "SELECT COUNT(*) FROM facture", False),
    ("sp_role_caissier", "Lire l'identité minimale", "SELECT COUNT(*) FROM v_patient_identite_minimale", True),
    ("sp_role_caissier", "Lire la table patient complète", "SELECT COUNT(*) FROM patient", False),
    ("sp_role_caissier", "Lire les consultations", "SELECT COUNT(*) FROM consultation", False),
    ("sp_role_caissier", "Lire les factures", "SELECT COUNT(*) FROM facture", True),
    ("sp_role_admin", "Lire les comptes du personnel", "SELECT COUNT(*) FROM personnel", True),
    ("sp_role_admin", "Lire les données cliniques", "SELECT COUNT(*) FROM consultation", False),
    ("sp_role_admin", "Effacer le journal d'audit", "DELETE FROM audit_evenement WHERE id = 0", False),
    ("sp_role_direction", "Lire les indicateurs agrégés", "SELECT COUNT(*) FROM v_indicateurs_sites", True),
    ("sp_role_direction", "Lire la table patient", "SELECT COUNT(*) FROM patient", False),
    ("sp_role_application", "Lire et écrire les données métier", "SELECT COUNT(*) FROM patient", True),
    ("sp_role_application", "Modifier le journal d'audit", "UPDATE audit_evenement SET details = details WHERE id = 0", False),
    ("sp_role_application", "Supprimer dans le journal d'audit", "DELETE FROM audit_evenement WHERE id = 0", False),
]


def run_privilege_tests():
    db = settings.DATABASES["default"]
    hosts = ["localhost", "127.0.0.1", "::1"]
    results = []
    admin = connections["default"]
    for role in ROLES:
        user = f"sp_test_{role.removeprefix('sp_role_')}"
        password = secrets.token_urlsafe(18) + "aA1!"
        with admin.cursor() as cursor:
            for host in hosts:
                cursor.execute(f"DROP USER IF EXISTS '{user}'@'{host}'")
                cursor.execute(f"CREATE USER '{user}'@'{host}' IDENTIFIED BY %s", [password])
                cursor.execute(f"GRANT {role} TO '{user}'@'{host}'")
                cursor.execute(f"SET DEFAULT ROLE {role} TO '{user}'@'{host}'")
        try:
            conn = MySQLdb.connect(
                host=db["HOST"] or "127.0.0.1", port=int(db["PORT"] or 3306), user=user, passwd=password,
                db=db["NAME"], charset="utf8mb4",
            )
            try:
                for test_role, label, sql, expected in TESTS:
                    if test_role != role:
                        continue
                    cur = conn.cursor()
                    try:
                        cur.execute(sql)
                        cur.fetchall()
                        allowed, error = True, ""
                    except MySQLdb.Error as exc:
                        allowed, error = False, str(exc.args[1] if len(exc.args) > 1 else exc)
                    finally:
                        conn.rollback()
                        cur.close()
                    results.append({"role": role, "label": label, "sql": sql, "expected": expected,
                                    "allowed": allowed, "ok": allowed == expected, "error": error})
            finally:
                conn.close()
        finally:
            with admin.cursor() as cursor:
                for host in hosts:
                    cursor.execute(f"DROP USER IF EXISTS '{user}'@'{host}'")
    results.append(_trigger_test())
    return results


def _trigger_test():
    with connections["default"].cursor() as cursor:
        db = settings.DATABASES["default"]["NAME"]
        cursor.execute(f"SELECT MIN(id) FROM `{db}`.audit_evenement")
        first = cursor.fetchone()[0]
        if first is None:
            return {"role": "root (DBA)", "label": "Déclencheur anti-modification du journal", "sql": "—",
                    "expected": False, "allowed": False, "ok": True, "error": "Journal vide"}
        sql = f"UPDATE `{db}`.audit_evenement SET details = details WHERE id = {int(first)}"
        try:
            cursor.execute(sql)
            allowed, error = True, ""
        except Exception as exc:
            allowed, error = False, str(exc)
    return {"role": "root (DBA)", "label": "Déclencheur anti-modification du journal (même pour un DBA)", "sql": sql,
            "expected": False, "allowed": allowed, "ok": not allowed, "error": error}
