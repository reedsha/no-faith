"""Verification tests for the Clean Studio Capacitor mobile app UI."""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_SRC = REPO_ROOT / "app" / "src" / "index.html"
APP_WWW = REPO_ROOT / "app" / "www" / "index.html"
REMOTE_WWW = REPO_ROOT / "remote" / "www" / "index.html"


class TestAppUi(unittest.TestCase):
    def test_app_ui_synced_and_offline_ready(self) -> None:
        self.assertTrue(APP_SRC.exists(), "app/src/index.html missing")
        self.assertTrue(APP_WWW.exists(), "app/www/index.html missing — run npm run sync:www")
        src = APP_SRC.read_text(encoding="utf-8")
        www = APP_WWW.read_text(encoding="utf-8")
        self.assertEqual(src, www, "app/www/index.html is out of sync with app/src/index.html")

        # Must be 100% offline-capable (no external CDN scripts/stylesheets)
        self.assertIsNone(re.search(r'<script[^>]+src=["\']https?://', src, re.I))
        self.assertIsNone(re.search(r'<link[^>]+href=["\']https?://', src, re.I))

    def test_clean_studio_tokens_and_required_features(self) -> None:
        src = APP_SRC.read_text(encoding="utf-8")
        for token in (
            "#0c0c0e",
            "#f59e0b",
            "FaithUsbTunnel",
            "setFlightMode",
            "saveMedia",
            "buildFmp4FragmentForRec",
            "flightHud",
            "videoStage",
            "stickLeft",
            "stickRight",
            "ch5Pills",
            "hudGimbalMarker",
            "connSheet",
            "previewModal",
        ):
            self.assertIn(token, src, f"Missing expected UI token: {token}")

        # Verify inline JavaScript syntax using node
        m = re.search(r"<script>([\s\S]*)</script>", src)
        self.assertIsNotNone(m, "Inline <script> block missing")
        res = subprocess.run(
            ["node", "-e", "new Function(require('fs').readFileSync(0,'utf8'));"],
            input=m.group(1),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"Inline JS syntax error: {res.stderr}")

    def test_remote_fallback_page_kept_compact(self) -> None:
        self.assertTrue(REMOTE_WWW.exists())
        self.assertLess(REMOTE_WWW.stat().st_size, 50 * 1024)


if __name__ == "__main__":
    unittest.main()
