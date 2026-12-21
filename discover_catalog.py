import re
from functools import lru_cache

from services import Catalog, normalize, titles


PERSON_ROLES = ("actor", "director")


SECTIONS = {
    "movie": (("popular", "Películas populares"), ("now_playing", "Últimos estrenos"),
              ("upcoming", "Próximos estrenos"), ("top_rated", "Mejor valoradas")),
    "tv": (("popular", "Series populares"), ("on_the_air", "Series en emisión"),
           ("airing_today", "Series emitidas hoy"), ("top_rated", "Mejor valoradas")),
}
MOVIE_GENRES = (28, 12, 878, 35, 27, 18, 16)


class DiscoverCatalog(Catalog):
    @lru_cache(maxsize=2)
    def genres(self, kind):
        return self.get(f"genre/{kind}/list")["genres"]

    def sections(self, kind):
        lookup = {genre["id"]: genre["name"] for genre in self.genres(kind)}
        ids = MOVIE_GENRES if kind == "movie" else lookup
        return [("day", "Tendencias de hoy"), ("week", "Tendencias de la semana"), *SECTIONS[kind],
                *((f"genre-{key}", lookup[key]) for key in ids if key in lookup)]

    @lru_cache(maxsize=12)
    def metadata(self, kind):
        return {
            "genres": self.genres(kind),
            "countries": self.get("configuration/countries"),
            "languages": self.get("configuration/languages"),
        }

    def shelf(self, kind, section):
        if section in {"day", "week"}:
            return self.get(f"trending/{kind}/{section}")["results"]
        if section in dict(SECTIONS[kind]):
            return self.get(f"{kind}/{section}", **({"region": "ES"} if kind == "movie" else {}))["results"]
        if re.fullmatch(r"genre-[0-9]{1,5}", section):
            return self.get(f"discover/{kind}", with_genres=section[6:], sort_by="popularity.desc")["results"]
        raise ValueError("Categoría desconocida.")

    def results(self, kind, query):
        page = int(query.get("page", "1"))
        text = query.get("q", "").strip()[:150]
        genre = query.get("genre", "")
        year = query.get("year", "")
        language = query.get("audio", "")
        country = query.get("country", "")
        actor = query.get("actor", "")
        director = query.get("director", "")
        people = {role: query[role] for role in PERSON_ROLES if query.get(role)}
        minimum = float(query.get("rating") or 0)
        order = query.get("sort", "popularity")
        date_key = "release_date" if kind == "movie" else "first_air_date"
        title_key = "title" if kind == "movie" else "name"
        ordering = {"popularity": "popularity.desc", "rating": "vote_average.desc",
                    "date": f"{date_key}.desc", "title": f"{title_key}.asc"}
        if not (1 <= page <= 500 and 0 <= minimum <= 10 and order in ordering
                and re.fullmatch(r"(?:[0-9]{1,5}(?:\|[0-9]{1,5})*)?", genre)
                and re.fullmatch(r"(?:[0-9]{4})?", year)
                and re.fullmatch(r"(?:[a-z]{2})?", language)
                and re.fullmatch(r"(?:[A-Z]{2})?", country)
                and len(people) <= 1
                and all(re.fullmatch(r"[1-9][0-9]{0,9}", person) for person in people.values())):
            raise ValueError("Comprueba los filtros introducidos.")
        if kind == "tv" and people:
            role, person = next(iter(people.items()))
            matches = self.series_for_person(role, person, text, genre, year, language, country, minimum, order)
            start = (page - 1) * 20
            return {"results": matches[start:start + 20], "total_pages": (len(matches) + 19) // 20}
        filters = {"with_genres": genre, "with_original_language": language, "with_origin_country": country,
                   "with_cast": actor,
                   "with_crew": director,
                   "primary_release_year" if kind == "movie" else "first_air_date_year": year}
        params = {name: value for name, value in filters.items() if value}
        directed = self.directed_movies(director) if director else None
        if directed is not None and not directed:
            return {"results": [], "total_pages": 0}
        if not text:
            result = self.get(f"discover/{kind}", page=page, sort_by=ordering[order],
                              **{"vote_average.gte": minimum, **params})
            if directed is not None:
                return {**result, "results": [item for item in result["results"] if item["id"] in directed]}
            return result
        year_param = "year" if kind == "movie" else "first_air_date_year"
        result = self.get(f"search/{kind}", query=text, page=page, **({year_param: year} if year else {}))
        cast_ids = self.actor_movies(actor) if actor else None
        genres = {int(value) for value in genre.split("|") if value}
        items = []
        for item in result["results"]:
            if (item.get("vote_average", 0) < minimum
                    or (language and item.get("original_language") != language)
                    or (genres and not genres.intersection(item.get("genre_ids", [])))
                    or (directed is not None and item["id"] not in directed)
                    or (cast_ids is not None and item["id"] not in cast_ids)):
                continue
            if country:
                origins = item.get("origin_country")
                if origins is None:
                    details = self.details(kind, item["id"])
                    origins = [entry["iso_3166_1"] for entry in details.get("production_countries", [])]
                if country not in origins:
                    continue
            items.append(item)
        sort_key = {"rating": "vote_average", "date": date_key, "title": title_key, "popularity": "popularity"}[order]
        result["results"] = sorted(items, key=lambda item: item.get(sort_key) or ("" if order in {"date", "title"} else 0),
                                   reverse=order != "title")
        return result

    @lru_cache(maxsize=32)
    def actor_movies(self, person):
        credits = self.get(f"person/{person}/movie_credits")
        return {movie["id"] for movie in credits.get("cast", [])}

    @lru_cache(maxsize=32)
    def directed_movies(self, person):
        credits = self.get(f"person/{person}/movie_credits")
        return {movie["id"] for movie in credits.get("crew", []) if movie.get("job") == "Director"}

    @lru_cache(maxsize=32)
    def tv_credits(self, person):
        return self.get(f"person/{person}/tv_credits")

    def series_for_person(self, role, person, text, genre, year, language, country, minimum, order):
        credits = self.tv_credits(person)
        if role == "actor":
            entries = credits.get("cast", [])
        else:
            entries = [item for item in credits.get("crew", []) if item.get("job") == "Director"]
        genres = {int(value) for value in genre.split("|") if value}
        needle = normalize(text)
        matches = {}
        for item in entries:
            if (item.get("adult")
                    or (needle and not any(needle in alias for alias in titles(item)))
                    or (genres and not genres.intersection(item.get("genre_ids") or ()))
                    or (year and not (item.get("first_air_date") or "").startswith(year))
                    or (language and item.get("original_language") != language)
                    or (country and country not in (item.get("origin_country") or ()))
                    or (item.get("vote_average") or 0) < minimum):
                continue
            matches[item["id"]] = item
        key = {"date": "first_air_date", "rating": "vote_average", "popularity": "popularity"}.get(order)
        return sorted(matches.values(), key=(lambda item: normalize(item["name"])) if order == "title"
                      else (lambda item: item.get(key) or ("" if order == "date" else 0)),
                      reverse=order != "title")

    @lru_cache(maxsize=128)
    def details(self, kind, identifier):
        return self.get(f"{kind}/{identifier}", append_to_response="credits,videos,recommendations,similar",
                        include_video_language="es,en")
