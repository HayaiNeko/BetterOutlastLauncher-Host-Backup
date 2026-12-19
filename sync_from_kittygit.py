#!/usr/bin/env python3
"""Synchronise the static GitHub backup from the canonical KittyGit host."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests

ROOT = Path(__file__).resolve().parent
LOCAL_UPDATES = ROOT.parent / "BOL Updates"
OWNER = "HayaiNeko"
BACKUP_REPOSITORY = "BetterOutlastLauncher-Host-Backup"
BACKUP_RAW_BASE = (
    f"https://raw.githubusercontent.com/{OWNER}/{BACKUP_REPOSITORY}/main"
)
UPDATES_RAW = (
    "https://kittygit.lanylow.xyz/"
    f"{OWNER}/BOL-Updates/raw/branch/main"
)
API_BASE = f"https://kittygit.lanylow.xyz/api/v1/repos/{OWNER}"
LAUNCHER_REPOSITORY = "BetterOutlastLauncher"
TIMEOUT = (10, 180)


def request(url: str, *, stream: bool = False) -> requests.Response:
    response = requests.get(url, stream=stream, timeout=TIMEOUT)
    response.raise_for_status()
    return response


def download(url: str, destination: Path, expected_sha256: str | None = None) -> None:
    """Downloads atomically and optionally validates the resulting SHA-256."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.part")
    digest = hashlib.sha256()
    try:
        with request(url, stream=True) as response, temporary.open("wb") as output:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    output.write(chunk)
                    digest.update(chunk)
        actual = digest.hexdigest()
        if expected_sha256 and actual.lower() != expected_sha256.lower():
            raise RuntimeError(
                f"SHA-256 mismatch for {url}: expected {expected_sha256}, got {actual}"
            )
        os.replace(temporary, destination)
        print(f"  {destination.relative_to(ROOT)}")
    finally:
        temporary.unlink(missing_ok=True)


def asset_name(url: str) -> str:
    name = unquote(Path(urlparse(url).path).name)
    if not name or name in {".", ".."}:
        raise RuntimeError(f"Could not determine asset name from {url}")
    return name


def expected_backup_url(*parts: str) -> str:
    from urllib.parse import quote

    path = "/".join(quote(part, safe="") for part in parts)
    return f"{BACKUP_RAW_BASE}/{path}"


def fetch_json(url: str) -> dict:
    return request(url).json()


def sync_descriptors() -> tuple[dict, dict]:
    print("Descriptors")
    pairs = [
        ("manifest.json", ROOT / "manifests" / "manifest.json"),
        ("manifest.sig", ROOT / "manifests" / "manifest.sig"),
        ("updates.json", ROOT / "launcher-updates" / "updates.json"),
        ("updates.sig", ROOT / "launcher-updates" / "updates.sig"),
    ]
    for source_name, destination in pairs:
        local_source = LOCAL_UPDATES / source_name
        if local_source.is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = destination.with_name(f".{destination.name}.part")
            shutil.copyfile(local_source, temporary)
            os.replace(temporary, destination)
            print(f"  {destination.relative_to(ROOT)} (local generated descriptor)")
        else:
            download(f"{UPDATES_RAW}/{source_name}", destination)

    manifest = json.loads((ROOT / "manifests" / "manifest.json").read_text("utf-8"))
    updates = json.loads(
        (ROOT / "launcher-updates" / "updates.json").read_text("utf-8")
    )
    return manifest, updates


def sync_mods(manifest: dict) -> None:
    print("Mods")
    for mod_id, mod in manifest.get("mods", {}).items():
        for version in mod.get("versions", []):
            number = str(version["version"])
            primary_url = version["download_url"]
            name = asset_name(primary_url)
            expected = expected_backup_url("mods", mod_id, number, name)
            if version.get("backup_url") != expected:
                raise RuntimeError(
                    f"Invalid backup_url for {mod_id} {number}: expected {expected}"
                )
            download(
                primary_url,
                ROOT / "mods" / mod_id / number / name,
                version.get("sha256"),
            )


def sync_launcher_releases(updates: dict) -> None:
    print("Launcher updates")
    releases = fetch_json(f"{API_BASE}/{LAUNCHER_REPOSITORY}/releases")
    for release in releases:
        if release.get("draft"):
            continue
        version = str(release.get("tag_name", "")).removeprefix("v")
        if not version:
            continue
        for asset in release.get("assets", []):
            url = asset.get("browser_download_url")
            name = asset.get("name")
            if url and name:
                download(url, ROOT / "launcher-updates" / version / name)

    latest = str(updates.get("version", ""))
    for target, platform in updates.get("platforms", {}).items():
        name = asset_name(platform["url"])
        expected = expected_backup_url("launcher-updates", latest, name)
        if platform.get("backup_url") != expected:
            raise RuntimeError(
                f"Invalid backup_url for launcher target {target}: expected {expected}"
            )


def sync_misc() -> None:
    print("Miscellaneous files")
    for name in ("Engine.upk", "Engine.upk.sig"):
        download(f"{UPDATES_RAW}/downloads/{name}", ROOT / "misc" / name)


def main() -> None:
    manifest, updates = sync_descriptors()
    sync_mods(manifest)
    sync_launcher_releases(updates)
    sync_misc()
    print("Backup is ready. Review it, then commit and push this repository.")


if __name__ == "__main__":
    main()
