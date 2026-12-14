from datetime import date, timedelta

from django.db import connections

from apps.continuity.cluster import cluster

QUERIES = {
    "historique": {
        "number": "01",
        "title": "Historique complet d'un patient",
        "subtitle": "Consultations, examens, prescriptions et hospitalisations",
        "capability": "reports.nominative",
        "needs_patient": True,
        "columns": ["Type", "Date", "Libellé", "Statut / détail", "Auteur", "Site"],
        "sql": """
SELECT 'Consultation' AS type_evenement, c.date_heure AS date_evenement, c.motif AS libelle,
       COALESCE(NULLIF(c.diagnostic, ''), '—') AS detail,
       CONCAT(u.first_name, ' ', u.last_name) AS auteur, s.nom AS site
FROM consultation c
JOIN personnel u ON u.id = c.medecin_id
JOIN site s ON s.id = c.site_id
WHERE c.patient_id = %(patient_id)s
UNION ALL
SELECT 'Examen', e.date_prescription, t.libelle, e.statut,
       CONCAT(u.first_name, ' ', u.last_name), s.nom
FROM examen e
JOIN type_examen t ON t.id = e.type_examen_id
JOIN personnel u ON u.id = e.prescripteur_id
JOIN site s ON s.id = e.site_id
WHERE e.patient_id = %(patient_id)s
UNION ALL
SELECT 'Prescription', p.date_prescription, p.medicament, CONCAT(p.posologie, ' — ', p.statut),
       CONCAT(u.first_name, ' ', u.last_name), s.nom
FROM prescription p
JOIN personnel u ON u.id = p.prescripteur_id
JOIN site s ON s.id = p.site_id
WHERE p.patient_id = %(patient_id)s
UNION ALL
SELECT 'Hospitalisation', h.date_admission, CONCAT(h.service, ' — ', h.motif), h.statut,
       CONCAT(u.first_name, ' ', u.last_name), s.nom
FROM hospitalisation h
JOIN personnel u ON u.id = h.medecin_responsable_id
JOIN site s ON s.id = h.site_id
WHERE h.patient_id = %(patient_id)s
ORDER BY date_evenement DESC""",
    },
    "pathologies": {
        "number": "02",
        "title": "Consultations par pathologie",
        "subtitle": "Suivi de l'activité médicale par diagnostic et par site",
        "capability": "reports.aggregated",
        "needs_period": True,
        "columns": ["Pathologie", "Site", "Consultations", "Patients distincts"],
        "sql": """
SELECT COALESCE(NULLIF(c.diagnostic, ''), 'Non renseigné') AS pathologie, s.nom AS site,
       COUNT(*) AS consultations, COUNT(DISTINCT c.patient_id) AS patients
FROM consultation c
JOIN site s ON s.id = c.site_id
WHERE c.date_heure >= %(du)s AND c.date_heure < %(au)s
GROUP BY pathologie, s.nom
ORDER BY consultations DESC, pathologie""",
    },
    "occupation": {
        "number": "03",
        "title": "Taux d'occupation des lits",
        "subtitle": "Situation des hospitalisations en cours par site",
        "capability": "reports.aggregated",
        "columns": ["Site", "Capacité", "Lits occupés", "Taux (%)", "Durée moyenne de séjour (j)"],
        "sql": """
SELECT s.nom AS site, s.capacite_lits AS capacite, COUNT(h.id) AS lits_occupes,
       ROUND(100 * COUNT(h.id) / NULLIF(s.capacite_lits, 0), 1) AS taux_occupation,
       ROUND(AVG(DATEDIFF(NOW(), h.date_admission)), 1) AS duree_moyenne
FROM site s
LEFT JOIN hospitalisation h ON h.site_id = s.id AND h.statut = 'en_cours'
WHERE s.actif = 1
GROUP BY s.id, s.nom, s.capacite_lits
ORDER BY s.nom""",
    },
    "relances": {
        "number": "04",
        "title": "Patients à relancer",
        "subtitle": "Contrôle prévu dépassé sans consultation ultérieure",
        "capability": "reports.nominative",
        "columns": ["Identifiant", "Nom", "Prénom", "Contrôle prévu", "Retard (j)", "Médecin", "Site"],
        "sql": """
SELECT p.identifiant, p.nom, p.prenom, c.prochain_controle,
       DATEDIFF(CURDATE(), c.prochain_controle) AS retard_jours,
       CONCAT(u.first_name, ' ', u.last_name) AS medecin, s.nom AS site
FROM consultation c
JOIN patient p ON p.id = c.patient_id
JOIN personnel u ON u.id = c.medecin_id
JOIN site s ON s.id = c.site_id
WHERE c.prochain_controle < CURDATE()
  AND p.actif = 1
  AND c.date_heure = (SELECT MAX(c2.date_heure) FROM consultation c2 WHERE c2.patient_id = c.patient_id)
ORDER BY retard_jours DESC, p.nom""",
    },
}


def default_period():
    today = date.today()
    return today - timedelta(days=30), today


def run(key, params):
    query = QUERIES[key]
    with connections[cluster.read_alias()].cursor() as cursor:
        cursor.execute(query["sql"], params)
        rows = cursor.fetchall()
        cursor.execute("EXPLAIN " + query["sql"], params)
        explain_columns = [c[0] for c in cursor.description]
        explain = cursor.fetchall()
    return rows, explain_columns, explain
