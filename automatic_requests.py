import json
import msvcrt
import sqlite3
from contextlib import closing

from diagnostics import describe_error, record_error
from library import published_episodes, published_season
from services import Catalog, Mule, ServiceError


ITEM_FIELDS = ("id", "media_type", "title", "name", "original_title", "original_name", "release_date", "first_air_date")


class AutomaticRequests:
    def __init__(self, database, organizer):
        self.database = database
        self.organizer = organizer

    def connect(self):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        connection.execute("""
            CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY, server TEXT NOT NULL, kind TEXT NOT NULL, tmdb_id INTEGER NOT NULL,
                scope TEXT NOT NULL, season INTEGER NOT NULL, episode INTEGER NOT NULL, item TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending', note TEXT NOT NULL DEFAULT '', hash TEXT NOT NULL DEFAULT '',
                UNIQUE(server, kind, tmdb_id, scope, season, episode)
            )
        """)
        return connection

    def add(self, url, item, episode=None, *, scope="item", season=None):
        if episode:
            season, number = episode
        else:
            number = -1
        snapshot = {key: item[key] for key in ITEM_FIELDS if key in item}
        with closing(self.connect()) as connection, connection:
            return self.insert(connection, url.rstrip("/"), snapshot, scope, -1 if season is None else season, number)

    def insert(self, connection, server, item, scope, season, episode):
        change = connection.execute(
            """INSERT INTO requests (server, kind, tmdb_id, scope, season, episode, item)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(server, kind, tmdb_id, scope, season, episode) DO UPDATE SET state='pending', note=''
               WHERE requests.state IN ('missing', 'error', 'local', 'expanded')""",
            (server, item["media_type"], item["id"], scope, season, episode, json.dumps(item, ensure_ascii=False)),
        )
        return bool(change.rowcount)

    def rows(self, url):
        if not self.database.is_file():
            return []
        with closing(self.connect()) as connection:
            return connection.execute(
                "SELECT * FROM requests WHERE server=? ORDER BY id DESC", (url.rstrip("/"),),
            ).fetchall()

    def next_job(self, preferences, inventory):
        if not self.database.is_file():
            return False
        with self.database.with_suffix(".lock").open("a+b") as lock:
            lock.seek(0)
            try:
                # El bloqueo de Windows se libera automáticamente al cerrar el proceso.
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return False
            return self.process(preferences, inventory)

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
        try:
            item = json.loads(job["item"])
            if job["scope"] != "item":
                self.expand(preferences, job, item)
            else:
                state, note = self.search(preferences, inventory, job, item)
                self.update(job, state, note)
        except ServiceError as error:
            if error.status in (0, 429, 500, 502, 503, 504):
                self.update(job, "pending", f"{error} Pendiente de reintento.")
                return False
            self.update(job, "error", str(error))
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError) as error:
            record_error("Solicitud automática", error)
            self.update(job, "error", "No se pudo completar la solicitud. " + describe_error(error))
        return True

    def expand(self, preferences, job, item):
        catalog = Catalog(preferences.catalog_token)
        if job["scope"] == "season":
            episodes = published_season(catalog, item["id"], job["season"])
        else:
            episodes = published_episodes(catalog, item["id"])
        with closing(self.connect()) as connection, connection:
            added = sum(
                self.insert(connection, job["server"], item, "item", season, episode)
                for season, episode in sorted(episodes)
            )
            note = f"{added} episodios preparados · {len(episodes) - added} ya solicitados" if episodes else "TMDB no devuelve episodios emitidos."
            connection.execute("UPDATE requests SET state='expanded', note=? WHERE id=?", (note, job["id"]))

    def search(self, preferences, inventory, job, item):
        episode = (job["season"], job["episode"]) if job["episode"] >= 0 else None
        matches = inventory.matching(item)
        if any(episode is None or (entry.season, entry.episode) == episode for entry in matches):
            return "local", "Ya está en la biblioteca."
        mule = Mule(preferences.mule_url, preferences.mule_password)
        queued = {row["hash"].lower() for row in mule.downloads()}
        if job["hash"] in queued or (job["hash"] and self.organizer.accepted(mule.base, job["hash"])):
            return "queued", "aMule ya había aceptado el archivo."
        rows = mule.find_media(item, episode, preferences.network, preferences.language, preferences.resolution)
        if not rows:
            return "missing", "No se encontraron archivos que coincidan."
        best = rows[0]
        file_hash = best["hash"].lower()
        with closing(self.connect()) as connection, connection:
            connection.execute("UPDATE requests SET hash=? WHERE id=?", (file_hash, job["id"]))
        if file_hash not in queued and not self.organizer.accepted(mule.base, file_hash):
            self.organizer.enqueue(mule, best, item, episode)
        return "queued", "Archivo añadido a aMule."

    def update(self, job, state, note):
        with closing(self.connect()) as connection, connection:
            connection.execute("UPDATE requests SET state=?, note=? WHERE id=?", (state, note, job["id"]))
