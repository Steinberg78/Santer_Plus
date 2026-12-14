from django.db import transaction


def atomic():
    from apps.continuity.cluster import cluster

    return transaction.atomic(using=cluster.write_alias())
