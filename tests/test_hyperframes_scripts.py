from __future__ import annotations

import contextlib
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from media_tooling import hyperframes_scripts as hs


def run_main(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = hs.main(argv)
    return code, out.getvalue(), err.getvalue()


class RegistryTest(unittest.TestCase):
    def test_every_registered_script_ships(self) -> None:
        for script in hs.SCRIPTS:
            self.assertTrue((hs.VENDOR_DIR / script.file).is_file(), script.file)

    def test_licence_and_notice_ship(self) -> None:
        self.assertIn("Apache License", (hs.VENDOR_DIR / "LICENSE").read_text(encoding="utf-8"))
        notice = (hs.VENDOR_DIR / "NOTICE.md").read_text(encoding="utf-8")
        for script in hs.SCRIPTS:
            self.assertIn(Path(script.file).name, notice)


class CliTest(unittest.TestCase):
    def test_list_names_every_script_and_its_modes(self) -> None:
        code, out, _ = run_main(["list"])
        self.assertEqual(code, 0)
        for script in hs.SCRIPTS:
            self.assertIn(script.name, out)
        self.assertIn("sync-durations", out)
        self.assertIn("inject; verify", out)

    def test_path_prints_the_folder(self) -> None:
        code, out, _ = run_main(["path"])
        self.assertEqual(code, 0)
        self.assertEqual(Path(out.strip()), hs.VENDOR_DIR)

    def test_path_prints_one_script(self) -> None:
        code, out, _ = run_main(["path", "captions"])
        self.assertEqual(code, 0)
        self.assertEqual(Path(out.strip()), hs.VENDOR_DIR / "faceless-explainer" / "captions.mjs")
        self.assertTrue(Path(out.strip()).is_absolute())

    def test_path_accepts_the_file_extension(self) -> None:
        self.assertEqual(hs.script_path("transitions.mjs"), hs.script_path("transitions"))

    def test_unknown_script_is_an_error(self) -> None:
        for argv in (["path", "nope"], ["run", "nope"]):
            code, _, err = run_main(argv)
            self.assertEqual(code, 2)
            self.assertIn("unknown script 'nope'", err)
            self.assertIn("assemble-index", err)

    def test_run_without_node_is_an_error(self) -> None:
        with mock.patch.object(hs.shutil, "which", return_value=None):
            code, _, err = run_main(["run", "captions", "build"])
        self.assertEqual(code, 2)
        self.assertIn("node is not on PATH", err)

    def test_run_passes_arguments_and_exit_code_through(self) -> None:
        done: subprocess.CompletedProcess[str] = subprocess.CompletedProcess(args=[], returncode=7)
        with mock.patch.object(hs.shutil, "which", return_value="/usr/bin/node"), \
                mock.patch.object(hs.subprocess, "run", return_value=done) as run:
            code, _, _ = run_main(["run", "transitions", "verify", "--storyboard", "STORYBOARD.md", "--index", "index.html"])
        self.assertEqual(code, 7)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], "/usr/bin/node")
        self.assertEqual(Path(cmd[1]), hs.VENDOR_DIR / "faceless-explainer" / "transitions.mjs")
        self.assertEqual(cmd[2:], ["verify", "--storyboard", "STORYBOARD.md", "--index", "index.html"])

    def test_run_drops_a_leading_separator(self) -> None:
        done: subprocess.CompletedProcess[str] = subprocess.CompletedProcess(args=[], returncode=0)
        with mock.patch.object(hs.shutil, "which", return_value="/usr/bin/node"), \
                mock.patch.object(hs.subprocess, "run", return_value=done) as run:
            run_main(["run", "captions", "--", "build", "--hyperframes", "."])
        self.assertEqual(run.call_args.args[0][2:], ["build", "--hyperframes", "."])


@unittest.skipUnless(shutil.which("node"), "node is not on PATH")
class NodeTest(unittest.TestCase):
    def test_vendored_node_tests_pass(self) -> None:
        tests = sorted(str(p) for p in hs.VENDOR_DIR.rglob("*.test.mjs"))
        self.assertTrue(tests)
        result = subprocess.run(["node", "--test", *tests], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:] + result.stderr[-2000:])

    def test_run_executes_a_script(self) -> None:
        storyboard = (
            "---\nformat: 1920x1080\n---\n\n"
            "## Frame 1 — Opener\n- src: compositions/frames/01-opener.html\n- duration: 1s\n- status: outline\n"
        )
        audio_meta = '{"voices": [{"frame": 1, "path": "assets/voice/01.wav", "duration_s": 2.5}]}'
        with tempfile.TemporaryDirectory() as tmp:
            sb = Path(tmp) / "STORYBOARD.md"
            sb.write_text(storyboard, encoding="utf-8")
            meta = Path(tmp) / "audio_meta.json"
            meta.write_text(audio_meta, encoding="utf-8")
            result = subprocess.run(
                ["node", str(hs.script_path("audio")), "sync-durations", "--audio-meta", str(meta), "--storyboard", str(sb)],
                capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("duration: 2.5", sb.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
