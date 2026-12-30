#!/usr/bin/env python3
"""Validate payloads.json against PS5 Payload Manager schema and security constraints."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import urllib.parse

MAX_CATALOG_BYTES = 16 * 1024 * 1024
MAX_PAYLOAD_ENTRIES = 4096

REQUIRED_ENTRY_KEYS = (
    "id",
    "name",
    "filename",
    "url",
    "version",
    "last_update",
    "description",
    "category",
    "author",
)

ID_RE = re.compile(r"^[a-z0-9._-]+$")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def validate_catalog_file(path: Path) -> list[str]:
    """Validate a payloads.json file and return a list of error strings (empty if valid)."""
    errors: list[str] = []

    if not path.exists():
        return [f"Catalog file does not exist: {path}"]

    raw_bytes = path.read_bytes()
    if len(raw_bytes) >= MAX_CATALOG_BYTES:
        errors.append(
            f"Catalog size {len(raw_bytes)} bytes exceeds limit (< {MAX_CATALOG_BYTES} bytes)."
        )

    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return [f"Invalid UTF-8/JSON in {path}: {exc}"]

    if not isinstance(data, dict):
        return ["Top-level catalog must be a JSON object."]

    top_name = data.get("name")
    if not isinstance(top_name, str) or not top_name.strip():
        errors.append("Top-level 'name' must be a non-empty string.")

    payloads = data.get("payloads")
    if not isinstance(payloads, list):
        errors.append("Top-level 'payloads' must be a JSON array.")
        return errors

    if len(payloads) > MAX_PAYLOAD_ENTRIES:
        errors.append(
            f"Catalog entry count {len(payloads)} exceeds maximum of {MAX_PAYLOAD_ENTRIES}."
        )

    seen_ids: set[str] = set()

    for idx, entry in enumerate(payloads):
        prefix = f"payloads[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{prefix}: entry must be a JSON object.")
            continue

        for key in REQUIRED_ENTRY_KEYS:
            if key not in entry:
                errors.append(f"{prefix}: missing required key '{key}'.")

        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not ID_RE.fullmatch(entry_id):
            errors.append(f"{prefix}: invalid 'id' ({entry_id!r}); must match ^[a-z0-9._-]+$.")
        elif entry_id in seen_ids:
            errors.append(f"{prefix}: duplicate 'id' ({entry_id!r}).")
        else:
            seen_ids.add(entry_id)

        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            errors.append(f"{prefix}: 'name' must be a non-empty string.")

        filename = entry.get("filename")
        if not isinstance(filename, str) or not filename.strip():
            errors.append(f"{prefix}: 'filename' must be a non-empty string.")
        else:
            if "/" in filename or "\\" in filename or ".." in filename:
                errors.append(f"{prefix}: 'filename' contains path traversal ({filename!r}).")
            if not filename.lower().endswith(".elf"):
                errors.append(f"{prefix}: 'filename' must end with .elf ({filename!r}).")

        url = entry.get("url")
        if not isinstance(url, str) or not url.strip():
            errors.append(f"{prefix}: 'url' must be a non-empty string.")
        else:
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                errors.append(f"{prefix}: 'url' must be a valid HTTP/HTTPS URL ({url!r}).")

        last_update = entry.get("last_update")
        if not isinstance(last_update, str):
            errors.append(f"{prefix}: 'last_update' must be a YYYY-MM-DD string.")
        else:
            try:
                datetime.strptime(last_update, "%Y-%m-%d")
            except ValueError:
                errors.append(f"{prefix}: 'last_update' is not valid YYYY-MM-DD ({last_update!r}).")

        if "checksum" in entry and entry["checksum"] is not None:
            checksum = entry["checksum"]
            if not isinstance(checksum, str) or not SHA256_HEX_RE.fullmatch(checksum):
                errors.append(
                    f"{prefix}: 'checksum' must be 64 lowercase hex chars ({checksum!r})."
                )

    return errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Validate payloads.json schema and constraints.")
    parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=Path("payloads.json"),
        help="Path to payloads.json (default: payloads.json)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = parse_args(argv)
    errors = validate_catalog_file(args.path)
    if errors:
        for err in errors:
            print(f"Validation error: {err}", file=sys.stderr)
        return 1
    print(f"Validation passed: {args.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
