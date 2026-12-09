"""Clean-checkout smoke for the legacy pilot static assets (loopback, synthetic only)."""
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

PILOT = Path(__file__).resolve().parent.parent / "pilot"
if str(PILOT) not in sys.path:
    sys.path.insert(0, str(PILOT))

import server as pilot_server


class PilotAssetTests(unittest.TestCase):
    def test_clean_checkout_serves_or_404s_without_crashing(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-smoke.sqlite3"
            pilot_server.init(str(database))
            service = pilot_server.Sandbox(str(database), 0)
            worker = threading.Thread(target=service.serve_forever, daemon=True)
            worker.start()
            self.addCleanup(service.server_close)
            self.addCleanup(service.shutdown)
            base = f"http://127.0.0.1:{service.server_port}"

            def fetch(path):
                try:
                    with urlopen(base + path, timeout=5) as response:
                        return response.status, response.headers.get_content_type(), response.read()
                except HTTPError as error:
                    with error:
                        return error.code, error.headers.get_content_type(), error.read()

            seen = {}
            for path, (_, media) in pilot_server.ASSETS.items():
                status, content_type, _ = fetch(path)
                seen[path] = status
                # Missing checkout files must fall back to 404, never crash or hang.
                self.assertIn(status, (200, 404), path)
                if status == 200:
                    self.assertEqual(media.split(";")[0], content_type, path)
                else:
                    self.assertEqual("application/json", content_type, path)
            # The root and every referenced same-origin asset must be covered.
            status, content_type, body = fetch("/")
            self.assertIn(status, (200, 404))
            if status == 200 and content_type == "text/html":
                text = body.decode("utf-8", errors="strict")
                referenced = {token for token in self._referenced(text) if token in pilot_server.ASSETS}
                for token in referenced:
                    self.assertEqual(200, seen[token], token)

    @staticmethod
    def _referenced(html):
        import re
        for match in re.finditer(r'''(?:src|href)=["'](/[^"']*)["']''', html):
            yield match.group(1).split("?")[0]


if __name__ == "__main__":
    unittest.main()
