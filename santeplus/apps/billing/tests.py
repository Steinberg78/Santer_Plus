from apps.billing.models import Facture, Prestation
from apps.core.testing import SantePlusTestCase


class BillingTests(SantePlusTestCase):
    def setUp(self):
        super().setUp()
        self.prestation = Prestation.objects.create(code="CONS", libelle="Consultation", categorie="consultation", tarif=10000)
        self.client_c = self.client_for("caissier")
        self.justify(self.client_c, motif="facturation")
        self.client_c.post("/facturation/nouvelle/", {
            "identifiant": self.patient.identifiant, "lignes-TOTAL_FORMS": "1", "lignes-INITIAL_FORMS": "0",
            "lignes-MIN_NUM_FORMS": "0", "lignes-MAX_NUM_FORMS": "20",
            "lignes-0-prestation": self.prestation.pk, "lignes-0-quantite": "2",
        })
        self.facture = Facture.objects.get(patient=self.patient)

    def test_invoice_totals_and_number(self):
        self.assertEqual(self.facture.montant_total, 20000)
        self.assertTrue(self.facture.numero.startswith("FAC-DLA-"))

    def test_partial_then_full_payment(self):
        self.client_c.post(f"/facturation/{self.facture.pk}/paiement/", {"montant": "5000", "mode": "especes"})
        self.facture.refresh_from_db()
        self.assertEqual((self.facture.statut, self.facture.reste_a_payer), ("partielle", 15000))
        self.client_c.post(f"/facturation/{self.facture.pk}/paiement/", {"montant": "15000", "mode": "mobile_money", "reference": "TX1"})
        self.facture.refresh_from_db()
        self.assertEqual(self.facture.statut, "payee")

    def test_overpayment_and_missing_reference_rejected(self):
        self.client_c.post(f"/facturation/{self.facture.pk}/paiement/", {"montant": "30000", "mode": "especes"})
        self.client_c.post(f"/facturation/{self.facture.pk}/paiement/", {"montant": "100", "mode": "carte"})
        self.facture.refresh_from_db()
        self.assertEqual(self.facture.montant_paye, 0)

    def test_doctor_has_read_only_access(self):
        doctor = self.client_for("medecin")
        self.justify(doctor)
        self.assertEqual(doctor.get(f"/facturation/{self.facture.pk}/").status_code, 200)
        self.assertEqual(doctor.post(f"/facturation/{self.facture.pk}/paiement/", {"montant": "1", "mode": "especes"}).status_code, 403)
        self.assertEqual(doctor.get("/facturation/").status_code, 403)
