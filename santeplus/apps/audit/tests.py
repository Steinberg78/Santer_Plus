from apps.audit.models import AuditEvent
from apps.audit.services import log_event, verify_chain
from apps.core.testing import SantePlusTestCase


class AuditChainTests(SantePlusTestCase):
    def test_chain_valid_then_tampering_detected(self):
        for i in range(3):
            log_event(None, AuditEvent.Action.CONSULTATION, user=self.users["medecin"], details=f"evt {i}")
        self.assertTrue(verify_chain()["ok"])
        target = AuditEvent.objects.order_by("id")[1]
        AuditEvent.objects.filter(pk=target.pk).update(details="falsifié")
        result = verify_chain()
        self.assertFalse(result["ok"])
        self.assertEqual(result["altered"], [target.pk])

    def test_events_are_append_only_in_application(self):
        event = log_event(None, AuditEvent.Action.CONSULTATION, user=self.users["medecin"])
        with self.assertRaises(PermissionError):
            event.save()
        with self.assertRaises(PermissionError):
            event.delete()
