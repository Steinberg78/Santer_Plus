from datetime import date

from django.test import Client, TestCase

from apps.accounts.models import User
from apps.clinical.models import Patient
from apps.continuity.cluster import cluster
from apps.core.models import Site
from apps.core.roles import Role

PASSWORD = "Test#Passw0rd2026"


class SantePlusTestCase(TestCase):
    databases = {"default", "replica", "ops"}

    @classmethod
    def setUpTestData(cls):
        cls.dla = Site.objects.create(code="DLA", nom="Clinique Douala", ville="Douala", capacite_lits=2)
        cls.yde = Site.objects.create(code="YDE", nom="Clinique Yaoundé", ville="Yaoundé", capacite_lits=1)
        cls.users = {}
        for role in Role:
            user = User(username=f"u.{role.value}", first_name="Test", last_name=role.label, role=role, site=cls.dla,
                        must_change_password=False)
            user.set_password(PASSWORD)
            user.save()
            cls.users[role.value] = user
        cls.patient = Patient.objects.create(nom="NGONO", prenom="Marie", date_naissance=date(1992, 3, 14), sexe="F",
                                             site_creation=cls.dla, created_by=cls.users["medecin"])
        cls.patient.assign_identifiant()

    def setUp(self):
        cluster.reset()

    def client_for(self, role, site=None):
        client = Client(HTTP_USER_AGENT="tests")
        response = client.post("/compte/connexion/", {
            "username": f"u.{role}", "password": PASSWORD, "site": (site or self.dla).pk,
        })
        self.assertEqual(response.status_code, 302)
        return client

    def justify(self, client, patient=None, motif="prise_en_charge"):
        patient = patient or self.patient
        response = client.post(f"/patients/{patient.identifiant}/acces/", {"motif": motif, "precision": ""})
        self.assertEqual(response.status_code, 302)
