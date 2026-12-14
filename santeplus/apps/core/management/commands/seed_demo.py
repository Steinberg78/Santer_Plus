import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.core.management import BaseCommand
from django.db import transaction

from apps.accounts.models import User
from apps.audit.models import AuditEvent
from apps.audit.services import write_record
from apps.billing.models import Facture, LigneFacture, Paiement, Prestation
from apps.clinical.models import (
    Antecedent, Consultation, Examen, Hospitalisation, Patient, Prescription, SoinInfirmier,
)
from apps.core.models import Site, TypeExamen
from apps.core.roles import Role

DEMO_PASSWORD = "SantePlus#2026"

SITES = [
    ("DLA", "Clinique Santé Plus Douala", "Douala", "Rue Njo-Njo, Bonapriso", "+237 233 40 00 01", 30),
    ("YDE", "Clinique Santé Plus Yaoundé", "Yaoundé", "Avenue des Ambassades, Bastos", "+237 222 20 00 02", 24),
]

STAFF = [
    ("admin.reseau", "Joseph", "Ekotto", Role.ADMIN, "DLA", "Administrateur systèmes et réseaux"),
    ("direction", "Hélène", "Ndjock", Role.DIRECTION, "DLA", "Directrice générale"),
    ("dr.tchoumi", "Alain", "Tchoumi", Role.MEDECIN, "DLA", "Médecine générale"),
    ("dr.fotso", "Pauline", "Fotso", Role.MEDECIN, "DLA", "Pédiatrie"),
    ("dr.mballa", "Christian", "Mballa", Role.MEDECIN, "YDE", "Médecine interne"),
    ("inf.etoa", "Marie", "Etoa", Role.INFIRMIER, "DLA", "Infirmière diplômée d'État"),
    ("inf.abena", "Sylvie", "Abena", Role.INFIRMIER, "YDE", "Infirmière diplômée d'État"),
    ("caisse.douala", "Rose", "Nlend", Role.CAISSIER, "DLA", "Caissière principale"),
    ("caisse.yaounde", "Éric", "Owona", Role.CAISSIER, "YDE", "Caissier"),
]

TYPES_EXAMEN = [
    ("NFS", "Numération formule sanguine", "biologie"),
    ("GE", "Goutte épaisse (recherche de paludisme)", "biologie"),
    ("GAJ", "Glycémie à jeun", "biologie"),
    ("HBA1C", "Hémoglobine glyquée (HbA1c)", "biologie"),
    ("CRP", "Protéine C réactive", "biologie"),
    ("CREAT", "Créatininémie", "biologie"),
    ("WIDAL", "Sérodiagnostic de Widal", "biologie"),
    ("ECBU", "Examen cytobactériologique des urines", "biologie"),
    ("RXTH", "Radiographie thoracique", "imagerie"),
    ("ECHOABD", "Échographie abdominale", "imagerie"),
    ("ECG", "Électrocardiogramme", "fonctionnel"),
]

PRESTATIONS = [
    ("CONS-G", "Consultation de médecine générale", "consultation", 10000),
    ("CONS-S", "Consultation spécialisée", "consultation", 20000),
    ("NFS", "Numération formule sanguine", "examen", 6000),
    ("GE", "Goutte épaisse", "examen", 3000),
    ("GAJ", "Glycémie à jeun", "examen", 2500),
    ("RX", "Radiographie thoracique", "examen", 15000),
    ("ECHO", "Échographie abdominale", "examen", 20000),
    ("ECG", "Électrocardiogramme", "examen", 10000),
    ("HOSP-J", "Journée d'hospitalisation", "hospitalisation", 25000),
    ("SOINS", "Forfait soins infirmiers", "soin", 5000),
    ("PHARMA", "Délivrance de médicaments (forfait)", "pharmacie", 7500),
]

PATIENTS = [
    ("NGONO", "Marie", "F", 1992), ("EBANDA", "Paul", "M", 1985), ("MBARGA", "Sarah", "F", 1998),
    ("FOUTCHOU", "Jean", "M", 1979), ("ATANGANA", "Brigitte", "F", 1967), ("KAMGA", "Didier", "M", 1990),
    ("NJOYA", "Aïcha", "F", 2001), ("TCHAKOUNTE", "Serge", "M", 1958), ("ESSOMBA", "Laure", "F", 1983),
    ("NANA", "Boris", "M", 2015), ("MOUKOKO", "Grâce", "F", 2019), ("BELLA", "Thierry", "M", 1974),
    ("ONANA", "Claudine", "F", 1949), ("DJOUMESSI", "Franck", "M", 1995), ("EYENGA", "Patricia", "F", 1988),
    ("NDONGO", "Martial", "M", 1962), ("KEMAJOU", "Estelle", "F", 2004), ("MVONDO", "Alex", "M", 1993),
    ("ZE", "Raïssa", "F", 1980), ("FOKOU", "Hervé", "M", 1970), ("ABOMO", "Nadège", "F", 1996),
    ("TAGNE", "Cyrille", "M", 2012), ("EWANE", "Josiane", "F", 1975), ("MANGA", "Olivier", "M", 1987),
    ("NKENG", "Sandrine", "F", 1991), ("BIKOI", "Arnaud", "M", 1955), ("YOMBA", "Carine", "F", 2009),
    ("OWONO", "Gaston", "M", 1945), ("LEKOA", "Vanessa", "F", 1999), ("TCHINDA", "Rodrigue", "M", 1982),
    ("MBIDA", "Florence", "F", 1972), ("NGUEMA", "Steve", "M", 2007),
]

CASES = [
    ("Fièvre et courbatures depuis 3 jours", "Paludisme simple", "GE", ("Artéméther-luméfantrine 80/480 mg", "1 cp matin et soir", 3)),
    ("Céphalées, contrôle tensionnel", "Hypertension artérielle", "CREAT", ("Amlodipine 5 mg", "1 cp le matin", 30)),
    ("Polyurie, soif intense", "Diabète de type 2", "HBA1C", ("Metformine 850 mg", "1 cp matin et soir au repas", 30)),
    ("Toux productive et fièvre", "Infection respiratoire aiguë", "RXTH", ("Amoxicilline 1 g", "1 g trois fois par jour", 7)),
    ("Diarrhée et vomissements", "Gastro-entérite aiguë", "NFS", ("Sels de réhydratation orale", "1 sachet après chaque selle", 3)),
    ("Fièvre prolongée, douleurs abdominales", "Fièvre typhoïde", "WIDAL", ("Ciprofloxacine 500 mg", "1 cp matin et soir", 10)),
    ("Asthénie, pâleur", "Anémie ferriprive", "NFS", ("Fer + acide folique", "1 cp par jour", 60)),
    ("Douleurs lombaires", "Lombalgie commune", "", ("Paracétamol 1 g", "1 g toutes les 8 h si douleur", 5)),
    ("Brûlures mictionnelles", "Infection urinaire basse", "ECBU", ("Nitrofurantoïne 100 mg", "1 gélule trois fois par jour", 5)),
    ("Bilan de santé annuel", "Bilan de santé sans anomalie", "GAJ", None),
    ("Palpitations, essoufflement", "Trouble du rythme à explorer", "ECG", ("Bisoprolol 2,5 mg", "1 cp le matin", 30)),
    ("Douleurs abdominales épigastriques", "Gastrite", "ECHOABD", ("Oméprazole 20 mg", "1 gélule le matin à jeun", 28)),
]

RESULTS = {
    "GE": "Présence de Plasmodium falciparum, parasitémie 0,8 %.",
    "CREAT": "Créatininémie 9 mg/L (normale).",
    "HBA1C": "HbA1c 8,2 %.",
    "RXTH": "Opacité basale droite compatible avec un foyer infectieux.",
    "NFS": "Hb 10,1 g/dL, GB 7 800/mm³, plaquettes 245 000/mm³.",
    "WIDAL": "TO 1/320, TH 1/160.",
    "ECBU": "Leucocyturie significative, E. coli 10⁵ UFC/mL.",
    "GAJ": "Glycémie à jeun 0,92 g/L.",
    "ECG": "Rythme sinusal, extrasystoles ventriculaires isolées.",
    "ECHOABD": "Foie et vésicule sans anomalie, épaississement pariétal gastrique discret.",
}

ALLERGIES = ["Pénicilline", "Sulfamides", "Aspirine", "Arachide"]
ANTECEDENTS = [
    ("medical", "Hypertension artérielle connue"), ("medical", "Drépanocytose AS"), ("chirurgical", "Appendicectomie"),
    ("chirurgical", "Césarienne"), ("familial", "Diabète chez la mère"), ("medical", "Asthme"),
]
SERVICES = ["Médecine interne", "Pédiatrie", "Maternité", "Chirurgie"]


class Command(BaseCommand):
    help = "Insère des données de démonstration exclusivement fictives."

    def add_arguments(self, parser):
        parser.add_argument("--minimal", action="store_true", help="Sites, référentiels et comptes uniquement.")

    def handle(self, *args, **options):
        rng = random.Random(2026)
        with transaction.atomic():
            sites = self._sites()
            self._referentials()
            staff = self._staff(sites)
            if not options["minimal"]:
                self._clinical(rng, sites, staff)
        admin = staff["admin.reseau"]
        write_record({
            "horodatage": datetime.now().isoformat(), "user_id": admin.pk, "username": admin.username, "role": admin.role,
            "site_code": admin.site.code, "action": AuditEvent.Action.ADMINISTRATION, "object_type": "systeme",
            "object_id": "", "patient_identifiant": "", "resultat": AuditEvent.Resultat.SUCCES, "motif": "",
            "details": "Initialisation de l'environnement de démonstration (données fictives)", "ip": None, "user_agent": "",
        })
        self.stdout.write(self.style.SUCCESS("Données de démonstration créées (fictives). Mot de passe des comptes : " + DEMO_PASSWORD))
        for username, *_ in STAFF:
            self.stdout.write(f"  - {username}")

    def _sites(self):
        sites = {}
        for code, nom, ville, adresse, tel, lits in SITES:
            sites[code], _ = Site.objects.get_or_create(
                code=code, defaults={"nom": nom, "ville": ville, "adresse": adresse, "telephone": tel, "capacite_lits": lits}
            )
        return sites

    def _referentials(self):
        for code, libelle, categorie in TYPES_EXAMEN:
            TypeExamen.objects.get_or_create(code=code, defaults={"libelle": libelle, "categorie": categorie})
        for code, libelle, categorie, tarif in PRESTATIONS:
            Prestation.objects.get_or_create(code=code, defaults={"libelle": libelle, "categorie": categorie, "tarif": tarif})

    def _staff(self, sites):
        staff = {}
        for username, first, last, role, site, fonction in STAFF:
            user = User.objects.filter(username=username).first()
            if user is None:
                user = User(username=username, first_name=first, last_name=last, role=role, site=sites[site],
                            fonction=fonction, email=f"{username}@santeplus.example", must_change_password=False,
                            password_changed_at=datetime.now())
                user.set_password(DEMO_PASSWORD)
                user.save()
            staff[username] = user
        return staff

    def _clinical(self, rng, sites, staff):
        now = datetime.now().replace(second=0, microsecond=0)
        doctors = {"DLA": [staff["dr.tchoumi"], staff["dr.fotso"]], "YDE": [staff["dr.mballa"]]}
        nurses = {"DLA": staff["inf.etoa"], "YDE": staff["inf.abena"]}
        cashiers = {"DLA": staff["caisse.douala"], "YDE": staff["caisse.yaounde"]}
        types = {t.code: t for t in TypeExamen.objects.all()}
        prestations = {p.code: p for p in Prestation.objects.all()}
        beds = {"DLA": 0, "YDE": 0}
        for index, (nom, prenom, sexe, year) in enumerate(PATIENTS):
            home = "DLA" if index % 3 != 1 else "YDE"
            born = date(year, rng.randint(1, 12), rng.randint(1, 28))
            creator = doctors[home][0]
            patient = Patient.objects.create(
                nom=nom, prenom=prenom, sexe=sexe, date_naissance=born,
                telephone=f"+237 6{rng.randint(50, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)}",
                ville=sites[home].ville, adresse=f"Quartier {rng.choice(['Akwa', 'Bonamoussadi', 'Makepe', 'Mvog-Mbi', 'Essos', 'Biyem-Assi'])}",
                profession=rng.choice(["Commerçant(e)", "Enseignant(e)", "Étudiant(e)", "Fonctionnaire", "Retraité(e)", "Élève", "Agriculteur"]),
                contact_urgence_nom=f"{rng.choice(['M.', 'Mme'])} {rng.choice(['Abega', 'Ngo', 'Fouda', 'Kotto'])}",
                contact_urgence_telephone=f"+237 6{rng.randint(50, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)}",
                groupe_sanguin=rng.choice(Patient.GroupeSanguin.values), site_creation=sites[home], created_by=creator,
            )
            patient.assign_identifiant()
            if rng.random() < 0.3:
                Antecedent.objects.create(patient=patient, type="allergie", libelle=rng.choice(ALLERGIES),
                                          details="Réaction cutanée rapportée", auteur=creator, site=sites[home])
            for kind, label in rng.sample(ANTECEDENTS, rng.randint(0, 2)):
                Antecedent.objects.create(patient=patient, type=kind, libelle=label, auteur=creator, site=sites[home],
                                          date_debut=born + timedelta(days=rng.randint(3000, 9000)) if year < 2000 else None)
            visits = rng.randint(1, 4)
            for v in range(visits):
                site_code = home if rng.random() < 0.75 else ("YDE" if home == "DLA" else "DLA")
                site = sites[site_code]
                doctor = rng.choice(doctors[site_code])
                when = now - timedelta(days=rng.randint(0 if v == visits - 1 else 8, 75), hours=rng.randint(0, 8))
                when = when.replace(hour=rng.randint(8, 17), minute=rng.choice([0, 15, 30, 45]))
                if when > now:
                    when = now - timedelta(minutes=rng.randint(10, 300))
                motif, diagnostic, exam_code, drug = rng.choice(CASES)
                follow = when.date() + timedelta(days=rng.choice([7, 14, 30])) if rng.random() < 0.55 else None
                consultation = Consultation.objects.create(
                    patient=patient, medecin=doctor, site=site, date_heure=when, motif=motif,
                    observations="Patient conscient, coopérant. Antécédents revus.",
                    examen_clinique="Examen cardio-pulmonaire et abdominal réalisé.",
                    temperature=Decimal(str(round(rng.uniform(36.4, 39.6), 1))),
                    tension_systolique=rng.randint(105, 165), tension_diastolique=rng.randint(60, 95),
                    pouls=rng.randint(60, 110), poids=Decimal(str(round(rng.uniform(14, 95) if year > 2010 else rng.uniform(50, 98), 1))),
                    diagnostic=diagnostic, conclusion="Traitement prescrit, conseils hygiéno-diététiques donnés.",
                    prochain_controle=follow,
                )
                patient.touch(site, when)
                if exam_code:
                    done = rng.random() < 0.7 or when < now - timedelta(days=10)
                    exam = Examen.objects.create(
                        patient=patient, consultation=consultation, type_examen=types[exam_code],
                        indication=diagnostic, prescripteur=doctor, site=site, date_prescription=when,
                        statut=Examen.Statut.REALISE if done else Examen.Statut.EN_COURS,
                        date_realisation=min(when.date() + timedelta(days=rng.randint(0, 2)), now.date()) if done else None,
                        resultat=RESULTS[exam_code] if done else "", interpretation="À confronter à la clinique." if done else "",
                        saisi_par=doctor if done else None,
                    )
                if drug:
                    medicament, posologie, days = drug
                    finished = when < now - timedelta(days=days)
                    Prescription.objects.create(
                        patient=patient, consultation=consultation, prescripteur=doctor, site=site, date_prescription=when,
                        medicament=medicament, posologie=posologie, duree_jours=days,
                        statut=Prescription.Statut.CLOTURE if finished else Prescription.Statut.EN_COURS,
                        date_cloture=when + timedelta(days=days) if finished else None,
                        cloture_par=doctor if finished else None, motif_cloture="Traitement terminé" if finished else "",
                    )
                lines = [(prestations["CONS-G" if doctor.fonction == "Médecine générale" else "CONS-S"], 1)]
                if exam_code and exam_code in prestations:
                    lines.append((prestations[exam_code], 1))
                facture = Facture.objects.create(patient=patient, site=site, caissier=cashiers[site_code],
                                                 date_emission=when + timedelta(minutes=40))
                for prestation, qty in lines:
                    LigneFacture.objects.create(facture=facture, prestation=prestation, libelle=prestation.libelle,
                                                quantite=qty, prix_unitaire=prestation.tarif, montant=prestation.tarif * qty)
                facture.recompute()
                facture.save()
                facture.assign_numero()
                roll = rng.random()
                if roll < 0.8:
                    amount = facture.montant_total if roll < 0.65 else facture.montant_total // 2
                    mode = rng.choice(Paiement.Mode.values)
                    Paiement.objects.create(facture=facture, montant=amount, mode=mode,
                                            reference="" if mode in ("especes", "assurance") else f"TX{rng.randint(100000, 999999)}",
                                            date_paiement=facture.date_emission + timedelta(minutes=5),
                                            caissier=cashiers[site_code], site=site)
                    facture.recompute()
                    facture.save()
            if index % 4 == 0 and beds[home] < 6:
                beds[home] += 1
                site = sites[home]
                doctor = doctors[home][0]
                admission = now - timedelta(days=rng.randint(1, 6), hours=rng.randint(1, 10))
                hospit = Hospitalisation.objects.create(
                    patient=patient, site=site, service=rng.choice(SERVICES), chambre=str(100 + beds[home]),
                    lit=rng.choice(["A", "B"]), medecin_responsable=doctor, date_admission=admission,
                    motif="Surveillance et traitement parentéral",
                )
                patient.touch(site, admission)
                for h in range(rng.randint(2, 4)):
                    SoinInfirmier.objects.create(
                        patient=patient, hospitalisation=hospit, infirmier=nurses[home], site=site,
                        date_heure=admission + timedelta(hours=6 * (h + 1)), type_soin=SoinInfirmier.Type.CONSTANTES,
                        description="Surveillance des constantes", temperature=Decimal(str(round(rng.uniform(36.5, 38.8), 1))),
                        tension_systolique=rng.randint(105, 150), tension_diastolique=rng.randint(60, 90),
                        pouls=rng.randint(65, 105), saturation=rng.randint(93, 99), observations="RAS",
                    )
            elif index % 7 == 3:
                site = sites[home]
                admission = now - timedelta(days=rng.randint(20, 50))
                Hospitalisation.objects.create(
                    patient=patient, site=site, service=rng.choice(SERVICES), chambre="210", lit="A",
                    medecin_responsable=doctors[home][0], date_admission=admission,
                    date_sortie=admission + timedelta(days=rng.randint(2, 5)), statut=Hospitalisation.Statut.SORTIE,
                    motif="Prise en charge d'un épisode aigu", mode_sortie=Hospitalisation.ModeSortie.DOMICILE,
                    compte_rendu_sortie="Évolution favorable. Sortie avec ordonnance et rendez-vous de contrôle.",
                )
