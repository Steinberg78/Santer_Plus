from .cluster import OPS, cluster

OPS_MODELS = {"opsevent", "backupschedule", "backuprecord", "failovertest"}
OPS_APPS = {"sessions", "django_cache"}


def is_ops_model(model):
    meta = model._meta
    return meta.app_label in OPS_APPS or (meta.app_label == "continuity" and meta.model_name in OPS_MODELS)


class ClusterRouter:
    def db_for_read(self, model, **hints):
        return OPS if is_ops_model(model) else cluster.read_alias()

    def db_for_write(self, model, **hints):
        return OPS if is_ops_model(model) else cluster.write_alias()

    def allow_relation(self, obj1, obj2, **hints):
        return is_ops_model(obj1) == is_ops_model(obj2)

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        ops_model = app_label in OPS_APPS or (app_label == "continuity" and model_name in OPS_MODELS)
        if db == OPS:
            return ops_model
        return not ops_model
