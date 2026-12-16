import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from services import ServiceError, check_cancelled, request, title
from version import VERSION


# Franquicias publicadas por Paramount, con sus identificadores de TMDB.
KNOWN_COLLECTIONS = {
    "Dexter": (1405, 131927, 219937, 259909),
    "NCIS": (4614, 17610, 61387, 124271, 157950, 243006, 247732, 319800),
}


def known_series_collection(series_id):
    for name, members in KNOWN_COLLECTIONS.items():
        if series_id in members:
            return {"name": name, "ids": members}
    return None


def load_series_collection(catalog, series):
    series_id = int(series["id"])
    external = series.get("external_ids") or {}
    imdb = external.get("imdb_id") or ""
    tvdb = str(external.get("tvdb_id") or "")
    identifiers = [f'(wdt:P4983 "{series_id}")']
    if re.fullmatch(r"tt[0-9]+", imdb):
        identifiers.append(f'(wdt:P345 "{imdb}")')
    if re.fullmatch(r"[0-9]+", tvdb):
        identifiers.append(f'(wdt:P4835 "{tvdb}")')
    # Solo se usan vínculos explícitos de Wikidata con equivalencia en TMDB.
    query = f"""
SELECT DISTINCT ?group ?groupLabel ?member ?tmdb ?imdb ?tvdb ?priority WHERE {{
  VALUES (?identifier ?value) {{ {' '.join(identifiers)} }}
  ?origin ?identifier ?value .
  {{
    VALUES (?membership ?priority) {{ (wdt:P179 0) (wdt:P8345 1) }}
    ?origin ?membership ?group .
    ?member (wdt:P179|wdt:P8345|wdt:P361|^wdt:P527) ?group .
  }} UNION {{
    ?origin (wdt:P361|^wdt:P527) ?group .
    VALUES ?groupType {{ wd:Q196600 wd:Q7725310 }}
    ?group wdt:P31/wdt:P279* ?groupType .
    ?member (wdt:P179|wdt:P8345|wdt:P361|^wdt:P527) ?group .
    BIND(2 AS ?priority)
  }} UNION {{
    ?group wdt:P2512 ?origin .
    ?group wdt:P2512? ?member .
    BIND(3 AS ?priority)
  }} UNION {{
    ?origin (wdt:P2512|wdt:P155|wdt:P156|^wdt:P155|^wdt:P156) ?member .
    BIND(?origin AS ?group)
    BIND(4 AS ?priority)
  }} UNION {{
    VALUES ?role {{ wd:Q261636 wd:Q678345 }}
    {{
      ?origin p:P5940 ?statement .
      ?statement ps:P5940 ?member .
    }} UNION {{
      ?member p:P5940 ?statement .
      ?statement ps:P5940 ?origin .
    }}
    ?statement pq:P3831 ?role .
    BIND(?origin AS ?group)
    BIND(5 AS ?priority)
  }}
  FILTER(?member != ?origin)
  OPTIONAL {{ ?member wdt:P4983 ?tmdb . }}
  FILTER(BOUND(?tmdb) || EXISTS {{ ?member wdt:P31/wdt:P279* wd:Q5398426 . }})
  OPTIONAL {{ ?member wdt:P345 ?imdb . }}
  OPTIONAL {{ ?member wdt:P4835 ?tvdb . }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "es,en". }}
}}
ORDER BY ?priority ?group ?tmdb
LIMIT 100
"""
    check_cancelled(catalog.stop_event)
    data = request(
        "https://query.wikidata.org/sparql?" + urlencode({"query": query, "format": "json"}),
        user_agent=f"MuleHub/{VERSION} (https://github.com/Coldrakes/MuleHub)",
        timeout=5,
    )
    rows = data.get("results", {}).get("bindings", [])
    groups = {}
    for row in rows:
        value = row.get("tmdb", {}).get("value", "")
        group = row.get("group", {}).get("value")
        if not group or value == str(series_id):
            continue
        priority = int(row.get("priority", {}).get("value", 0))
        _, _, members, external_ids = groups.setdefault(
            group, (priority, row.get("groupLabel", {}).get("value", ""), set(), {}),
        )
        if value.isascii() and value.isdecimal() and int(value) > 0:
            members.add(int(value))
            continue
        qid = row.get("member", {}).get("value", "").rsplit("/", 1)[-1]
        imdb_id = row.get("imdb", {}).get("value", "")
        tvdb_id = row.get("tvdb", {}).get("value", "")
        links = tuple((source, identifier) for source, identifier, pattern in (
            ("wikidata_id", qid, r"Q[1-9][0-9]*"),
            ("imdb_id", imdb_id, r"tt[0-9]+"),
            ("tvdb_id", tvdb_id, r"[1-9][0-9]*"),
        ) if re.fullmatch(pattern, identifier))
        if links:
            external_ids.setdefault(qid or links[0][1], links)
    selected = next((group for group in groups.values() if group[2] or group[3]), None)
    if selected is None:
        return None
    _, label, members, external_ids = selected
    # Los vínculos directos pueden identificar obras que todavía no figuran en el grupo.
    for priority, _, linked_members, linked_external in groups.values():
        if priority >= 3:
            members.update(linked_members)
            for key, sources in linked_external.items():
                external_ids.setdefault(key, sources)
    if re.fullmatch(r"Q[0-9]+", label):
        label = ""
    return {
        "name": label or f"Saga de {series['name']}", "ids": (series_id, *sorted(members)),
        "external_ids": tuple(external_ids.values()),
    }


def load_series_collection_parts(catalog, collection, origin):
    def get(path, **params):
        try:
            return catalog.get(path, **params)
        except ServiceError as error:
            if error.status != 404:
                raise
            return None

    def fetch(identifier):
        if not isinstance(identifier, tuple):
            return get(f"tv/{identifier}")
        for source, value in identifier:
            found = (get(f"find/{value}", external_source=source) or {}).get("tv_results", [])
            if len(found) == 1:
                return found[0]
        return None

    with ThreadPoolExecutor(max_workers=4) as executor:
        members = [identifier for identifier in collection["ids"] if identifier != origin["id"]]
        members.extend(collection.get("external_ids", ()))
        parts = {origin["id"]: origin}
        for item in executor.map(fetch, members):
            if item and item.get("id"):
                parts.setdefault(item["id"], item)
    return list(parts.values())


def wikidata_bindings(catalog, query):
    check_cancelled(catalog.stop_event)
    data = request(
        "https://query.wikidata.org/sparql?" + urlencode({"query": query, "format": "json"}),
        user_agent=f"MuleHub/{VERSION} (https://github.com/Coldrakes/MuleHub)",
        timeout=10,
    )
    return data.get("results", {}).get("bindings", [])


def load_franchise(catalog, item):
    kind = item["media_type"]
    identifier = int(item["id"])
    external = item.get("external_ids") or {}
    imdb = external.get("imdb_id") or item.get("imdb_id") or ""
    tmdb_property = "P4983" if kind == "tv" else "P4947"
    identifiers = [f'(wdt:{tmdb_property} "{identifier}")']
    if re.fullmatch(r"tt[0-9]+", imdb):
        identifiers.append(f'(wdt:P345 "{imdb}")')
    tvdb = str(external.get("tvdb_id") or "")
    if kind == "tv" and re.fullmatch(r"[1-9][0-9]*", tvdb):
        identifiers.append(f'(wdt:P4835 "{tvdb}")')
    query = f"""
SELECT DISTINCT ?group ?groupLabel ?priority WHERE {{
  VALUES (?identifier ?value) {{ {' '.join(identifiers)} }}
  ?origin ?identifier ?value .
  {{
    ?origin (wdt:P179|wdt:P361|^wdt:P527)?/wdt:P8345 ?group .
    BIND(0 AS ?priority)
  }} UNION {{
    ?origin wdt:P179 ?group .
    BIND(1 AS ?priority)
  }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "es,en". }}
}}
ORDER BY ?priority ?group
LIMIT 8
"""
    groups = {}
    for row in wikidata_bindings(catalog, query):
        identifier = row["group"]["value"].rsplit("/", 1)[-1]
        if re.fullmatch(r"Q[1-9][0-9]*", identifier):
            label = row.get("groupLabel", {}).get("value", "")
            if not label or re.fullmatch(r"Q[0-9]+", label):
                label = f"Saga de {title(item)}"
            groups.setdefault(identifier, label)
    if not groups:
        return load_series_collection(catalog, item) if kind == "tv" else None
    return {"name": next(iter(groups.values())), "groups": groups}


def load_franchise_parts(catalog, collection, origin):
    if "groups" not in collection:
        parts = load_series_collection_parts(catalog, collection, origin)
        return {**collection, "parts": [{**item, "media_type": "tv"} for item in parts]}
    groups = collection["groups"]
    origin_key = origin["media_type"], origin["id"]
    query = f"""
SELECT DISTINCT ?group ?movie ?tv WHERE {{
  VALUES ?group {{ {' '.join(f'wd:{group}' for group in groups)} }}
  ?group (^wdt:P179|^wdt:P8345|^wdt:P361|wdt:P527)/(^wdt:P179|^wdt:P8345|^wdt:P361|wdt:P527)? ?member .
  {{ ?member wdt:P4947 ?movie . }} UNION {{ ?member wdt:P4983 ?tv . }}
}}
LIMIT 150
"""
    grouped_members = {}
    for row in wikidata_bindings(catalog, query):
        group = row["group"]["value"].rsplit("/", 1)[-1]
        for field, kind in (("movie", "movie"), ("tv", "tv")):
            value = row.get(field, {}).get("value", "")
            if re.fullmatch(r"[1-9][0-9]*", value) and (kind, int(value)) != origin_key:
                grouped_members.setdefault(group, set()).add((kind, int(value)))
    group = next((identifier for identifier in groups if identifier in grouped_members), None)
    if group is None:
        return {**collection, "parts": [origin]}
    def fetch(member):
        kind, identifier = member
        try:
            item = catalog.get(f"{kind}/{identifier}")
        except ServiceError as error:
            if error.status != 404:
                raise
            return None
        return {**item, "media_type": kind}

    with ThreadPoolExecutor(max_workers=4) as executor:
        parts = [item for item in executor.map(fetch, sorted(grouped_members[group])) if item and item.get("id")]
    return {**collection, "name": groups[group], "parts": [origin, *parts]}
