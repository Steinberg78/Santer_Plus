from django.db import connections

from apps.clinical.models import Patient
from apps.continuity.cluster import cluster
from apps.continuity.models import ReplicationJournal
from apps.continuity.replication import apply_pending
from apps.core.testing import SantePlusTestCase


class ReplicationTests(SantePlusTestCase):
    def test_changes_are_journaled_and_applied_identically(self):
        apply_pending()
        patient = Patient.objects.get(pk=self.patient.pk)
        patient.telephone = "+237 699 00 00 00"
        patient.save()
        self.assertTrue(ReplicationJournal.objects.using("default").filter(status="pending").exists())
        result = apply_pending()
        self.assertIsNone(result["error"])
        self.assertFalse(ReplicationJournal.objects.using("default").filter(status="pending").exists())
        replica = Patient.objects.using("replica").get(pk=patient.pk)
        primary = Patient.objects.using("default").get(pk=patient.pk)
        for field in ("identifiant", "telephone", "updated_at", "version", "created_by_id"):
            self.assertEqual(getattr(replica, field), getattr(primary, field), field)

    def test_ids_do_not_collide_between_instances(self):
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT @@SESSION.auto_increment_offset")
            primary_offset = cursor.fetchone()[0]
        with connections["replica"].cursor() as cursor:
            cursor.execute("SELECT @@SESSION.auto_increment_offset")
            replica_offset = cursor.fetchone()[0]
        self.assertNotEqual(primary_offset, replica_offset)

    def test_degraded_mode_reads_replica_and_blocks_writes(self):
        apply_pending()
        cluster.mark_primary_down()
        client = self.client_for("medecin")
        self.justify_status = client.post(f"/patients/{self.patient.identifiant}/acces/", {"motif": "prise_en_charge"})
        self.assertEqual(self.justify_status.status_code, 503)
        self.assertEqual(client.get("/patients/?identifiant=" + self.patient.identifiant).status_code, 200)
        cluster.reset()


class NativeHelpersTests(SantePlusTestCase):
    def test_gtid_count(self):
        from apps.continuity.nodes import gtid_count

        self.assertEqual(gtid_count(""), 0)
        self.assertEqual(gtid_count("3E11FA47-71CA-11E1-9E33-C80AA9429562:1-5"), 5)
        self.assertEqual(gtid_count("aaaa:1-3:7,\nbbbb:10-11"), 6)

    def test_sessions_and_cache_live_in_supervision_database(self):
        from django.contrib.sessions.models import Session

        from apps.continuity.routers import ClusterRouter

        router = ClusterRouter()
        self.assertEqual(router.db_for_write(Session), "ops")
        self.assertTrue(router.allow_migrate("ops", "sessions", "session"))
        self.assertFalse(router.allow_migrate("default", "sessions", "session"))
        self.client_for("medecin")
        self.assertTrue(Session.objects.using("ops").exists())

    def test_session_survives_cache_loss(self):
        from django.core.cache import cache

        client = self.client_for("medecin")
        cache.clear()
        self.assertEqual(client.get("/").status_code, 200)
