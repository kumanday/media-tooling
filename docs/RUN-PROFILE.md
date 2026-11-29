# Profiling a run with `media-run-profile`

`media-run-profile` reads the records a video run leaves behind and reports where its tokens, time and money
went. It only reads; it writes nothing and calls no service.

```bash
media-run-profile ~/work/videos                       # every slot under a folder
media-run-profile ~/work/videos ~/work/runs --json    # the same data as one JSON object
media-run-profile --transcript session.jsonl          # how one agent session spent its tool calls
```

Folders are searched six levels deep (`--depth N` changes that); `node_modules` and `.git` are skipped. A single
record file can be passed in place of a folder. The command exits 1 when it finds no records at all.

## What it reads

| Section | Files | What you get |
|---|---|---|
| Workers | `.hyperframes/workers.jsonl` in each slot | tokens, seconds and tool uses per worker and per frame, by renderer and pass |
| Renders | `media-render` records (`<out>.json`), `media-cloud-render` records, and `renders/*.log` | renders per backend with frames per second and cost; the median of each timed step of a render job |
| Agent runs | `claude-result.json` (the output of `claude -p --output-format json`) | cost, minutes, turns, and the split between the session and its subagents |
| Transcripts | a Claude Code session `.jsonl`, with `--transcript` | tool calls by tool, Bash commands by stage, Edits by file, long runs of Edits |

A section with nothing to show is left out.

### Worker rows

One JSON object per line, appended as each worker returns:

```json
{"at": "2030-01-01T00:00:00Z", "worker": "w01", "renderer": "hyperframes", "frames": ["02-why", "03-trend"],
 "pass": "build", "total_tokens": 59674, "tool_uses": 11, "duration_s": 209.5}
```

| Field | Meaning |
|---|---|
| `at` | when the row was written (UTC) |
| `worker` | the worker's id in its dispatch |
| `renderer` | what the frames are written for, for example `hyperframes` or `raea` |
| `frames` | the frame ids the worker built or fixed |
| `pass` | `build` for the first pass; anything else (`fix`, `pass2`, ...) counts as a fix pass |
| `total_tokens` | every token the worker used; when absent, `input_tokens` + `output_tokens` |
| `tool_uses` | tool calls the worker made |
| `duration_s` | wall-clock seconds |
| `backend`, `model`, `effort` | optional: the agent CLI, model and reasoning effort; rows that carry them are grouped apart |
| `cost_usd`, `input_tokens`, `output_tokens`, `session` | optional: cost when the backend reports it, the token split, the worker's session id |

A slot copied to make a new version carries the same log. Logs with identical content count once, and the table
names the copies.

### Render records

- A `media-render` record: `backend`, `engine_version`, `project`, `out`, `frames`, `fps`, `size`, `duration_s`,
  `quality`, `wall_s`, `rendered_at`, and `cost_usd` when the backend reports one.
- A `media-cloud-render` record. A cloud render that `media-render` recorded and that also has its own record
  counts once.
- A render job log: the last `"timing": {"<step>_s": seconds, ...}` object printed into `renders/*.log`, with
  the `frames` and `cost` printed near it. A step that took 0 s (a reused draft) is left out of that step's median.

### Transcripts

`--stage-pattern REGEX` names the stage of a Bash command: its first group is the stage, and a command it does
not match counts as `other`. The default, `\.py\s+(\S+)`, takes the word after a script name, so
`python3 tools/video.py check --slot slot-a` counts as `check`.

## Example

```text
Workers (2 log(s), 1 copied log(s) counted once; fix passes are 38% of worker tokens)

renderer     pass   workers  frames  tok/worker med  tok/frame  s/worker med  s/frame  tools med  slots
hyperframes  build       12      24          71,200     41,900         215.0    118.2       11.0      2
hyperframes  fix          9      18          50,300     29,800         138.4     80.1       10.0      2

slot                  workers  fix workers   tokens  fix tokens  fix share
slot-a (= slot-a-v2)       11            5  812,400     331,000        41%
slot-b                     10            4  729,700     205,400        28%

Renders

backend            renders  frames med  wall s med  frames/s  cost med  cost total
hyperframes-cloud        2       9,900       244.0      40.6     $0.20       $0.41
raea-local               2       9,900        48.0     206.3         -           -

Agent runs (session = the top-level agent, subagents = everything it spawned; tokens in thousands)

date        run     cost   min  turns  ctx/turn  ses out  ses read  ses write  sub out  sub read  sub write
2030-01-04  run-a  $20.64  57.6    184        74       92    13,582        302      364     4,078      1,115
```

## Reading it

**Fix share.** The share of worker tokens spent after the build pass. Each fix pass that starts a new worker pays
again for everything the worker reads before it changes a line, so a high fix share usually means checks run too
late. Catch more inside the build pass (let the worker lint or look at a still), or send the finding to the
worker that built the frame.

**Tokens per frame against tokens per worker.** A worker reads the same references whether it builds one frame or
three. If tokens per frame fall as workers take more frames, the fixed reading is what you are paying for.

**Session against subagents.** `usage` in a result file belongs to the top-level session; `modelUsage` covers the
session and everything it spawned. The difference is the subagents. A session's cache reads grow with turns times
context (`ctx/turn`), so a session with many small tool calls pays for re-reading its own context. `--transcript`
shows which calls those were; a run of twenty Edits to one file is twenty turns that one Write, or the pipeline
itself, could have done.

**Cost split.** Result files give a run's cost but not its cost by token type. With four or more runs of at least
50 turns, the command fits dollars per million tokens for output, cache reads and cache writes by least squares
and prices each run's split with them. These are fitted rates, not list prices: they are only as good as the
largest residual printed beside them, and they blend every model the runs used. With fewer runs, or when a fitted
rate comes out negative, only tokens are shown. Runs under 50 turns are marked `*` and left out; they are usually
resumed sessions whose own usage covers a fraction of the run.

**Frames per second.** Frames divided by wall-clock seconds, per render. For a cloud render the wall clock
includes the upload and the download, so compare it with a local render of the same quality before deciding which
is faster.
