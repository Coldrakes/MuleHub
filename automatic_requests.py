import json
import msvcrt
import sqlite3
import time
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from queue import SimpleQueue
from threading import Event
from uuid import uuid4

from diagnostics import describe_error, record_error, record_request
from library import identify, published_episodes, published_season
from services import Catalog, Mule, OperationCancelled, ServiceError, check_cancelled, normalize, ranked_results, title, titles, year


ITEM_FIELDS = ("id", "media_type", "title", "name", "original_title", "original_name",
               "release_date", "first_air_date", "original_language")


def log_automatic_request(event, job, **fields):
    record_request(event, mode="automatic", request_id=job["id"], kind=job["kind"],
                   tmdb_id=job["tmdb_id"], scope=job["scope"],
                   season=job["season"] if job["season"] >= 0 else None,
                   episode=job["episode"] if job["episode"] >= 0 else None, **fields)


class AutomaticRequests:
    def __init__(self, organizer, stop_event=None):
        self.organizer = organizer
        self.database = organizer.database.with_name("pending-requests.sqlite3")
        self.lock_path = self.database.with_suffix(".lock")
        self.keeper = None
        self.persistence_warning = ""
        try:
            self.database.parent.mkdir(parents=True, exist_ok=True)
            with closing(self.connect()) as connection:
                connection.execute("PRAGMA journal_mode=WAL")
                self.initialize(connection)
        except (OSError, sqlite3.Error) as error:
            record_error("Apertura de las solicitudes guardadas", error)
            self.persistence_warning = "MuleHub no pudo abrir el registro de solicitudes. Solo se guardarán durante esta sesión."
            self.database = f"file:mulehub-{uuid4().hex}?mode=memory&cache=shared"
            self.lock_path = None
            self.keeper = self.connect()
            self.initialize(self.keeper)
        self.notices = SimpleQueue()
        self.closed = Event() if stop_event is None else stop_event
        self.without_sources_since = {}
        self.without_progress_since = {}

    def connect(self):
        connection = sqlite3.connect(self.database, uri=isinstance(self.database, str), timeout=1.5)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def initialize(connection):
        connection.execute("""
            CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY, server TEXT NOT NULL, kind TEXT NOT NULL, tmdb_id INTEGER NOT NULL,
                scope TEXT NOT NULL, season INTEGER NOT NULL, episode INTEGER NOT NULL, item TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending', note TEXT NOT NULL DEFAULT '', hash TEXT NOT NULL DEFAULT '',
                UNIQUE(server, kind, tmdb_id, scope, season, episode)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS replacements (
                request_id INTEGER NOT NULL, blocked_hash TEXT NOT NULL, checked_at INTEGER NOT NULL,
                candidate TEXT NOT NULL DEFAULT '', removed INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (request_id, blocked_hash)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS manual_requests (
                key TEXT PRIMARY KEY, server TEXT NOT NULL, item TEXT NOT NULL,
                season INTEGER, episode INTEGER, selected_hash TEXT NOT NULL DEFAULT ''
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS cleared_request_downloads (
                server TEXT NOT NULL, hash TEXT NOT NULL, PRIMARY KEY (server, hash)
            )
        """)
        connection.commit()

    def save_manual(self, key, server, item, episode):
        snapshot = {name: item[name] for name in ITEM_FIELDS if name in item}
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """INSERT INTO manual_requests (key, server, item, season, episode) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET item=excluded.item, selected_hash=''""",
                (key, server, json.dumps(snapshot, ensure_ascii=False), *(episode or (None, None))),
            )

    def manual_rows(self):
        with closing(self.connect()) as connection:
            return connection.execute("SELECT * FROM manual_requests ORDER BY rowid").fetchall()

    def select_manual_file(self, key, digest):
        with closing(self.connect()) as connection, connection:
            connection.execute("UPDATE manual_requests SET selected_hash=? WHERE key=?", (digest, key))

    def remove_manual(self, key):
        with closing(self.connect()) as connection, connection:
            connection.execute("DELETE FROM manual_requests WHERE key=?", (key,))

    def add(self, url, item, episode=None, *, scope="item", season=None):
        if episode:
            season, number = episode
        else:
            number = -1
        snapshot = {key: item[key] for key in ITEM_FIELDS if key in item}
        server = url.rstrip("/")
        season = -1 if season is None else season
        with closing(self.connect()) as connection, connection:
            added = self.insert(connection, server, snapshot, scope, season, number)
        record_request("registered" if added else "duplicate", mode="automatic", kind=item["media_type"],
                       tmdb_id=item["id"], scope=scope, season=season if season >= 0 else None,
                       episode=number if number >= 0 else None)
        return added

    def insert(self, connection, server, item, scope, season, episode):
        change = connection.execute(
            """INSERT INTO requests (server, kind, tmdb_id, scope, season, episode, item)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(server, kind, tmdb_id, scope, season, episode) DO UPDATE SET state='pending', note='', hash=''
               WHERE requests.state IN ('missing', 'no_new_candidates', 'other_language', 'error', 'queued')""",
            (server, item["media_type"], item["id"], scope, season, episode, json.dumps(item, ensure_ascii=False)),
        )
        return bool(change.rowcount)

    def rows(self, url):
        with closing(self.connect()) as connection:
            return connection.execute(
                "SELECT * FROM requests WHERE server=? ORDER BY id DESC", (url.rstrip("/"),),
            ).fetchall()

    def next_job(self, preferences, inventory, check_blocked=False):
        if self.closed.is_set():
            return False
        if self.lock_path is None:
            return self.process_next(preferences, inventory, check_blocked)
        with self.lock_path.open("a+b") as lock:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return False
            return self.process_next(preferences, inventory, check_blocked)

    def process_next(self, preferences, inventory, check_blocked):
        if check_blocked:
            self.remove_completed(preferences)
            if self.replace_blocked(preferences, inventory):
                return True
        return self.process(preferences, inventory)

    def remove_completed(self, preferences):
        url = preferences.mule_url
        with closing(self.connect()) as connection:
            tracked = connection.execute(
                "SELECT id, hash, kind, tmdb_id, scope, season, episode FROM requests WHERE server=? AND state='queued'",
                (url.rstrip("/"),),
            ).fetchall()
        if not tracked:
            return
        try:
            mule = Mule(url, preferences.mule_password, self.closed)
            complete = {row["hash"].lower() for row in mule.downloads() if row.get("status") == "completed"}
            complete.update(self.organizer.moved_downloads(url))
        except OperationCancelled:
            return
        except ServiceError as error:
            record_error("Comprobación de descargas completadas", error)
            return
        with closing(self.connect()) as connection, connection:
            for job in tracked:
                if job["hash"] in complete and connection.execute(
                    "SELECT 1 FROM requests WHERE id=? AND hash=? AND state='queued'", (job["id"], job["hash"]),
                ).fetchone():
                    self.remove(connection, job["id"])
                    log_automatic_request("download_completed", job, file_hash=job["hash"])

    def remove(self, connection, request_id):
        connection.execute("DELETE FROM replacements WHERE request_id=?", (request_id,))
        connection.execute("DELETE FROM requests WHERE id=?", (request_id,))

    def clear_finished(self, url, manual_keys, completed_hashes):
        with closing(self.connect()) as connection, connection:
            finished = connection.execute(
                """DELETE FROM requests WHERE server=?
                   AND state IN ('missing', 'no_new_candidates', 'other_language', 'error') RETURNING id""",
                (url.rstrip("/"),),
            ).fetchall()
            for digest in completed_hashes:
                finished.extend(connection.execute(
                    "DELETE FROM requests WHERE server=? AND state='queued' AND hash=? RETURNING id",
                    (url.rstrip("/"), digest),
                ).fetchall())
            connection.executemany("DELETE FROM replacements WHERE request_id=?", finished)
            connection.executemany("DELETE FROM manual_requests WHERE key=?", ((key,) for key in manual_keys))

    def clear_all(self, url):
        server = url.rstrip("/")
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """INSERT OR IGNORE INTO cleared_request_downloads
                   SELECT server, hash FROM requests WHERE server=? AND hash<>''""", (server,),
            )
            connection.execute("DELETE FROM replacements WHERE request_id IN (SELECT id FROM requests WHERE server=?)",
                               (server,))
            connection.execute("DELETE FROM requests WHERE server=?", (server,))
            connection.execute("DELETE FROM manual_requests WHERE server=?", (server,))

    def queued_media(self, url, item, transfers):
        tracked = self.organizer.tracked_downloads(url)
        aliases = set(titles(item))
        release_year = year(item)
        queued = {}
        for row in transfers:
            if row.get("status") == "completed":
                continue
            digest = row["hash"].lower()
            entry = tracked.get(digest)
            if entry is not None:
                kind, name, actual_year, season, episode = (
                    entry["kind"], entry["title"], entry["year"], entry["season"], entry["episode"],
                )
            else:
                detected = identify(Path(row["name"]), ())
                if detected is None:
                    continue
                kind, name, actual_year, season, episode = (
                    detected.kind, detected.title, detected.year, detected.season, detected.episode,
                )
            if (kind == item["media_type"] and normalize(name) in aliases
                    and not (actual_year and release_year and actual_year != release_year)):
                queued[(season, episode) if kind == "tv" else None] = row
        return queued

    def replace_blocked(self, preferences, inventory):
        server = preferences.mule_url.rstrip("/")
        now = int(time.time())
        tracked = self.organizer.tracked_downloads(preferences.mule_url)
        if not tracked and not any(row["state"] in {"queued", "replacing"} for row in self.rows(server)):
            return False
        try:
            mule = Mule(preferences.mule_url, preferences.mule_password, self.closed)
            transfers = {row["hash"].lower(): row for row in mule.downloads_with_connectivity(reuse_recent=True)}
        except OperationCancelled:
            return False
        except ServiceError as error:
            record_error("Consulta de fuentes bloqueadas", error)
            self.without_progress_since.clear()
            return False
        for key in tuple(self.without_progress_since):
            if key[0] == server and key[1] not in transfers:
                self.without_progress_since.pop(key)
        for digest, transfer in transfers.items():
            self.needs_alternative(server, digest, transfer)
        self.restore_tracked_downloads(server, tracked, transfers)
        with closing(self.connect()) as connection:
            jobs = connection.execute(
                """SELECT requests.*, replacements.candidate, COALESCE(replacements.removed, 0) AS removed FROM requests
                   LEFT JOIN replacements ON request_id=requests.id AND blocked_hash=requests.hash
                   WHERE server=? AND (
                       state='replacing' OR (state='queued' AND COALESCE(checked_at, 0) <= ?)
                   ) ORDER BY id""", (server, now - 300),
            ).fetchall()
        if not jobs:
            return False
        for job in jobs:
            old_hash = job["hash"]
            original = transfers.get(old_hash, {})
            candidate = job["candidate"]
            if not (self.needs_alternative(server, old_hash, original)
                    or job["state"] == "replacing" or candidate in transfers):
                continue
            try:
                self.replace_one(preferences, inventory, mule, job, transfers, now, candidate)
            except OperationCancelled:
                return False
            except (ServiceError, OSError, sqlite3.Error, KeyError, TypeError, ValueError) as error:
                record_error("Sustitución de descarga bloqueada", error)
                with closing(self.connect()) as connection:
                    replacement = connection.execute(
                        "SELECT removed, candidate FROM replacements WHERE request_id=? AND blocked_hash=?",
                        (job["id"], old_hash),
                    ).fetchone()
                if replacement and (replacement["removed"] or replacement["candidate"]):
                    self.update(job, "replacing", "Sustitución pendiente de reintento.")
                else:
                    self.update(job, "queued", "Se conserva la descarga anterior.")
            return True
        return False

    def restore_tracked_downloads(self, server, tracked, transfers):
        requests = self.rows(server)
        known = {row["hash"] for row in requests if row["hash"]}
        for digest, transfer in transfers.items():
            saved = tracked.get(digest)
            if not saved or digest in known or not self.needs_alternative(server, digest, transfer):
                continue
            kind = saved["kind"]
            season = saved["season"] if kind == "tv" else -1
            episode = saved["episode"] if kind == "tv" else -1
            if kind == "tv" and (season is None or episode is None):
                continue
            identity = f"{kind}|{normalize(saved['title'])}|{saved['year']}"
            # El seguimiento anterior no guardaba el ID de TMDB. La clave local solo dura esta sesión.
            media_id = -1 - int.from_bytes(sha256(identity.encode()).digest()[:7], "big")
            item = {
                "id": media_id, "media_type": kind,
                "title" if kind == "movie" else "name": saved["title"],
                "release_date" if kind == "movie" else "first_air_date": saved["year"],
            }
            with closing(self.connect()) as connection, connection:
                connection.execute(
                    """INSERT OR IGNORE INTO requests
                       (server, kind, tmdb_id, scope, season, episode, item, state, hash)
                       SELECT ?, ?, ?, 'item', ?, ?, ?, 'queued', ?
                       WHERE NOT EXISTS (SELECT 1 FROM cleared_request_downloads WHERE server=? AND hash=?)""",
                    (server, kind, media_id, season, episode, json.dumps(item, ensure_ascii=False), digest,
                     server, digest),
                )

    def needs_alternative(self, server, file_hash, transfer):
        key = server, file_hash
        stalled = self.stalled_without_progress(key, transfer)
        if transfer.get("low_id_blocked"):
            return True
        sources = transfer.get("sources") or {}
        if (transfer.get("status") in {"waiting", "downloading"}
                and sources.get("total") == 0 and not transfer.get("speed_bytes_per_second")):
            now = time.monotonic()
            return now - self.without_sources_since.setdefault(key, now) >= 60
        self.without_sources_since.pop(key, None)
        return stalled

    def stalled_without_progress(self, key, transfer):
        sources = transfer.get("sources") or {}
        progress = (transfer.get("progress") or {}).get("percent")
        if (transfer.get("status") in {"waiting", "downloading"}
                and (sources.get("total") or 0) > 0
                and not sources.get("transferring")
                and transfer.get("completed_bytes", progress) == 0
                and transfer.get("transferred_bytes", progress) == 0
                and not transfer.get("speed_bytes_per_second")):
            now = time.monotonic()
            return now - self.without_progress_since.setdefault(key, now) >= 300
        self.without_progress_since.pop(key, None)
        return False

    def replace_one(self, preferences, inventory, mule, job, transfers, now, candidate):
        old_hash = job["hash"]
        removed = bool(job["removed"])
        if candidate and (candidate in transfers or self.organizer.accepted(mule.base, candidate)):
            self.finish_replacement(mule, job, candidate, transfers.get(old_hash, {}))
            return
        if not removed and not self.needs_alternative(job["server"], old_hash, transfers.get(old_hash, {})):
            self.update(job, "queued", "La descarga anterior ya no está bloqueada.")
            return
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """INSERT INTO replacements (request_id, blocked_hash, checked_at) VALUES (?, ?, ?)
                   ON CONFLICT(request_id, blocked_hash) DO UPDATE SET checked_at=excluded.checked_at, candidate=''""",
                (job["id"], old_hash, now),
            )
            exclusions = dict(connection.execute(
                "SELECT blocked_hash, removed FROM replacements WHERE request_id=?", (job["id"],),
            ))
            connection.execute("UPDATE requests SET state='replacing', note='' WHERE id=?", (job["id"],))
        item = json.loads(job["item"])
        if item["id"] < 0 and preferences.catalog_token:
            try:
                match = Catalog(preferences.catalog_token, self.closed).find_exact(item["media_type"], title(item), year(item))
                if match:
                    item = match
            except ServiceError as error:
                record_error("Datos de la descarga recuperada", error)
        episode = (job["season"], job["episode"]) if job["episode"] >= 0 else None
        if any(episode is None or (entry.season, entry.episode) == episode for entry in inventory.matching(item)):
            self.update(job, "local", "Ya está en la biblioteca.")
            return
        if not removed and (
            (transfers[old_hash].get("sources") or {}).get("total") == 0
            or self.stalled_without_progress((job["server"], old_hash), transfers[old_hash])
        ):
            removed = self.remove_empty_download(mule, job)
        language = preferences.language or "español"
        rows, reusable = self.reuse_replacement_results(
            mule, old_hash, item, episode, exclusions, preferences, language,
        )
        if not rows:
            rows = mule.find_media(
                item, episode, preferences.network, language, preferences.resolution,
                exclude=exclusions, require_language=True, allow_redownload=True,
                allow_other_languages=preferences.allow_other_languages,
                search_log_mode="replacement" if preferences.save_search_results else None,
                removed_downloads={digest for digest, was_removed in exclusions.items()
                                   if was_removed or (digest == old_hash and removed)},
            )
        if not rows:
            if removed:
                state, note = self.empty_search(mule, language)
                self.update(job, state, "Descarga sin progreso retirada. " + note)
            else:
                self.update(job, "queued", "Sin alternativa compatible. Se conserva la descarga anterior.")
            return
        current = {row["hash"].lower(): row for row in mule.downloads_with_connectivity(only_hash=old_hash)}
        original = current.get(old_hash, {})
        if not removed and not self.needs_alternative(job["server"], old_hash, original):
            mule.clear_started_searches()
            self.update(job, "queued", "La descarga anterior ya no está bloqueada.")
            return
        best = rows[0]
        candidate = best["hash"].lower()
        if reusable:
            mule.started_searches.extend(reusable)
            record_request("replacement_reused_results", previous_hash=old_hash,
                           file_hash=candidate, candidates=len(rows))
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE replacements SET candidate=? WHERE request_id=? AND blocked_hash=?",
                (candidate, job["id"], old_hash),
            )
        if candidate not in current and not self.organizer.accepted(mule.base, candidate):
            if self.closed.is_set():
                mule.clear_started_searches()
                return
            self.organizer.enqueue(mule, best, item, episode)
        else:
            mule.record_search_selection(best)
            self.organizer.track_download_searches(mule, candidate)
        self.finish_replacement(mule, job, candidate, original)

    def reuse_replacement_results(self, mule, old_hash, item, episode, excluded, preferences, language):
        searches = self.organizer.searches_for_download(mule.base, old_hash)
        try:
            rows, reusable = mule.previous_search_results(searches)
        except ServiceError as error:
            record_error("Consulta de resultados previos para una sustitución", error)
            return [], []
        available = mule.exclude_blocked_sources(
            row for row in rows if row["hash"].lower() not in excluded and row["sources"]["complete"] > 0
        )
        ranked = ranked_results(
            available, item, episode, language, preferences.resolution, require_language=True,
            allow_redownload=True, allow_other_languages=preferences.allow_other_languages,
        )
        return ranked, reusable if ranked else []

    def remove_empty_download(self, mule, job):
        digest = job["hash"]
        try:
            detail = mule.call(f"downloads/{digest}")
            if (detail.get("status") not in {"waiting", "downloading"}
                    or (
                        (detail.get("sources") or {}).get("total") != 0
                        and not self.stalled_without_progress((job["server"], digest), detail)
                    )
                    or detail.get("completed_bytes") != 0
                    or detail.get("transferred_bytes") != 0
                    or detail.get("speed_bytes_per_second")):
                return False
            if self.closed.is_set():
                return False
            mule.cancel_download(digest)
        except OperationCancelled:
            return False
        except ServiceError as error:
            if error.status != 404:
                raise
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE replacements SET removed=1 WHERE request_id=? AND blocked_hash=?",
                (job["id"], digest),
            )
        log_automatic_request("download_removed", job, file_hash=digest, reason="no_progress")
        return True

    def finish_replacement(self, mule, job, candidate, previous):
        if self.needs_alternative(job["server"], job["hash"], previous):
            try:
                if self.stalled_without_progress((job["server"], job["hash"]), previous):
                    self.remove_empty_download(mule, job)
                else:
                    digest = job["hash"]
                    current = next((row for row in mule.downloads_with_connectivity(only_hash=digest)
                                    if row["hash"].lower() == digest), {})
                    if (current.get("low_id_blocked") and current.get("status") in {"waiting", "downloading"}
                            and not current.get("speed_bytes_per_second")
                            and not (current.get("sources") or {}).get("transferring")
                            and (current.get("transferred_bytes") or 0) <= (previous.get("transferred_bytes") or 0)
                            and (current.get("completed_bytes") or 0) <= (previous.get("completed_bytes") or 0)):
                        mule.cancel_download(digest)
                        with closing(self.connect()) as connection, connection:
                            connection.execute(
                                "UPDATE replacements SET removed=1 WHERE request_id=? AND blocked_hash=?",
                                (job["id"], digest),
                            )
                        log_automatic_request("download_removed", job, file_hash=digest, reason="low_id")
            except ServiceError as error:
                if error.status not in (404, 409):
                    record_error("Retirada de descarga sustituida", error)
                    self.update(job, "replacing", "Alternativa en aMule. Pendiente de retirar la descarga anterior.")
                    return
        self.without_sources_since.pop((job["server"], job["hash"]), None)
        self.without_progress_since.pop((job["server"], job["hash"]), None)
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE requests SET hash=?, state='queued', note=? WHERE id=?",
                (candidate, "Archivo alternativo añadido a aMule.", job["id"]),
            )
        log_automatic_request("download_replaced", job, file_hash=candidate, previous_hash=job["hash"])

    def process(self, preferences, inventory):
        server = preferences.mule_url.rstrip("/")
        with closing(self.connect()) as connection, connection:
            job = connection.execute(
                """SELECT * FROM requests WHERE server=? AND state IN ('working', 'pending')
                   ORDER BY CASE state WHEN 'working' THEN 0 ELSE 1 END, id LIMIT 1""", (server,),
            ).fetchone()
            if job is None:
                return False
            connection.execute("UPDATE requests SET state='working', note='' WHERE id=?", (job["id"],))
        log_automatic_request("searching" if job["scope"] == "item" else "expanding", job)
        try:
            item = json.loads(job["item"])
            if job["scope"] != "item":
                self.expand(preferences, inventory, job, item)
            else:
                state, note = self.search(preferences, inventory, job, item)
                if state == "finished":
                    with closing(self.connect()) as connection, connection:
                        self.remove(connection, job["id"])
                    log_automatic_request("finished", job, reason=note)
                else:
                    self.update(job, state, note)
        except OperationCancelled:
            self.update(job, "pending", "Se retomará al volver a abrir MuleHub.")
            return False
        except ServiceError as error:
            record_error("Solicitud automática", error)
            if self.closed.is_set():
                self.update(job, "pending", "Se retomará al volver a abrir MuleHub.")
                return False
            if error.status in (0, 429, 500, 502, 503, 504):
                self.update(job, "pending", f"{error} Pendiente de reintento.")
                return False
            self.update(job, "error", str(error))
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError) as error:
            record_error("Solicitud automática", error)
            if (getattr(error, "sqlite_errorname", "") or "").startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
                self.update(job, "pending", "Base de seguimiento ocupada. Pendiente de reintento.")
                return False
            self.update(job, "error", "No se pudo completar la solicitud. " + describe_error(error))
        return True

    def expand(self, preferences, inventory, job, item):
        catalog = Catalog(preferences.catalog_token, self.closed)
        if job["scope"] == "season":
            episodes = published_season(catalog, item["id"], job["season"])
        else:
            episodes = published_episodes(catalog, item["id"])
        local = {(entry.season, entry.episode) for entry in inventory.matching(item) if entry.path.is_file()}
        mule = Mule(preferences.mule_url, preferences.mule_password, self.closed)
        queued = set(self.queued_media(preferences.mule_url, item, mule.downloads()))
        missing = episodes - local - queued
        with closing(self.connect()) as connection, connection:
            added = sum(
                self.insert(connection, job["server"], item, "item", season, episode)
                for season, episode in sorted(missing)
            )
            self.remove(connection, job["id"])
        scope = "Serie completa" if job["scope"] == "series" else f"Temporada {job['season']}"
        if episodes:
            summary = (
                f"Para buscar: {added} · En biblioteca: {len(episodes & local)} · "
                f"En aMule: {len((episodes - local) & queued)} · "
                f"Ya solicitados: {len(missing) - added}"
            )
        else:
            summary = "TMDB no devuelve episodios emitidos."
        self.notices.put(f"{title(item)} · {scope}\n{summary}")
        log_automatic_request("expanded", job, scheduled=added, published=len(episodes))

    def search(self, preferences, inventory, job, item):
        episode = (job["season"], job["episode"]) if job["episode"] >= 0 else None
        name = f"{title(item)} · S{episode[0]:02}E{episode[1]:02}" if episode else title(item)
        matches = inventory.matching(item)
        if any((episode is None or (entry.season, entry.episode) == episode) and entry.path.is_file()
               for entry in matches):
            self.notices.put(f"{name} ya está en la biblioteca.")
            return "finished", "in_library"
        mule = Mule(preferences.mule_url, preferences.mule_password, self.closed)
        transfers = mule.downloads(reuse_recent=True)
        if job["hash"] and any(row["hash"].lower() == job["hash"] and row.get("status") == "completed"
                               for row in transfers):
            return "queued", "aMule ya completó el archivo."
        queued = {row["hash"].lower(): row for row in transfers if row.get("status") != "completed"}
        match = self.queued_media(preferences.mule_url, item, transfers).get(episode) or queued.get(job["hash"])
        if match:
            self.notices.put(f"{name} ya está en la cola de aMule.")
            if match["hash"].lower() == job["hash"]:
                return "queued", ""
            return "finished", "already_queued"
        with closing(self.connect()) as connection:
            excluded = {row[0] for row in connection.execute(
                "SELECT blocked_hash FROM replacements WHERE request_id=? AND removed=1", (job["id"],),
            )}
        language = preferences.language or "español"
        rows = mule.find_media(
            item, episode, preferences.network, language, preferences.resolution,
            exclude=excluded | queued.keys(), require_language=True, allow_redownload=True,
            allow_other_languages=preferences.allow_other_languages,
            search_log_mode="automatic" if preferences.save_search_results else None,
            removed_downloads=excluded,
        )
        if not rows:
            return self.empty_search(mule, language)
        best = rows[0]
        file_hash = best["hash"].lower()
        current = [row for row in mule.downloads() if row.get("status") != "completed"]
        if (episode in self.queued_media(preferences.mule_url, item, current)
                or any(row["hash"].lower() == file_hash for row in current)):
            mule.clear_started_searches()
            self.notices.put(f"{name} ya está en aMule.")
            return "finished", "already_queued"
        check_cancelled(self.closed)
        with closing(self.connect()) as connection, connection:
            connection.execute("UPDATE requests SET hash=? WHERE id=?", (file_hash, job["id"]))
        self.organizer.enqueue(mule, best, item, episode)
        return "queued", "Archivo añadido a aMule."

    @staticmethod
    def empty_search(mule, language):
        if mule.search_empty_reason == "other_language":
            return "other_language", f"Hay alternativas de otro idioma. Idioma solicitado · {language}."
        if mule.search_empty_reason == "no_new_candidates":
            return "no_new_candidates", "Los candidatos compatibles ya se retiraron o estaban excluidos."
        return "missing", "No se encontraron archivos compatibles."

    def update(self, job, state, note):
        with closing(self.connect()) as connection, connection:
            connection.execute("UPDATE requests SET state=?, note=? WHERE id=?", (state, note, job["id"]))
        log_automatic_request(state, job)
