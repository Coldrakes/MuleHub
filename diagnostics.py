import errno
import logging
import sqlite3
from logging.handlers import RotatingFileHandler


logger = logging.getLogger("mulehub")


def configure_diagnostics(directory):
    if logger.handlers:
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(directory / "mulehub.log", maxBytes=256_000, backupCount=1, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.WARNING)
    logger.propagate = False


def describe_error(error):
    code = getattr(error, "sqlite_errorname", "") or ""
    windows_code = getattr(error, "winerror", None)
    if code.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")) or windows_code in (32, 33):
        return "El archivo está ocupado. MuleHub volverá a intentarlo en el próximo ciclo si la descarga está en seguimiento."
    if code.startswith("SQLITE_READONLY") or isinstance(error, PermissionError) or windows_code in (5, 19):
        return "Windows denegó el acceso de escritura."
    if isinstance(error, FileExistsError):
        return "Ya existe un archivo con ese nombre en la biblioteca."
    if isinstance(error, FileNotFoundError) or code.startswith("SQLITE_CANTOPEN"):
        return "La ruta no está disponible o no se pudo abrir."
    if code.startswith("SQLITE_FULL") or getattr(error, "errno", None) == errno.ENOSPC:
        return "No hay espacio disponible."
    if isinstance(error, sqlite3.Error):
        return "Error al acceder a la base de seguimiento."
    return "No se pudo acceder al archivo."


def record_error(operation, error):
    # Se registran códigos técnicos, sin credenciales, URLs ni nombres de archivos.
    logger.warning(
        "%s: %s sqlite=%s winerror=%s errno=%s http=%s motivo=%s",
        operation, type(error).__name__, getattr(error, "sqlite_errorname", None),
        getattr(error, "winerror", None), getattr(error, "errno", None),
        getattr(error, "status", None), getattr(error, "reason", "") or None,
    )
