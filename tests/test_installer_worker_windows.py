"""Run actual PowerShell worker and rollback code against synthetic installations."""
import inspect
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from stories_yggdrasil_osc.update_manager import UpdateManager

EXE = "Stories Of Yggdrasil OSC.exe"
SOURCE = inspect.getsource(UpdateManager._install_worker)


@unittest.skipUnless(os.name == "nt" and shutil.which("powershell.exe"), "Windows PowerShell required")
class InstallerWorkerTests(unittest.TestCase):
    def run_ps(self, script, root, name):
        path = root / name
        path.write_text(script, encoding="utf-8-sig")
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(path)],
            capture_output=True, text=True, timeout=90,
        )

    def test_generated_parent_and_worker_parse(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent = SOURCE.split("script = r'''", 1)[1].split("\n'''", 1)[0]
            worker = SOURCE.split("$workerCode = @'\n", 1)[1].split("\n'@", 1)[0]
            for token in ("__PID__", "__ARCHIVE__", "__INSTALL__", "__VERSION__",
                          "__LOG__", "__RESULT__", "__RECOVERY__", "__PHASEFILE__",
                          "__OUTCOMEFILE__", "__BACKUP__"):
                value = "123" if token == "__PID__" else "example"
                parent = parent.replace(token, value)
                worker = worker.replace(token, value)
            for name, script in (("parent.ps1", parent), ("worker.ps1", worker)):
                path = root / name
                path.write_text(script, encoding="utf-8-sig")
                quoted = str(path).replace("'", "''")
                parser = "$tokens=$null; $errors=$null\n"
                parser += "[void][System.Management.Automation.Language.Parser]::ParseFile('" + quoted + "', [ref]$tokens, [ref]$errors)\n"
                parser += "if ($errors.Count) { $errors | Out-String | Write-Output; exit 1 }\n"
                proc = self.run_ps(parser, root, "parse.ps1")
                self.assertEqual(proc.returncode, 0, (name, proc.stdout, proc.stderr))

    def test_worker_and_rollback_preserve_unrelated_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            install = root / "install"
            install.mkdir()
            (install / EXE).write_bytes(b"previous")
            (install / "version.json").write_text('{"version":"old"}')
            (install / "user-data.txt").write_bytes(b"preserve")
            archive = root / "test.zip"
            backup = root / "backup"
            outcome = root / "result.json"
            phase = root / "phase.json"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("Stories Of Yggdrasil OSC/" + EXE, b"updated")
                package.writestr("Stories Of Yggdrasil OSC/version.json", '{"version":"new"}')
                package.writestr("Stories Of Yggdrasil OSC/_internal/new.dll", b"new")
            worker = SOURCE.split("$workerCode = @'\n", 1)[1].split("\n'@", 1)[0]
            for token, value in {
                "__ARCHIVE__": archive, "__INSTALL__": install, "__VERSION__": "new",
                "__PHASEFILE__": phase, "__OUTCOMEFILE__": outcome, "__BACKUP__": backup,
            }.items():
                worker = worker.replace(token, str(value).replace("'", "''"))
            proc = self.run_ps(worker, root, "worker.ps1")
            result = json.loads(outcome.read_text(encoding="utf-8-sig"))
            self.assertEqual(proc.returncode, 0, (result, proc.stderr, proc.stdout))
            self.assertTrue(result["ok"])
            self.assertEqual((install / EXE).read_bytes(), b"updated")
            self.assertEqual((install / "user-data.txt").read_bytes(), b"preserve")
            self.assertTrue((backup / "pending.json").is_file())
            journal = json.loads((backup / "pending.json").read_text(encoding="utf-8-sig"))
            self.assertIsInstance(journal, list)
            self.assertEqual(len(journal), 3)
            self.assertTrue(all(isinstance(item["path"], str) for item in journal))


            # Exercise the same restore function the parent uses after a failed restart.
            restore = SOURCE.split("function Restore-Update", 1)[1].split("\ntry {\n", 1)[0]
            script = "$ErrorActionPreference = 'Stop'\n$install = '" + str(install).replace("'", "''") + "'\n"
            script += "function Restore-Update" + restore + "\n"
            script += "Restore-Update '" + str(backup / "pending.json").replace("'", "''") + "' '" + str(backup).replace("'", "''") + "'\n"
            proc = self.run_ps(script, root, "restore.ps1")
            self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
            self.assertEqual((install / EXE).read_bytes(), b"previous")
            self.assertEqual(json.loads((install / "version.json").read_text())["version"], "old")
            self.assertFalse((install / "_internal" / "new.dll").exists())
            self.assertEqual((install / "user-data.txt").read_bytes(), b"preserve")
            self.assertFalse((backup / "pending.json").exists())


if __name__ == "__main__":
    unittest.main()
