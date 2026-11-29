from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from media_tooling import render


def project(tmp: Path, *files: str, package: str | None = None) -> Path:
    for name in files:
        (tmp / name).write_text('<div data-composition-id="main" data-width="1920" data-height="1080" data-fps="24"></div>'
                                if name.endswith(".html") else "export {};\n", encoding="utf-8")
    if package:
        (tmp / "package.json").write_text(package, encoding="utf-8")
    return tmp


class PlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patcher = mock.patch.object(render, "raea_bin", return_value="raea")
        patcher.start()
        self.addCleanup(patcher.stop)
        version = mock.patch.object(render, "raea_version", return_value="9.9.9")
        version.start()
        self.addCleanup(version.stop)

    def plan(self, *argv: str) -> render.Plan:
        return render.build_plan(render.parse_args(list(argv)))

    def test_auto_follows_the_entry_file(self) -> None:
        (self.tmp / "a").mkdir()
        (self.tmp / "b").mkdir()
        html, tsx = project(self.tmp / "a", "index.html"), project(self.tmp / "b", "edit.tsx")
        self.assertEqual(self.plan(str(html)).backend, "hyperframes")
        self.assertEqual(self.plan(str(tsx)).backend, "raea")

    def test_both_entries_need_a_backend(self) -> None:
        both = project(self.tmp, "index.html", "edit.tsx")
        with self.assertRaises(render.RenderError):
            self.plan(str(both))
        self.assertEqual(self.plan(str(both), "--backend", "raea").entry, "edit.tsx")
        self.assertEqual(self.plan(str(both), "--backend", "hyperframes").entry, "index.html")

    def test_empty_folder_and_wrong_pairing_are_refused(self) -> None:
        with self.assertRaises(render.RenderError):
            self.plan(str(self.tmp))
        tsx = project(self.tmp, "edit.tsx")
        with self.assertRaises(render.RenderError):
            self.plan(str(tsx / "edit.tsx"), "--backend", "hyperframes")

    def test_hyperframes_uses_the_project_pin(self) -> None:
        p = project(self.tmp, "index.html", package='{"scripts": {"render": "npx hyperframes@0.9.19 render"}}')
        plan = self.plan(str(p), "--quality", "master", "--workers", "3", "--out", str(self.tmp / "o.mp4"))
        self.assertEqual(plan.cmd, ["npx", "--yes", "hyperframes@0.9.19", "render", "--quality", "high",
                                    "--output", str(self.tmp / "o.mp4"), "--workers", "3"])
        self.assertEqual(plan.engine_version, "0.9.19")
        self.assertEqual(plan.env, {"HYPERFRAMES_SKIP_SKILLS": "1"})
        self.assertEqual(self.plan(str(p), "--hyperframes-version", "1.2.3").cmd[2], "hyperframes@1.2.3")

    def test_hyperframes_stills_are_in_seconds(self) -> None:
        p = project(self.tmp, "index.html", package='{"devDependencies": {"x": "hyperframes@0.9.19"}}')
        plan = self.plan(str(p), "--at", "1.5,12", "--out", str(self.tmp / "stills"))
        self.assertEqual(plan.cmd[3:], ["snapshot", "--at", "1.5,12", "--no-end", "--output", str(self.tmp / "stills")])

    def test_raea_video_is_lite_unless_master(self) -> None:
        p = project(self.tmp, "edit.tsx")
        draft = self.plan(str(p), "--quality", "draft", "--out", str(self.tmp / "d.mp4"), "--words", "words.json")
        self.assertEqual(draft.cmd, ["raea", "render", "edit.tsx", "--lite", "--quality", "draft", "-o",
                                     str(self.tmp / "d.mp4"), "--words", "words.json"])
        self.assertNotIn("--lite", self.plan(str(p), "--quality", "master").cmd)
        self.assertIn("--lite", self.plan(str(p), "--quality", "master", "--lite").cmd)
        self.assertNotIn("--lite", self.plan(str(p), "--no-lite").cmd)
        self.assertEqual(self.plan(str(p), "--quality", "standard").quality, "high")

    def test_raea_stills_turn_seconds_into_frames(self) -> None:
        p = project(self.tmp, "edit.tsx")
        (p / "scenes.json").write_text('{"fps": 24}', encoding="utf-8")
        plan = self.plan(str(p), "--at", "0.5,2", "--out", str(self.tmp / "s"))
        self.assertEqual(plan.cmd[plan.cmd.index("--at") + 1], "12,48")
        self.assertTrue(plan.cmd[plan.cmd.index("-o") + 1].endswith("/"))

    def test_raea_can_render_a_hyperframes_page(self) -> None:
        p = project(self.tmp, "index.html")
        plan = self.plan(str(p), "--backend", "raea", "--at", "5")
        self.assertEqual(plan.cmd[:3], ["raea", "render", "index.html"])
        self.assertEqual(plan.cmd[plan.cmd.index("--at") + 1], "120")  # the page's own 24 fps

    def test_alpha_output_is_a_mov(self) -> None:
        p = project(self.tmp, "edit.tsx")
        plan = self.plan(str(p), "--alpha")
        self.assertEqual(plan.out.suffix, ".mov")
        self.assertIn("--alpha", plan.cmd)

    def test_cloud_is_explicit_and_video_only(self) -> None:
        p = project(self.tmp, "index.html")
        plan = self.plan(str(p), "--backend", "hyperframes-cloud", "--profile", "work", "--out", str(self.tmp / "c.mp4"))
        self.assertEqual(plan.cmd, ["render", str(p), "--out", str(self.tmp / "c.mp4"), "--quality", "high",
                                    "--max-parallel-chunks", "16", "--profile", "work"])
        with self.assertRaises(render.RenderError):
            self.plan(str(p), "--backend", "hyperframes-cloud", "--at", "1")

    def test_cloud_refuses_a_single_composition(self) -> None:
        p = project(self.tmp, "index.html")
        with self.assertRaises(render.RenderError) as cm:
            self.plan(str(p), "--backend", "hyperframes-cloud", "--composition", "compositions/intro.html")
        self.assertIn("whole project", str(cm.exception))
        with mock.patch.object(render.cloud_render, "cmd_render") as cloud:
            self.assertEqual(render.main([str(p), "--backend", "hyperframes-cloud", "--composition", "x.html"]), 2)
        cloud.assert_not_called()


class RunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        project(self.tmp, "edit.tsx")
        for name, value in (("raea_bin", "raea"), ("raea_version", "9.9.9")):
            patcher = mock.patch.object(render, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_dry_run_prints_the_plan_and_runs_nothing(self) -> None:
        with mock.patch.object(render, "run_local") as run:
            self.assertEqual(render.main([str(self.tmp), "--dry-run"]), 0)
        run.assert_not_called()

    def test_a_render_writes_its_record(self) -> None:
        out = self.tmp / "renders" / "film.mp4"

        def fake(plan: render.Plan) -> int:
            plan.out.parent.mkdir(parents=True, exist_ok=True)
            plan.out.write_bytes(b"not a video")
            return 0

        with mock.patch.object(render, "run_local", side_effect=fake), mock.patch.object(render, "probe", return_value={"frames": 90}):
            self.assertEqual(render.main([str(self.tmp), "--out", str(out)]), 0)
        record = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual({k: record[k] for k in ("backend", "engine_version", "quality", "frames")},
                         {"backend": "raea", "engine_version": "9.9.9", "quality": "high", "frames": 90})
        self.assertIn("wall_s", record)

    def test_a_failed_render_writes_no_record(self) -> None:
        out = self.tmp / "film.mp4"
        with mock.patch.object(render, "run_local", return_value=3):
            self.assertEqual(render.main([str(self.tmp), "--out", str(out)]), 3)
        self.assertFalse(out.with_suffix(".json").exists())

    def test_an_existing_output_is_never_overwritten(self) -> None:
        out = self.tmp / "film.mp4"
        out.write_bytes(b"x")
        with mock.patch.object(render, "run_local") as run:
            self.assertEqual(render.main([str(self.tmp), "--out", str(out)]), 2)
        run.assert_not_called()

    def test_cloud_record_is_folded_in_with_its_cost(self) -> None:
        project(self.tmp, "index.html")
        out = self.tmp / "cloud.mp4"

        def fake_cloud(args: object) -> int:
            out.write_bytes(b"x")
            out.with_suffix(".json").write_text(json.dumps({
                "stack": {"hyperframes_version": "0.9.19"}, "render": {"costs": {"accruedSoFarUsd": 0.2}}}), encoding="utf-8")
            return 0

        with mock.patch.object(render.cloud_render, "cmd_render", side_effect=fake_cloud), \
                mock.patch.object(render, "probe", return_value={}):
            self.assertEqual(render.main([str(self.tmp), "--backend", "hyperframes-cloud", "--out", str(out)]), 0)
        record = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual((record["backend"], record["engine_version"], record["cost_usd"]), ("hyperframes-cloud", "0.9.19", 0.2))
        self.assertIn("cloud", record)


if __name__ == "__main__":
    unittest.main()
