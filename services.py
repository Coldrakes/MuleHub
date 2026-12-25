import json
import re
import time
import unicodedata
from copy import deepcopy
from pathlib import PurePath
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from diagnostics import record_request


class ServiceError(Exception):
    def __init__(self, message, status=None, reason=""):
        super().__init__(message)
        self.status = status
        self.reason = reason


class OperationCancelled(ServiceError):
    def __init__(self):
        super().__init__("Operación interrumpida al cerrar MuleHub.")


def check_cancelled(event):
    if event is not None and event.is_set():
        raise OperationCancelled()


VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".mov", ".webm", ".m4v", ".wmv"}
RESOLUTION_MARKER = re.compile(r"(?<![a-z0-9])(?:(?:4320|2160|1440|1080|720|576|480|360)[pi]|[48]k|uhd)(?![a-z0-9])")


def video_resolution(name):
    match = RESOLUTION_MARKER.search(name.casefold())
    if not match:
        return ""
    value = match[0]
    return {"8k": "4320p", "4k": "2160p", "uhd": "2160p"}.get(value, value)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(url, token="", body=None, method=None, binary=False, *, user_agent=None, timeout=12):
    headers = {"Accept": "application/json"}
    if user_agent:
        headers["User-Agent"] = user_agent
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
    payload = json.dumps(body).encode() if body is not None else None
    try:
        with build_opener(NoRedirect()).open(
            Request(url, payload, headers, method=method), timeout=timeout
        ) as response:
            data = response.read()
            return data if binary else json.loads(data) if data else None
    except HTTPError as error:
        reason = ""
        if error.code == 400 and urlsplit(url).path.endswith("/api/v1/search"):
            try:
                details = json.loads(error.read(4096)).get("error", {})
                if (details.get("code") == "amuled_rejected"
                        and "search expression is too complex" in details.get("message", "").casefold()):
                    reason = "complex_search"
            except (OSError, ValueError, AttributeError):
                pass
        message = ("aMule rechazó la expresión de búsqueda por compleja."
                   if reason else f"{urlsplit(url).hostname} respondió HTTP {error.code}.")
        raise ServiceError(message, error.code, reason) from None
    except (URLError, TimeoutError, OSError):
        raise ServiceError(f"No se pudo conectar con {urlsplit(url).hostname}.", 0) from None
    except ValueError:
        raise ServiceError("El servicio devolvió una respuesta inválida.") from None


class Catalog:
    def __init__(self, token, stop_event=None):
        if not token:
            raise ServiceError("Introduce el token de lectura de TMDB.")
        self.token = token
        self.stop_event = stop_event

    def get(self, path, **params):
        check_cancelled(self.stop_event)
        query = urlencode({"language": "es-ES", **params})
        return request(f"https://api.themoviedb.org/3/{path}?{query}", self.token)

    def search(self, query):
        return self.media("search/multi", query=query)

    def find_exact(self, kind, name, release_year):
        if kind == "movie" and release_year:
            return self.find_library_movie(name, release_year)
        matches = {}
        for item in self.search(name):
            if (item["media_type"] == kind and normalize(name) in titles(item)
                    and (not release_year or year(item) == release_year)):
                matches[item["id"]] = item
        return next(iter(matches.values())) if len(matches) == 1 else None

    def find_library_movie(self, name, release_year):
        normalized = normalize(name)
        if not normalized:
            return None
        matches = {}
        page = 1
        while True:
            response = self.get("search/movie", query=name, primary_release_year=release_year, page=page)
            for item in response["results"]:
                if year(item) != release_year:
                    continue
                candidate = {**item, "media_type": "movie"}
                if normalized in titles(candidate):
                    matches[item["id"]] = candidate
                    continue
                for label in (item.get("title"), item.get("original_title")):
                    if label and normalized in {normalize(part) for part in re.split(r"\s*[:：]\s*|\s+[-–—]\s+", label)}:
                        matches[item["id"]] = {**candidate, "library_title": name}
            if page >= response.get("total_pages", 1) or len(matches) > 1:
                break
            page += 1
        return next(iter(matches.values())) if len(matches) == 1 else None

    def shelves(self, kind):
        trending = self.media(f"trending/{kind or 'all'}/week")
        if not kind:
            return [
                ("En tendencia", trending),
                ("Películas populares", self.browse("movie", "movie/popular")),
                ("Series populares", self.browse("tv", "tv/popular")),
                ("Películas de acción", self.browse("movie", "discover/movie", with_genres=28)),
                ("Series de comedia", self.browse("tv", "discover/tv", with_genres=35)),
            ]
        popular = self.browse(kind, f"{kind}/popular")
        genres = (("Acción", 28), ("Ciencia ficción", 878)) if kind == "movie" else (
            ("Comedia", 35), ("Crimen", 80),
        )
        return [
            ("En tendencia", trending),
            ("Más populares", popular),
            *[(name, self.browse(kind, f"discover/{kind}", with_genres=genre)) for name, genre in genres],
        ]

    def browse(self, kind, path, **params):
        return [{**item, "media_type": kind} for item in self.get(path, **params)["results"]]

    def media(self, path, **params):
        return [item for item in self.get(path, **params)["results"] if item["media_type"] in {"movie", "tv"}]


def normalize(value):
    value = unicodedata.normalize("NFKD", value.casefold())
    return " ".join(re.findall(r"[^\W_]+", "".join(
        char for char in value if not unicodedata.combining(char)
    )))


def title(item):
    return item.get("title") or item["name"]


def year(item):
    return (item.get("release_date") or item.get("first_air_date") or "")[:4]


def titles(item):
    original = item.get("original_title") or item.get("original_name")
    return list(dict.fromkeys(normalize(name) for name in (title(item), original, item.get("library_title")) if name))


def media_search_titles(item):
    variants = titles(item)
    original = item.get("original_title") or item.get("original_name")
    localized = re.fullmatch(r"(.+?)\s+\(([^()]+)\)", title(item))
    if original and localized and normalize(localized[2]) == normalize(original):
        # Algunos títulos localizados incluyen el original entre paréntesis.
        variants = [normalize(localized[1]), *variants[1:], variants[0]]
    return list(dict.fromkeys(filter(None, variants)))


EPISODE_MARKER = re.compile(
    r"\b(?:s(?:eason)?|t(?:emporada)?)\s*(\d{1,2})\s*"
    r"(?:episodes?|episodios?|cap(?:itulo)?s?|[ecx])\s*(\d{1,3})\b"
    r"|\b(\d{1,2})\s*x\s*(\d{1,3})\b"
)


def episode_queries(variant, episode):
    season, number = episode
    canonical = f"s{season:02}e{number:02}"
    markers = dict.fromkeys((
        f"s{season}e{number}", f"{season}x{number}",
        f"t{season:02}e{number:02}", f"t{season:02}c{number:02}",
    ))
    aliases = f"{variant} AND ({' OR '.join(markers)})" if len(variant.split()) <= 4 else variant
    return f"{variant} {canonical}", f"{variant} {season}x{number:02}", aliases, variant


def matches_episode(suffix, episode):
    marker = EPISODE_MARKER.search(suffix)
    if marker is None:
        return False
    identifiers = marker.groups()[:2] if marker[1] else marker.groups()[2:]
    return tuple(map(int, identifiers)) == episode


def advertised_names(rows):
    for row in rows:
        yield row
        for alternate in row.get("alternate_names", []):
            yield {
                **row, "name": alternate["name"], "ecid": alternate["ecid"],
            }


SPANISH_TAGS = {"castellano", "espanol", "spanish", "spa", "esp", "cast", "latino", "latam"}
AUDIO_LANGUAGE_TAGS = (
    SPANISH_TAGS | {"es"},
    {"en", "eng", "english", "ingles"},
    {"fr", "fra", "fre", "french", "frances", "vf", "vfq"},
    {"it", "ita", "italian", "italiano"},
    {"de", "deu", "ger", "german", "aleman", "deutsch"},
    {"pt", "por", "portuguese", "portugues"},
    {"ja", "jpn", "japanese", "japones"},
    {"ko", "kor", "korean", "coreano"},
    {"zh", "zho", "chi", "chinese", "chino", "mandarin"},
    {"ru", "rus", "russian", "ruso"},
)
SUBTITLE_TAGS = {"sub", "subs", "subtitulos", "subtitles", "subtitulado", "subbed"}
SPANISH_AUDIO_CODEC = re.compile(r"\b(?:es (?:dts|e?ac ?3|aac)|(?:dts|e?ac ?3|aac) es)\b")
RELEASE_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
RELEASE_PREFIX = re.compile(r"^(?:web ?(?:dl|rip)|blu ?ray|b[dr]rip|hdtv|remux|m?(?:720|1080|2160)p)\b")


def matches_language(suffix, language):
    preferred = normalize(language)
    if not preferred:
        return False
    if preferred in SPANISH_TAGS | {"es"} and SPANISH_AUDIO_CODEC.search(suffix):
        return True
    tags = next((tags for tags in AUDIO_LANGUAGE_TAGS if preferred in tags), {preferred})
    for tag in tags - {"es"}:
        for match in re.finditer(rf"(?<!\w){re.escape(tag)}(?!\w)", suffix):
            neighbors = suffix[:match.start()].split()[-1:] + suffix[match.end():].split()[:1]
            if not SUBTITLE_TAGS.intersection(neighbors):
                return True
    return False


def release_suffix(name, variants, release_year):
    raw = PurePath(name).stem
    cleaned = re.sub(r"^(?:\[[^\]]+\]\s*)+", "", raw)
    cleaned = re.sub(r"^\d{1,3}\s*[-_.]\s*", "", cleaned)
    for stem in dict.fromkeys((normalize(raw), normalize(cleaned))):
        prefix = release_year + " "
        leading_year = bool(release_year and stem.startswith(prefix))
        stems = (stem, stem[len(prefix):]) if leading_year else (stem,)
        for candidate in stems:
            matches = [variant for variant in variants if candidate.startswith(variant + " ")]
            if matches:
                suffix = candidate[len(max(matches, key=len)):].strip()
                return candidate, suffix, candidate != stem
    return "", "", False


def ranked_results(rows, item, episode=None, language="", resolution="1080p", *,
                   require_language=False, allow_redownload=False, allow_other_languages=False):
    candidates = []
    title_variants = media_search_titles(item)
    for row in advertised_names(rows):
        name = row["name"]
        stem = normalize(PurePath(name).stem)
        if (
            PurePath(name).suffix.lower() not in VIDEO_EXTENSIONS
            or not re.fullmatch(r"[a-fA-F0-9]{32}", row["hash"])
            or (row.get("already_downloaded") and not allow_redownload)
            or row["size_bytes"] < 20 * 1024**2
            or {"sample", "trailer", "teaser"} & set(stem.split())
        ):
            continue
        release_year = year(item) if episode is None else ""
        stem, suffix, leading_year = release_suffix(name, title_variants, release_year)
        if not stem or {"camrip", "telesync", "hdcam"} & set(suffix.split()):
            continue
        if episode is not None:
            if not matches_episode(suffix, episode):
                continue
        elif release_year:
            years = RELEASE_YEAR.search(suffix)
            if leading_year:
                if years and years.start() == 0 and years[0] != release_year:
                    continue
            elif not years or years[0] != release_year or (years.start() and not RELEASE_PREFIX.match(suffix)):
                continue
        sources = row["sources"]
        if sources["total"] < 1:
            continue
        language_match = matches_language(suffix, language)
        if require_language and not allow_other_languages and not language_match:
            continue
        original_match = allow_other_languages and (
            matches_language(suffix, item.get("original_language") or "") or matches_language(suffix, "vo")
        )
        score = (
            language_match,
            original_match,
            sources["complete"] > 0,
            bool({resolution, f"m{resolution}"} & set(stem.split())),
            sources["complete"],
            sources["total"],
        )
        candidates.append((score, row))
    candidates.sort(key=lambda candidate: candidate[0], reverse=True)
    unique = {}
    for _, row in candidates:
        unique.setdefault(row["hash"].lower(), row)
    return list(unique.values())


def validate_mule_url(url):
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ServiceError("La URL de aMule no es válida.") from None
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if (
        not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment
        or any(char.isspace() for char in url) or port == 0
        or not (parsed.scheme == "https" or (parsed.scheme == "http" and local))
    ):
        raise ServiceError("Usa una URL HTTPS o la dirección HTTP local de aMule.")


class Mule:
    blocked_sources = {}
    blocked_lock = Lock()
    search_lock = Lock()
    queue_lock = Lock()
    queue_snapshots = {}
    queue_generation = 0
    productive_fallbacks = {}
    source_checks = {}

    def __init__(self, url, password, stop_event=None):
        self.stop_event = stop_event
        check_cancelled(stop_event)
        validate_mule_url(url)
        if not password:
            raise ServiceError("Introduce la contraseña de administrador de amuleapi.")
        self.base = url.rstrip("/") + "/api/v1/"
        session = request(self.base + "auth/login?include_token=true", body={"password": password})
        if session.get("role") != "admin" or not session.get("token"):
            raise ServiceError("La cuenta de aMule debe tener permiso para añadir descargas.")
        self.token = session["token"]

    def call(self, path, body=None, method=None):
        check_cancelled(self.stop_event)
        try:
            return request(self.base + path, self.token, body, method)
        except ServiceError as error:
            if error.reason or error.status != 400:
                raise
            operation = ("añadir a la cola" if path.endswith("/download")
                         else "iniciar la búsqueda" if path == "search"
                         else "consultar los resultados" if path.split("?", 1)[0].endswith("/results")
                         else "detener la búsqueda" if path.endswith("/stop") else "")
            if not operation:
                raise
            raise ServiceError(f"aMule rechazó la operación «{operation}» (HTTP 400).", 400, operation) from None

    def downloads(self, *, reuse_recent=False):
        check_cancelled(self.stop_event)
        with self.queue_lock:
            generation = Mule.queue_generation
            cached = self.queue_snapshots.get(self.base)
            if reuse_recent and cached and time.monotonic() - cached[0] < 5:
                return deepcopy(cached[1])
        started = time.monotonic()
        rows = self.call("downloads?status=all")["downloads"]
        with self.queue_lock:
            cached = self.queue_snapshots.get(self.base)
            if generation == Mule.queue_generation and (not cached or cached[0] <= started):
                self.queue_snapshots[self.base] = (started, deepcopy(rows))
                if len(self.queue_snapshots) > 8:
                    self.queue_snapshots.pop(next(iter(self.queue_snapshots)))
        return rows

    def invalidate_downloads(self):
        with self.queue_lock:
            Mule.queue_generation += 1
            self.queue_snapshots.pop(self.base, None)

    def downloads_with_connectivity(self, *, reuse_recent=False, only_hash=None):
        rows = self.downloads(reuse_recent=reuse_recent)
        for row in rows:
            file_hash = row["hash"].lower()
            if only_hash is not None and file_hash != only_hash:
                continue
            key = self.base, file_hash
            sources = row.get("sources") or {}
            if row.get("status") == "completed" or row.get("speed_bytes_per_second") or sources.get("transferring"):
                with self.blocked_lock:
                    self.blocked_sources.pop(key, None)
                    self.source_checks.pop(key, None)
                continue
            if row.get("status") not in {"waiting", "downloading"} or not sources.get("total"):
                with self.blocked_lock:
                    self.source_checks.pop(key, None)
                continue
            now = time.monotonic()
            signature = (sources["total"], row.get("completed_bytes"), row.get("transferred_bytes"))
            if reuse_recent and only_hash is None:
                with self.blocked_lock:
                    cached = self.source_checks.get(key)
                    if cached is None or cached[0] != signature:
                        self.source_checks[key] = (signature, now, None, False)
                        if len(self.source_checks) > 1024:
                            self.source_checks.pop(next(iter(self.source_checks)))
                        continue
                    _, stalled_since, checked_at, blocked = cached
                    if now - stalled_since < 20 or checked_at is not None and now - checked_at < 30:
                        if blocked:
                            row["low_id_blocked"] = True
                        continue
            try:
                details = self.call(f"downloads/{file_hash}/clients")
            except OperationCancelled:
                raise
            except ServiceError:
                continue
            clients = details.get("clients") or []
            blocked = (
                bool(clients) and len(clients) == details.get("total", len(clients))
                and len(clients) >= sources["total"]
                and all(client.get("download_state") == "low_to_low_ip" for client in clients)
            )
            with self.blocked_lock:
                previous = self.source_checks.get(key)
                self.source_checks[key] = (signature, previous[1] if previous and previous[0] == signature else now,
                                           now, blocked)
                if len(self.source_checks) > 1024:
                    self.source_checks.pop(next(iter(self.source_checks)))
                if blocked:
                    self.blocked_sources[key] = now + 300
                elif any(client.get("download_state") not in {None, "low_to_low_ip", "unknown"} for client in clients):
                    self.blocked_sources.pop(key, None)
            if blocked:
                row["low_id_blocked"] = True
        return rows

    def exclude_blocked_sources(self, rows):
        now = time.monotonic()
        with self.blocked_lock:
            keys = [key for key, until in self.blocked_sources.items() if until <= now]
            for key in keys:
                del self.blocked_sources[key]
            blocked = {digest for server, digest in self.blocked_sources if server == self.base}
        return [row for row in rows if row["hash"].lower() not in blocked]

    def search(self, query, network):
        # El núcleo admite una sola búsqueda eD2k activa, incluida la parte eD2k de «all».
        while not self.search_lock.acquire(timeout=0.25):
            check_cancelled(self.stop_event)
        try:
            return self.collect_search_results(query, network)
        finally:
            self.search_lock.release()

    def collect_search_results(self, query, network):
        try:
            started = self.call("search", {"query": query, "type": network, "file_type": "video"})
        except ServiceError as error:
            if error.status == 400 and error.reason != "complex_search":
                disconnected = self.disconnected_search_network(network)
                if disconnected:
                    raise ServiceError(
                        f"aMule aún no está conectado a {disconnected}.", 503, "network_disconnected",
                    ) from None
            raise
        path = f"search/{int(started['search_id'])}"
        deadline = time.monotonic() + 50
        active = True
        try:
            while True:
                snapshot = self.call(path + "/results?limit=500")
                active = snapshot["progress"]["state"] == "running"
                if not active:
                    break
                if time.monotonic() >= deadline:
                    self.call(path + "/stop", method="POST")
                    active = False
                    snapshot = self.call(path + "/results?limit=500")
                    break
                if self.stop_event is None:
                    time.sleep(2)
                else:
                    self.stop_event.wait(2)
                    check_cancelled(self.stop_event)
        finally:
            if active and self.stop_event is not None and self.stop_event.is_set():
                # La orden de parada debe llegar a la API aunque la búsqueda ya esté cancelada localmente.
                try:
                    request(self.base + path + "/stop", self.token, method="POST", timeout=5)
                except ServiceError as error:
                    if error.status not in (404, 409):
                        raise ServiceError("aMule no confirmó la cancelación.", error.status, "search_stop_failed") from None
        check_cancelled(self.stop_event)
        results = snapshot["results"]
        while results and len(results) < snapshot.get("total", len(results)):
            page = self.call(f"{path}/results?limit=500&offset={len(results)}")["results"]
            if not page:
                break
            results.extend(page)
        return results

    def disconnected_search_network(self, network):
        try:
            status = self.call("status")
        except ServiceError:
            return ""
        names = {"global": ("ed2k",), "local": ("ed2k",), "kad": ("kad",), "all": ("ed2k", "kad")}
        required = names.get(network, ())
        states = [(status.get(name) or {}).get("state") for name in required]
        if states and all(state in {"disconnected", "connecting", "stopped"} for state in states):
            return " o ".join("eD2k" if name == "ed2k" else "Kad" for name in required)
        return ""

    def find_media(self, item, episode, network, language, resolution, *,
                   exclude=(), require_language=False, allow_redownload=False, allow_other_languages=False):
        names = media_search_titles(item)
        if episode is None:
            batches = (names, tuple(f"{name} {year(item)}".strip() for name in names))
        else:
            batches = tuple(zip(*(episode_queries(name, episode) for name in names)))
        rows = {}
        ranked = []
        searched = set()
        networks = (network, "all", "kad") if network == "global" else (network,)
        for search_network in networks:
            try:
                strategy = (self.base, episode is not None, search_network)
                with self.blocked_lock:
                    preferred_batch = self.productive_fallbacks.get(strategy)
                order = list(range(len(batches)))
                if require_language and preferred_batch in order[2:]:
                    order.remove(preferred_batch)
                    order.insert(1, preferred_batch)
                for batch_index in order:
                    batch = batches[batch_index]
                    for title_variant, query in enumerate(batch):
                        key = search_network, query.casefold()
                        if key in searched:
                            continue
                        searched.add(key)
                        for row in self.search_media_query(query, search_network, episode,
                                                           batch=batch_index, title_variant=title_variant):
                            rows[row["hash"].lower(), row["name"]] = row
                    eligible = [row for (digest, _), row in rows.items() if digest not in exclude]
                    ranked = ranked_results(
                        self.exclude_blocked_sources(eligible), item, episode, language, resolution,
                        require_language=require_language, allow_redownload=allow_redownload,
                        allow_other_languages=allow_other_languages,
                    )
                    if ranked and ranked[0]["sources"]["complete"] > 0:
                        _, suffix, _ = release_suffix(ranked[0]["name"], names, year(item) if episode is None else "")
                        if not allow_other_languages or matches_language(suffix, language):
                            if require_language and batch_index:
                                with self.blocked_lock:
                                    self.productive_fallbacks[strategy] = batch_index
                                    if len(self.productive_fallbacks) > 24:
                                        self.productive_fallbacks.pop(next(iter(self.productive_fallbacks)))
                            return ranked
                if search_network == "all":
                    break
            except ServiceError as error:
                if search_network == network or (error.status != 400 and error.reason != "network_disconnected"):
                    raise
        return ranked

    def search_media_query(self, query, network, episode, *, batch=None, title_variant=None):
        started = time.monotonic()
        rows = None
        try:
            rows = self.search_media_variant(query, network, episode)
            return rows
        finally:
            record_request("search_variant", network=network, episode_search=episode is not None,
                           batch=batch, title_variant=title_variant,
                           duration_ms=round((time.monotonic() - started) * 1000),
                           results=len(rows) if rows is not None else None,
                           outcome="received" if rows is not None else "interrupted")

    def search_media_variant(self, query, network, episode):
        try:
            return self.search(query, network)
        except ServiceError as error:
            if error.reason != "complex_search":
                raise
        if " AND (" in query:
            # Las consultas simples de este episodio se prueban en sus propios pasos.
            return []
        words = query.split()
        marker = words[-1] if episode and EPISODE_MARKER.fullmatch(words[-1]) else ""
        if marker:
            words.pop()
        shortened = list(dict.fromkeys(words))[:6]
        if marker:
            shortened.append(marker)
        simpler = " ".join(shortened)
        if simpler == query:
            return []
        try:
            return self.search(simpler, network)
        except ServiceError as error:
            if error.reason != "complex_search":
                raise
            return []

    def download(self, file_hash, ecid=None):
        if not re.fullmatch(r"[a-fA-F0-9]{32}", file_hash):
            raise ServiceError("El identificador del archivo no es válido.")
        body = {"ecid": ecid} if ecid is not None else {}
        self.call(f"search/results/{file_hash}/download", body)
        self.invalidate_downloads()

    def cancel_download(self, file_hash):
        if not re.fullmatch(r"[a-fA-F0-9]{32}", file_hash):
            raise ServiceError("El identificador del archivo no es válido.")
        self.call(f"downloads/{file_hash}", method="DELETE")
        self.invalidate_downloads()
