"""Unit tests for scripts/update_payloads.py covering all 12 cases in docs/04-implementation-plan.md."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import update_payloads  # noqa: E402


def _mock_http_response(payload: dict) -> MagicMock:
    """Create a context-manager mock for urllib.request.urlopen returning JSON."""
    raw = json.dumps(payload).encode("utf-8")
    resp = MagicMock()
    resp.read.return_value = raw
    resp.headers.get_content_charset.return_value = "utf-8"
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


class UpdatePayloadsTests(unittest.TestCase):
    """Test suite matching docs/04-implementation-plan.md Section 2."""

    def test_normalize_repo_formats(self) -> None:
        variants = [
            "Pharaoh2k/kstuff-ng-p2k",
            "Pharaoh2k/kstuff-ng-p2k.git",
            "https://github.com/Pharaoh2k/kstuff-ng-p2k",
            "https://github.com/Pharaoh2k/kstuff-ng-p2k/",
            "https://github.com/Pharaoh2k/kstuff-ng-p2k.git",
            "https://github.com/Pharaoh2k/kstuff-ng-p2k/releases",
            "https://github.com/Pharaoh2k/kstuff-ng-p2k/releases/",
        ]
        for ref in variants:
            with self.subTest(ref=ref):
                self.assertEqual(
                    update_payloads.normalize_repo(ref),
                    ("Pharaoh2k", "kstuff-ng-p2k"),
                )

    def test_rejects_prerelease_and_draft(self) -> None:
        for flag in ("prerelease", "draft"):
            with self.subTest(flag=flag):
                release = {
                    "tag_name": "v1.0-rc1",
                    "published_at": "2026-12-01T00:00:00Z",
                    "draft": flag == "draft",
                    "prerelease": flag == "prerelease",
                    "assets": [
                        {
                            "name": "tool.elf",
                            "browser_download_url": "https://example.com/tool.elf",
                        }
                    ],
                }
                stderr = io.StringIO()
                with (
                    patch("urllib.request.urlopen", return_value=_mock_http_response(release)),
                    contextlib.redirect_stderr(stderr),
                ):
                    result = update_payloads.fetch_latest_release("owner", "repo")
                self.assertIsNone(result)
                self.assertIn("::warning::", stderr.getvalue())

    def test_404_skips_without_fallback(self) -> None:
        err_404 = urllib.error.HTTPError(
            url="https://api.github.com/repos/owner/repo/releases/latest",
            code=404,
            msg="Not Found",
            hdrs=None,
            fp=None,
        )
        stderr = io.StringIO()
        with (
            patch("urllib.request.urlopen", side_effect=err_404) as mock_urlopen,
            contextlib.redirect_stderr(stderr),
        ):
            result = update_payloads.fetch_latest_release("owner", "repo")

        self.assertIsNone(result)
        self.assertEqual(mock_urlopen.call_count, 1)
        called_url = mock_urlopen.call_args[0][0].full_url
        self.assertTrue(called_url.endswith("/repos/owner/repo/releases/latest"))
        self.assertIn("::warning::", stderr.getvalue())

    def test_filename_rename_preserves_id_and_filename(self) -> None:
        sources_config = {
            "name": "Test Feed",
            "sources": [
                {
                    "repo": "owner/tool",
                    "id": "my-tool",
                    "name": "My Tool",
                    "filename": "my-tool.elf",
                    "category": "Utilities",
                    "description": "Stable tool",
                    "include": ["*.elf"],
                }
            ],
        }
        release_v2 = {
            "tag_name": "v2.0",
            "published_at": "2026-12-20T10:00:00Z",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "tool-2.0-final.elf",
                    "browser_download_url": "https://github.com/owner/tool/releases/download/v2.0/tool-2.0-final.elf",
                    "digest": "sha256:" + ("a" * 64),
                }
            ],
        }
        with patch.object(update_payloads, "fetch_latest_release", return_value=release_v2):
            catalog = update_payloads.build_catalog(sources_config)

        self.assertEqual(len(catalog["payloads"]), 1)
        entry = catalog["payloads"][0]
        self.assertEqual(entry["id"], "my-tool")
        self.assertEqual(entry["filename"], "my-tool.elf")
        self.assertEqual(entry["version"], "v2.0")
        self.assertEqual(
            entry["url"],
            "https://github.com/owner/tool/releases/download/v2.0/tool-2.0-final.elf",
        )

    def test_checksum_cache_invalidated_on_rename(self) -> None:
        cache_by_id = {
            "my-tool": {
                "id": "my-tool",
                "version": "v1.0",
                "url": "https://github.com/owner/tool/releases/download/v1.0/tool-1.0.elf",
                "checksum": "b" * 64,
            }
        }
        renamed_asset = {
            "name": "tool-1.0-hotfix.elf",
            "browser_download_url": "https://github.com/owner/tool/releases/download/v1.0/tool-1.0-hotfix.elf",
        }
        new_digest = "c" * 64
        with patch.object(
            update_payloads, "compute_sha256_from_url", return_value=new_digest
        ) as mock_stream:
            checksum = update_payloads.resolve_checksum(
                renamed_asset,
                entry_id="my-tool",
                version="v1.0",
                cache_by_id=cache_by_id,
            )

        mock_stream.assert_called_once_with(renamed_asset["browser_download_url"])
        self.assertEqual(checksum, new_digest)

    def test_digest_header_preferred_no_download(self) -> None:
        expected_hex = "d" * 64
        asset = {
            "name": "tool.elf",
            "browser_download_url": "https://example.com/tool.elf",
            "digest": f"sha256:{expected_hex.upper()}",
        }
        with patch.object(update_payloads, "compute_sha256_from_url") as mock_stream:
            checksum = update_payloads.resolve_checksum(
                asset,
                entry_id="my-tool",
                version="v1.0",
                cache_by_id={},
            )

        mock_stream.assert_not_called()
        self.assertEqual(checksum, expected_hex)

    def test_multi_asset_used_tracking(self) -> None:
        sources_config = {
            "name": "Test Feed",
            "sources": [
                {
                    "repo": "EchoStretch/kstuff-ng",
                    "category": "System & Jailbreak",
                    "assets": [
                        {
                            "id": "echostretch-kstuff-ng-14xx",
                            "name": "kstuff-ng (FW 14.00-14.42)",
                            "filename": "kstuff-ng-14xx.elf",
                            "match": ["*14xx*.elf", "*14.xx*.elf", "*1400*.elf", "*14.00*.elf"],
                            "exclude": ["*debug*"],
                        },
                        {
                            "id": "echostretch-kstuff-ng",
                            "name": "kstuff-ng (FW <=13.60)",
                            "filename": "kstuff.elf",
                            "match": ["*.elf"],
                            "exclude": ["*14xx*", "*14.xx*", "*1400*", "*14.00*", "*debug*"],
                        },
                    ],
                }
            ],
        }
        release = {
            "tag_name": "v1.2",
            "published_at": "2026-12-15T00:00:00Z",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "kstuff-14.00-release.elf",
                    "browser_download_url": "https://example.com/kstuff-14.00-release.elf",
                    "digest": "sha256:" + ("1" * 64),
                },
                {
                    "name": "kstuff.elf",
                    "browser_download_url": "https://example.com/kstuff.elf",
                    "digest": "sha256:" + ("2" * 64),
                },
                {
                    "name": "kstuff.elf.sha256",
                    "browser_download_url": "https://example.com/kstuff.elf.sha256",
                },
            ],
        }
        with patch.object(update_payloads, "fetch_latest_release", return_value=release):
            catalog = update_payloads.build_catalog(sources_config)

        by_id = {p["id"]: p for p in catalog["payloads"]}
        self.assertEqual(set(by_id.keys()), {"echostretch-kstuff-ng-14xx", "echostretch-kstuff-ng"})
        self.assertTrue(by_id["echostretch-kstuff-ng-14xx"]["url"].endswith("kstuff-14.00-release.elf"))
        self.assertTrue(by_id["echostretch-kstuff-ng"]["url"].endswith("kstuff.elf"))

    def test_multi_match_tie_break(self) -> None:
        assets = [
            {
                "name": "payload-old.elf",
                "updated_at": "2026-12-01T00:00:00Z",
                "browser_download_url": "https://example.com/payload-old.elf",
            },
            {
                "name": "payload-new.elf",
                "updated_at": "2026-12-10T00:00:00Z",
                "browser_download_url": "https://example.com/payload-new.elf",
            },
        ]
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            chosen = update_payloads.match_assets(
                assets=assets,
                include=["*.elf"],
                exclude=[],
                used_assets=set(),
                repo_label="owner/repo",
                tag_name="v1.0",
            )
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["name"], "payload-new.elf")
        self.assertIn("::warning::", stderr.getvalue())

    def test_transient_error_preserves_previous(self) -> None:
        prior_entry = {
            "id": "vicetuner",
            "name": "ViceTuner",
            "filename": "vicetuner.elf",
            "url": "https://github.com/HSgod/ViceTuner/releases/download/v1.0/vicetuner.elf",
            "version": "v1.0",
            "last_update": "2026-12-01",
            "description": "Utility",
            "category": "Utilities",
            "author": "HSgod",
            "checksum": "e" * 64,
        }
        sources_config = {
            "name": "Test Feed",
            "sources": [
                {
                    "repo": "HSgod/ViceTuner",
                    "id": "vicetuner",
                    "name": "ViceTuner",
                    "filename": "vicetuner.elf",
                    "category": "Utilities",
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            existing_path = Path(tmp) / "payloads.json"
            existing_path.write_text(
                json.dumps({"name": "Test Feed", "payloads": [prior_entry]}),
                encoding="utf-8",
            )
            err_502 = urllib.error.HTTPError(
                url="https://api.github.com/repos/HSgod/ViceTuner/releases/latest",
                code=502,
                msg="Bad Gateway",
                hdrs=None,
                fp=None,
            )
            stderr = io.StringIO()
            with (
                patch("urllib.request.urlopen", side_effect=err_502),
                contextlib.redirect_stderr(stderr),
            ):
                catalog = update_payloads.build_catalog(
                    sources_config, existing_payloads_path=existing_path
                )

        self.assertEqual(catalog["payloads"], [prior_entry])
        self.assertIn("::warning::", stderr.getvalue())

    def test_duplicate_id_fails_build(self) -> None:
        sources_config = {
            "name": "Test Feed",
            "sources": [
                {"repo": "owner/a", "id": "same-id", "filename": "a.elf"},
                {"repo": "owner/b", "id": "same-id", "filename": "b.elf"},
            ],
        }
        release = {
            "tag_name": "v1.0",
            "published_at": "2026-12-01T00:00:00Z",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "x.elf",
                    "browser_download_url": "https://example.com/x.elf",
                    "digest": "sha256:" + ("f" * 64),
                }
            ],
        }
        with patch.object(update_payloads, "fetch_latest_release", return_value=release):
            with self.assertRaises(ValueError):
                update_payloads.build_catalog(sources_config)

    def test_collision_filename_warns(self) -> None:
        sources_config = {
            "name": "Test Feed",
            "sources": [
                {"repo": "owner/a", "id": "id-a", "filename": "kstuff.elf"},
                {"repo": "owner/b", "id": "id-b", "filename": "kstuff.elf"},
            ],
        }
        release = {
            "tag_name": "v1.0",
            "published_at": "2026-12-01T00:00:00Z",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "kstuff.elf",
                    "browser_download_url": "https://example.com/kstuff.elf",
                    "digest": "sha256:" + ("0" * 64),
                }
            ],
        }
        stderr = io.StringIO()
        with (
            patch.object(update_payloads, "fetch_latest_release", return_value=release),
            contextlib.redirect_stderr(stderr),
        ):
            catalog = update_payloads.build_catalog(sources_config)

        self.assertEqual(len(catalog["payloads"]), 2)
        self.assertIn("Filename collision on 'kstuff.elf'", stderr.getvalue())

    def test_deterministic_sorting_idempotent(self) -> None:
        src_a = {"repo": "owner/a", "id": "alpha", "name": "Alpha", "filename": "a.elf", "category": "CatB"}
        src_b = {"repo": "owner/b", "id": "beta", "name": "Beta", "filename": "b.elf", "category": "CatA"}

        release = {
            "tag_name": "v1.0",
            "published_at": "2026-12-01T00:00:00Z",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "item.elf",
                    "browser_download_url": "https://example.com/item.elf",
                    "digest": "sha256:" + ("9" * 64),
                }
            ],
        }
        with patch.object(update_payloads, "fetch_latest_release", return_value=release):
            out1 = json.dumps(
                update_payloads.build_catalog({"name": "Feed", "sources": [src_a, src_b]}),
                indent=2,
            )
            out2 = json.dumps(
                update_payloads.build_catalog({"name": "Feed", "sources": [src_b, src_a]}),
                indent=2,
            )

        self.assertEqual(out1, out2)
        parsed = json.loads(out1)
        self.assertEqual([p["id"] for p in parsed["payloads"]], ["beta", "alpha"])

    def test_icons_url_and_icon_key_passthrough(self) -> None:
        sources_config = {
            "name": "Feed",
            "icons_url": "icons.json",
            "sources": [
                {
                    "repo": "owner/a",
                    "id": "alpha",
                    "name": "Alpha",
                    "filename": "a.elf",
                    "icon_key": "custom-hen",
                }
            ],
        }
        release = {
            "tag_name": "v1.0",
            "published_at": "2026-12-01T00:00:00Z",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "a.elf",
                    "browser_download_url": "https://example.com/a.elf",
                    "digest": "sha256:" + ("9" * 64),
                }
            ],
        }
        with patch.object(update_payloads, "fetch_latest_release", return_value=release):
            catalog = update_payloads.build_catalog(sources_config)

        self.assertEqual(catalog["icons_url"], "icons.json")
        self.assertEqual(catalog["payloads"][0]["icon_key"], "custom-hen")


if __name__ == "__main__":
    unittest.main()
