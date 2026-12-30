#!/usr/bin/env python3
"""Aggregate latest stable PS5 .elf payload releases from GitHub into payloads.json."""

from __future__ import annotations

import argparse
from datetime import datetime
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

GITHUB_API_BASE = "https://api.github.com"
GITHUB_API_VERSION = "2022-11-28"
USER_AGENT = "ps5-payloads-source/1.0"
API_TIMEOUT_SECONDS = 30
STREAM_TIMEOUT_SECONDS = 120
CHUNK_SIZE_BYTES = 64 * 1024
MAX_ASSET_BYTES = 512 * 1024 * 1024

ID_RE = re.compile(r"^[a-z0-9._-]+$")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


class TransientFetchError(RuntimeError):
    """Raised on transient HTTP/network failures when querying GitHub."""


def emit_warning(message: str) -> None:
    """Emit a GitHub Actions workflow warning annotation to stderr."""
    print(f"::warning::{message}", file=sys.stderr)


def normalize_repo(repo_ref: str) -> tuple[str, str]:
    """Normalize a GitHub repository reference into (owner, repo).

    Accepts `owner/repo`, `owner/repo.git`, `https://github.com/owner/repo`,
    and URLs with trailing `/releases`, `/releases/latest`, or slashes.
    """
    if not isinstance(repo_ref, str) or not repo_ref.strip():
        raise ValueError(f"Invalid repository reference: {repo_ref!r}")

    raw = repo_ref.strip()
    if raw.startswith(("http://", "https://")):
        parsed = urllib.parse.urlparse(raw)
        if parsed.netloc.lower() not in {"github.com", "www.github.com"}:
            raise ValueError(f"Unsupported repository host in {repo_ref!r}")
        path = parsed.path.strip("/")
    else:
        path = raw.strip("/")

    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        raise ValueError(f"Invalid GitHub repository format: {repo_ref!r}")

    owner = parts[0]
    repo = parts[1]
    if repo.endswith(".git"):
        repo = repo[:-4]

    if len(parts) > 2 and parts[2] != "releases":
        raise ValueError(f"Unexpected path segments in repository reference: {repo_ref!r}")

    if not owner or not repo:
        raise ValueError(f"Invalid GitHub repository format: {repo_ref!r}")

    return owner, repo


def _as_pattern_list(value: str | list[str] | None, default: list[str]) -> list[str]:
    """Normalize a string or list of glob patterns into a lowercase list."""
    if value is None:
        return list(default)
    if isinstance(value, str):
        return [value.lower()]
    if isinstance(value, list):
        return [str(item).lower() for item in value]
    raise ValueError(f"Glob pattern must be a string or list of strings, got {type(value).__name__}")


def _parse_iso_epoch(ts: str | None) -> float:
    """Parse an ISO-8601 timestamp into a sortable POSIX epoch float."""
    if not ts:
        return 0.0
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def extract_date(ts: str | None) -> str:
    """Extract YYYY-MM-DD from an ISO-8601 timestamp."""
    if not ts:
        return ""
    candidate = ts.strip()[:10]
    try:
        datetime.strptime(candidate, "%Y-%m-%d")
        return candidate
    except ValueError:
        return ""


def fetch_latest_release(
    owner: str,
    repo: str,
    token: str | None = None,
) -> dict[str, Any] | None:
    """Fetch the latest stable release from GitHub.

    Only queries `GET /repos/{owner}/{repo}/releases/latest`. Never falls back
    to `/releases`, and rejects `draft` or `prerelease` responses.
    Returns `None` when no stable release exists (404/draft/prerelease),
    and raises `TransientFetchError` on transient HTTP/network failures.
    """
    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
        "User-Agent": USER_AGENT,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=API_TIMEOUT_SECONDS) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            data = json.loads(resp.read().decode(charset))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            emit_warning(f"No stable (non-prerelease) release found for {owner}/{repo}")
            return None
        raise TransientFetchError(f"HTTP {exc.code} fetching {owner}/{repo}: {exc.reason}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise TransientFetchError(f"Network/JSON error fetching {owner}/{repo}: {exc}") from exc

    if not isinstance(data, dict):
        raise TransientFetchError(f"Unexpected non-object response for {owner}/{repo}")

    if data.get("draft") or data.get("prerelease"):
        emit_warning(f"Skipping draft/prerelease latest release for {owner}/{repo}")
        return None

    return data


def match_assets(
    assets: list[dict[str, Any]],
    include: str | list[str] | None,
    exclude: str | list[str] | None,
    used_assets: set[str],
    repo_label: str,
    tag_name: str,
) -> dict[str, Any] | None:
    """Select one unused `.elf` asset matching case-insensitive include/exclude globs."""
    include_patterns = _as_pattern_list(include, ["*.elf"])
    exclude_patterns = _as_pattern_list(exclude, [])

    candidates: list[dict[str, Any]] = []
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = asset.get("name")
        if not isinstance(name, str) or not name.lower().endswith(".elf"):
            continue
        if name.lower() in used_assets:
            continue

        lower_name = name.lower()
        if not any(fnmatch.fnmatchcase(lower_name, pat) for pat in include_patterns):
            continue
        if any(fnmatch.fnmatchcase(lower_name, pat) for pat in exclude_patterns):
            continue
        candidates.append(asset)

    if not candidates:
        emit_warning(
            f"No unused .elf matched patterns {include_patterns} in {repo_label} ({tag_name})"
        )
        return None

    if len(candidates) > 1:
        candidates.sort(
            key=lambda a: (
                -_parse_iso_epoch(a.get("updated_at")),
                len(a["name"]),
                a["name"].lower(),
            )
        )
        chosen = candidates[0]
        emit_warning(
            f"Multiple .elf assets matched in {repo_label} ({tag_name}); picked {chosen['name']}"
        )
    else:
        chosen = candidates[0]

    used_assets.add(chosen["name"].lower())
    return chosen


def compute_sha256_from_url(url: str, max_bytes: int = MAX_ASSET_BYTES) -> str | None:
    """Stream an asset URL without Authorization headers and return its SHA-256 hex digest."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    hasher = hashlib.sha256()
    total_bytes = 0

    try:
        with urllib.request.urlopen(req, timeout=STREAM_TIMEOUT_SECONDS) as resp:
            while True:
                chunk = resp.read(CHUNK_SIZE_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    emit_warning(f"Asset exceeds {max_bytes} byte limit, skipping checksum: {url}")
                    return None
                hasher.update(chunk)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
        emit_warning(f"Failed streaming asset for SHA-256 ({url}): {exc}")
        return None

    return hasher.hexdigest()


def resolve_checksum(
    asset: dict[str, Any],
    entry_id: str,
    version: str,
    cache_by_id: dict[str, dict[str, Any]],
) -> str | None:
    """Resolve SHA-256 from GitHub digest, cache (version+url match), or streaming fallback."""
    digest = asset.get("digest")
    if isinstance(digest, str) and digest.lower().startswith("sha256:"):
        candidate = digest.split(":", 1)[1].strip().lower()
        if SHA256_HEX_RE.fullmatch(candidate):
            return candidate

    download_url = asset.get("browser_download_url", "")
    cached = cache_by_id.get(entry_id)
    if (
        cached
        and cached.get("url") == download_url
        and cached.get("version") == version
        and isinstance(cached.get("checksum"), str)
    ):
        cached_hex = cached["checksum"].strip().lower()
        if SHA256_HEX_RE.fullmatch(cached_hex):
            return cached_hex

    if not download_url:
        return None
    return compute_sha256_from_url(download_url)


def validate_safe_filename(filename: str) -> str:
    """Ensure local filename is a safe basename ending in .elf with no path traversal."""
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("Payload filename must be a non-empty string.")
    clean = filename.strip()
    if "/" in clean or "\\" in clean or ".." in clean:
        raise ValueError(f"Unsafe path traversal characters in filename: {filename!r}")
    if not clean.lower().endswith(".elf"):
        raise ValueError(f"Payload filename must end with .elf: {filename!r}")
    return clean


def build_entry(
    owner: str,
    repo: str,
    rule: dict[str, Any],
    source_defaults: dict[str, Any],
    release: dict[str, Any],
    asset: dict[str, Any],
    cache_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Build a single validated payloads.json entry."""
    entry_id = str(rule.get("id") or source_defaults.get("id") or f"{owner}-{repo}".lower()).strip()
    if not ID_RE.fullmatch(entry_id):
        raise ValueError(f"Invalid payload id {entry_id!r}; must match ^[a-z0-9._-]+$")

    name = str(rule.get("name") or source_defaults.get("name") or entry_id).strip()
    raw_filename = rule.get("filename") or source_defaults.get("filename") or asset["name"]
    filename = validate_safe_filename(str(raw_filename))

    version = str(release.get("tag_name") or "").strip()
    last_update = extract_date(release.get("published_at"))
    description = str(
        rule.get("description") if rule.get("description") is not None else source_defaults.get("description", "")
    ).strip()
    category = str(
        rule.get("category") or source_defaults.get("category") or "Uncategorized"
    ).strip()

    entry: dict[str, Any] = {
        "id": entry_id,
        "name": name,
        "filename": filename,
        "url": str(asset["browser_download_url"]).strip(),
        "version": version,
        "last_update": last_update,
        "description": description,
        "category": category,
        "author": owner,
    }

    icon_key = rule.get("icon_key") or source_defaults.get("icon_key")
    if isinstance(icon_key, str) and icon_key.strip():
        clean_icon_key = icon_key.strip()
        if len(clean_icon_key.encode("utf-8")) > 127:
            raise ValueError(f"icon_key exceeds 127 UTF-8 bytes: {clean_icon_key!r}")
        entry["icon_key"] = clean_icon_key

    checksum = resolve_checksum(asset, entry_id=entry_id, version=version, cache_by_id=cache_by_id)
    if checksum and SHA256_HEX_RE.fullmatch(checksum):
        entry["checksum"] = checksum

    return entry


def _source_entry_ids(source: dict[str, Any], owner: str, repo: str) -> list[str]:
    """Return all configured catalog IDs belonging to a source entry."""
    assets_rules = source.get("assets")
    if isinstance(assets_rules, list) and assets_rules:
        return [str(rule["id"]) for rule in assets_rules if isinstance(rule, dict) and rule.get("id")]
    if source.get("id"):
        return [str(source["id"])]
    return [f"{owner}-{repo}".lower()]


def load_existing_catalog(path: Path) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Load existing payloads.json for checksum caching and transient-error fallback."""
    if not path.exists():
        return {}, []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}, []

    payloads = data.get("payloads") if isinstance(data, dict) else None
    if not isinstance(payloads, list):
        return {}, []

    by_id: dict[str, dict[str, Any]] = {}
    valid_list: list[dict[str, Any]] = []
    for item in payloads:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            by_id[item["id"]] = item
            valid_list.append(item)
    return by_id, valid_list


def build_catalog(
    sources_config: dict[str, Any],
    existing_payloads_path: Path | None = None,
    token: str | None = None,
) -> dict[str, Any]:
    """Build the full payloads.json catalog dictionary from sources_config."""
    catalog_name = str(sources_config.get("name") or "Custom PS5 Payloads").strip()
    sources = sources_config.get("sources")
    if not isinstance(sources, list):
        raise ValueError("sources.json must contain a 'sources' list.")

    if existing_payloads_path is not None:
        cache_by_id, existing_list = load_existing_catalog(existing_payloads_path)
    else:
        cache_by_id, existing_list = {}, []

    entries: list[dict[str, Any]] = []

    for source in sources:
        if not isinstance(source, dict):
            raise ValueError("Each item in sources[] must be a JSON object.")
        owner, repo = normalize_repo(source["repo"])
        repo_label = f"{owner}/{repo}"

        try:
            release = fetch_latest_release(owner, repo, token=token)
        except TransientFetchError as exc:
            emit_warning(f"Failed fetching {repo_label}: {exc}")
            expected_ids = set(_source_entry_ids(source, owner, repo))
            repo_url_marker = f"github.com/{owner}/{repo}/".lower()
            retained = [
                item
                for item in existing_list
                if item.get("id") in expected_ids
                or repo_url_marker in str(item.get("url", "")).lower()
            ]
            entries.extend(retained)
            continue

        if release is None:
            continue

        assets = release.get("assets")
        tag_name = str(release.get("tag_name") or "<unknown>")
        if not isinstance(assets, list) or not any(
            isinstance(a, dict) and str(a.get("name", "")).lower().endswith(".elf")
            for a in assets
        ):
            emit_warning(f"No .elf assets in {repo_label} ({tag_name})")
            continue

        used_assets: set[str] = set()
        assets_rules = source.get("assets")

        if isinstance(assets_rules, list) and assets_rules:
            for rule in assets_rules:
                matched = match_assets(
                    assets=assets,
                    include=rule.get("match"),
                    exclude=rule.get("exclude"),
                    used_assets=used_assets,
                    repo_label=repo_label,
                    tag_name=tag_name,
                )
                if matched is not None:
                    entries.append(
                        build_entry(owner, repo, rule, source, release, matched, cache_by_id)
                    )
        else:
            matched = match_assets(
                assets=assets,
                include=source.get("include"),
                exclude=source.get("exclude"),
                used_assets=used_assets,
                repo_label=repo_label,
                tag_name=tag_name,
            )
            if matched is not None:
                entries.append(
                    build_entry(owner, repo, source, source, release, matched, cache_by_id)
                )

    seen_ids: set[str] = set()
    seen_filenames: dict[str, str] = {}
    for entry in entries:
        entry_id = entry["id"]
        if entry_id in seen_ids:
            raise ValueError(f"Duplicate payload id detected: {entry_id!r}")
        seen_ids.add(entry_id)

        fname_key = entry["filename"].lower()
        if fname_key in seen_filenames:
            emit_warning(
                f"Filename collision on '{entry['filename']}' between "
                f"'{seen_filenames[fname_key]}' and '{entry_id}'"
            )
        else:
            seen_filenames[fname_key] = entry_id

    entries.sort(
        key=lambda e: (
            e.get("category", "").lower(),
            e.get("name", "").lower(),
            e["id"],
        )
    )

    catalog: dict[str, Any] = {
        "name": catalog_name,
    }
    icons_url = sources_config.get("icons_url")
    if isinstance(icons_url, str) and icons_url.strip():
        catalog["icons_url"] = icons_url.strip()
    catalog["payloads"] = entries
    return catalog


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Update payloads.json from latest stable GitHub releases in sources.json."
    )
    parser.add_argument(
        "--sources",
        type=Path,
        default=Path("sources.json"),
        help="Path to sources.json (default: sources.json)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("payloads.json"),
        help="Path to payloads.json (default: payloads.json)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = parse_args(argv)
    sources_config = json.loads(args.sources.read_text(encoding="utf-8"))
    token = os.environ.get("GITHUB_TOKEN") or None

    catalog = build_catalog(
        sources_config=sources_config,
        existing_payloads_path=args.output,
        token=token,
    )
    args.output.write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
