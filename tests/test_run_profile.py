from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from media_tooling.run_profile import (
    agent_run,
    discover,
    fit_rates,
    job_log,
    main,
    profile,
    profile_transcript,
    render_record,
    render_text,
)

RATES = {"output": 20.0, "cache_read": 0.5, "cache_write": 5.0}


def worker_row(worker: str, frames: list[str], tokens: int, *, renderer: str = "hyperframes", pass_: str = "build",
               seconds: float = 100.0, **extra: Any) -> dict[str, Any]:
    return {"at": "2030-01-01T00:00:00Z", "worker": worker, "renderer": renderer, "frames": frames, "pass": pass_,
            "total_tokens": tokens, "tool_uses": 10, "duration_s": seconds, **extra}


def write_workers(slot: Path, rows: list[dict[str, Any]]) -> Path:
    log = slot / ".hyperframes" / "workers.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return log


def agent_result(out: int, read: int, write: int, *, turns: int = 100, sub_out: int = 0, sub_read: int = 0,
                 sub_write: int = 0) -> dict[str, Any]:
    """A result whose cost follows RATES exactly: `out/read/write` belong to the session, `sub_*` to its subagents."""
    total = (out + sub_out, read + sub_read, write + sub_write)
    cost = (total[0] * RATES["output"] + total[1] * RATES["cache_read"] + total[2] * RATES["cache_write"]) / 1e6
    return {"type": "result", "num_turns": turns, "duration_ms": 600000, "duration_api_ms": 900000,
            "total_cost_usd": cost,
            "usage": {"input_tokens": 10, "output_tokens": out, "cache_read_input_tokens": read,
                      "cache_creation_input_tokens": write},
            "modelUsage": {"model-a": {"inputTokens": 20, "outputTokens": total[0], "cacheReadInputTokens": total[1],
                                       "cacheCreationInputTokens": total[2], "costUSD": cost}}}


def write_run(root: Path, name: str, data: dict[str, Any]) -> Path:
    path = root / "runs" / name / "claude-result.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def tool_use(name: str, sidechain: bool = False, **args: Any) -> str:
    return json.dumps({"type": "assistant", "isSidechain": sidechain,
                       "message": {"content": [{"type": "tool_use", "name": name, "input": args}]}})


class WorkersTest(unittest.TestCase):
    def test_groups_by_renderer_and_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_workers(root / "slot-a", [
                worker_row("w01", ["01", "02"], 80000, seconds=200),
                worker_row("w02", ["03"], 40000, seconds=100),
                worker_row("w01", ["01"], 30000, pass_="fix", seconds=50),
                worker_row("w03", ["04"], 36000, renderer="raea", seconds=90),
            ])
            w = profile([root])["workers"]
            groups = {(g["renderer"], g["pass"]): g for g in w["groups"]}
            build = groups[("hyperframes", "build")]
            self.assertEqual((build["workers"], build["frames"]), (2, 3))
            self.assertEqual(build["tokens_per_frame"], 40000)
            self.assertEqual(build["tokens_per_worker_median"], 60000)
            self.assertEqual(build["seconds_per_frame"], 100.0)
            self.assertEqual(groups[("hyperframes", "fix")]["tokens_per_frame"], 30000)
            self.assertEqual(groups[("raea", "build")]["workers"], 1)
            slot = w["slots"][0]
            self.assertEqual((slot["slot"], slot["workers"], slot["fix_workers"]), ("slot-a", 4, 1))
            self.assertEqual(slot["fix_share"], round(30000 / 186000, 3))
            self.assertEqual(w["fix_share"], round(30000 / 186000, 3))

    def test_copied_log_counts_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [worker_row("w01", ["01"], 50000)]
            write_workers(root / "slot-a", rows)
            write_workers(root / "slot-a-copy", rows)
            write_workers(root / "slot-b", [worker_row("w01", ["01"], 70000)])
            w = profile([root])["workers"]
            self.assertEqual((w["logs"], w["duplicate_logs"]), (2, 1))
            self.assertEqual(w["groups"][0]["workers"], 2)
            self.assertEqual(w["tokens"], 120000)
            by_slot = {s["slot"]: s for s in w["slots"]}
            self.assertEqual(by_slot["slot-a"]["duplicates"], ["slot-a-copy"])

    def test_backend_model_effort_and_cost_split_groups(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_workers(root / "slot-a", [
                worker_row("w01", ["01"], 20000, backend="cli-b", model="model-b", effort="low", cost_usd=0.02),
                worker_row("w01", ["01"], 30000, backend="cli-b", model="model-b", effort="high", cost_usd=0.05),
                {"worker": "w02", "renderer": "hyperframes", "frames": ["02"], "pass": "build",
                 "input_tokens": 9000, "output_tokens": 1000, "duration_s": 10, "tool_uses": 2},
            ])
            data = profile([root])
            groups = {g["via"]: g for g in data["workers"]["groups"]}
            self.assertEqual(groups["cli-b/model-b/low"]["cost_usd"], 0.02)
            self.assertEqual(groups["cli-b/model-b/high"]["cost_per_frame_usd"], 0.05)
            self.assertEqual(groups[""]["tokens_per_frame"], 10000)  # input + output when total_tokens is absent
            self.assertIn("backend/model/effort", render_text(data))

    def test_search_depth_and_skipped_folders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_workers(root / "a" / "b" / "slot-deep", [worker_row("w01", ["01"], 1000)])
            write_workers(root / "node_modules" / "slot-x", [worker_row("w01", ["01"], 1000)])
            self.assertEqual(len(discover([root]).worker_logs), 1)
            self.assertEqual(discover([root], depth=2).worker_logs, [])


class RendersTest(unittest.TestCase):
    def cloud(self, render_id: str, frames: int = 9000, wall: float = 300.0, cost: float = 0.2) -> dict[str, Any]:
        return {"profile": "work", "frames": frames, "duration_s": frames / 30, "wall_s": wall, "quality": "high",
                "max_parallel_chunks": 16, "upload": {"mb": 100.0},
                "render": {"renderId": render_id, "costs": {"accruedSoFarUsd": cost},
                           "startedAt": "2030-01-01T00:00:00.000Z", "endedAt": "2030-01-01T00:04:00.000Z"}}

    def test_record_shapes(self) -> None:
        local = {"backend": "raea-local", "engine_version": "1.0.0", "project": "p", "out": "o.mp4", "frames": 900,
                 "fps": 30, "size": "1920x1080", "duration_s": 30.0, "quality": "high", "wall_s": 6.0,
                 "rendered_at": "2030-01-01T00:00:00Z"}
        rec = render_record(local, Path("o.mp4.json"))
        assert rec is not None
        self.assertEqual((rec["backend"], rec["frames"], rec["wall_s"]), ("raea-local", 900.0, 6.0))
        cloud = render_record(self.cloud("r1"), Path("cloud.json"))
        assert cloud is not None
        self.assertEqual((cloud["backend"], cloud["cost_usd"], cloud["workflow_s"]), ("hyperframes-cloud", 0.2, 240.0))
        self.assertIsNone(render_record({"fingerprint": "abc", "fps": None}, Path("draft.json")))
        self.assertIsNone(render_record({"pid": 1, "wall_s": 400, "status": "done"}, Path("render-job.json")))

    def test_backends_job_logs_and_nested_cloud_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            renders = Path(tmp) / "slot-a" / "renders"
            renders.mkdir(parents=True)
            (renders / "cloud-1.json").write_text(json.dumps(self.cloud("r1")), encoding="utf-8")
            (renders / "cloud-2.json").write_text(json.dumps(self.cloud("r2", frames=6000, wall=200.0, cost=0.1)), encoding="utf-8")
            # a media-render cloud record nests the cloud record; the standalone copy of r3 must not count twice
            front = {"backend": "hyperframes-cloud", "engine_version": "1.0.0", "project": "p", "out": "m.mp4",
                     "frames": 3000, "fps": 30, "size": "1920x1080", "duration_s": 100.0, "quality": "high",
                     "wall_s": 100.0, "rendered_at": "2030-01-01T00:00:00Z", "cloud": self.cloud("r3", 3000, 100.0, 0.05)}
            (renders / "m.mp4.json").write_text(json.dumps(front), encoding="utf-8")
            (renders / "cloud-3.json").write_text(json.dumps(self.cloud("r3", 3000, 100.0, 0.05)), encoding="utf-8")
            (renders / "d.mp4.json").write_text(json.dumps(
                {"backend": "raea-local", "frames": 3000, "wall_s": 10.0, "quality": "draft"}), encoding="utf-8")
            (renders / "draft.json").write_text(json.dumps({"fingerprint": "abc"}), encoding="utf-8")
            (renders / "render-job.log").write_text(
                'noise\n{\n "timing": {"draft_s": 9.9, "cloud_s": 1.0}\n}\n'
                '{\n "stage": "render",\n "cloud_plan": {"frames": 9000},\n "timing": {\n  "draft_s": 0.0,\n'
                '  "cloud_s": 250.5,\n  "score_s": 120.0\n },\n "cloud": {"cost": "$0.2060"}\n}\n', encoding="utf-8")
            r = profile([Path(tmp)])["renders"]
            backends = {b["backend"]: b for b in r["backends"]}
            cloud = backends["hyperframes-cloud"]
            self.assertEqual(cloud["count"], 3)
            self.assertEqual(cloud["frames_per_second"], 30.0)
            self.assertEqual(cloud["cost_usd_total"], 0.35)
            self.assertEqual(backends["raea-local"]["frames_per_second"], 300.0)
            jobs = r["jobs"]
            self.assertEqual((jobs["count"], jobs["frames_median"], jobs["cost_usd_total"]), (1, 9000.0, 0.206))
            steps = {s["step"]: s for s in jobs["steps"]}
            self.assertEqual(steps["cloud_s"]["median_s"], 250.5)  # the last timing block wins
            self.assertNotIn("draft_s", steps)  # 0 s = a reused draft

    def test_log_without_timing_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "render-job.log"
            log.write_text("nothing here\n", encoding="utf-8")
            self.assertIsNone(job_log(log))


class AgentRunsTest(unittest.TestCase):
    def test_session_and_subagent_split(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_run(Path(tmp), "run-1", agent_result(100_000, 10_000_000, 300_000, turns=200, sub_out=400_000,
                                                              sub_read=5_000_000, sub_write=1_000_000))
            run = agent_run(json.loads(path.read_text()), path)
            assert run is not None
            self.assertEqual(run["turns"], 200)
            self.assertEqual(run["minutes"], 10.0)
            self.assertEqual(run["context_per_turn"], 50_000)
            self.assertEqual(run["session"]["output"], 100_000)
            self.assertEqual(run["subagents"], {"output": 400_000, "cache_read": 5_000_000, "cache_write": 1_000_000, "input": 10})
            self.assertIsNone(agent_run({"backend": "x", "wall_s": 1}, path))

    def test_fit_recovers_known_rates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shapes = [(100_000, 10_000_000, 300_000, 400_000, 5_000_000, 1_000_000),
                      (150_000, 20_000_000, 350_000, 300_000, 6_000_000, 900_000),
                      (90_000, 8_000_000, 250_000, 150_000, 1_000_000, 500_000),
                      (120_000, 12_000_000, 280_000, 500_000, 4_000_000, 1_400_000),
                      (70_000, 9_000_000, 240_000, 100_000, 800_000, 450_000)]
            for i, (o, r, w, so, sr, sw) in enumerate(shapes):
                write_run(root, f"run-{i}", agent_result(o, r, w, turns=120 + i, sub_out=so, sub_read=sr, sub_write=sw))
            write_run(root, "run-short", agent_result(5_000, 1_000_000, 10_000, turns=12))
            a = profile([root])["agent_runs"]
            rates = a["rates"]
            self.assertTrue(rates["fitted"] and rates["reliable"])
            self.assertEqual(rates["runs"], 5)
            for key, want in RATES.items():
                self.assertAlmostEqual(rates["usd_per_million"][key], want, places=2)
            self.assertLess(rates["max_residual_usd"], 0.01)
            full = [r for r in a["runs"] if not r["short"]]
            first = next(r for r in full if r["run"] == "run-0")
            split = first["cost_split_usd"]
            self.assertAlmostEqual(split["session"]["output"], 2.0, places=2)
            self.assertAlmostEqual(split["session"]["cache_read"], 5.0, places=2)
            self.assertAlmostEqual(split["subagents"]["cache_write"], 5.0, places=2)
            self.assertAlmostEqual(split["session"]["total"] + split["subagents"]["total"], first["cost_usd"], places=1)
            short = next(r for r in a["runs"] if r["short"])
            self.assertNotIn("cost_split_usd", short)
            text = render_text({"agent_runs": a})
            self.assertIn("Fitted rates from 5 runs", text)
            self.assertIn("run-short *", text)

    def test_few_runs_print_tokens_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(3):
                write_run(root, f"run-{i}", agent_result(100_000 + i, 10_000_000, 300_000))
            a = profile([root])["agent_runs"]
            self.assertIsNone(a["rates"])
            self.assertIsNone(fit_rates(a["runs"]))
            self.assertIn("tokens only", render_text({"agent_runs": a}))

    def test_unparseable_result_is_skipped_with_a_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_run(root, "run-ok", agent_result(1000, 2000, 3000))
            bad = root / "runs" / "run-bad" / "claude-result.json"
            bad.parent.mkdir(parents=True)
            bad.write_text("", encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                a = profile([root])["agent_runs"]
            self.assertEqual(len(a["runs"]), 1)
            self.assertIn("run-bad", err.getvalue())


class TranscriptTest(unittest.TestCase):
    def transcript(self, root: Path) -> Path:
        lines = [
            tool_use("Read", file_path="/work/RUNBOOK.md"),
            tool_use("Bash", command="python3 /work/tools/video.py voice --slot slot-a"),
            *[tool_use("Edit", file_path="/work/slot-a/STORYBOARD.md") for _ in range(3)],
            tool_use("Edit", file_path="/work/slot-a/frames/01.html"),
            tool_use("Edit", file_path="/work/elsewhere/STORYBOARD.md", sidechain=True),  # a subagent's call
            tool_use("Bash", command="python3 /work/tools/video.py check --slot slot-a --label pass1"),
            *[tool_use("Edit", file_path="/work/slot-a/video.json") for _ in range(3)],  # a run of 3: not listed
            tool_use("Read", file_path="/work/slot-a/sheet.jpg"),
            tool_use("Bash", command="npx --yes tool lint file.html"),
            "not json",
            json.dumps({"type": "user", "message": {"content": "hello"}}),
        ]
        path = root / "session.jsonl"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_counts_tools_stages_and_edit_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = profile_transcript(self.transcript(Path(tmp)))
            assert t is not None
            self.assertEqual(t["tools"], {"Edit": 7, "Bash": 3, "Read": 2})
            self.assertEqual(t["tool_calls"], 12)
            self.assertEqual(t["bash_stages"], {"voice": 1, "check": 1, "other": 1})
            self.assertEqual(t["reads_by_extension"], {"md": 1, "jpg": 1})
            self.assertEqual(t["edits_by_file"], {"STORYBOARD.md": 3, "video.json": 3, "01.html": 1})
            self.assertEqual(t["edit_runs"], [{"edits": 4, "files": {"STORYBOARD.md": 3, "01.html": 1}}])

    def test_stage_pattern(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = profile_transcript(self.transcript(Path(tmp)), r"npx --yes tool (\S+)")
            assert t is not None
            self.assertEqual(t["bash_stages"], {"other": 2, "lint": 1})


class MainTest(unittest.TestCase):
    def run_main(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_json_output_has_every_section(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_workers(root / "slot-a", [worker_row("w01", ["01"], 50000)])
            renders = root / "slot-a" / "renders"
            renders.mkdir()
            (renders / "o.mp4.json").write_text(json.dumps({"backend": "hyperframes-local", "frames": 900, "wall_s": 30.0}),
                                                encoding="utf-8")
            write_run(root, "run-1", agent_result(1000, 2000, 3000))
            transcript = TranscriptTest().transcript(root)
            code, out, _ = self.run_main([str(root), "--json", "--transcript", str(transcript)])
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(sorted(data), ["agent_runs", "renders", "transcripts", "workers"])
            self.assertEqual(data["renders"]["backends"][0]["frames_per_second"], 30.0)

    def test_tables_omit_empty_sections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = write_workers(root / "slot-a", [worker_row("w01", ["01"], 50000)])
            code, out, _ = self.run_main([str(log)])
            self.assertEqual(code, 0)
            self.assertIn("Workers", out)
            self.assertIn("slot-a", out)
            for absent in ("Renders", "Agent runs", "Transcript"):
                self.assertNotIn(absent, out)

    def test_nothing_found_exits_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.run_main([tmp])
            self.assertEqual((code, out), (1, ""))
            self.assertIn("found no", err)

    def test_transcript_alone_needs_no_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            transcript = TranscriptTest().transcript(Path(tmp))
            code, out, _ = self.run_main(["--transcript", str(transcript)])
            self.assertEqual(code, 0)
            self.assertIn("Runs of 4 or more Edits in a row", out)


if __name__ == "__main__":
    unittest.main()
