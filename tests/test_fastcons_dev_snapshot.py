import importlib.util
import json
from pathlib import Path
import shutil
import stat
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("snapshot", ROOT / "scripts" / "fastcons_dev_snapshot.py")
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)
HEADER = ",".join(snapshot.HEADER) + "\n"
PROJECT = "project,project,active,pm,later\n"
TASK = "task,task,doing,site,this_week\n"

class SnapshotTests(unittest.TestCase):
    def read(self, text):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "data.csv"
            src.write_text(text, encoding="utf-8-sig")
            return snapshot.structural_rows(src)

    def test_strict_schema_and_unknown_values(self):
        for raw in (HEADER.rstrip() + ",amount\n" + PROJECT,
                    HEADER + PROJECT + TASK.replace("site","Not-a-role"),
                    HEADER + PROJECT + TASK.replace("this_week","2026-12-01"),
                    HEADER + PROJECT + TASK.replace("doing","something"),
                    HEADER + PROJECT + "request,leave,submitted,site,today\n"):
            with self.subTest(), self.assertRaises(ValueError):
                self.read(raw)

    def test_project_and_row_limits(self):
        for raw in (HEADER, HEADER + PROJECT, HEADER + PROJECT * 2 + TASK, HEADER + PROJECT + TASK * 51):
            with self.subTest(), self.assertRaises(ValueError):
                self.read(raw)

    def test_normalizes_date_buckets(self):
        actual = self.read(HEADER + PROJECT + TASK)
        self.assertEqual(actual["project"], [("project","active","pm",14)])
        self.assertEqual(actual["task"], [("task","doing","site",3)])

    def test_build_is_local_and_isolates_browser_storage(self):
        actual = self.read(HEADER + PROJECT + TASK)
        folder = snapshot.build(actual)
        try:
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
            self.assertEqual({p.name for p in folder.iterdir()}, {"app.js","dev-seed.js","model.js","styles.css","index.html"})
            html = (folder / "index.html").read_text(encoding="utf-8")
            self.assertLess(html.index("dev-seed.js"), html.index("app.js"))
            self.assertIn("dev-snapshot-"+folder.name, (folder / "app.js").read_text(encoding="utf-8"))
            js = (folder / "dev-seed.js").read_text(encoding="utf-8")
            payload = js.split("rows=", 1)[1].split(";", 1)[0]
            self.assertEqual(json.loads(payload)["task"], [["task","doing","site",3]])
            self.assertIn("obligations:[],settlements:[]", js)
        finally:
            shutil.rmtree(folder)

if __name__ == "__main__":
    unittest.main()
