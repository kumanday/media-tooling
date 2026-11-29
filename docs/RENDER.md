# Rendering with `media-render`

`media-render` renders a motion-graphics project with the engine it is written for, and writes a record of the
render. It is the one command a workflow needs whether the project is HyperFrames HTML or a raea composition, and
whether the render runs on this machine or on Cloud Run.

```bash
media-render path/to/slot                                   # index.html -> HyperFrames, edit.tsx -> raea
media-render path/to/slot --quality draft --workers 3       # a quick HyperFrames draft
media-render path/to/slot --at 5,40,90 --out stills/        # stills at those seconds
media-render path/to/slot --alpha                           # transparent ProRes 4444 for an EDL overlay
media-render path/to/slot --backend hyperframes-cloud       # the profile's Cloud Run stack (billable)
media-render path/to/slot --dry-run                         # print the plan, run nothing
```

## Backends

| Backend | Renders | Picked when | Runs |
| --- | --- | --- | --- |
| `hyperframes` | `index.html` | the project has `index.html` | `hyperframes render` or `hyperframes snapshot` at the project's pinned version (`--hyperframes-version` overrides), with skill installs turned off |
| `hyperframes-cloud` | `index.html` | only with `--backend hyperframes-cloud` | [`media-cloud-render render`](CLOUD-RENDER.md) on the project's render profile (`--profile`, `--max-parallel-chunks`) |
| `raea` | `edit.tsx` | the project has `edit.tsx` | `raea render` on the local GPU ([RAEA.md](RAEA.md)) |

A project with both entry files needs `--backend`. `--backend raea` on an `index.html` project renders the
HyperFrames page with raea: quick for stills, about three times slower than HyperFrames for a whole film, and its
captions lose their word-by-word highlight.

The cloud backend costs money, so `media-render` never chooses it for you. It renders the whole project as an MP4:
stills, alpha renders and `--composition` are refused there rather than billed for something else, so do those
locally.

## Options that mean the same everywhere

- `--quality draft|standard|high|master` maps to each engine's own levels: HyperFrames has no `master` (it uses
  `high`), raea has no `standard` (it uses `high`).
- `--at` is in seconds for every backend. raea takes frame numbers, so the command converts with the project's
  frame rate: the page's `data-fps`, a raea project's `scenes.json`, or `--fps`.
- `--alpha` writes a `.mov` with an alpha channel.
- `--composition` renders one composition: a HyperFrames composition file, or a raea composition id.
- `--out` names the video, or the stills folder with `--at`. The default is under `<project>/renders/`. An existing
  video is never overwritten.

raea options: `--words words.json`, and `--lite` / `--no-lite` (the default skips raea's whole-timeline pre-pass
for every quality but `master`).

## The render record

Every successful render writes `<out>.json` next to the video (`render.json` inside a stills folder):

```json
{
 "backend": "raea",
 "engine_version": "0.1.12",
 "project": "/work/videos/slot-a",
 "entry": "edit.tsx",
 "out": "/work/videos/slot-a/renders/raea-20300101T000000Z.mp4",
 "quality": "draft",
 "wall_s": 3.8,
 "rendered_at": "2030-01-01T00:00:00Z",
 "frames": 538,
 "fps": 30.0,
 "size": "1920x1080",
 "duration_s": 17.933
}
```

A cloud render adds `cost_usd` and keeps the full `media-cloud-render` record under `cloud`. A failed render writes
no record. [`media-run-profile`](RUN-PROFILE.md) reads these records and reports renders per backend with their
frames per second and cost, which is how to compare engines or decide whether the cloud is worth it for your films.

## After the render

Loudness, delivery and checks are the same for every backend: `media-loudnorm` or the project's delivery script on
the rendered master, then `media-verify`.
