import errno
import json
import logging
import sqlite3
import sys
from pathlib import Path


logger = logging.getLogger("mulehub")
requests_logger = logging.getLogger("mulehub.requests")
requests_logger.propagate = False


def configure_diagnostics(directory):
    if logger.handlers:
        return
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    for channel, filename, level in (
        (logger, "mulehub.log", logging.WARNING),
        (requests_logger, "mulehub-solicitudes.log", logging.INFO),
    ):
        try:
            directory.mkdir(parents=True, exist_ok=True)
            handler = logging.FileHandler(directory / filename, mode="w", encoding="utf-8")
        except OSError:
            handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        channel.addHandler(handler)
        channel.setLevel(level)
        channel.propagate = False


def record_request(event, **fields):
    # Los eventos usan identificadores y estados. Se omiten URLs, rutas, nombres de archivo y credenciales.
    requests_logger.info("%s %s", event, json.dumps(
        {key: value for key, value in fields.items() if value is not None}, ensure_ascii=False,
    ))


def report_unhandled_error(error_type, error, traceback):
    frame = traceback
    while frame and frame.tb_next:
        frame = frame.tb_next
    location = f"{Path(frame.tb_frame.f_code.co_filename).name}:{frame.tb_lineno}" if frame else ""
    record_error(f"Error no controlado {location}".strip(), error)
    sys.__excepthook__(error_type, error, traceback)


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
