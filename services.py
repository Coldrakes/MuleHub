import json
import re
import time
import unicodedata
from pathlib import PurePath
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ServiceError(Exception):
    def __init__(self, message, status=None, reason=""):
        super().__init__(message)
        self.status = status
        self.reason = reason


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


def request(url, token="", body=None, method=None, binary=False):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
    payload = json.dumps(body).encode() if body is not None else None
    try:
        with build_opener(NoRedirect()).open(
            Request(url, payload, headers, method=method), timeout=12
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
    def __init__(self, token):
        if not token:
            raise ServiceError("Introduce el token de lectura de TMDB.")
        self.token = token

    def get(self, path, **params):
        query = urlencode({"language": "es-ES", **params})
        return request(f"https://api.themoviedb.org/3/{path}?{query}", self.token)

    def search(self, query):
        return self.media("search/multi", query=query)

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
    return list(dict.fromkeys(normalize(name) for name in (title(item), original) if name))


EPISODE_MARKER = re.compile(
    r"\b(?:s(?:eason)?|t(?:emporada)?)\s*(\d{1,2})\s*"
    r"(?:episodes?|episodios?|cap(?:itulo)?s?|[ecx])\s*(\d{1,3})\b"
    r"|\b(\d{1,2})\s*x\s*(\d{1,3})\b"
)


def episode_queries(variant, episode):
    season, number = episode
    markers = dict.fromkeys((
        f"s{season:02}e{number:02}", f"s{season}e{number}",
        f"{season}x{number:02}", f"{season}x{number}",
        f"t{season:02}e{number:02}", f"t{season:02}c{number:02}",
    ))
    return f"{variant} AND ({' OR '.join(markers)})", variant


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


def ranked_results(rows, item, episode=None, language="", resolution="1080p"):
    candidates = []
    title_variants = titles(item)
    for row in advertised_names(rows):
        name = row["name"]
        stem = normalize(PurePath(name).stem)
        if (
            PurePath(name).suffix.lower() not in VIDEO_EXTENSIONS
            or not re.fullmatch(r"[a-fA-F0-9]{32}", row["hash"])
            or row.get("already_downloaded")
            or row["size_bytes"] < 20 * 1024**2
            or {"sample", "trailer", "teaser"} & set(stem.split())
        ):
            continue
        matches = [variant for variant in title_variants if stem == variant or stem.startswith(variant + " ")]
        if not matches and episode is not None:
            stem = normalize(re.sub(r"^(?:\[[^\]]+\]\s*)+", "", PurePath(name).stem))
            matches = [variant for variant in title_variants if stem.startswith(variant + " ")]
        if not matches:
            continue
        suffix = stem[len(max(matches, key=len)):].strip()
        if episode is not None:
            if not matches_episode(suffix, episode):
                continue
        elif year(item) and suffix.split()[:1] != [year(item)]:
            continue
        sources = row["sources"]
        if sources["total"] < 1:
            continue
        language_match = bool(language and f" {normalize(language)} " in f" {stem} ")
        score = (
            sources["complete"] > 0,
            language_match,
            resolution in stem.split(),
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
    def __init__(self, url, password):
        validate_mule_url(url)
        if not password:
            raise ServiceError("Introduce la contraseña de administrador de amuleapi.")
        self.base = url.rstrip("/") + "/api/v1/"
        session = request(self.base + "auth/login?include_token=true", body={"password": password})
        if session.get("role") != "admin" or not session.get("token"):
            raise ServiceError("La cuenta de aMule debe tener permiso para añadir descargas.")
        self.token = session["token"]

    def call(self, path, body=None, method=None):
        return request(self.base + path, self.token, body, method)

    def downloads(self):
        return self.call("downloads?status=all")["downloads"]

    def search(self, query, network):
        started = self.call("search", {"query": query, "type": network, "file_type": "video"})
        path = f"search/{int(started['search_id'])}"
        deadline = time.monotonic() + 50
        while True:
            snapshot = self.call(path + "/results?limit=500")
            if snapshot["progress"]["state"] != "running":
                break
            if time.monotonic() >= deadline:
                self.call(path + "/stop", method="POST")
                snapshot = self.call(path + "/results?limit=500")
                break
            time.sleep(2)
        results = snapshot["results"]
        while results and len(results) < snapshot.get("total", len(results)):
            page = self.call(f"{path}/results?limit=500&offset={len(results)}")["results"]
            if not page:
                break
            results.extend(page)
        return results

    def find_media(self, item, episode, network, language, resolution):
        variants = titles(item)
        if episode is None:
            queries = [(f"{variant} {year(item)}".strip(),) for variant in variants]
        else:
            queries = [episode_queries(variant, episode) for variant in variants]
        rows = []
        ranked = []
        for batch_index, batch in enumerate(zip(*queries)):
            for variant, query in zip(variants, batch):
                try:
                    rows.extend(self.search(query, network))
                except ServiceError as error:
                    if error.reason != "complex_search":
                        raise
                    # aMule limita el número de términos de una expresión.
                    words = list(dict.fromkeys(variant.split()))[:8]
                    simpler = " ".join(words)
                    if episode is not None and batch_index == 0:
                        simpler += f" s{episode[0]:02}e{episode[1]:02}"
                    elif episode is None and year(item):
                        simpler += f" {year(item)}"
                    rows.extend(self.search(simpler, network))
            ranked = ranked_results(rows, item, episode, language, resolution)
            if ranked and ranked[0]["sources"]["complete"] > 0:
                break
        return ranked

    def download(self, file_hash, ecid=None):
        if not re.fullmatch(r"[a-fA-F0-9]{32}", file_hash):
            raise ServiceError("El identificador del archivo no es válido.")
        body = {"ecid": ecid} if ecid is not None else {}
        self.call(f"search/results/{file_hash}/download", body)
