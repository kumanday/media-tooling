"""HyperFrames process scripts shipped with media-tooling.

HyperFrames' workflow skills used to ship Node scripts for the mechanical steps
of a storyboard-driven video: write voice durations into the storyboard, build
the captions track, assemble ``index.html`` and inject transitions. Those
skills were retired upstream, so media-tooling keeps a copy of the scripts
(Apache-2.0; ``vendor/hyperframes/NOTICE.md`` lists sources and changes).

``media-hyperframes-scripts`` finds and runs them:

- ``list``: every script with its purpose and modes;
- ``path [SCRIPT]``: the folder, or one script's file, as an absolute path;
- ``run SCRIPT [ARGS ...]``: run the script with ``node``, passing output and
  the exit code through.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

VENDOR_DIR = Path(__file__).resolve().parent / "vendor" / "hyperframes"


@dataclass(frozen=True)
class Script:
    name: str
    file: str  # relative to VENDOR_DIR
    purpose: str
    modes: tuple[str, ...] = ()


SCRIPTS: tuple[Script, ...] = (
    Script("audio", "faceless-explainer/audio.mjs",
           "Write real voice durations from audio_meta.json into STORYBOARD.md.",
           ("sync-durations", "generate and fetch-sfx need HF_MEDIA_ENGINE (the media-use skill's audio.mjs)")),
    Script("captions", "faceless-explainer/captions.mjs",
           "Build compositions/captions.html and caption_groups.json from STORYBOARD.md and audio_meta.json word timings.",
           ("build",)),
    Script("assemble-index", "faceless-explainer/assemble-index.mjs",
           "Assemble index.html from STORYBOARD.md, the built frame files and audio_meta.json."),
    Script("transitions", "faceless-explainer/transitions.mjs",
           "Inject each frame's transition_in into index.html, or verify the result.",
           ("inject", "verify")),
    Script("animation-map", "hyperframes-animation/animation-map.mjs",
           "Map every GSAP tween of a composition (timing, bounding boxes, flags) into animation-map.json."),
    Script("contrast-report", "hyperframes-creative/contrast-report.mjs",
           "Measure WCAG contrast of on-screen text against the rendered pixels behind it."),
    Script("carve", "hyperframes-audio/carve.mjs",
           "Carve room for the voice in a music bed (EQ dips and level match written onto the bed's track)."),
)
BY_NAME = {s.name: s for s in SCRIPTS}


class ScriptError(ValueError):
    pass


def script_path(name: str) -> Path:
    """Absolute path of a vendored script, by its short name."""
    script = BY_NAME.get(name.removesuffix(".mjs"))
    if script is None:
        raise ScriptError(f"unknown script {name!r}; choose one of: {', '.join(BY_NAME)}")
    path = VENDOR_DIR / script.file
    if not path.is_file():
        raise ScriptError(f"{path} is missing from this install of media-tooling")
    return path


def node_bin() -> str:
    node = shutil.which("node")
    if node is None:
        raise ScriptError("node is not on PATH; the HyperFrames scripts need Node.js (https://nodejs.org)")
    return node


def run_script(name: str, args: list[str]) -> int:
    """Run a vendored script with node in the current directory; returns its exit code."""
    path = script_path(name)
    return subprocess.run([node_bin(), str(path), *args], check=False).returncode


def format_list() -> str:
    lines = []
    for s in SCRIPTS:
        lines.append(f"{s.name:16s} {s.purpose}")
        if s.modes:
            lines.append(f"{'':16s} modes: {'; '.join(s.modes)}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Find and run the HyperFrames process scripts shipped with media-tooling.")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="scripts, what each does, and its modes")
    path = sub.add_parser("path", help="print the scripts folder, or one script's file")
    path.add_argument("script", nargs="?", help="script name (see list)")
    run = sub.add_parser("run", help="run a script with node; everything after its name goes to the script")
    run.add_argument("script", help="script name (see list)")
    run.add_argument("args", nargs=argparse.REMAINDER, help="arguments for the script")
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        if a.command == "list":
            print(format_list())
            return 0
        if a.command == "path":
            print(script_path(a.script) if a.script else VENDOR_DIR)
            return 0
        args = a.args[1:] if a.args[:1] == ["--"] else a.args
        return run_script(a.script, args)
    except ScriptError as exc:
        print(f"media-hyperframes-scripts: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
