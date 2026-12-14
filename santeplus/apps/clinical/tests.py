from datetime import datetime, timedelta

from apps.audit.models import AuditEvent
from apps.clinical.models import Consultation, Hospitalisation, Patient
from apps.core.models import ConcurrentModificationError
from apps.core.testing import SantePlusTestCase


class PatientRecordTests(SantePlusTestCase):
    def test_record_requires_justification(self):
        client = self.client_for("medecin")
        response = client.get(f"/patients/{self.patient.identifiant}/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/acces/", response.url)
        self.justify(client)
        self.assertEqual(client.get(f"/patients/{self.patient.identifiant}/").status_code, 200)
        event = AuditEvent.objects.filter(action=AuditEvent.Action.CONSULTATION, patient_identifiant=self.patient.identifiant).latest("id")
        self.assertEqual(event.motif, "Prise en charge en cours")

    def test_role_restrictions_on_tabs(self):
        cashier = self.client_for("caissier")
        self.justify(cashier, motif="facturation")
        self.assertEqual(cashier.get(f"/patients/{self.patient.identifiant}/?onglet=identite").status_code, 200)
        self.assertEqual(cashier.get(f"/patients/{self.patient.identifiant}/?onglet=consultations").status_code, 403)
        nurse = self.client_for("infirmier")
        self.justify(nurse)
        self.assertEqual(nurse.get(f"/patients/{self.patient.identifiant}/?onglet=facturation").status_code, 403)
        self.assertEqual(nurse.get(f"/patients/{self.patient.identifiant}/consultations/nouvelle/").status_code, 403)
        admin = self.client_for("admin")
        self.assertEqual(admin.get("/patients/").status_code, 403)

    def test_search_is_limited_and_audited(self):
        client = self.client_for("caissier")
        response = client.get("/patients/?nom=NG")
        self.assertContains(response, self.patient.identifiant)
        self.assertTrue(AuditEvent.objects.filter(action=AuditEvent.Action.RECHERCHE).exists())
        self.assertContains(client.get("/patients/?prenom=Marie"), "trop imprécis")

    def test_consultation_records_author_date_and_site(self):
        client = self.client_for("medecin", site=self.yde)
        self.justify(client)
        client.post(f"/patients/{self.patient.identifiant}/consultations/nouvelle/", {
            "date_heure": datetime.now().strftime("%Y-%m-%dT%H:%M"), "motif": "Fièvre", "conclusion": "Repos",
        })
        consultation = Consultation.objects.get(patient=self.patient)
        self.assertEqual((consultation.medecin, consultation.site), (self.users["medecin"], self.yde))
        self.assertEqual(Patient.objects.get(pk=self.patient.pk).dernier_site, self.yde)

    def test_future_consultation_rejected(self):
        client = self.client_for("medecin")
        self.justify(client)
        future = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
        response = client.post(f"/patients/{self.patient.identifiant}/consultations/nouvelle/", {
            "date_heure": future, "motif": "x", "conclusion": "y"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Consultation.objects.exists())

    def test_optimistic_locking(self):
        stale = Patient.objects.get(pk=self.patient.pk)
        fresh = Patient.objects.get(pk=self.patient.pk)
        fresh.telephone = "1"
        fresh.save_versioned(fresh.version)
        stale.telephone = "2"
        with self.assertRaises(ConcurrentModificationError):
            stale.save_versioned(stale.version)

    def test_bed_capacity_enforced(self):
        client = self.client_for("medecin", site=self.yde)
        other = Patient.objects.create(nom="EBANDA", prenom="Paul", date_naissance="1985-07-22", sexe="M",
                                       site_creation=self.yde, created_by=self.users["medecin"])
        other.assign_identifiant()
        for patient, lit in ((self.patient, "A"), (other, "B")):
            self.justify(client, patient)
            client.post(f"/patients/{patient.identifiant}/hospitalisations/nouvelle/", {
                "date_admission": datetime.now().strftime("%Y-%m-%dT%H:%M"), "service": "Médecine", "chambre": "1",
                "lit": lit, "medecin_responsable": self.users["medecin"].pk, "motif": "Test"})
        self.assertEqual(Hospitalisation.objects.filter(site=self.yde, statut="en_cours").count(), 1)

    def test_homonym_detection(self):
        client = self.client_for("caissier")
        data = {"nom": "Ngono", "prenom": "marie", "date_naissance": "1992-03-14", "sexe": "F"}
        self.assertContains(client.post("/patients/nouveau/", data), "même identité")
        data["confirmer_homonyme"] = "on"
        self.assertEqual(client.post("/patients/nouveau/", data).status_code, 302)
        self.assertEqual(Patient.objects.filter(nom="NGONO").count(), 2)
