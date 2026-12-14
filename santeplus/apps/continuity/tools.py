import glob
import shutil
from pathlib import Path

from django.conf import settings


class BackupError(Exception):
    pass


def mysql_tool(name):
    candidates = []
    if settings.MYSQL_BIN_DIR:
        candidates.append(Path(settings.MYSQL_BIN_DIR) / name)
        candidates.append(Path(settings.MYSQL_BIN_DIR) / f"{name}.exe")
    found = shutil.which(name)
    if found:
        candidates.append(Path(found))
    for pattern in ("C:/Program Files/MySQL/MySQL Server */bin", "C:/Program Files/MariaDB */bin", "/usr/sbin", "/usr/bin", "/usr/local/bin"):
        for directory in sorted(glob.glob(pattern), reverse=True):
            candidates.append(Path(directory) / f"{name}.exe")
            candidates.append(Path(directory) / name)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    raise BackupError(f"Outil « {name} » introuvable. Renseignez SANTEPLUS_MYSQL_BIN_DIR.")
