"""One command to render a motion-graphics project, whichever engine it is written for.

``media-render PROJECT`` picks a backend from the project and renders it:

- ``hyperframes``: an ``index.html`` composition, rendered on this machine by the HyperFrames CLI;
- ``hyperframes-cloud``: the same composition on the render profile's Cloud Run stack
  (``media-cloud-render``; billable, so it is never picked automatically);
- ``raea``: an ``edit.tsx`` composition, rendered on this machine's GPU by raea. Passing
  ``--backend raea`` for an ``index.html`` project renders the HyperFrames page with raea instead,
  which is quick for stills and slow for a whole film.

Every render writes a record next to its output (``<out>.json``): backend, engine version,
frames, wall-clock seconds and, for the cloud, the cost. ``media-run-profile`` reads those
records. ``--at`` takes stills at the given seconds instead of rendering a video.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from media_tooling import cloud_render
from media_tooling.local_config import LocalConfigError

BACKENDS = ("hyperframes", "hyperframes-cloud", "raea")
QUALITIES = ("draft", "standard", "high", "master")
# Each engine's own quality names for the four levels this command offers.
QUALITY_MAP = {
    "hyperframes": {"draft": "draft", "standard": "standard", "high": "high", "master": "high"},
    "hyperframes-cloud": {"draft": "draft", "standard": "standard", "high": "high", "master": "high"},
    "raea": {"draft": "draft", "standard": "high", "high": "high", "master": "master"},
}
HTML_ENTRY, TSX_ENTRY = "index.html", "edit.tsx"
DEFAULT_FPS = 30


class RenderError(RuntimeError):
    pass


@dataclass
class Plan:
    backend: str
    project: Path
    entry: str
    out: Path
    quality: str
    stills: list[float] = field(default_factory=list)
    cmd: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    engine_version: str | None = None
    fps: int | None = None

    def summary(self) -> dict[str, Any]:
        return {"backend": self.backend, "engine_version": self.engine_version, "project": str(self.project),
                "entry": self.entry, "out": str(self.out), "quality": self.quality,
                **({"stills_at_s": self.stills} if self.stills else {}), "command": self.cmd}


def resolve_entry(target: Path) -> tuple[Path, str | None]:
    """The project folder and its entry file. The entry is None when the folder has both kinds and
    the backend has to choose."""
    target = target.resolve()
    if target.is_file():
        if target.suffix not in (".html", ".tsx"):
            raise RenderError(f"{target.name}: expected an .html or .tsx composition")
        return target.parent, target.name
    if not target.is_dir():
        raise RenderError(f"{target}: not found")
    has_html, has_tsx = (target / HTML_ENTRY).exists(), (target / TSX_ENTRY).exists()
    if has_html and has_tsx:
        return target, None
    if has_html:
        return target, HTML_ENTRY
    if has_tsx:
        return target, TSX_ENTRY
    raise RenderError(f"{target} has no {HTML_ENTRY} (HyperFrames) or {TSX_ENTRY} (raea)")


def pick_backend(project: Path, entry: str | None, requested: str) -> tuple[str, str]:
    """The backend and entry to use. ``auto`` follows the entry file and never picks the cloud."""
    if requested == "auto":
        if entry is None:
            raise RenderError(f"{project} has both {HTML_ENTRY} and {TSX_ENTRY}; pass --backend")
        return ("raea" if entry.endswith(".tsx") else "hyperframes"), entry
    if requested == "raea":
        return "raea", entry or TSX_ENTRY
    entry = entry or HTML_ENTRY
    if not entry.endswith(".html"):
        raise RenderError(f"--backend {requested} renders an HTML composition; {entry} is a raea composition")
    return requested, entry


def raea_bin() -> str:
    found = os.environ.get("RAEA_BIN") or shutil.which("raea")
    if found:
        return found
    home = Path(os.environ.get("RAEA_PREFIX") or Path.home() / ".raea") / "bin" / "raea"
    if home.exists():
        return str(home)
    raise RenderError("raea is not installed (run scripts/install-raea.sh; see docs/RAEA.md)")


def raea_version() -> str | None:
    version = Path(os.environ.get("RAEA_PREFIX") or Path.home() / ".raea") / "share" / "raea" / "VERSION"
    return version.read_text(encoding="utf-8").strip() if version.exists() else None


def hyperframes_cli(project: Path, version: str | None) -> tuple[list[str], str | None]:
    """The HyperFrames CLI to run: the given version, else the project's pin, else whatever is installed."""
    version = version or cloud_render.pinned_version(project)
    if version:
        return ["npx", "--yes", f"hyperframes@{version}"], version
    if shutil.which("hyperframes"):
        return ["hyperframes"], None
    return ["npx", "--yes", "hyperframes"], None


def project_fps(project: Path, entry: str, given: int | None) -> int:
    """Frame rate for turning --at seconds into frame numbers."""
    if given:
        return given
    if entry.endswith(".html"):
        try:
            return cloud_render.project_dims(project)[2]
        except (cloud_render.CloudRenderError, OSError):
            return DEFAULT_FPS
    scenes = project / "scenes.json"
    if scenes.exists():
        try:
            return int(json.loads(scenes.read_text(encoding="utf-8")).get("fps") or DEFAULT_FPS)
        except (ValueError, OSError):
            return DEFAULT_FPS
    return DEFAULT_FPS


def default_out(project: Path, backend: str, stills: bool, alpha: bool) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    if stills:
        return project / "renders" / f"stills-{backend}-{stamp}"
    return project / "renders" / f"{backend}-{stamp}.{'mov' if alpha else 'mp4'}"


def build_plan(args: argparse.Namespace) -> Plan:
    project, entry = resolve_entry(Path(args.project))
    backend, entry = pick_backend(project, entry, args.backend)
    stills = [float(x) for x in args.at.split(",")] if args.at else []
    if backend == "hyperframes-cloud" and (stills or args.alpha):
        raise RenderError("the cloud backend renders MP4 videos only; take stills and alpha renders locally")
    if backend == "hyperframes-cloud" and args.composition:
        # the cloud stack always renders the project's index.html: passing this on would bill for the whole film
        raise RenderError("the cloud backend renders the whole project; render one composition locally "
                          "(drop --backend hyperframes-cloud), or drop --composition")
    out = Path(args.out).resolve() if args.out else default_out(project, backend, bool(stills), args.alpha)
    quality = QUALITY_MAP[backend][args.quality]
    plan = Plan(backend, project, entry, out, quality, stills)
    if backend == "raea":
        plan.engine_version = raea_version()
        plan.fps = project_fps(project, entry, args.fps)
        lite = args.lite if args.lite is not None else args.quality != "master"
        cmd = [raea_bin(), "render", entry, *(["--lite"] if lite else [])]
        if stills:
            cmd += ["--at", ",".join(str(round(s * plan.fps)) for s in stills), "-o", f"{out}{os.sep}"]
        else:
            cmd += ["--quality", quality, "-o", str(out)]
        for flag, value in (("--composition", args.composition), ("--words", args.words)):
            if value:
                cmd += [flag, value]
        if args.alpha:
            cmd.append("--alpha")
        if args.fps and entry.endswith(".tsx"):
            cmd += ["--fps", str(args.fps)]
        plan.cmd = cmd
    elif backend == "hyperframes":
        cli, plan.engine_version = hyperframes_cli(project, args.hyperframes_version)
        plan.env = {"HYPERFRAMES_SKIP_SKILLS": "1"}
        if stills:
            cmd = [*cli, "snapshot", "--at", ",".join(f"{s:g}" for s in stills), "--no-end", "--output", str(out)]
        else:
            cmd = [*cli, "render", "--quality", quality, "--output", str(out)]
            if args.workers:
                cmd += ["--workers", str(args.workers)]
            if args.fps:
                cmd += ["--fps", str(args.fps)]
            if args.alpha:
                cmd += ["--format", "mov"]
        if args.composition:
            cmd += ["--composition", args.composition]
        plan.cmd = cmd
    else:
        cmd = ["render", str(project), "--out", str(out), "--quality", quality,
               "--max-parallel-chunks", str(args.max_parallel_chunks)]
        if args.profile:
            cmd += ["--profile", args.profile]
        if args.fps:
            cmd += ["--fps", str(args.fps)]
        if args.dry_run:
            cmd.append("--dry-run")
        plan.cmd = cmd
    return plan


def probe(path: Path) -> dict[str, Any]:
    """Frames, frame rate, size and duration of a rendered video; empty when ffprobe cannot read it."""
    if not shutil.which("ffprobe") or not path.is_file():
        return {}
    done = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
         "-show_entries", "stream=width,height,r_frame_rate,nb_read_packets:format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=False)
    if done.returncode != 0:
        return {}
    try:
        data = json.loads(done.stdout)
        stream = (data.get("streams") or [{}])[0]
        num, _, den = str(stream.get("r_frame_rate", "0/1")).partition("/")
        fps = float(num) / float(den or 1) if float(den or 1) else 0.0
        return {"frames": int(stream.get("nb_read_packets") or 0), "fps": round(fps, 3),
                "size": f"{stream.get('width')}x{stream.get('height')}",
                "duration_s": round(float(data.get("format", {}).get("duration") or 0), 3)}
    except (ValueError, TypeError, ZeroDivisionError):
        return {}


def write_record(plan: Plan, wall_s: float, extra: dict[str, Any] | None = None) -> Path:
    record: dict[str, Any] = {
        "backend": plan.backend, "engine_version": plan.engine_version, "project": str(plan.project),
        "entry": plan.entry, "out": str(plan.out), "quality": plan.quality, "wall_s": round(wall_s, 1),
        "rendered_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), **probe(plan.out), **(extra or {})}
    if plan.stills:
        record["stills_at_s"] = plan.stills
        path = plan.out / "render.json"
    else:
        path = plan.out.with_suffix(".json")
    path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    return path


def run_local(plan: Plan) -> int:
    plan.out.mkdir(parents=True, exist_ok=True) if plan.stills else plan.out.parent.mkdir(parents=True, exist_ok=True)
    return subprocess.run(plan.cmd, cwd=plan.project, env={**os.environ, **plan.env}, check=False).returncode


def run_cloud(plan: Plan) -> tuple[int, dict[str, Any]]:
    """Render through media-cloud-render and fold its record into ours."""
    code = cloud_render.cmd_render(cloud_render.build_parser().parse_args(plan.cmd))
    cloud_record = plan.out.with_suffix(".json")
    if not cloud_record.exists():
        return code, {}
    cloud = json.loads(cloud_record.read_text(encoding="utf-8"))
    plan.engine_version = (cloud.get("stack") or {}).get("hyperframes_version")
    cost = ((cloud.get("render") or {}).get("costs") or {}).get("accruedSoFarUsd")
    return code, {"cloud": cloud, **({"cost_usd": cost} if cost is not None else {})}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="media-render", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("project", help="project folder, or its index.html / edit.tsx")
    p.add_argument("--backend", choices=("auto", *BACKENDS), default="auto",
                   help="auto follows the entry file: index.html -> hyperframes, edit.tsx -> raea (default)")
    p.add_argument("--out", help="output video, or a folder with --at (default: under <project>/renders/)")
    p.add_argument("--quality", choices=QUALITIES, default="high")
    p.add_argument("--at", help="comma-separated seconds: take stills at those times instead of rendering a video")
    p.add_argument("--fps", type=int, help="frame rate override")
    p.add_argument("--alpha", action="store_true", help="transparent background (ProRes 4444 .mov); local backends only")
    p.add_argument("--composition", help="render one composition: a HyperFrames file, or a raea composition id")
    p.add_argument("--workers", type=int, help="hyperframes: parallel browser workers")
    p.add_argument("--hyperframes-version", help="hyperframes: CLI version (default: the project's pin)")
    p.add_argument("--words", help="raea: words.json for word-timed checks and captions")
    lite = p.add_mutually_exclusive_group()
    lite.add_argument("--lite", dest="lite", action="store_true", default=None,
                      help="raea: skip the whole-timeline pre-pass (default for every quality but master)")
    lite.add_argument("--no-lite", dest="lite", action="store_false", help="raea: run the pre-pass")
    p.add_argument("--profile", help="hyperframes-cloud: render profile (default: the project's)")
    p.add_argument("--max-parallel-chunks", type=int, default=16, help="hyperframes-cloud: chunks rendered at once")
    p.add_argument("--dry-run", action="store_true",
                   help="print the plan and run nothing (the cloud backend also stages and checks the upload)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        plan = build_plan(args)
        if args.dry_run and plan.backend != "hyperframes-cloud":
            print(json.dumps(plan.summary(), indent=1))
            return 0
        if not plan.stills and plan.out.exists():
            raise RenderError(f"{plan.out} exists; pass another --out")
        t0 = time.time()
        extra: dict[str, Any] = {}
        if plan.backend == "hyperframes-cloud":
            code, extra = run_cloud(plan)
            if args.dry_run:
                return code
        else:
            code = run_local(plan)
        wall = time.time() - t0
    except (RenderError, cloud_render.CloudRenderError, LocalConfigError) as exc:
        print(f"media-render: {exc}", file=sys.stderr)
        return 2
    produced = plan.out.is_dir() if plan.stills else plan.out.is_file()
    if code != 0 or not produced:
        print(f"media-render: the {plan.backend} render failed (exit {code})", file=sys.stderr)
        return code or 1
    record = write_record(plan, wall, extra)
    print(json.dumps({"out": str(plan.out), "backend": plan.backend, "wall_s": round(wall, 1),
                      "record": str(record), **({"cost_usd": extra["cost_usd"]} if "cost_usd" in extra else {})}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
