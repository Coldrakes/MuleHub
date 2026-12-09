import errno
import os
import re
import shutil
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from diagnostics import describe_error, record_error
from services import Mule, ServiceError, VIDEO_EXTENSIONS, title, video_resolution, year


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def local_server(url):
    return urlsplit(url).hostname in LOCAL_HOSTS


def plex_name(name, release_year):
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name)
    clean = re.sub(r"\s+", " ", clean).strip(" .")
    if not clean:
        raise ServiceError("El título no permite crear un nombre de archivo.")
    if re.fullmatch(r"(?i)(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])", clean.split(".")[0]):
        clean = "_" + clean
    suffix = f" ({release_year})" if re.fullmatch(r"\d{4}", release_year) else ""
    return clean[:140].rstrip(" .") + suffix


def plex_destination(root, job, extension, resolution=""):
    name = plex_name(job["title"], job["year"])
    folder = root / name
    filename = name
    if job["kind"] == "tv":
        folder /= f"Season {job['season']:02}"
        filename += f" - S{job['season']:02}E{job['episode']:02}"
    if resolution:
        filename += f" [{resolution}]"
    return folder / (filename + extension)


def file_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def move_file(source, destination, info):
    if file_identity(source.lstat()) != file_identity(info):
        raise ServiceError("El archivo de origen cambió antes del traslado.")
    try:
        # En Windows rename falla si el destino existe, incluso si aparece tras la comprobación.
        source.rename(destination)
        return
    except OSError as error:
        if error.errno != errno.EXDEV and getattr(error, "winerror", None) != 17:
            raise

    temporary = None
    try:
        with NamedTemporaryFile(dir=destination.parent, prefix=".mulehub-", suffix=".partial", delete=False) as target:
            temporary = Path(target.name)
            with source.open("rb") as original:
                shutil.copyfileobj(original, target, 1024 * 1024)
            target.flush()
            os.fsync(target.fileno())
        if temporary.stat().st_size != info.st_size or file_identity(source.lstat()) != file_identity(info):
            raise ServiceError("El archivo de origen cambió durante la copia.")
        temporary.rename(destination)
        temporary = None
        if file_identity(source.lstat()) != file_identity(info):
            raise ServiceError("Se conservó el origen porque cambió durante el traslado.")
        source.unlink()
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class Organizer:
    def __init__(self, database):
        self.database = database

    def connect(self):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        connection.execute("""
            CREATE TABLE IF NOT EXISTS transfers (
                server TEXT NOT NULL, hash TEXT NOT NULL, kind TEXT NOT NULL,
                title TEXT NOT NULL, year TEXT NOT NULL, season INTEGER, episode INTEGER,
                accepted INTEGER NOT NULL DEFAULT 0, moved TEXT NOT NULL DEFAULT '',
                problem TEXT NOT NULL DEFAULT '', PRIMARY KEY (server, hash)
            )
        """)
        return connection

    def enqueue(self, mule, row, item, episode):
        server = mule.base
        file_hash = row["hash"].lower()
        if not local_server(server):
            mule.download(file_hash, row.get("ecid"))
            return
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """INSERT OR IGNORE INTO transfers (server, hash, kind, title, year, season, episode)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (server, file_hash, item["media_type"], title(item), year(item), *(episode or (None, None))),
            )
        try:
            mule.download(file_hash, row.get("ecid"))
        except ServiceError as error:
            if error.status in (400, 401, 403, 404):
                with closing(self.connect()) as connection, connection:
                    connection.execute("DELETE FROM transfers WHERE server=? AND hash=? AND accepted=0", (server, file_hash))
            raise
        with closing(self.connect()) as connection, connection:
            connection.execute("UPDATE transfers SET accepted=1 WHERE server=? AND hash=?", (server, file_hash))

    def accepted(self, server, file_hash):
        if not self.database.is_file():
            return False
        with closing(self.connect()) as connection:
            return connection.execute(
                "SELECT 1 FROM transfers WHERE server=? AND hash=? AND accepted=1", (server, file_hash),
            ).fetchone() is not None

    def moved_files(self, url):
        if not self.database.is_file():
            return set()
        server = url.rstrip("/") + "/api/v1/"
        with closing(self.connect()) as connection:
            return {row[0] for row in connection.execute(
                "SELECT hash FROM transfers WHERE server=? AND moved<>''", (server,),
            )}

    def organize(self, preferences):
        url = preferences.mule_url
        if (not preferences.mule_password or not local_server(url)
                or not (preferences.movies_directory or preferences.series_directory)
                or not self.database.is_file()):
            return [], []
        server = url.rstrip("/") + "/api/v1/"
        with closing(self.connect()) as connection:
            pending = connection.execute(
                "SELECT * FROM transfers WHERE server=? AND moved='' ORDER BY rowid", (server,),
            ).fetchall()
        if not pending:
            return [], []
        mule = Mule(url, preferences.mule_password)
        queue = {row["hash"].lower(): row for row in mule.downloads()}
        moved = []
        problems = []
        for job in pending:
            path = preferences.movies_directory if job["kind"] == "movie" else preferences.series_directory
            if not path:
                continue
            file_hash = job["hash"]
            status = queue.get(file_hash, {}).get("status")
            try:
                if status == "completed":
                    info = mule.call(f"downloads/{file_hash}")
                    if info.get("status") != "completed":
                        continue
                elif status is None and job["accepted"]:
                    try:
                        info = mule.call(f"shared/{file_hash}")
                    except ServiceError as error:
                        if error.status == 404:
                            continue
                        raise
                    if info.get("incomplete") is not False:
                        continue
                    incoming = mule.call("categories/0").get("save_path")
                    if not incoming or Path(incoming) != Path(info.get("directory") or ""):
                        continue
                else:
                    if status and not job["accepted"]:
                        with closing(self.connect()) as connection, connection:
                            connection.execute("UPDATE transfers SET accepted=1 WHERE server=? AND hash=?", (server, file_hash))
                    continue
                if info.get("hash", "").lower() != file_hash:
                    continue
                with closing(self.connect()) as connection, connection:
                    connection.execute("BEGIN IMMEDIATE")
                    current = connection.execute(
                        "SELECT moved FROM transfers WHERE server=? AND hash=?", (server, file_hash),
                    ).fetchone()
                    if current is None or current["moved"]:
                        continue
                    destination = self.organize_file(path, job, info)
                    connection.execute(
                        "UPDATE transfers SET moved=?, problem='' WHERE server=? AND hash=?",
                        (str(destination), server, file_hash),
                    )
                moved.append(destination.name)
            except (OSError, ServiceError, ValueError) as error:
                message = str(error) if isinstance(error, ServiceError) else describe_error(error)
                if message != job["problem"]:
                    record_error("Traslado a la biblioteca", error)
                    with closing(self.connect()) as connection, connection:
                        connection.execute(
                            "UPDATE transfers SET problem=? WHERE server=? AND hash=?", (message, server, file_hash),
                        )
                problems.append(f"{job['title']} · {message}")
        return moved, problems

    def organize_file(self, path, job, info):
        name = info.get("name") or ""
        if name in {".", ".."} or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
            raise ServiceError("aMule devolvió un nombre de archivo no válido.")
        extension = Path(name).suffix.lower()
        if extension not in VIDEO_EXTENSIONS:
            raise ServiceError("El archivo finalizado no tiene una extensión de vídeo reconocida.")
        directory = Path(info.get("directory") or "")
        root = Path(path).expanduser()
        if not directory.is_absolute() or not root.is_absolute():
            raise ServiceError("aMule y la biblioteca deben usar rutas absolutas accesibles desde Windows.")
        root = root.resolve(strict=True)
        source = directory.resolve(strict=True) / name
        details = source.lstat()
        if not stat.S_ISREG(details.st_mode) or details.st_size != info.get("size_bytes"):
            raise ServiceError("El archivo local no coincide con la descarga finalizada de aMule.")
        destination = plex_destination(root, job, extension, video_resolution(Path(name).stem))
        if not destination.parent.resolve().is_relative_to(root):
            raise ServiceError("La carpeta de destino apunta fuera de la biblioteca.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source == destination:
            return destination
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(destination)
        move_file(source, destination, details)
        return destination
