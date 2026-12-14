from django.core.cache import cache

from apps.accounts import totp
from apps.accounts.models import User
from apps.audit.models import AuditEvent
from apps.core.testing import PASSWORD, SantePlusTestCase


class AuthenticationTests(SantePlusTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()

    def login(self, username, password):
        return self.client.post("/compte/connexion/", {"username": username, "password": password, "site": self.dla.pk})

    def test_neutral_error_for_unknown_and_wrong_password(self):
        unknown = self.login("personne", "x").content.decode()
        wrong = self.login("u.medecin", "mauvais").content.decode()
        self.assertIn("Identifiants incorrects", unknown)
        self.assertIn("Identifiants incorrects", wrong)

    def test_account_locked_after_repeated_failures(self):
        for _ in range(5):
            self.login("u.infirmier", "mauvais")
        self.assertTrue(User.objects.get(username="u.infirmier").is_locked)
        self.assertEqual(self.login("u.infirmier", PASSWORD).status_code, 200)
        self.assertTrue(AuditEvent.objects.filter(action=AuditEvent.Action.VERROUILLAGE, username="u.infirmier").exists())

    def test_successful_login_records_site_and_audit(self):
        response = self.login("u.caissier", PASSWORD)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session["site_id"], self.dla.pk)
        event = AuditEvent.objects.filter(action=AuditEvent.Action.CONNEXION).latest("id")
        self.assertEqual((event.username, event.site_code), ("u.caissier", "DLA"))

    def test_must_change_password_is_enforced(self):
        user = self.users["medecin"]
        user.must_change_password = True
        user.save()
        client = self.client_for("medecin")
        self.assertRedirects(client.get("/"), "/compte/mot-de-passe/")

    def test_session_bound_to_user_agent(self):
        client = self.client_for("medecin")
        client.defaults["HTTP_USER_AGENT"] = "autre-navigateur"
        self.assertRedirects(client.get("/"), "/compte/connexion/", fetch_redirect_response=False)

    def test_totp_rfc6238_vector(self):
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        self.assertEqual(totp._code_at(secret, 1), "287082")


class AdministrationTests(SantePlusTestCase):
    def test_admin_creates_account_with_one_time_password(self):
        client = self.client_for("admin")
        response = client.post("/compte/utilisateurs/nouveau/", {
            "username": "Nouveau.Medecin", "first_name": "N", "last_name": "M", "role": "medecin", "site": self.yde.pk,
        })
        user = User.objects.get(username="nouveau.medecin")
        self.assertTrue(user.must_change_password)
        first = client.get(response.url).content.decode()
        second = client.get(response.url).content.decode()
        self.assertIn("<code>", first)
        self.assertNotIn("<code>", second)

    def test_admin_cannot_deactivate_self(self):
        client = self.client_for("admin")
        client.post(f"/compte/utilisateurs/{self.users['admin'].pk}/activation/")
        self.assertTrue(User.objects.get(pk=self.users["admin"].pk).is_active)

    def test_non_admin_is_refused_and_audited(self):
        client = self.client_for("medecin")
        self.assertEqual(client.get("/compte/utilisateurs/").status_code, 403)
        self.assertTrue(AuditEvent.objects.filter(action=AuditEvent.Action.REFUS, username="u.medecin").exists())
