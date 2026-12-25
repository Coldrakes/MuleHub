import json
import os
import re
import stat
from time import monotonic
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile

from services import EPISODE_MARKER, RESOLUTION_MARKER, VIDEO_EXTENSIONS, OperationCancelled, ServiceError, check_cancelled, normalize, titles, video_resolution, year


MOVIE_FOLDERS = {"cine", "movie", "movies", "pelicula", "peliculas", "films", "film"}
SERIES_FOLDERS = {"serie", "series", "tv", "tv shows", "television"}
IGNORED_FOLDERS = {"sample", "samples", "extras", "bonus", "trailers", "featurettes"}
SEASON_FOLDER = re.compile(r"(?:s|season|temporada)\s*0*(\d{1,2})$")
NUMBERED_EPISODE = re.compile(r"^(?:(?:e|ep|episode|episodio|capitulo)\s*)?0*(\d{1,3})(?:\s|$)")
GENERIC_VIDEO = re.compile(r"(?:video|archivo|pelicula|movie|film|episodio|episode)\s*\d*")
UNPARSED_EPISODE = re.compile(r"\bs\d{1,2}\s*e\d|\btemporada\s+\d")
RELEASE_TAG = re.compile(
    RESOLUTION_MARKER.pattern + r"|(?<!\w)(?:web[ -]?dl|web[ -]?rip|blu[ -]?ray|"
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
    resolution: str = ""
    tmdb_id: int | None = None


@dataclass(frozen=True)
class LibraryScan:
    entries: list[LibraryEntry]
    unreadable: int
    unavailable_roots: tuple[str, ...] = ()
    folders: dict[str, tuple[int, tuple[str, ...]]] = field(default_factory=dict)
    unavailable_folders: tuple[str, ...] = ()


def load_library_index(path, locations):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if data["version"] != 1 or data["locations"] != [list(location) for location in locations]:
        return None
    entries = []
    for row in data["entries"]:
        entry = LibraryEntry(**{**row, "path": Path(row["path"])})
        if not all(isinstance(value, str) for value in (entry.kind, entry.title, entry.year, entry.resolution)):
            raise ValueError("Entrada inválida en el índice de la biblioteca.")
        if any(value is not None and type(value) is not int for value in (entry.season, entry.episode, entry.tmdb_id)):
            raise ValueError("Identificador inválido en el índice de la biblioteca.")
        entries.append(entry)
    if type(data["unreadable"]) is not int or data["unreadable"] < 0:
        raise ValueError("Recuento inválido en el índice de la biblioteca.")
    unavailable = data.get("unavailable_roots", [])
    if not isinstance(unavailable, list) or not all(isinstance(root, str) for root in unavailable):
        raise ValueError("Carpetas inaccesibles inválidas en el índice.")
    folders = {}
    for folder, (stamp, children) in data.get("folders", {}).items():
        if (type(stamp) is not int or not isinstance(children, list)
                or any(not isinstance(child, str) or Path(child).name != child
                       or child in {"", ".", ".."} for child in children)):
            raise ValueError("Subcarpetas inválidas en el índice.")
        folders[folder] = stamp, tuple(children)
    failed_folders = data.get("unavailable_folders", [])
    if not isinstance(failed_folders, list) or not all(isinstance(folder, str) for folder in failed_folders):
        raise ValueError("Subcarpetas inaccesibles inválidas en el índice.")
    return LibraryScan(entries, data["unreadable"], tuple(unavailable), folders, tuple(failed_folders))


def save_library_index(path, locations, scan):
    data = {
        "version": 1,
        "locations": locations,
        "entries": [{**asdict(entry), "path": str(entry.path)} for entry in scan.entries],
        "unreadable": scan.unreadable,
        "unavailable_roots": scan.unavailable_roots,
        "folders": scan.folders,
        "unavailable_folders": scan.unavailable_folders,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(data, file, ensure_ascii=False, separators=(",", ":"))
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class LibraryInventory:
    def __init__(self, entries=()):
        self.by_title = {}
        self.by_id = {}
        for entry in entries:
            self.by_title.setdefault((entry.kind, normalize(entry.title)), []).append(entry)
            if entry.tmdb_id is not None:
                self.by_id.setdefault((entry.kind, entry.tmdb_id), []).append(entry)

    def matching(self, item):
        release_year = year(item)
        kind = item["media_type"]
        identifier = item.get("id")
        exact = self.by_id.get((kind, identifier), ())
        return [*exact, *(
            entry for name in titles(item)
            for entry in self.by_title.get((kind, name), ())
            if (identifier is None or entry.tmdb_id is None)
            if not (entry.year and release_year and entry.year != release_year)
        )]


def series_status(entries, expected):
    if not expected:
        return "Sin comprobar"
    local = {(entry.season, entry.episode) for entry in entries}
    return "Completa" if expected <= local else "Incompleta"


def available_resolutions(entries):
    return " · ".join(sorted(
        {entry.resolution for entry in entries if entry.resolution},
        key=lambda value: (int(value[:-1]), value.endswith("p")), reverse=True,
    ))


def published_episodes(catalog, series_id):
    today = date.today().isoformat()
    details = catalog.get(f"tv/{series_id}")
    expected = set()
    for season in details["seasons"]:
        number = season["season_number"]
        if number <= 0 or (season.get("air_date") or "") > today:
            continue
        expected.update(published_season(catalog, series_id, number, today))
    return expected


def published_season(catalog, series_id, season, today=None):
    today = today or date.today().isoformat()
    response = catalog.get(f"tv/{series_id}/season/{season}")
    return {
        (season, episode["episode_number"]) for episode in response["episodes"]
        if episode.get("air_date") and episode["air_date"] <= today
    }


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


def identify(path, folders, root_name="", kind=""):
    stem = readable(path.stem)
    resolution = video_resolution(stem)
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
    series_folder = kind == "tv" or root_label in SERIES_FOLDERS or SERIES_FOLDERS.intersection(folder_names)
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
            return LibraryEntry("tv", title, path, year, season, episode, resolution)
        return LibraryEntry("unknown", stem or path.name, path, resolution=resolution)
    title, year = clean_title(stem)
    if title and not year and folders:
        folder_title, folder_year = clean_title(readable(folders[-1]))
        if folder_year and normalize(title) == normalize(folder_title):
            year = folder_year
    if not title or GENERIC_VIDEO.fullmatch(normalize(title)) or (not any(char.isalpha() for char in title) and not year):
        if folders and folder_names[-1] not in MOVIE_FOLDERS:
            folder_title, folder_year = clean_title(readable(folders[-1]))
            if folder_title and folder_year:
                return LibraryEntry("movie", folder_title, path, folder_year, resolution=resolution)
        return LibraryEntry("unknown", stem or path.name, path, resolution=resolution)
    return LibraryEntry("movie", title, path, year, resolution=resolution)


def scan_library(directory, kind="", stop_event=None, report_progress=None, *,
                 previous_folders=None, previous_by_folder=None):
    check_cancelled(stop_event)
    try:
        # La enumeración comprueba el acceso, sin resolver previamente cada componente UNC.
        root = Path(os.path.abspath(Path(directory).expanduser()))
    except (OSError, ValueError, RuntimeError):
        raise ServiceError("La carpeta de la biblioteca no existe o no es accesible.") from None

    entries = []
    errors = []
    folder_index = {}
    failed_folders = set()
    previous_folders = previous_folders or {}
    previous_by_folder = previous_by_folder or {}
    pending = [root]
    folders_visited = 0
    next_report = 0.0
    while pending:
        check_cancelled(stop_event)
        current = pending.pop()
        folders_visited += 1
        folders = current.relative_to(root).parts
        if report_progress and monotonic() >= next_report:
            report_progress(folders_visited, len(entries))
            next_report = monotonic() + .2
        check_cancelled(stop_event)
        try:
            try:
                attributes = current.stat(follow_symlinks=current == root)
            except OSError:
                if current != root:
                    raise
                attributes = None
            if current != root and (stat.S_ISLNK(attributes.st_mode)
                    or getattr(attributes, "st_reparse_tag", 0) == stat.IO_REPARSE_TAG_MOUNT_POINT):
                continue
            stamp = attributes.st_mtime_ns if attributes is not None else None
            cached = previous_folders.get(str(current))
            if cached and cached[0] == stamp:
                children = cached[1]
                pending.extend(current / name for name in children)
                entries.extend(previous_by_folder.get(current, ()))
                folder_index[str(current)] = cached
                continue
            children = []
            listing_incomplete = False
            with os.scandir(current) as listing:
                for member in listing:
                    check_cancelled(stop_event)
                    try:
                        if member.is_symlink():
                            continue
                        if member.is_dir(follow_symlinks=False):
                            if member.name.casefold() == ".mulehub" or normalize(member.name) in IGNORED_FOLDERS:
                                continue
                            if hasattr(member, "is_junction"):
                                junction = member.is_junction()
                            else:
                                attributes = member.stat(follow_symlinks=False)
                                junction = getattr(attributes, "st_reparse_tag", 0) == stat.IO_REPARSE_TAG_MOUNT_POINT
                            if not junction:
                                pending.append(current / member.name)
                                children.append(member.name)
                        elif Path(member.name).suffix.casefold() in VIDEO_EXTENSIONS:
                            entry = identify(current / member.name, folders, root.name, kind)
                            if entry is not None:
                                entries.append(entry)
                    except OSError as error:
                        errors.append(error)
                        failed_folders.add(str(current / member.name))
                        listing_incomplete = True
            if stamp is not None and not listing_incomplete:
                folder_index[str(current)] = stamp, tuple(sorted(children))
        except OSError as error:
            if current == root:
                raise ServiceError("No se pudo leer la carpeta de la biblioteca.") from None
            errors.append(error)
            failed_folders.add(str(current))
    check_cancelled(stop_event)
    entries.sort(key=lambda entry: (
        normalize(entry.title), entry.year, entry.season or 0, entry.episode or 0, str(entry.path).casefold(),
    ))
    if report_progress:
        report_progress(folders_visited, len(entries))
    return LibraryScan(entries, len(errors), folders=folder_index,
                       unavailable_folders=tuple(sorted(failed_folders)))


def scan_libraries(locations, stop_event=None, previous_entries=(), report_progress=None, *,
                   previous_folders=None, incremental=False):
    entries = {}
    errors = 0
    unavailable = []
    folder_index = {}
    failed_folders = set()
    previous_folders = previous_folders or {}
    previous_by_folder = {}
    if incremental:
        for entry in previous_entries:
            previous_by_folder.setdefault(entry.path.parent, []).append(entry)
    for index, (path, kind) in enumerate(locations, 1):
        def report(folders, files):
            report_progress(index, len(locations), folders, files)

        if report_progress:
            report(0, 0)
        try:
            result = scan_library(
                path, kind, stop_event, report if report_progress else None,
                previous_folders=previous_folders if incremental else None,
                previous_by_folder=previous_by_folder,
            )
        except OperationCancelled:
            raise
        except ServiceError:
            result = LibraryScan([], 1)
        errors += result.unreadable
        if result.unreadable:
            unavailable.append(path)
            failed = {Path(folder) for folder in result.unavailable_folders}
            if not failed:
                failed.add(Path(os.path.abspath(Path(path).expanduser())))
            failed_folders.update(map(str, failed))
            for entry in previous_entries:
                if ((not kind or entry.kind in (kind, "unknown"))
                        and any(entry.path.is_relative_to(folder) for folder in failed)):
                    entries.setdefault(entry.path, entry)
        folder_index.update(result.folders)
        for entry in result.entries:
            previous = entries.get(entry.path)
            if previous is None or previous.kind in (entry.kind, "unknown"):
                entries[entry.path] = entry
    return LibraryScan(list(entries.values()), errors, tuple(unavailable), folder_index, tuple(sorted(failed_folders)))
