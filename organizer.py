import errno
import msvcrt
import os
import re
import sqlite3
import stat
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from queue import SimpleQueue
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from diagnostics import describe_error, record_error, record_request
from library import LibraryEntry, scan_libraries
from services import Mule, OperationCancelled, ServiceError, VIDEO_EXTENSIONS, check_cancelled, title, video_resolution, year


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


def move_file(source, destination, info, stop_event=None, report_progress=None):
    check_cancelled(stop_event)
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
    copied = 0
    try:
        with NamedTemporaryFile(dir=destination.parent, prefix=".mulehub-", suffix=".partial", delete=False) as target:
            temporary = Path(target.name)
            with source.open("rb") as original:
                while True:
                    check_cancelled(stop_event)
                    block = original.read(1024 * 1024)
                    if not block:
                        break
                    target.write(block)
                    copied += len(block)
                    if report_progress is not None:
                        report_progress(copied)
            target.flush()
            os.fsync(target.fileno())
        if temporary.stat().st_size != info.st_size or file_identity(source.lstat()) != file_identity(info):
            raise ServiceError("El archivo de origen cambió durante la copia.")
        check_cancelled(stop_event)
        temporary.rename(destination)
        temporary = None
        if file_identity(source.lstat()) != file_identity(info):
            raise ServiceError("Se conservó el origen porque cambió durante el traslado.")
        source.unlink()
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class Organizer:
    def __init__(self, database, stop_event=None):
        self.database = database
        self.stop_event = stop_event
        self.moving = None
        self.incorporated = SimpleQueue()

    def connect(self):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        connection.execute("""
            CREATE TABLE IF NOT EXISTS transfers (
                server TEXT NOT NULL, hash TEXT NOT NULL, kind TEXT NOT NULL,
                title TEXT NOT NULL, year TEXT NOT NULL, season INTEGER, episode INTEGER,
                accepted INTEGER NOT NULL DEFAULT 0, moved TEXT NOT NULL DEFAULT '',
                problem TEXT NOT NULL DEFAULT '', tmdb_id INTEGER, PRIMARY KEY (server, hash)
            )
        """)
        if "tmdb_id" not in {column["name"] for column in connection.execute("PRAGMA table_info(transfers)")}:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                if "tmdb_id" not in {column["name"] for column in connection.execute("PRAGMA table_info(transfers)")}:
                    connection.execute("ALTER TABLE transfers ADD COLUMN tmdb_id INTEGER")
        return connection

    def scan_library(self, locations, previous=None, report_progress=None, *, cancel=None, incremental=False):
        scan = scan_libraries(
            locations, cancel if cancel is not None else self.stop_event,
            previous.entries if previous else (), report_progress,
            previous_folders=previous.folders if previous else None, incremental=incremental,
        )
        if not self.database.is_file():
            return scan
        with closing(self.connect()) as connection:
            identifiers = {
                (Path(row["moved"]), row["kind"]): row["tmdb_id"]
                for row in connection.execute(
                    "SELECT moved, kind, tmdb_id FROM transfers WHERE moved<>'' AND tmdb_id IS NOT NULL ORDER BY rowid"
                )
            }
        return replace(scan, entries=[
            replace(entry, tmdb_id=identifiers[entry.path, entry.kind])
            if (entry.path, entry.kind) in identifiers else entry
            for entry in scan.entries
        ])

    def enqueue(self, mule, row, item, episode):
        server = mule.base
        file_hash = row["hash"].lower()
        season, number = episode or (None, None)
        reference = {"file_hash": file_hash, "kind": item["media_type"], "tmdb_id": item.get("id"),
                     "season": season, "episode": number}
        if not local_server(server):
            mule.download(file_hash, row.get("ecid"))
            record_request("download_queued", **reference)
            return
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """INSERT INTO transfers (server, hash, kind, title, year, season, episode, tmdb_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(server, hash) DO UPDATE SET kind=excluded.kind, title=excluded.title,
                   year=excluded.year, season=excluded.season, episode=excluded.episode, tmdb_id=excluded.tmdb_id
                   WHERE transfers.accepted=0 OR transfers.moved<>'' OR transfers.tmdb_id IS NULL""",
                (server, file_hash, item["media_type"], title(item), year(item), *(episode or (None, None)), item.get("id")),
            )
        try:
            mule.download(file_hash, row.get("ecid"))
        except ServiceError as error:
            if error.status in (400, 401, 403, 404):
                with closing(self.connect()) as connection, connection:
                    connection.execute("DELETE FROM transfers WHERE server=? AND hash=? AND accepted=0", (server, file_hash))
            raise
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE transfers SET accepted=1, moved='', problem='' WHERE server=? AND hash=?",
                (server, file_hash),
            )
        record_request("download_queued", **reference)

    def accepted(self, server, file_hash):
        if not self.database.is_file():
            return False
        with closing(self.connect()) as connection:
            return connection.execute(
                "SELECT 1 FROM transfers WHERE server=? AND hash=? AND accepted=1 AND moved=''", (server, file_hash),
            ).fetchone() is not None

    def moved_downloads(self, url):
        if not self.database.is_file():
            return {}
        server = url.rstrip("/") + "/api/v1/"
        with closing(self.connect()) as connection:
            return {row["hash"]: Path(row["moved"]).name for row in connection.execute(
                "SELECT hash, moved FROM transfers WHERE server=? AND moved<>''", (server,),
            )}

    def tracked_downloads(self, url):
        if not self.database.is_file():
            return {}
        server = url.rstrip("/") + "/api/v1/"
        with closing(self.connect()) as connection:
            return {row["hash"]: row for row in connection.execute(
                "SELECT hash, kind, title, year, season, episode, tmdb_id, moved, problem "
                "FROM transfers WHERE server=? AND accepted=1",
                (server,),
            )}

    def unassigned_downloads(self, server, rows):
        if not local_server(server):
            return set()
        tracked = set()
        if self.database.is_file():
            with closing(self.connect()) as connection:
                tracked = {row["hash"] for row in connection.execute(
                    "SELECT hash FROM transfers WHERE server=?", (server,),
                )}
        return {
            row["hash"].lower() for row in rows
            if row.get("status") == "completed" and row["hash"].lower() not in tracked
            and Path(row["name"]).suffix.lower() in VIDEO_EXTENSIONS
        }

    def assign_completed(self, preferences, digest, item, episode):
        path = preferences.movies_directory if item["media_type"] == "movie" else preferences.series_directory
        if not path:
            raise ServiceError("Configura la carpeta de destino de la biblioteca en Ajustes.")
        if not local_server(preferences.mule_url) or not re.fullmatch(r"[a-f0-9]{32}", digest):
            raise ServiceError("La descarga debe pertenecer al aMule local.")
        mule = Mule(preferences.mule_url, preferences.mule_password, self.stop_event)
        info = mule.call(f"downloads/{digest}")
        if (info.get("status") != "completed" or info.get("hash", "").lower() != digest
                or Path(info.get("name") or "").suffix.lower() not in VIDEO_EXTENSIONS):
            raise ServiceError("El archivo ya no figura como vídeo completado en aMule.")
        with closing(self.connect()) as connection, connection:
            change = connection.execute(
                """INSERT OR IGNORE INTO transfers (server, hash, kind, title, year, season, episode, accepted, tmdb_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                (mule.base, digest, item["media_type"], title(item), year(item), *(episode or (None, None)), item.get("id")),
            )
            if not change.rowcount:
                raise ServiceError("El archivo ya está asignado a la biblioteca.")
        season, number = episode or (None, None)
        record_request("download_assigned", file_hash=digest, kind=item["media_type"], tmdb_id=item.get("id"),
                       season=season, episode=number)

    def organize(self, preferences):
        url = preferences.mule_url
        if ((self.stop_event is not None and self.stop_event.is_set())
                or not preferences.mule_password or not local_server(url)
                or not (preferences.movies_directory or preferences.series_directory)
                or not self.database.is_file()):
            return [], []
        with self.database.with_suffix(".move.lock").open("a+b") as lock:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return [], []
            return self.organize_pending(preferences)

    def organize_pending(self, preferences):
        url = preferences.mule_url
        server = url.rstrip("/") + "/api/v1/"
        with closing(self.connect()) as connection:
            pending = connection.execute(
                "SELECT * FROM transfers WHERE server=? AND moved='' ORDER BY rowid", (server,),
            ).fetchall()
        if not pending:
            return [], []
        mule = Mule(url, preferences.mule_password, self.stop_event)
        queue = {row["hash"].lower(): row for row in mule.downloads(reuse_recent=True)}
        moved = []
        problems = []
        for job in pending:
            if self.stop_event is not None and self.stop_event.is_set():
                break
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
                record_request("moving_to_library", file_hash=file_hash, tmdb_id=job["tmdb_id"])
                # El bloqueo de archivo coordina los traslados sin retener una transacción SQLite durante la copia.
                destination = self.organize_file(path, job, info)
                with closing(self.connect()) as connection, connection:
                    connection.execute(
                        "UPDATE transfers SET moved=?, problem='' WHERE server=? AND hash=?",
                        (str(destination), server, file_hash),
                    )
                moved.append(destination.name)
                record_request("moved_to_library", file_hash=file_hash, tmdb_id=job["tmdb_id"])
                self.incorporated.put((server, file_hash, path, LibraryEntry(
                    job["kind"], job["title"], destination, job["year"], job["season"],
                    job["episode"], video_resolution(destination.stem), job["tmdb_id"],
                )))
            except OperationCancelled:
                break
            except (OSError, ServiceError, ValueError) as error:
                message = str(error) if isinstance(error, ServiceError) else describe_error(error)
                if message != job["problem"]:
                    record_error("Traslado a la biblioteca", error)
                    record_request("move_error", file_hash=file_hash, tmdb_id=job["tmdb_id"],
                                   error_type=type(error).__name__)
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
        started = time.monotonic()

        def report_progress(copied):
            elapsed = time.monotonic() - started
            speed = copied / elapsed if copied and elapsed >= 1 else None
            remaining = max(details.st_size - copied, 0)
            self.moving = job["server"], job["hash"], {
                "name": destination.name,
                "status": "moving",
                "size_bytes": details.st_size,
                "progress": {"percent": 100 * copied / details.st_size if details.st_size else 0},
                "speed_bytes_per_second": speed,
                "remaining_seconds": remaining / speed if speed and remaining else None,
            }

        report_progress(0)
        try:
            move_file(source, destination, details, self.stop_event, report_progress)
        finally:
            self.moving = None
        return destination
