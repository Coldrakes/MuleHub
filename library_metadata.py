import json
import re
from datetime import date
from hashlib import sha256
from tempfile import NamedTemporaryFile

from diagnostics import record_error
from services import ServiceError, check_cancelled, normalize, request, title, year


def fetch_details(catalog, item):
    kind = item["media_type"]
    details = catalog.get(
        f"{kind}/{item['id']}",
        append_to_response="credits,recommendations,videos,similar" + (",external_ids,aggregate_credits" if kind == "tv" else ""),
        include_video_language="es,en",
    )
    return {**item, **details}


def fetch_image(path, size):
    if path and re.fullmatch(r"/[\w.-]+", path):
        try:
            return request(f"https://image.tmdb.org/t/p/{size}{path}", binary=True)
        except ServiceError:
            pass
    return b""


def load_local_metadata(key, folders, catalog, name, stop_event, *, selected=None, details=None, refresh_cast=False):
    kind, _, release_year = key
    digest = sha256(json.dumps(key, ensure_ascii=False).encode("utf-8")).hexdigest()[:20]
    paths = [folder / ".mulehub" / f"{digest}.json" for folder in folders]
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (data["version"] == 1 and data["item"]["media_type"] == kind and data["item"]["id"]
                    and (selected is None or data["item"]["id"] == selected["id"])
                    and isinstance(data["seasons"], dict)):
                break
        except (OSError, KeyError, TypeError, ValueError):
            continue
    else:
        data = None
    if data is not None:
        item = data["item"]
        if refresh_cast and kind == "tv" and catalog is not None and "aggregate_credits" not in item:
            try:
                credits = catalog.get(f"tv/{item['id']}/aggregate_credits")
            except ServiceError as error:
                record_error("Actualización del reparto de la serie", error)
            else:
                if isinstance(credits.get("cast"), list):
                    item["aggregate_credits"] = credits
                    write_local_metadata(path, data, stop_event)
        return data, path
    if catalog is None:
        return None
    item = selected or catalog.find_exact(kind, name, release_year)
    if not item:
        return None
    item = details if details is not None else fetch_details(catalog, item)
    seasons = {}
    if kind == "tv":
        today = date.today().isoformat()
        for season in item.get("seasons", []):
            number = season["season_number"]
            if (season.get("air_date") or "") > today:
                continue
            seasons[str(number)] = catalog.get(f"tv/{item['id']}/season/{number}")["episodes"]
    data = {"version": 1, "item": item, "seasons": seasons}
    path = paths[0]
    try:
        path.parent.mkdir(exist_ok=True)
        for field, size in (("poster", "w185"), ("backdrop", "w1280")):
            check_cancelled(stop_event)
            image = fetch_image(item.get(f"{field}_path"), size)
            if image:
                path.with_suffix(f".{field}.jpg").write_bytes(image)
    except OSError as error:
        record_error("Guardado de imágenes de la biblioteca", error)
    write_local_metadata(path, data, stop_event)
    return data, path


def write_local_metadata(path, data, stop_event):
    check_cancelled(stop_event)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = path.parent / file.name
            json.dump(data, file, ensure_ascii=False)
        temporary.replace(path)
    except OSError as error:
        record_error("Guardado de metadatos de la biblioteca", error)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as error:
                record_error("Limpieza de metadatos temporales", error)


def main_cast(item):
    if item["media_type"] == "tv":
        cast = (item.get("aggregate_credits") or {}).get("cast") or []
        if cast:
            ranked = sorted(cast, key=lambda person: (-(person.get("total_episode_count") or 0),
                                                       person.get("order") or 0))
            return [
                {**person, "character": max(
                    (role for role in person.get("roles") or [] if role.get("character")),
                    key=lambda role: role.get("episode_count") or 0, default={},
                ).get("character")}
                for person in ranked[:18]
            ]
    return (item.get("credits") or {}).get("cast", [])[:18]


def read_local_image(path, field):
    try:
        return path.with_suffix(f".{field}.jpg").read_bytes()
    except OSError:
        return b""


def origin_countries(item):
    return item.get("origin_country") or [
        country["iso_3166_1"] for country in item.get("production_countries", []) if country.get("iso_3166_1")
    ]


def library_filter_options(items):
    genres, languages, countries = {}, set(), {}
    for item in items:
        for genre in item.get("genres", []):
            genres[genre["id"]] = genre
        if item.get("original_language"):
            languages.add(item["original_language"])
        for code in origin_countries(item):
            countries.setdefault(code, code)
        for country in item.get("production_countries", []):
            code = country.get("iso_3166_1")
            if code in countries and country.get("name"):
                countries[code] = country["name"]
    return {
        "genres": sorted(genres.values(), key=lambda genre: normalize(genre["name"])),
        "languages": [{"iso_639_1": code, "english_name": code.upper()} for code in sorted(languages)],
        "countries": [{"iso_3166_1": code, "english_name": name} for code, name in countries.items()],
    }


def filter_library_titles(items, filters):
    genres = {int(value) for value in filters.get("genre", "").split("|") if value}
    minimum = float(filters.get("rating", 0))
    selected = [
        item for item in items
        if (not genres or genres.intersection(item.get("genre_ids") or [genre["id"] for genre in item.get("genres", [])]))
        and (not filters.get("year") or year(item) == filters["year"])
        and (not minimum or (item.get("vote_average") or 0) >= minimum)
        and (not filters.get("audio") or item.get("original_language") == filters["audio"])
        and (not filters.get("country") or filters["country"] in origin_countries(item))
    ]
    order = filters.get("sort", "title")
    if order == "title":
        return sorted(selected, key=lambda item: normalize(title(item)))
    if order == "date":
        return sorted(selected, key=lambda item: item.get("release_date") or item.get("first_air_date") or "", reverse=True)
    field = "vote_average" if order == "rating" else "popularity"
    return sorted(selected, key=lambda item: item.get(field) or 0, reverse=True)
