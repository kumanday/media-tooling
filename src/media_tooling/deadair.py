"""Find dead air in a clip or a run of stills: stretches where the picture does not change.

``media-deadair`` reports each frozen stretch and how much of the picture changed, in numbers a
person or an agent can act on:

- for a **clip**, the frozen stretches come from ffmpeg's ``freezedetect``, so a check run on one
  scene and a gate run on the whole film use the same detector and cannot disagree about a frame;
- for a **folder of stills** taken at a fixed step, the same rule is applied to the samples.

A stretch is frozen when, for ``--min-s`` seconds, no frame differs from the frame that started
the stretch by more than ``--noise``: the mean absolute difference over every sample of the
picture, as a fraction of full scale (0.002 = 0.2%). A small element changing completely moves
that number very little: a counter's digits or a blinking dot are far under 0.2% of a 1920x1080
picture, and a stretch that only they animate is frozen.

``--crop-top`` keeps the top N pixels (drop a caption band). ``--exclude X,Y,W,H`` blacks out a
box (a window another clip will fill later). ``--skip A-B`` names seconds where the picture is
known to change (that clip playing): a stretch is cut there, and pieces shorter than ``--min-s``
are dropped.

The report gives every frozen stretch with the largest change inside it (``max_change_pct``,
against the stretch's first sample) and the change between neighbouring samples across the whole
input (``intervals``), so "what moved and how little" is a number.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

NOISE = 0.002
MIN_S = 3.0
SAMPLE_S = 0.5
PROBE_WIDTH = 640
STILL_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


class DeadAirError(RuntimeError):
    pass


@dataclass
class Box:
    x: int
    y: int
    w: int
    h: int


def parse_box(text: str) -> Box:
    try:
        x, y, w, h = (int(float(v)) for v in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r}: expected X,Y,W,H in pixels") from None
    return Box(x, y, w, h)


def parse_span(text: str) -> tuple[float, float]:
    m = re.fullmatch(r"\s*([\d.]+)\s*-\s*([\d.]+)\s*", text)
    if not m or float(m.group(2)) <= float(m.group(1)):
        raise argparse.ArgumentTypeError(f"{text!r}: expected START-END in seconds")
    return float(m.group(1)), float(m.group(2))


def r2(x: float) -> float:
    return round(float(x), 2)


# ── clip ─────────────────────────────────────────────────────────────────────


def picture_filters(crop_top: int | None, boxes: list[Box]) -> list[str]:
    out = [f"drawbox=x={b.x}:y={b.y}:w={b.w}:h={b.h}:color=black:t=fill" for b in boxes]
    if crop_top:
        out.append(f"crop=iw:min(ih\\,{crop_top}):0:0")
    return out


def run(cmd: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(cmd, capture_output=True, check=False)


def clip_info(path: Path) -> tuple[float, int, int]:
    done = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
                "-of", "json", str(path)])
    try:
        data = json.loads(done.stdout)
        stream = data["streams"][0]
        return float(data["format"]["duration"]), int(stream["width"]), int(stream["height"])
    except (ValueError, KeyError, IndexError):
        raise DeadAirError(f"{path}: not a readable video ({done.stderr.decode(errors='replace').strip()[-200:]})") from None


def clip_freezes(path: Path, duration: float, crop_top: int | None, boxes: list[Box], noise: float, min_s: float) -> list[tuple[float, float]]:
    """Frozen stretches from ffmpeg freezedetect, with the settings a full-film gate would use."""
    vf = ",".join([*picture_filters(crop_top, boxes), f"freezedetect=n={noise}:d={min_s}"])
    done = run(["ffmpeg", "-hide_banner", "-i", str(path), "-vf", vf, "-map", "0:v", "-f", "null", "-"])
    log = done.stderr.decode(errors="replace")
    if done.returncode != 0:
        raise DeadAirError(f"ffmpeg failed on {path}: {log.strip()[-300:]}")
    starts = [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"freeze_end: ([\d.]+)", log)]
    ends += [duration] * (len(starts) - len(ends))   # a freeze that runs to the end has no end line
    return [(a, b) for a, b in zip(starts, ends)]


def clip_samples(path: Path, width: int, height: int, crop_top: int | None, boxes: list[Box], step: float) -> np.ndarray:
    """One small yuv420p picture every `step` seconds, as rows of samples (what freezedetect sums over)."""
    kept = min(height, crop_top) if crop_top else height
    w = PROBE_WIDTH
    h = max(2, round(kept * w / width / 2) * 2)
    vf = ",".join([*picture_filters(crop_top, boxes), f"fps={1 / step:.6f}", f"scale={w}:{h}"])
    done = run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", vf, "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"])
    size = w * h * 3 // 2
    if done.returncode != 0 or len(done.stdout) < size:
        raise DeadAirError(f"ffmpeg could not sample {path}: {done.stderr.decode(errors='replace').strip()[-300:]}")
    n = len(done.stdout) // size
    return np.frombuffer(done.stdout[:n * size], dtype=np.uint8).reshape(n, size).astype(np.int16)


# ── stills ───────────────────────────────────────────────────────────────────


def still_samples(folder: Path, crop_top: int | None, boxes: list[Box]) -> np.ndarray:
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in STILL_EXTS)
    if len(files) < 2:
        raise DeadAirError(f"{folder}: needs at least two stills")
    rows = []
    for f in files:
        im = Image.open(f).convert("RGB")
        arr = np.asarray(im).copy()
        for b in boxes:
            arr[max(b.y, 0):b.y + b.h, max(b.x, 0):b.x + b.w] = 0
        if crop_top:
            arr = arr[:crop_top]
        im = Image.fromarray(arr)
        h = max(2, round(im.height * PROBE_WIDTH / im.width / 2) * 2)
        y, cb, cr = im.resize((PROBE_WIDTH, h)).convert("YCbCr").split()
        half = (PROBE_WIDTH // 2, h // 2)
        rows.append(np.concatenate([np.asarray(y).ravel(), np.asarray(cb.resize(half)).ravel(), np.asarray(cr.resize(half)).ravel()]))
    if len({len(r) for r in rows}) != 1:
        raise DeadAirError(f"{folder}: the stills differ in size")
    return np.stack(rows).astype(np.int16)


def sample_freezes(samples: np.ndarray, step: float, noise: float, min_s: float) -> list[tuple[float, float]]:
    """freezedetect's rule on samples: a stretch stays frozen while each sample is within `noise` of the sample
    that started it."""
    out: list[tuple[float, float]] = []
    ref = 0
    for i in range(1, len(samples) + 1):
        moved = i == len(samples) or change(samples[ref], samples[i]) > noise
        if moved:
            if (i - 1 - ref) * step >= min_s - 1e-9:
                out.append((ref * step, (i - 1) * step if i < len(samples) else (len(samples) - 1) * step))
            ref = i
    return out


# ── shared ───────────────────────────────────────────────────────────────────


def change(a: np.ndarray, b: np.ndarray) -> float:
    """Mean absolute difference as a fraction of full scale: the number freezedetect compares with its noise."""
    return float(np.abs(a - b).mean()) / 255.0


def cut_spans(freezes: list[tuple[float, float]], skips: list[tuple[float, float]], min_s: float) -> list[tuple[float, float]]:
    """Frozen stretches with the skipped seconds removed; pieces shorter than `min_s` are dropped."""
    pieces = list(freezes)
    for a, b in skips:
        nxt: list[tuple[float, float]] = []
        for s, e in pieces:
            if b <= s or a >= e:
                nxt.append((s, e))
                continue
            if a > s:
                nxt.append((s, a))
            if b < e:
                nxt.append((b, e))
        pieces = nxt
    return [(s, e) for s, e in pieces if e - s >= min_s - 1e-9]


def report(source: str, duration: float, samples: np.ndarray, step: float, freezes: list[tuple[float, float]],
           settings: dict[str, Any]) -> dict[str, Any]:
    intervals = [{"start_s": r2(i * step), "end_s": r2(min((i + 1) * step, duration)),
                  "change_pct": round(change(samples[i], samples[i + 1]) * 100, 3)} for i in range(len(samples) - 1)]
    out = []
    for a, b in freezes:
        # samples well inside the stretch: one taken at its edge may still show the move that ended just before it
        first = min(len(samples) - 1, int(np.ceil((a + step / 2) / step - 1e-9)))
        last = min(len(samples) - 1, int(np.floor((b - step / 2) / step + 1e-9)))
        inside = [change(samples[first], samples[k]) for k in range(first + 1, last + 1)]
        out.append({"start_s": r2(a), "end_s": r2(b), "duration_s": r2(b - a),
                    "max_change_pct": round(max(inside, default=0.0) * 100, 3)})
    return {"input": source, "duration_s": r2(duration), "settings": settings, "frozen_s": r2(sum(f["duration_s"] for f in out)),
            "freezes": out, "sample_step_s": step, "intervals": intervals}


def analyse(args: argparse.Namespace) -> dict[str, Any]:
    src = Path(args.input)
    boxes: list[Box] = args.exclude or []
    skips: list[tuple[float, float]] = args.skip or []
    settings = {"noise": args.noise, "min_s": args.min_s, "crop_top": args.crop_top,
                "exclude": [[b.x, b.y, b.w, b.h] for b in boxes], "skip": [list(s) for s in skips]}
    if src.is_dir():
        if not args.step:
            raise DeadAirError("a folder of stills needs --step (seconds between stills)")
        samples = still_samples(src, args.crop_top, boxes)
        duration = (len(samples) - 1) * args.step
        freezes = sample_freezes(samples, args.step, args.noise, args.min_s)
        step = args.step
    elif src.is_file():
        for tool in ("ffmpeg", "ffprobe"):
            if not shutil.which(tool):
                raise DeadAirError(f"{tool} is required")
        duration, width, height = clip_info(src)
        freezes = clip_freezes(src, duration, args.crop_top, boxes, args.noise, args.min_s)
        step = args.step or SAMPLE_S
        samples = clip_samples(src, width, height, args.crop_top, boxes, step)
    else:
        raise DeadAirError(f"{src}: not found")
    return report(str(src), duration, samples, step, cut_spans(freezes, skips, args.min_s), settings)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="media-deadair", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("input", help="a video clip, or a folder of stills taken --step seconds apart")
    p.add_argument("--noise", type=float, default=NOISE, help=f"largest change that still counts as frozen, 0-1 (default {NOISE})")
    p.add_argument("--min-s", type=float, default=MIN_S, help=f"shortest frozen stretch to report (default {MIN_S})")
    p.add_argument("--crop-top", type=int, help="keep only the top N pixels of the picture")
    p.add_argument("--exclude", type=parse_box, action="append", metavar="X,Y,W,H", help="black out a box before measuring (repeatable)")
    p.add_argument("--skip", type=parse_span, action="append", metavar="A-B", help="seconds where the picture is known to change (repeatable)")
    p.add_argument("--step", type=float, help=f"seconds between samples (default {SAMPLE_S} for a clip; required for stills)")
    p.add_argument("--out", type=Path, help="write the JSON report here")
    p.add_argument("--json", action="store_true", help="print the JSON report instead of the table")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        rep = analyse(args)
    except DeadAirError as exc:
        print(f"media-deadair: {exc}", file=sys.stderr)
        return 2
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(rep, indent=1) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(rep, indent=1))
    else:
        limit = args.noise * 100
        print(f"{len(rep['freezes'])} frozen stretch(es), {rep['frozen_s']} s of {rep['duration_s']} s "
              f"(frozen = under {limit:g}% change for {args.min_s:g} s)")
        for f in rep["freezes"]:
            print(f"  {f['start_s']:7.2f} - {f['end_s']:7.2f} s  ({f['duration_s']:.1f} s)  largest change {f['max_change_pct']:.3f}%")
    return 1 if rep["freezes"] else 0


if __name__ == "__main__":
    sys.exit(main())
