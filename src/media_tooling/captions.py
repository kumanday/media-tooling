"""Caption groups from word timings, for any renderer.

``media-captions`` turns the word timings narration already has into timed caption groups on
the film's clock, and writes them as ``caption_groups.json``, SRT or WebVTT, or into a raea
project's ``scenes.json``.

Words come from one of:

- ``--audio-meta``: a ``media-tts-frames`` ``audio_meta.json`` (words on each frame's own
  clock). Each frame's start on the film clock comes from ``--storyboard`` (the ``- duration:``
  of every frame, as HyperFrames projects keep them), from ``--scenes`` (a
  ``media-raea-timing`` ``scenes.json``), or, with neither, from laying the voice clips end to
  end (``--lead``, ``--hold``, as ``media-raea-timing`` does).
- ``--words``: a ``words.json`` already on the film clock (``[{text, start, end}]``), with
  ``--scenes`` to mark where scenes change.

Grouping follows the rules of HyperFrames' caption builder, so both produce the same groups
from the same words: a group ends at a frame change, after a word that ends a clause, at a
silence longer than ``--gap``, and at a word cap that shrinks as speech gets denser (4 words,
3 above 2.5 words a second, 2 above 3.5). Each group stays up ``--tail-pad`` seconds after its
last word, never past the next group's start.

A voiced frame with no known start is an error, not a caption at 0 s.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SILENCE_GAP = 0.18
TAIL_PAD = 0.12
DENSITY_WINDOW = 1.0
CLAUSE_END = re.compile(r"[.?!,;:—]$")
BARE_PUNCTUATION = re.compile(r"^[.?!,;:—–-]+$")
FRAME_HEADING = re.compile(r"^(#{2,3})[ \t]+(?:frame|beat|scene)\b[\s.:—-]*(\d+)?", re.I)
ANY_HEADING = re.compile(r"^(#{1,6})\s+")
DURATION_BULLET = re.compile(r"^\s*[-*]\s+duration\s*:\s*(.+?)\s*$", re.I)
FORMAT_LINE = re.compile(r"^format\s*:\s*(.+?)\s*$", re.I | re.M)
ORIENTATIONS = {"landscape": (1920, 1080), "portrait": (1080, 1920), "square": (1080, 1080)}
NUMBER = re.compile(r"(\d+(?:\.\d+)?)")


class CaptionError(ValueError):
    pass


@dataclass
class Word:
    text: str
    start: float
    end: float
    frame: int | str


@dataclass
class Group:
    frame: int | str
    cap: int
    words: list[Word] = field(default_factory=list)


def r3(x: float) -> float:
    return round(x + 0.0, 3)


def word_cap(density: float) -> int:
    return 2 if density > 3.5 else 3 if density > 2.5 else 4


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CaptionError(f"{path}: not found") from None
    except json.JSONDecodeError as exc:
        raise CaptionError(f"{path}: not JSON ({exc})") from None


# ── where each frame starts ──────────────────────────────────────────────────


def storyboard_timeline(text: str) -> tuple[dict[int, float], float, list[int], tuple[int, int]]:
    """Frame starts by frame number, the total, the numbered frames with no duration, and the canvas."""
    starts: dict[int, float] = {}
    missing: list[int] = []
    acc = 0.0
    current: int | None = None
    in_frame = False
    level = 2
    duration: float | None = None

    def close() -> None:
        nonlocal acc
        if not in_frame:
            return
        if current is not None:
            starts[current] = r3(acc)
            if duration is None:
                missing.append(current)
        acc += duration or 0.0

    for line in text.splitlines():
        heading = FRAME_HEADING.match(line)
        if heading:
            close()
            in_frame, level, duration = True, len(heading.group(1)), None
            current = int(heading.group(2)) if heading.group(2) else None
            continue
        other = ANY_HEADING.match(line)
        if in_frame and other and len(other.group(1)) <= level:
            close()
            in_frame = False
            continue
        bullet = DURATION_BULLET.match(line) if in_frame else None
        if bullet:
            number = NUMBER.search(bullet.group(1))
            duration = float(number.group(1)) if number else None
    close()
    return starts, r3(acc), missing, storyboard_canvas(text)


def storyboard_canvas(text: str) -> tuple[int, int]:
    """The storyboard's `format:` as (width, height): WxH or a named orientation; landscape when absent."""
    fmt = FORMAT_LINE.search(text)
    value = fmt.group(1).strip().lower() if fmt else ""
    if value in ORIENTATIONS:
        return ORIENTATIONS[value]
    size = re.fullmatch(r"(\d+)\s*[x×]\s*(\d+)", value)
    if size and all(240 <= int(n) <= 8192 for n in size.groups()):
        return int(size.group(1)), int(size.group(2))
    return ORIENTATIONS["landscape"]


def end_to_end_starts(voices: list[dict[str, Any]], lead: float, hold: float) -> tuple[dict[int, float], float]:
    """Voice clips laid end to end in frame order: where each frame's own clock starts, and the total."""
    starts: dict[int, float] = {}
    t = 0.0
    for k, v in enumerate(sorted(voices, key=lambda v: v["frame"])):
        offset = lead if k == 0 else 0.0
        starts[int(v["frame"])] = r3(t + offset)
        t += offset + float(v["duration_s"]) + hold
    return starts, r3(t)


def scene_starts(scenes: dict[str, Any]) -> tuple[list[tuple[str, float, float]], float]:
    out = [(str(s["id"]), float(s["start"]), float(s["start"]) + float(s["dur"])) for s in scenes.get("scenes") or []]
    if not out:
        raise CaptionError("scenes.json has no scenes[]")
    return out, r3(float(scenes.get("total") or max(end for _, _, end in out)))


# ── words on the film clock ──────────────────────────────────────────────────


def usable(text: Any, start: Any, end: Any) -> str | None:
    """The word's text, or None for an empty word, bare punctuation or a word without times."""
    word = str(text or "").strip()
    if not word or BARE_PUNCTUATION.match(word):
        return None
    try:
        float(start), float(end)
    except (TypeError, ValueError):
        return None
    return word


def words_from_audio_meta(meta: dict[str, Any], starts: dict[int, float]) -> list[Word]:
    """Film-clock words from frame-clock words. A voiced frame with no start raises."""
    voices = meta.get("voices") or []
    unplaced = sorted({int(v["frame"]) for v in voices if v.get("words") and int(v["frame"]) not in starts})
    if unplaced:
        raise CaptionError(f"no start time for voiced frame(s) {unplaced}: the timeline does not have them")
    words: list[Word] = []
    for v in voices:
        base = starts.get(int(v["frame"]))
        if base is None:
            continue
        for w in v.get("words") or []:
            text = usable(w.get("text"), w.get("start"), w.get("end"))
            if text:
                words.append(Word(text, r3(base + float(w["start"])), r3(base + float(w["end"])), int(v["frame"])))
    return sorted(words, key=lambda w: w.start)


def words_from_film_clock(raw: list[dict[str, Any]], scenes: list[tuple[str, float, float]] | None) -> list[Word]:
    def scene_of(t: float) -> str:
        for sid, start, end in scenes or []:
            if start <= t < end:
                return sid
        return scenes[-1][0] if scenes else "film"

    words: list[Word] = []
    for w in raw:
        start, end = w.get("start", w.get("s")), w.get("end", w.get("e"))
        text = usable(w.get("text", w.get("w")), start, end)
        if text and start is not None and end is not None:
            words.append(Word(text, r3(float(start)), r3(float(end)), scene_of(float(start))))
    return sorted(words, key=lambda w: w.start)


# ── grouping ─────────────────────────────────────────────────────────────────


def group_words(words: list[Word], *, gap: float = SILENCE_GAP, tail_pad: float = TAIL_PAD,
                max_words: int | None = None) -> list[dict[str, Any]]:
    """Caption groups in the shape HyperFrames caption skins read."""

    def density_at(i: int) -> float:
        t0 = words[i].start
        return sum(1 for w in words[i:] if w.start < t0 + DENSITY_WINDOW) / DENSITY_WINDOW

    groups: list[Group] = []
    cur: Group | None = None
    for i, w in enumerate(words):
        prev = cur.words[-1] if cur and cur.words else None
        new_frame = cur is not None and w.frame != cur.frame
        silent = prev is not None and w.start - prev.end > gap
        full = cur is not None and len(cur.words) >= cur.cap
        if cur is None or new_frame or silent or full:
            if cur is not None:
                groups.append(cur)
            cap = word_cap(density_at(i))
            cur = Group(w.frame, min(cap, max_words) if max_words else cap)
        cur.words.append(w)
        if CLAUSE_END.search(w.text):
            groups.append(cur)
            cur = None
    if cur is not None:
        groups.append(cur)

    out: list[dict[str, Any]] = []
    for gi, g in enumerate(groups):
        end = r3(g.words[-1].end + tail_pad)
        if gi + 1 < len(groups) and groups[gi + 1].words[0].start < end:
            end = r3(groups[gi + 1].words[0].start)
        out.append({
            "id": f"caption-group-{gi}", "frame": g.frame, "start": r3(g.words[0].start), "end": end,
            "text": " ".join(w.text for w in g.words),
            "words": [{"id": f"caption-word-{gi}-{wi}", "text": w.text, "start": r3(w.start), "end": r3(w.end)}
                      for wi, w in enumerate(g.words)]})
    return out


# ── outputs ──────────────────────────────────────────────────────────────────


def clock(t: float, sep: str) -> str:
    ms = round(t * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{sep}{ms % 1000:03d}"


def to_srt(groups: list[dict[str, Any]]) -> str:
    return "\n".join(f"{i}\n{clock(g['start'], ',')} --> {clock(g['end'], ',')}\n{g['text']}\n"
                     for i, g in enumerate(groups, 1))


def to_vtt(groups: list[dict[str, Any]]) -> str:
    return "WEBVTT\n\n" + "\n".join(f"{clock(g['start'], '.')} --> {clock(g['end'], '.')}\n{g['text']}\n" for g in groups)


def document(groups: list[dict[str, Any]], total: float, size: tuple[int, int] | None) -> dict[str, Any]:
    doc: dict[str, Any] = {"total_duration_s": int(total) if float(total).is_integer() else total}
    if size:
        doc["width"], doc["height"] = size
    doc["groups"] = groups
    return doc


def build(args: argparse.Namespace) -> tuple[list[dict[str, Any]], float, tuple[int, int] | None, str]:
    """Groups, the film's length, the canvas when known, and where the frame starts came from."""
    size: tuple[int, int] | None = None
    scenes = scene_starts(read_json(args.scenes)) if args.scenes else None
    if args.words:
        raw = read_json(args.words)
        if not isinstance(raw, list):
            raise CaptionError(f"{args.words}: expected a list of words")
        words = words_from_film_clock(raw, scenes[0] if scenes else None)
        total = scenes[1] if scenes else r3(max((w.end for w in words), default=0.0))
        source = "words.json" + (" + scenes.json" if scenes else "")
    else:
        meta = read_json(args.audio_meta)
        voices = meta.get("voices") or []
        if not voices:
            raise CaptionError(f"{args.audio_meta}: no voices[] (run media-tts-frames first)")
        if args.storyboard:
            try:
                text = args.storyboard.read_text(encoding="utf-8")
            except FileNotFoundError:
                raise CaptionError(f"{args.storyboard}: not found") from None
            starts, total, missing, size = storyboard_timeline(text)
            voiced = {int(v["frame"]) for v in voices if v.get("words")}
            unsized = sorted(n for n in missing if n in voiced)
            if unsized:
                raise CaptionError(
                    f"{args.storyboard.name}: voiced frame(s) {unsized} have no `- duration:`; every caption "
                    "after them would be mistimed. Write the durations first (for a HyperFrames project: "
                    "`media-hyperframes-scripts run audio sync-durations`)")
            source = "storyboard durations"
        elif scenes:
            order = [int(v["frame"]) for v in sorted(voices, key=lambda v: v["frame"])]
            if len(order) != len(scenes[0]):
                raise CaptionError(f"scenes.json has {len(scenes[0])} scenes; audio_meta.json has {len(order)} voiced frames")
            voice_at = {str(v["scene"]): float(v["start"]) for v in read_json(args.scenes).get("voices") or []}
            starts = {n: r3(voice_at.get(sid, start)) for n, (sid, start, _) in zip(order, scenes[0])}
            total = scenes[1]
            source = "scenes.json"
        else:
            starts, total = end_to_end_starts(voices, args.lead, args.hold)
            source = "voice clips end to end"
        words = words_from_audio_meta(meta, starts)
    if not words:
        raise CaptionError("no usable words (the input has no word timings)")
    return group_words(words, gap=args.gap, tail_pad=args.tail_pad, max_words=args.max_words), total, size, source


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="media-captions", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--audio-meta", type=Path, help="media-tts-frames audio_meta.json (words on each frame's clock)")
    src.add_argument("--words", type=Path, help="words.json on the film clock: [{text, start, end}]")
    p.add_argument("--storyboard", type=Path, help="STORYBOARD.md whose frame durations place each frame (with --audio-meta)")
    p.add_argument("--scenes", type=Path, help="media-raea-timing scenes.json that places each scene")
    p.add_argument("--lead", type=float, default=0.0, help="end-to-end timeline: silence before the first voice")
    p.add_argument("--hold", type=float, default=0.0, help="end-to-end timeline: extra seconds after each clip")
    p.add_argument("--gap", type=float, default=SILENCE_GAP, help=f"silence that splits a group (default {SILENCE_GAP})")
    p.add_argument("--tail-pad", type=float, default=TAIL_PAD, help=f"seconds a group stays after its last word (default {TAIL_PAD})")
    p.add_argument("--max-words", type=int, help="cap every group at this many words (lowers the density cap, never raises it)")
    p.add_argument("--out", type=Path, help="write caption_groups.json here")
    p.add_argument("--srt", type=Path, help="write an .srt here")
    p.add_argument("--vtt", type=Path, help="write a .vtt here")
    p.add_argument("--into-scenes", type=Path,
                   help="write the groups as `captions` ([{text, start, end}]) into this scenes.json")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.storyboard and not args.audio_meta:
            raise CaptionError("--storyboard goes with --audio-meta")
        groups, total, size, source = build(args)
        if args.into_scenes:
            scenes = read_json(args.into_scenes)
            scenes["captions"] = [{"text": g["text"], "start": g["start"], "end": g["end"]} for g in groups]
    except CaptionError as exc:
        print(f"media-captions: {exc}", file=sys.stderr)
        return 1
    written: list[str] = []
    for path, text in ((args.out, json.dumps(document(groups, total, size), ensure_ascii=False, indent=2)),
                       (args.srt, to_srt(groups)), (args.vtt, to_vtt(groups)),
                       (args.into_scenes, json.dumps(scenes, ensure_ascii=False, indent=1) + "\n" if args.into_scenes else "")):
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            written.append(path.name)
    words = sum(len(g["words"]) for g in groups)
    print(f"{len(groups)} caption groups from {words} words, {groups[0]['start']:.2f}-{groups[-1]['end']:.2f} s "
          f"of {total:.2f} s (frame starts: {source})")
    print("wrote " + ", ".join(written) if written else "nothing written (pass --out, --srt, --vtt or --into-scenes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
