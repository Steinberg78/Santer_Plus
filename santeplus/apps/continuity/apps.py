import os
import sys

from django.apps import AppConfig


class ContinuityConfig(AppConfig):
    name = "apps.continuity"
    label = "continuity"
    verbose_name = "Continuité de service"

    def ready(self):
        from django.conf import settings
        from django.db.backends.signals import connection_created
        from django.db.models.signals import post_delete, post_save
        from django.db.utils import OperationalError

        from .cluster import PRIMARY, REPLICA, cluster, is_replica_writer, primary_access_allowed
        from .replication import on_post_delete, on_post_save

        post_save.connect(on_post_save, dispatch_uid="sp_replication_save")
        post_delete.connect(on_post_delete, dispatch_uid="sp_replication_delete")

        def guard_connection(sender, connection, **kwargs):
            if connection.alias == PRIMARY and not cluster.primary_up and not primary_access_allowed():
                connection.close()
                raise OperationalError(2003, "Instance primaire injoignable")
            if connection.alias == REPLICA and not cluster.replica_writable() and not is_replica_writer():
                with connection.cursor() as cursor:
                    cursor.execute("SET SESSION TRANSACTION READ ONLY")

        connection_created.connect(guard_connection, dispatch_uid="sp_connection_guard")

        serving = "runserver" in sys.argv and (os.environ.get("RUN_MAIN") == "true" or "--noreload" in sys.argv)
        if settings.EMBEDDED_WORKER and serving:
            from .worker import start_embedded

            start_embedded()
