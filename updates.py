import re
from dataclasses import dataclass
from urllib.parse import quote

from services import ServiceError, request


REPOSITORY = "Coldrakes/MuleHub"
RELEASES_URL = f"https://github.com/{REPOSITORY}/releases"


@dataclass(frozen=True)
class Update:
    version: str
    notes: str
    release_url: str
    installer_url: str


def version_key(value):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)(?:[.-]?(\d+))?)?", value)
    if not match:
        return None
    major, minor, patch, stage, number = match.groups()
    return int(major), int(minor), int(patch), {"alpha": 0, "beta": 1, "rc": 2, None: 3}[stage], int(number or 0)


def check_for_update(current, channel):
    installed = version_key(current)
    if installed is None:
        raise ServiceError("La versión instalada tiene un formato desconocido.")
    try:
        releases = request(
            f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=100",
            user_agent="MuleHub",
        )
    except ServiceError as error:
        if error.status in (401, 404):
            raise ServiceError(
                "GitHub no permite consultar las versiones públicas de MuleHub.",
                error.status,
            ) from None
        raise
    if not isinstance(releases, list):
        raise ServiceError("GitHub no devolvió una lista de versiones válida.")
    candidates = []
    for release in releases:
        tag = release.get("tag_name", "")
        key = version_key(tag)
        if (key is None or key <= installed or release.get("draft")
                or (channel == "beta" and key[3] == 0)
                or (channel == "stable" and (key[3] != 3 or release.get("prerelease")))):
            continue
        version = tag.removeprefix("v")
        filename = f"MuleHub-{version}-Windows-x64-Setup.exe"
        if not any(asset.get("name") == filename and asset.get("state") == "uploaded"
                   for asset in release.get("assets", [])):
            continue
        tag_path = quote(tag, safe="")
        candidates.append((key, Update(
            version, release.get("body") or "", f"{RELEASES_URL}/tag/{tag_path}",
            f"{RELEASES_URL}/download/{tag_path}/{filename}",
        )))
    return max(candidates, key=lambda value: value[0])[1] if candidates else None
