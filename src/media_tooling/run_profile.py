"""Where a video run's tokens, time and money went.

``media-run-profile`` reads the records a run leaves behind and prints four
tables, each left out when it has nothing to show:

- **Workers**: ``.hyperframes/workers.jsonl``, one row per frame worker
  (tokens, tool uses, seconds), grouped by renderer, backend, model, effort
  and pass (``build``, or ``fix`` for every later pass).
- **Renders**: ``media-render`` and ``media-cloud-render`` records and the
  per-step ``timing`` a render job prints into ``renders/*.log``.
- **Agent runs**: result files shaped like ``claude -p --output-format json``
  (cost, turns, minutes, and the split between the top-level session and its
  subagents).
- **Transcripts** (``--transcript``): a Claude Code session ``.jsonl``; tool
  calls by tool, Bash commands by stage, and every long run of Edits.

Folders are searched to ``--depth`` levels; ``node_modules`` and ``.git`` are
skipped. Nothing is written. See docs/RUN-PROFILE.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import statistics
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

SKIP_DIRS = {"node_modules", ".git", ".venv", "__pycache__"}
DEFAULT_DEPTH = 6
DEFAULT_STAGE_PATTERN = r"\.py\s+(\S+)"
EDIT_TOOLS = {"Edit", "MultiEdit"}
MIN_EDIT_RUN = 4
FIT_MIN_RUNS = 4
FIT_MIN_TURNS = 50
TIMING_BLOCK = re.compile(r'"timing":\s*(\{[^{}]*\})')
FRAMES_FIELD = re.compile(r'"frames":\s*(\d+)')
NUMERIC_CELL = re.compile(r"^(-|\$?-?[\d,]*\.?\d+%?)$")
COST_FIELD = re.compile(r'"cost":\s*"\$([0-9.]+)"')


def warn(message: str) -> None:
    print(f"media-run-profile: {message}", file=sys.stderr)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _median(values: list[float]) -> float | None:
    return float(statistics.median(values)) if values else None


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError) as exc:
        warn(f"skipped {path}: {exc}")
        return None


# ---------------------------------------------------------------- discovery


class Found:
    def __init__(self) -> None:
        self.worker_logs: list[Path] = []
        self.json_files: list[Path] = []  # candidates: render records and agent results
        self.job_logs: list[Path] = []

    def add_file(self, path: Path, *, explicit: bool) -> None:
        name = path.name
        if name == "workers.jsonl" or (explicit and path.suffix == ".jsonl"):
            self.worker_logs.append(path)
        elif path.suffix == ".log" and (explicit or path.parent.name == "renders"):
            self.job_logs.append(path)
        elif path.suffix == ".json" and (explicit or name == "claude-result.json" or path.parent.name == "renders"):
            self.json_files.append(path)


def discover(paths: list[Path], depth: int = DEFAULT_DEPTH) -> Found:
    found = Found()
    for root in paths:
        if root.is_file():
            found.add_file(root, explicit=True)
            continue
        if not root.is_dir():
            warn(f"skipped {root}: not found")
            continue
        base = len(root.parts)
        for folder, dirs, files in os.walk(root):
            here = Path(folder)
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS) if len(here.parts) - base < depth else []
            for name in sorted(files):
                found.add_file(here / name, explicit=False)
    return found


# ---------------------------------------------------------------- workers


def slot_name(log: Path) -> str:
    parent = log.parent
    return parent.parent.name if parent.name == ".hyperframes" and parent.parent.name else parent.name


def read_worker_rows(log: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def row_tokens(row: dict[str, Any]) -> float:
    total = _num(row.get("total_tokens"))
    if total:
        return total
    return (_num(row.get("input_tokens")) or 0.0) + (_num(row.get("output_tokens")) or 0.0)


def row_frames(row: dict[str, Any]) -> int:
    frames = row.get("frames")
    return max(1, len(frames)) if isinstance(frames, list) else 1


def pass_kind(row: dict[str, Any]) -> str:
    return "build" if str(row.get("pass", "build")) == "build" else "fix"


def profile_workers(logs: list[Path]) -> dict[str, Any] | None:
    by_hash: dict[str, dict[str, Any]] = {}
    for log in logs:
        try:
            digest = hashlib.sha256(log.read_bytes()).hexdigest()
        except OSError as exc:
            warn(f"skipped {log}: {exc}")
            continue
        slot = slot_name(log)
        if digest in by_hash:
            by_hash[digest]["duplicates"].append(slot)
            continue
        by_hash[digest] = {"slot": slot, "path": str(log), "rows": read_worker_rows(log), "duplicates": []}
    entries = [e for e in by_hash.values() if e["rows"]]
    if not entries:
        return None

    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    slots: list[dict[str, Any]] = []
    skipped = 0
    for entry in entries:
        slot_tokens = fix_tokens = 0.0
        fix_workers = 0
        for row in entry["rows"]:
            tokens = row_tokens(row)
            kind = pass_kind(row)
            slot_tokens += tokens
            if kind == "fix":
                fix_tokens += tokens
                fix_workers += 1
            if not tokens:
                skipped += 1
                continue
            via = "/".join(str(row[k]) for k in ("backend", "model", "effort") if row.get(k))
            key = (str(row.get("renderer") or "?"), via, kind)
            g = groups.setdefault(key, {"tokens": [], "seconds": [], "tools": [], "frames": 0, "slots": set(), "costs": []})
            g["tokens"].append(tokens)
            g["seconds"].append(_num(row.get("duration_s")) or 0.0)
            g["tools"].append(_num(row.get("tool_uses")) or 0.0)
            g["frames"] += row_frames(row)
            g["slots"].add(entry["slot"])
            cost = _num(row.get("cost_usd"))
            if cost is not None:
                g["costs"].append(cost)
        slots.append({"slot": entry["slot"], "path": entry["path"], "duplicates": entry["duplicates"],
                      "workers": len(entry["rows"]), "fix_workers": fix_workers, "tokens": round(slot_tokens),
                      "fix_tokens": round(fix_tokens),
                      "fix_share": round(fix_tokens / slot_tokens, 3) if slot_tokens else None})

    group_rows = []
    for (renderer, via, kind), g in sorted(groups.items()):
        frames = g["frames"]
        group_rows.append({
            "renderer": renderer, "via": via, "pass": kind, "workers": len(g["tokens"]), "frames": frames,
            "tokens_per_worker_median": round(statistics.median(g["tokens"])),
            "tokens_per_frame": round(sum(g["tokens"]) / frames),
            "seconds_per_worker_median": round(statistics.median(g["seconds"]), 1),
            "seconds_per_frame": round(sum(g["seconds"]) / frames, 1),
            "tool_uses_median": round(statistics.median(g["tools"]), 1),
            "slots": len(g["slots"]),
            "cost_usd": round(sum(g["costs"]), 4) if g["costs"] else None,
            "cost_per_frame_usd": round(sum(g["costs"]) / frames, 4) if g["costs"] else None,
        })
    total = sum(s["tokens"] for s in slots)
    fix = sum(s["fix_tokens"] for s in slots)
    return {"logs": len(entries), "duplicate_logs": sum(len(e["duplicates"]) for e in entries),
            "rows_without_tokens": skipped, "groups": group_rows, "slots": sorted(slots, key=lambda s: s["slot"]),
            "tokens": total, "fix_tokens": fix, "fix_share": round(fix / total, 3) if total else None}


# ---------------------------------------------------------------- renders


def _seconds_between(start: Any, end: Any) -> float | None:
    if not (isinstance(start, str) and isinstance(end, str)):
        return None
    try:
        a = datetime.fromisoformat(start.replace("Z", "+00:00"))
        b = datetime.fromisoformat(end.replace("Z", "+00:00"))
    except ValueError:
        return None
    return round((b - a).total_seconds(), 1)


def cloud_record(data: dict[str, Any], path: Path) -> dict[str, Any]:
    render = _dict(data.get("render"))
    costs = _dict(render.get("costs"))
    upload = _dict(data.get("upload"))
    return {"path": str(path), "backend": "hyperframes-cloud", "frames": _num(data.get("frames")),
            "duration_s": _num(data.get("duration_s")), "wall_s": _num(data.get("wall_s")),
            "quality": data.get("quality"), "cost_usd": _num(costs.get("accruedSoFarUsd")),
            "render_id": render.get("renderId"), "max_parallel_chunks": _num(data.get("max_parallel_chunks")),
            "upload_mb": _num(upload.get("mb")),
            "workflow_s": _seconds_between(render.get("startedAt"), render.get("endedAt"))}


def render_record(data: Any, path: Path) -> dict[str, Any] | None:
    """A media-render record, a media-cloud-render record, or None for any other JSON."""
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("backend"), str) and _num(data.get("wall_s")) is not None:
        rec: dict[str, Any] = {"path": str(path), "backend": data["backend"], "frames": _num(data.get("frames")),
                               "duration_s": _num(data.get("duration_s")), "wall_s": _num(data.get("wall_s")),
                               "quality": data.get("quality"), "cost_usd": _num(data.get("cost_usd")),
                               "engine_version": data.get("engine_version")}
        nested = data.get("cloud")
        if isinstance(nested, dict) and isinstance(nested.get("render"), dict):
            inner = cloud_record(nested, path)
            rec["render_id"] = inner["render_id"]
            for key in ("cost_usd", "max_parallel_chunks", "upload_mb", "workflow_s"):
                if rec.get(key) is None:
                    rec[key] = inner[key]
        return rec
    if "profile" in data and isinstance(data.get("render"), dict):
        return cloud_record(data, path)
    return None


def job_log(path: Path) -> dict[str, Any] | None:
    """The last ``"timing": {...}`` block a render job printed, with the frames and cost near it."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        warn(f"skipped {path}: {exc}")
        return None
    blocks = list(TIMING_BLOCK.finditer(text))
    if not blocks:
        return None
    try:
        timing = json.loads(blocks[-1].group(1))
    except json.JSONDecodeError:
        return None
    steps: dict[str, float] = {}
    for step, value in timing.items():
        seconds = _num(value)
        if seconds is not None:
            steps[step] = seconds
    frames = FRAMES_FIELD.findall(text)
    cost = COST_FIELD.findall(text)
    return {"path": str(path), "slot": path.parent.parent.name if path.parent.name == "renders" else path.parent.name,
            "timing": steps, "frames": float(frames[-1]) if frames else None, "cost_usd": float(cost[-1]) if cost else None}


def _render_stats(records: list[dict[str, Any]]) -> dict[str, Any]:
    walls = [r["wall_s"] for r in records if r.get("wall_s")]
    frames = [r["frames"] for r in records if r.get("frames")]
    rates = [r["frames"] / r["wall_s"] for r in records if r.get("frames") and r.get("wall_s")]
    costs = [r["cost_usd"] for r in records if r.get("cost_usd") is not None]
    med = _median(costs)
    fps = _median(rates)
    return {"count": len(records), "frames_median": _median(frames), "wall_s_median": _median(walls),
            "frames_per_second": round(fps, 1) if fps is not None else None,
            "cost_usd_median": round(med, 4) if med is not None else None,
            "cost_usd_total": round(sum(costs), 4) if costs else None}


def profile_renders(records: list[dict[str, Any]], logs: list[dict[str, Any]]) -> dict[str, Any] | None:
    # a cloud render nested in a media-render record and saved on its own counts once
    nested = {r["render_id"] for r in records if r["backend"] != "hyperframes-cloud" and r.get("render_id")}
    seen: set[str] = set()
    kept: list[dict[str, Any]] = []
    for r in records:
        rid = r.get("render_id")
        if r["backend"] == "hyperframes-cloud" and rid and (rid in nested or rid in seen):
            continue
        if rid:
            seen.add(rid)
        kept.append(r)
    if not kept and not logs:
        return None
    out: dict[str, Any] = {}
    if kept:
        backends: dict[str, list[dict[str, Any]]] = {}
        for r in kept:
            backends.setdefault(r["backend"], []).append(r)
        out["backends"] = [{"backend": b, **_render_stats(rs)} for b, rs in sorted(backends.items())]
        out["records"] = kept
    if logs:
        steps: dict[str, list[float]] = {}
        for log in logs:
            for step, seconds in log["timing"].items():
                if seconds > 0:  # a reused draft reports 0 s
                    steps.setdefault(step, []).append(seconds)
        costs = [log["cost_usd"] for log in logs if log.get("cost_usd") is not None]
        med = _median(costs)
        out["jobs"] = {"count": len(logs),
                       "frames_median": _median([log["frames"] for log in logs if log.get("frames")]),
                       "steps": [{"step": s, "runs": len(v), "median_s": round(statistics.median(v), 1)}
                                 for s, v in steps.items()],
                       "cost_usd_median": round(med, 4) if med is not None else None,
                       "cost_usd_total": round(sum(costs), 4) if costs else None,
                       "logs": logs}
    return out


# ---------------------------------------------------------------- agent runs


def agent_run(data: Any, path: Path) -> dict[str, Any] | None:
    """A ``claude -p --output-format json`` result, or None for any other JSON."""
    if isinstance(data, list) and data:
        data = data[-1]
    if not isinstance(data, dict) or not isinstance(data.get("usage"), dict) or "num_turns" not in data:
        return None
    usage = data["usage"]
    top = {"output": _num(usage.get("output_tokens")) or 0.0, "cache_read": _num(usage.get("cache_read_input_tokens")) or 0.0,
           "cache_write": _num(usage.get("cache_creation_input_tokens")) or 0.0, "input": _num(usage.get("input_tokens")) or 0.0}
    models = _dict(data.get("modelUsage"))
    total = {"output": 0.0, "cache_read": 0.0, "cache_write": 0.0, "input": 0.0}
    model_cost = 0.0
    for m in models.values():
        if not isinstance(m, dict):
            continue
        total["output"] += _num(m.get("outputTokens")) or 0.0
        total["cache_read"] += _num(m.get("cacheReadInputTokens")) or 0.0
        total["cache_write"] += _num(m.get("cacheCreationInputTokens")) or 0.0
        total["input"] += _num(m.get("inputTokens")) or 0.0
        model_cost += _num(m.get("costUSD")) or 0.0
    if not models:
        total = dict(top)
    cost = _num(data.get("total_cost_usd"))
    turns = int(_num(data.get("num_turns")) or 0)
    try:
        date = time.strftime("%Y-%m-%d", time.localtime(path.stat().st_mtime))
    except OSError:
        date = ""
    return {"path": str(path), "run": path.parent.name[:12], "date": date,
            "cost_usd": round(cost if cost is not None else model_cost, 4),
            "minutes": round((_num(data.get("duration_ms")) or 0.0) / 60000, 1),
            "api_minutes": round((_num(data.get("duration_api_ms")) or 0.0) / 60000, 1),
            "turns": turns, "models": sorted(models),
            "context_per_turn": round(top["cache_read"] / turns) if turns else None,
            "session": {k: round(v) for k, v in top.items()},
            "subagents": {k: round(max(0.0, total[k] - top[k])) for k in total},
            "total": {k: round(v) for k, v in total.items()},
            "short": turns < FIT_MIN_TURNS}


def fit_rates(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Dollars per million tokens (output, cache read, cache write), fitted by least squares over full runs."""
    full = [r for r in runs if not r["short"]]
    if len(full) < FIT_MIN_RUNS:
        return None
    a = np.array([[r["total"]["output"], r["total"]["cache_read"], r["total"]["cache_write"]] for r in full]) / 1e6
    y = np.array([r["cost_usd"] for r in full])
    coef = np.linalg.lstsq(a, y, rcond=None)[0]
    residual = float(np.abs(a @ coef - y).max())
    rates = {"output": float(coef[0]), "cache_read": float(coef[1]), "cache_write": float(coef[2])}
    return {"fitted": True, "runs": len(full), "usd_per_million": {k: round(v, 3) for k, v in rates.items()},
            "max_residual_usd": round(residual, 3), "reliable": all(v >= 0 for v in rates.values())}


def profile_agent_runs(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not runs:
        return None
    runs = sorted(runs, key=lambda r: (r["date"], r["path"]))
    out: dict[str, Any] = {"runs": runs, "rates": fit_rates(runs)}
    rates = out["rates"]
    if rates and rates["reliable"]:
        price = rates["usd_per_million"]
        for r in runs:
            if r["short"]:
                continue
            split: dict[str, Any] = {}
            for who in ("session", "subagents"):
                split[who] = {k: round(r[who][k] * price[k] / 1e6, 2) for k in ("output", "cache_read", "cache_write")}
                split[who]["total"] = round(sum(split[who].values()), 2)
            split["session_share"] = round(split["session"]["total"] / r["cost_usd"], 3) if r["cost_usd"] else None
            r["cost_split_usd"] = split
    return out


# ---------------------------------------------------------------- transcripts


def profile_transcript(path: Path, stage_pattern: str = DEFAULT_STAGE_PATTERN) -> dict[str, Any] | None:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        warn(f"skipped {path}: {exc}")
        return None
    stage_re = re.compile(stage_pattern)
    tools: Counter[str] = Counter()
    stages: Counter[str] = Counter()
    reads: Counter[str] = Counter()
    edits: Counter[str] = Counter()
    edit_runs: list[dict[str, Any]] = []
    run: Counter[str] = Counter()

    def close_run() -> None:
        if sum(run.values()) >= MIN_EDIT_RUN:
            edit_runs.append({"edits": sum(run.values()), "files": dict(run.most_common())})
        run.clear()

    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("type") != "assistant" or event.get("isSidechain"):
            continue
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for part in content if isinstance(content, list) else []:
            if not isinstance(part, dict) or part.get("type") != "tool_use":
                continue
            name = str(part.get("name"))
            args = _dict(part.get("input"))
            tools[name] += 1
            if name in EDIT_TOOLS:
                file_name = Path(str(args.get("file_path", "?"))).name
                edits[file_name] += 1
                run[file_name] += 1
                continue
            close_run()
            if name == "Bash":
                m = stage_re.search(str(args.get("command", "")))
                stages[m.group(1) if m and m.groups() else "other"] += 1
            elif name == "Read":
                reads[Path(str(args.get("file_path", ""))).suffix.lstrip(".") or "(none)"] += 1
    close_run()
    if not tools:
        return None
    return {"path": str(path), "tool_calls": sum(tools.values()), "tools": dict(tools.most_common()),
            "bash_stages": dict(stages.most_common()), "reads_by_extension": dict(reads.most_common()),
            "edits_by_file": dict(edits.most_common()), "edit_runs": edit_runs,
            "edits_in_runs": sum(r["edits"] for r in edit_runs)}


# ---------------------------------------------------------------- report


def profile(paths: list[Path], *, transcripts: list[Path] | None = None, depth: int = DEFAULT_DEPTH,
            stage_pattern: str = DEFAULT_STAGE_PATTERN) -> dict[str, Any]:
    found = discover(paths, depth)
    records: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
    for path in found.json_files:
        data = _read_json(path)
        if data is None:
            continue
        run = agent_run(data, path)
        if run:
            runs.append(run)
            continue
        record = render_record(data, path)
        if record:
            records.append(record)
    logs = [log for log in (job_log(p) for p in found.job_logs) if log]
    out: dict[str, Any] = {}
    for key, section in (("workers", profile_workers(found.worker_logs)), ("renders", profile_renders(records, logs)),
                         ("agent_runs", profile_agent_runs(runs))):
        if section:
            out[key] = section
    shown = [t for t in (profile_transcript(p, stage_pattern) for p in transcripts or []) if t]
    if shown:
        out["transcripts"] = shown
    return out


def _cell(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:,.0f}" if value == int(value) and abs(value) >= 100 else f"{value:,.2f}".rstrip("0").rstrip(".")
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def table(headers: list[str], rows: list[list[Any]]) -> str:
    cells = [[_cell(v) for v in row] for row in rows]
    widths = [max(len(h), *(len(r[i]) for r in cells)) if cells else len(h) for i, h in enumerate(headers)]
    numeric = [bool(cells) and all(NUMERIC_CELL.match(r[i]) for r in cells) for i in range(len(headers))]

    def fmt(items: list[str]) -> str:
        return "  ".join(c.rjust(w) if numeric[i] else c.ljust(w) for i, (c, w) in enumerate(zip(items, widths))).rstrip()

    return "\n".join([fmt(headers), *(fmt(r) for r in cells)])


def _pct(share: float | None) -> str:
    return "-" if share is None else f"{share:.0%}"


def _usd(value: float | None) -> str:
    return "-" if value is None else f"${value:,.2f}"


def _one(value: float | None) -> str:
    return "-" if value is None else f"{value:,.1f}"


def _two(value: float | None) -> str:
    return "-" if value is None else f"{value:,.2f}"


def render_text(data: dict[str, Any]) -> str:
    out: list[str] = []
    w = data.get("workers")
    if w:
        note = f", {w['duplicate_logs']} copied log(s) counted once" if w["duplicate_logs"] else ""
        out += [f"Workers ({w['logs']} log(s){note}; fix passes are {_pct(w['fix_share'])} of worker tokens)", ""]
        has_via = any(g["via"] for g in w["groups"])
        has_cost = any(g["cost_usd"] is not None for g in w["groups"])
        headers = ["renderer", *(["backend/model/effort"] if has_via else []), "pass", "workers", "frames", "tok/worker med",
                   "tok/frame", "s/worker med", "s/frame", "tools med", "slots", *(["cost", "cost/frame"] if has_cost else [])]
        rows = [[g["renderer"], *([g["via"] or "-"] if has_via else []), g["pass"], g["workers"], g["frames"],
                 g["tokens_per_worker_median"], g["tokens_per_frame"], _one(g["seconds_per_worker_median"]),
                 _one(g["seconds_per_frame"]), _one(g["tool_uses_median"]), g["slots"],
                 *([_usd(g["cost_usd"]), "-" if g["cost_per_frame_usd"] is None else f"${g['cost_per_frame_usd']:.4f}"]
                   if has_cost else [])] for g in w["groups"]]
        out += [table(headers, rows), ""]
        rows = [[s["slot"] + (f" (= {', '.join(s['duplicates'])})" if s["duplicates"] else ""), s["workers"],
                 s["fix_workers"], s["tokens"], s["fix_tokens"], _pct(s["fix_share"])] for s in w["slots"]]
        out += [table(["slot", "workers", "fix workers", "tokens", "fix tokens", "fix share"], rows), ""]
    r = data.get("renders")
    if r:
        out += ["Renders", ""]
        if r.get("backends"):
            rows = [[b["backend"], b["count"], b["frames_median"], _one(b["wall_s_median"]), _one(b["frames_per_second"]),
                     _usd(b["cost_usd_median"]), _usd(b["cost_usd_total"])] for b in r["backends"]]
            out += [table(["backend", "renders", "frames med", "wall s med", "frames/s", "cost med", "cost total"], rows), ""]
        jobs = r.get("jobs")
        if jobs:
            out.append(f"Render jobs: {jobs['count']} log(s), median {_cell(jobs['frames_median'])} frames, "
                       f"cost median {_usd(jobs['cost_usd_median'])}, total {_usd(jobs['cost_usd_total'])}")
            out += [table(["step", "runs", "median s"], [[s["step"], s["runs"], _one(s["median_s"])] for s in jobs["steps"]]), ""]
    a = data.get("agent_runs")
    if a:
        out += ["Agent runs (session = the top-level agent, subagents = everything it spawned; tokens in thousands)", ""]
        rows = [[x["date"], x["run"] + (" *" if x["short"] else ""), _usd(x["cost_usd"]), _one(x["minutes"]), x["turns"],
                 round((x["context_per_turn"] or 0) / 1000), round(x["session"]["output"] / 1000),
                 round(x["session"]["cache_read"] / 1000), round(x["session"]["cache_write"] / 1000),
                 round(x["subagents"]["output"] / 1000), round(x["subagents"]["cache_read"] / 1000),
                 round(x["subagents"]["cache_write"] / 1000)] for x in a["runs"]]
        out += [table(["date", "run", "cost", "min", "turns", "ctx/turn", "ses out", "ses read", "ses write", "sub out",
                       "sub read", "sub write"], rows)]
        if any(x["short"] for x in a["runs"]):
            out.append(f"* under {FIT_MIN_TURNS} turns (a resumed or partial session): left out of the fit and the split")
        out.append("")
        rates = a.get("rates")
        if rates:
            p = rates["usd_per_million"]
            out.append(f"Fitted rates from {rates['runs']} runs (least squares, not list prices): output ${p['output']}/M, "
                       f"cache read ${p['cache_read']}/M, cache write ${p['cache_write']}/M; largest residual "
                       f"${rates['max_residual_usd']}")
            if not rates["reliable"]:
                out.append("A fitted rate is negative, so the runs are too alike to split the cost.")
            else:
                rows = []
                for x in a["runs"]:
                    s = x.get("cost_split_usd")
                    if s:
                        rows.append([x["date"], x["run"], _usd(x["cost_usd"]), _two(s["session"]["output"]),
                                     _two(s["session"]["cache_read"]), _two(s["session"]["cache_write"]),
                                     _pct(s["session_share"]), _two(s["subagents"]["output"]),
                                     _two(s["subagents"]["cache_read"]), _two(s["subagents"]["cache_write"])])
                out += ["", table(["date", "run", "cost", "ses out $", "ses read $", "ses write $", "ses share", "sub out $",
                                   "sub read $", "sub write $"], rows)]
            out.append("")
        else:
            out += [f"Cost split needs {FIT_MIN_RUNS} or more runs of at least {FIT_MIN_TURNS} turns; tokens only.", ""]
    for t in data.get("transcripts") or []:
        out += [f"Transcript {Path(t['path']).name}: {t['tool_calls']} tool calls", ""]
        out += [table(["tool", "calls"], [[k, v] for k, v in t["tools"].items()]), ""]
        if t["bash_stages"]:
            out += [table(["bash stage", "calls"], [[k, v] for k, v in t["bash_stages"].items()]), ""]
        if t["reads_by_extension"]:
            out += [table(["read", "calls"], [[k, v] for k, v in t["reads_by_extension"].items()]), ""]
        if t["edits_by_file"]:
            out += [table(["edited file", "edits"], [[k, v] for k, v in t["edits_by_file"].items()]), ""]
        if t["edit_runs"]:
            out.append(f"Runs of {MIN_EDIT_RUN} or more Edits in a row ({t['edits_in_runs']} edits in {len(t['edit_runs'])} runs):")
            out += [f"  {run['edits']:>3}  " + ", ".join(f"{name} x{n}" for name, n in run["files"].items())
                    for run in t["edit_runs"]]
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Where a video run's tokens, time and money went.")
    p.add_argument("paths", nargs="*", type=Path, help="folders to search, or single record files (default .)")
    p.add_argument("--json", action="store_true", help="print one JSON object instead of tables")
    p.add_argument("--transcript", action="append", type=Path, default=[], metavar="FILE",
                   help="a Claude Code session .jsonl to count tool calls in (repeatable)")
    p.add_argument("--depth", type=int, default=DEFAULT_DEPTH, help=f"folder levels to search (default {DEFAULT_DEPTH})")
    p.add_argument("--stage-pattern", default=DEFAULT_STAGE_PATTERN, metavar="REGEX",
                   help="regex whose first group names the stage of a Bash command (default: the word after a .py script)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    a = parse_args(argv)
    try:
        re.compile(a.stage_pattern)
    except re.error as exc:
        warn(f"--stage-pattern: {exc}")
        return 1
    paths = a.paths or ([] if a.transcript else [Path(".")])
    data = profile(paths, transcripts=a.transcript, depth=a.depth, stage_pattern=a.stage_pattern)
    if not data:
        warn("found no worker logs, render records, agent results or transcripts")
        return 1
    if a.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
    else:
        sys.stdout.write(render_text(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
