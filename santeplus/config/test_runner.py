import tempfile
from pathlib import Path

from django.conf import settings
from django.test.runner import DiscoverRunner


class SantePlusTestRunner(DiscoverRunner):
    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        self._tmp = tempfile.TemporaryDirectory(prefix="santeplus-tests-")
        root = Path(self._tmp.name)
        settings.CLUSTER_STATE_FILE = root / "cluster_state.json"
        settings.AUDIT_SPOOL_FILE = root / "audit_spool.jsonl"
        settings.BACKUP_DIR = root / "backups"
        settings.EMBEDDED_WORKER = False

    def teardown_test_environment(self, **kwargs):
        super().teardown_test_environment(**kwargs)
        self._tmp.cleanup()

    def setup_databases(self, **kwargs):
        from apps.continuity.cluster import replication_context

        with replication_context(applying=False, writer=True):
            return super().setup_databases(**kwargs)
