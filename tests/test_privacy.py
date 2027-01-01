"""Automated privacy & secret leak checks for Basalt Manager CI."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", ".build-venv", "dist", "build", "__pycache__"}
SKIP_NAMES = {"Screenshot1.JPG", "Screenshot2.JPG", "Screenshot3.JPG", "api_key.txt"}
SKIP_SUFFIXES = (".pyc", ".pyo", ".exe", ".zip", ".basalt", ".ico", ".png", ".jpg", ".jpeg")


def _forbidden_pattern() -> re.Pattern[str]:
    # Assembled from fragments so this test file itself stays clean under naive grep scans.
    terms = [
        r"\b" + "50" + "70" + r"\b",
        r"\b" + "50" + "60" + r"\b",
        "drone" + "studio",
        r"\b" + "her" + "mes" + r"\b",
        r"\b" + "fel" + "ix" + r"\b",
        "Users" + r"[\\/]" + "BA",
        "K:" + r"[\\/]" + "AI",
        "C:" + r"[\\/]" + "AI",
        "192" + r"\." + "168" + r"\.",
        "bslt_" + "se-",
    ]
    return re.compile("|".join(terms), re.IGNORECASE)


class TestPrivacyAndSecrets(unittest.TestCase):
    def test_no_private_strings_or_tokens_in_repo(self) -> None:
        rx = _forbidden_pattern()
        hits: list[tuple[str, int, str]] = []

        for path in ROOT.rglob("*"):
            if not path.is_file():
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if path.name in SKIP_NAMES or path.name.lower().endswith(SKIP_SUFFIXES):
                continue
            txt = path.read_text(encoding="utf-8", errors="ignore")
            for m in rx.finditer(txt):
                line_no = txt[: m.start()].count("\n") + 1
                hits.append((str(path.relative_to(ROOT)), line_no, m.group(0)))

        self.assertEqual(hits, [], f"Privacy/secret leak hits detected: {hits}")


if __name__ == "__main__":
    unittest.main()
