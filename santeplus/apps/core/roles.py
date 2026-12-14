from django.db import models


class Role(models.TextChoices):
    MEDECIN = "medecin", "Médecin"
    INFIRMIER = "infirmier", "Infirmier"
    CAISSIER = "caissier", "Caissier"
    ADMIN = "admin", "Administrateur"
    DIRECTION = "direction", "Direction"


M, I, C, A, D = Role.MEDECIN, Role.INFIRMIER, Role.CAISSIER, Role.ADMIN, Role.DIRECTION

CAPABILITIES = {
    "patient.search": ({M, I, C}, "Rechercher un patient"),
    "patient.create": ({M, I, C}, "Créer un dossier patient"),
    "patient.identity_full": ({M, I}, "Lire l'identité complète"),
    "patient.identity_min": ({M, I, C}, "Lire l'identité minimale"),
    "patient.identity_edit": ({M}, "Modifier l'identité"),
    "medical.read": ({M, I}, "Lire les données médicales"),
    "antecedent.write": ({M}, "Saisir les antécédents"),
    "consultation.write": ({M}, "Créer / modifier une consultation"),
    "examen.read": ({M, I}, "Consulter les examens"),
    "examen.write": ({M}, "Prescrire un examen et saisir le résultat"),
    "prescription.read": ({M, I}, "Consulter les prescriptions"),
    "prescription.write": ({M}, "Créer / clôturer une prescription"),
    "prescription.execute": ({M, I}, "Marquer une prescription réalisée"),
    "hospitalisation.read": ({M, I}, "Consulter les hospitalisations"),
    "hospitalisation.write": ({M}, "Admettre / faire sortir un patient"),
    "soin.write": ({I}, "Saisir un soin infirmier"),
    "billing.read_limited": ({M}, "Lecture limitée de la facturation"),
    "billing.manage": ({C}, "Créer et encaisser les factures"),
    "activity.view": ({M, I}, "Consulter l'activité clinique du site"),
    "admin.users": ({A}, "Gérer les comptes et les rôles"),
    "admin.sites": ({A}, "Gérer les sites et référentiels"),
    "audit.all": ({A, D}, "Consulter tout le journal d'audit"),
    "audit.own": ({M, I}, "Consulter ses propres événements"),
    "audit.billing": ({C}, "Consulter les événements de facturation"),
    "audit.verify": ({A}, "Vérifier l'intégrité du journal"),
    "continuity.manage": ({A}, "Superviser réplication et sauvegardes"),
    "dashboard.analytics": ({M, A, D}, "Indicateurs agrégés"),
    "reports.aggregated": ({M, A, D}, "Rapports agrégés"),
    "reports.nominative": ({M}, "Rapports nominatifs"),
}

ROLE_DESCRIPTIONS = {
    M: ("✚", "doctor", "Accès au dossier médical nécessaire à la prise en charge.", "Consultation + modification médicale"),
    I: ("♡", "nurse", "Accès aux informations de soins et saisie des actes infirmiers.", "Accès limité aux soins"),
    C: ("₣", "cashier", "Accès à l'identité minimale et aux opérations de facturation.", "Facturation uniquement"),
    A: ("⚙", "admin", "Gestion des comptes, rôles, sites et continuité technique.", "Administration, sans accès clinique"),
    D: ("◈", "admin", "Indicateurs agrégés, conformité et disponibilité.", "Pilotage non nominatif"),
}


def has_capability(user, capability):
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    entry = CAPABILITIES.get(capability)
    if entry is None:
        raise KeyError(f"Capacité inconnue : {capability}")
    return user.role in entry[0]


def capabilities_for(role):
    return {code for code, (roles, _) in CAPABILITIES.items() if role in roles}


def matrix():
    rows = []
    for code, (roles, label) in CAPABILITIES.items():
        rows.append({"code": code, "label": label, "roles": [r in roles for r in Role.values]})
    return rows
