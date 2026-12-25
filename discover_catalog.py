import re
from functools import lru_cache

from services import Catalog, normalize, titles


PERSON_ROLES = ("actor", "director")


class DiscoverCatalog(Catalog):
    @lru_cache(maxsize=2)
    def genres(self, kind):
        return self.get(f"genre/{kind}/list")["genres"]

    @lru_cache(maxsize=12)
    def metadata(self, kind):
        return {
            "genres": self.genres(kind),
            "countries": self.get("configuration/countries"),
            "languages": self.get("configuration/languages"),
        }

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
        order = query.get("sort", "popularity")
        date_key = "release_date" if kind == "movie" else "first_air_date"
        title_key = "title" if kind == "movie" else "name"
        ordering = {"popularity": "popularity.desc", "rating": "vote_average.desc",
                    "votes": "vote_count.desc",
                    "date": f"{date_key}.desc", "title": f"{title_key}.asc"}
        if not (1 <= page <= 500 and order in ordering
                and re.fullmatch(r"(?:[0-9]{1,5}(?:\|[0-9]{1,5})*)?", genre)
                and re.fullmatch(r"(?:[0-9]{4})?", year)
                and re.fullmatch(r"(?:[a-z]{2})?", language)
                and re.fullmatch(r"(?:[A-Z]{2})?", country)
                and len(people) <= 1
                and all(re.fullmatch(r"[1-9][0-9]{0,9}", person) for person in people.values())):
            raise ValueError("Comprueba los filtros introducidos.")
        if kind == "tv" and people:
            role, person = next(iter(people.items()))
            matches = self.series_for_person(role, person, text, genre, year, language, country, order)
            start = (page - 1) * 20
            return {"results": matches[start:start + 20], "total_pages": (len(matches) + 19) // 20}
        filters = {"with_genres": genre, "with_original_language": language, "with_origin_country": country,
                   "with_cast": actor,
                   "with_crew": director,
                   "primary_release_year" if kind == "movie" else "first_air_date_year": year}
        params = {name: value for name, value in filters.items() if value}
        if not (text or params) and order == "popularity":
            return self.get(f"{kind}/popular", page=page)
        directed = self.directed_movies(director) if director else None
        if directed is not None and not directed:
            return {"results": [], "total_pages": 0}
        if not text:
            result = self.get(f"discover/{kind}", page=page, sort_by=ordering[order], **params)
            if directed is not None:
                return {**result, "results": [item for item in result["results"] if item["id"] in directed]}
            return result
        year_param = "year" if kind == "movie" else "first_air_date_year"
        result = self.get(f"search/{kind}", query=text, page=page, **({year_param: year} if year else {}))
        cast_ids = self.actor_movies(actor) if actor else None
        genres = {int(value) for value in genre.split("|") if value}
        items = []
        for item in result["results"]:
            if ((language and item.get("original_language") != language)
                    or (genres and not genres.intersection(item.get("genre_ids", [])))
                    or (directed is not None and item["id"] not in directed)
                    or (cast_ids is not None and item["id"] not in cast_ids)):
                continue
            if country:
                origins = item.get("origin_country")
                if origins is None:
                    origins = self.production_countries(kind, item["id"])
                if country not in origins:
                    continue
            items.append(item)
        sort_key = {"rating": "vote_average", "votes": "vote_count", "date": date_key,
                    "title": title_key, "popularity": "popularity"}[order]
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

    def series_for_person(self, role, person, text, genre, year, language, country, order):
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
                    or (country and country not in (item.get("origin_country") or ()))):
                continue
            matches[item["id"]] = item
        key = {"date": "first_air_date", "rating": "vote_average",
               "votes": "vote_count", "popularity": "popularity"}.get(order)
        return sorted(matches.values(), key=(lambda item: normalize(item["name"])) if order == "title"
                      else (lambda item: item.get(key) or ("" if order == "date" else 0)),
                      reverse=order != "title")

    @lru_cache(maxsize=128)
    def production_countries(self, kind, identifier):
        details = self.get(f"{kind}/{identifier}")
        return tuple(entry["iso_3166_1"] for entry in details.get("production_countries", ()))
