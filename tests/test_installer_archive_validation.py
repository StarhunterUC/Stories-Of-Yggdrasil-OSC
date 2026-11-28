import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from stories_yggdrasil_osc.update_manager import validate_update_archive

class ArchiveValidationTests(unittest.TestCase):
    def check(self, extras=(), version="test"):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "update.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("Stories Of Yggdrasil OSC/Stories Of Yggdrasil OSC.exe", b"exe")
                archive.writestr("Stories Of Yggdrasil OSC/version.json", json.dumps({"version": version}))
                for name in extras:
                    archive.writestr("Stories Of Yggdrasil OSC/" + name, b"x")
            validate_update_archive(path, "test")

    def test_valid(self):
        self.check(["_internal/library.dll"])

    def test_conflicting_paths(self):
        for paths in (["a", "a/b"], ["A/b", "a/c"], ["a", "A"],
                      ["a."], ["a "], ["../escape"], ["CON.txt"], ["a:stream"]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                self.check(paths)

    def test_wrong_version(self):
        with self.assertRaises(ValueError):
            self.check(version="wrong")

if __name__ == "__main__":
    unittest.main()
