import os
import re
import stat
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from services import EPISODE_MARKER, VIDEO_EXTENSIONS, ServiceError, normalize, titles, year


MOVIE_FOLDERS = {"cine", "movie", "movies", "pelicula", "peliculas", "films", "film"}
SERIES_FOLDERS = {"serie", "series", "tv", "tv shows", "television"}
IGNORED_FOLDERS = {"sample", "samples", "extras", "bonus", "trailers", "featurettes"}
SEASON_FOLDER = re.compile(r"(?:s|season|temporada)\s*0*(\d{1,2})$")
NUMBERED_EPISODE = re.compile(r"^(?:(?:e|ep|episode|episodio|capitulo)\s*)?0*(\d{1,3})(?:\s|$)")
GENERIC_VIDEO = re.compile(r"(?:video|archivo|pelicula|movie|film|episodio|episode)\s*\d*")
UNPARSED_EPISODE = re.compile(r"\bs\d{1,2}\s*e\d|\btemporada\s+\d")
RELEASE_TAG = re.compile(
    r"(?<!\w)(?:2160p|1080p|720p|480p|4k|uhd|web[ -]?dl|web[ -]?rip|blu[ -]?ray|"
    r"b[rd]rip|hdtv|dvdrip|remux|[hx][ -]?26[45]|hevc|hdr10|av1)(?!\w)", re.IGNORECASE,
)


@dataclass(frozen=True)
class LibraryEntry:
    kind: str
    title: str
    path: Path
    year: str = ""
    season: int | None = None
    episode: int | None = None


@dataclass(frozen=True)
class LibraryScan:
    entries: list[LibraryEntry]
    unreadable: int


class LibraryInventory:
    def __init__(self, entries=()):
        self.by_title = {}
        for entry in entries:
            self.by_title.setdefault((entry.kind, normalize(entry.title)), []).append(entry)

    def matching(self, item):
        release_year = year(item)
        return [
            entry for name in titles(item)
            for entry in self.by_title.get((item["media_type"], name), ())
            if not (entry.year and release_year and entry.year != release_year)
        ]


def series_status(entries, expected):
    if not expected:
        return "Sin comprobar"
    local = {(entry.season, entry.episode) for entry in entries}
    return "Completa" if expected <= local else "Incompleta"


def published_episodes(catalog, series_id):
    today = date.today().isoformat()
    details = catalog.get(f"tv/{series_id}")
    expected = set()
    for season in details["seasons"]:
        number = season["season_number"]
        if number <= 0 or (season.get("air_date") or "") > today:
            continue
        response = catalog.get(f"tv/{series_id}/season/{number}")
        for episode in response["episodes"]:
            aired = episode.get("air_date")
            if aired and aired <= today:
                expected.add((number, episode["episode_number"]))
    return expected


def resolve_library_series(catalog, title, release_year):
    response = catalog.get("search/tv", query=title)
    candidates = []
    for item in response["results"]:
        if normalize(title) not in titles(item):
            continue
        if not release_year or year(item) == release_year:
            candidates.append(item)
    if len(candidates) != 1:
        raise ServiceError("TMDB no devolvió una coincidencia única para esta serie.")
    return candidates[0]["id"]


def readable(stem):
    return re.sub(r"\s+", " ", re.sub(r"[._]+", " ", stem)).strip(" -")


def clean_title(value):
    tag = RELEASE_TAG.search(value)
    if tag:
        value = value[:tag.start()]
    value = value.strip(" -[]()")
    match = re.search(r"[\s([]((?:18|19|20)\d{2})[)\]]?$", value)
    if match and int(match[1]) <= date.today().year + 2:
        return value[:match.start()].strip(" -[]()"), match[1]
    return value, ""


def identify(path, folders, root_name=""):
    stem = readable(path.stem)
    normalized = normalize(stem)
    if {"sample", "trailer", "teaser"} & set(normalized.split()):
        return None
    folder_names = [normalize(folder) for folder in folders]
    root_label = normalize(root_name)
    folders_with_season = [
        (index, match) for index, name in enumerate(folder_names)
        if (match := SEASON_FOLDER.fullmatch(name))
    ]
    marker = EPISODE_MARKER.search(normalized)
    series_folder = root_label in SERIES_FOLDERS or SERIES_FOLDERS.intersection(folder_names)
    if marker or folders_with_season or series_folder or UNPARSED_EPISODE.search(normalized):
        source = ""
        if folders_with_season:
            index, season_folder = folders_with_season[-1]
            if index > 0 and folder_names[index - 1] not in SERIES_FOLDERS:
                source = readable(folders[index - 1])
            elif index == 0 and root_label not in SERIES_FOLDERS:
                source = readable(root_name)
        season = episode = None
        if marker:
            identifiers = marker.groups()[:2] if marker[1] else marker.groups()[2:]
            season, episode = map(int, identifiers)
            if not source:
                # La cantidad de palabras conserva el corte al normalizar tildes y separadores.
                prefix_words = len(normalized[:marker.start()].split())
                words = list(re.finditer(r"[^\W_]+", stem))
                if 0 < prefix_words <= len(words):
                    source = stem[:words[prefix_words - 1].end()]
                elif folders and folder_names[-1] not in SERIES_FOLDERS:
                    source = readable(folders[-1])
        elif folders_with_season and (number := NUMBERED_EPISODE.match(normalized)):
            season, episode = int(season_folder[1]), int(number[1])
        title, year = clean_title(source)
        if title and season is not None and episode:
            return LibraryEntry("tv", title, path, year, season, episode)
        return LibraryEntry("unknown", stem or path.name, path)
    title, year = clean_title(stem)
    if title and not year and folders:
        folder_title, folder_year = clean_title(readable(folders[-1]))
        if folder_year and normalize(title) == normalize(folder_title):
            year = folder_year
    if not title or GENERIC_VIDEO.fullmatch(normalize(title)) or (not any(char.isalpha() for char in title) and not year):
        if folders and folder_names[-1] not in MOVIE_FOLDERS:
            folder_title, folder_year = clean_title(readable(folders[-1]))
            if folder_title and folder_year:
                return LibraryEntry("movie", folder_title, path, folder_year)
        return LibraryEntry("unknown", stem or path.name, path)
    return LibraryEntry("movie", title, path, year)


def scan_library(directory):
    try:
        root = Path(directory).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise OSError
    except (OSError, ValueError, RuntimeError):
        raise ServiceError("La carpeta de la biblioteca no existe o no es accesible.") from None

    entries = []
    errors = []
    for folder, subfolders, filenames in os.walk(root, onerror=errors.append):
        current = Path(folder)
        for name in subfolders[:]:
            if normalize(name) in IGNORED_FOLDERS:
                subfolders.remove(name)
                continue
            try:
                attributes = (current / name).lstat()
                if stat.S_ISLNK(attributes.st_mode) or getattr(attributes, "st_reparse_tag", 0) == stat.IO_REPARSE_TAG_MOUNT_POINT:
                    subfolders.remove(name)
            except OSError as error:
                errors.append(error)
                subfolders.remove(name)
        folders = current.relative_to(root).parts
        for filename in filenames:
            path = current / filename
            if path.suffix.casefold() not in VIDEO_EXTENSIONS:
                continue
            try:
                if path.is_symlink():
                    continue
            except OSError as error:
                errors.append(error)
                continue
            entry = identify(path, folders, root.name)
            if entry is not None:
                entries.append(entry)
    if any(error.filename and Path(error.filename) == root for error in errors):
        raise ServiceError("No se pudo leer la carpeta de la biblioteca.")
    entries.sort(key=lambda entry: (
        normalize(entry.title), entry.year, entry.season or 0, entry.episode or 0, str(entry.path).casefold(),
    ))
    return LibraryScan(entries, len(errors))
