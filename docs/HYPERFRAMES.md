# Hyperframes

Hyperframes is the optional HTML-rendered video path for media-tooling projects.
Use it when a video needs browser-native motion graphics: animated captions, lower thirds, title cards, UI motion, data visuals, website captures, transparent overlays, GIFs, or batch-rendered variants.

Keep using media-tooling for transcription, contact sheets, packed transcripts, EDL assembly, grading, loudness normalization, subtitle burning, and output verification.

For a copyable prompt that selects a spoken clip and packages it with
HyperFrames graphics (the `hyperframes` skill's `references/overlays.md`), see
[Create a short from your own video](WORKFLOWS.md#example-13-create-a-short-from-your-own-video).

## Install

From a media-tooling checkout:

```bash
./scripts/install-hyperframes.sh
hyperframes doctor
hyperframes skills update
```

For a manual install:

```bash
brew install node ffmpeg
npm install -g hyperframes@latest
hyperframes telemetry disable
hyperframes doctor
hyperframes skills update
```

Hyperframes requires Node.js 22 or newer plus FFmpeg and FFprobe. The motion
workflow uses the current upstream skills and CLI commands. The examples were
checked against CLI 0.8.116 and upstream commit
[`237a984`](https://github.com/heygen-com/hyperframes/tree/237a984bb8d97f8dff7a5464c78851d633747f54).
Check `hyperframes --version` and command help before using them in an older project.

For standalone agent skills, `hyperframes skills update` installs the core set
(`hyperframes`, `hyperframes-cli`, `hyperframes-registry`, `media-use`) and
refreshes already installed skills; `hyperframes skills update <name>` installs
an on-demand skill. Since CLI 0.9.9 it installs the skills at the CLI's own
release tag. For a HyperFrames plugin, use its plugin update mechanism. Read the
upstream `/hyperframes` skill first, then the references it names for the kind
of video. HyperFrames retired its workflow skills (faceless-explainer,
product-launch-video and others) in heygen-com/hyperframes#5651; it never
removes installed skills, so an older install may still list them. To keep one
pinned set, pass `--skip-skills` to `hyperframes init` or set
`HYPERFRAMES_SKIP_SKILLS=1`. See the [upstream skill catalog](https://github.com/heygen-com/hyperframes#skills). For agent runs, use these environment variables to keep CLI output predictable:

```bash
export HYPERFRAMES_NO_TELEMETRY=1
export HYPERFRAMES_NO_UPDATE_CHECK=1
export HYPERFRAMES_NO_AUTO_INSTALL=1
```

`hyperframes doctor` may report Docker as unavailable when Docker Desktop is not running. That only matters when using `hyperframes render --docker`; normal browser-based renders do not require Docker.

## Explicit Use

Create a composition inside the project workspace, not in the media-tooling repository:

```bash
mkdir -p "$PROJECT_DIR/edit/hyperframes"
hyperframes init "$PROJECT_DIR/edit/hyperframes/lower-third" \
  --example blank \
  --resolution landscape \
  --non-interactive
cd "$PROJECT_DIR/edit/hyperframes/lower-third"
```

Edit the generated HTML/CSS/JS using the upstream composition and motion skills.
Use `hyperframes lint .` for early feedback. Check the composition, review the
preview, and render once approved:

```bash
hyperframes check . --snapshots --at-transitions
hyperframes preview . --port 3002 --no-open
hyperframes render . \
  --format mov \
  --output "$PROJECT_DIR/edit/hyperframes/lower-third/render.mov" \
  --quality delivery
```

Use `--format mov` (ProRes 4444) for reliable alpha overlays. WebM alpha depends
on the local FFmpeg/libvpx encoder; the pilot encountered an opaque WebM despite
a transparent page. Verify encoded alpha pixels and composite a draft over a
contrasting background before assembly. Set page and composition backgrounds to
`transparent`; the `blank` example starts with an opaque background. Use `--format mp4` for standalone segments, `--format gif` for docs and PR previews, and `--format png-sequence` for handoff to tools such as After Effects.

Add a rendered Hyperframes overlay to an EDL with `overlays[].source`:

```json
{
  "version": 1,
  "sources": {"main": "source/main.mp4"},
  "ranges": [
    {"source": "main", "start": 12.4, "end": 22.9, "beat": "Hook"}
  ],
  "overlays": [
    {
      "source": "hyperframes/lower-third/render.mov",
      "start": 0.8,
      "end": 6.8,
      "position": {"x": 0, "y": 0},
      "z_order": 10,
      "duration_type": "sync"
    }
  ],
  "subtitles": {"style": "bold-overlay"}
}
```

Overlay paths resolve relative to the EDL directory, usually `$PROJECT_DIR/edit`.
`media-edl-render` composites overlays before burning subtitles and applies the overlay PTS shift required by the production hard rules.

Then render and verify:

```bash
media-edl-render "$PROJECT_DIR/edit/edl.json" \
  -o "$PROJECT_DIR/edit/preview.mp4" \
  --preview \
  --build-subtitles

media-verify "$PROJECT_DIR/edit/preview.mp4" \
  --edl "$PROJECT_DIR/edit/edl.json"
```

## Implicit Use

An agent may invoke Hyperframes as part of a broader media-tooling workflow when the request asks for:

- animated lower thirds, callouts, counters, title cards, chapter cards, or kinetic captions
- HTML/CSS/JS-native motion, brand typography, responsive layouts, website captures, or UI walkthroughs
- alpha overlays to be composited by `media-edl-render`
- GIFs, PNG sequences, or batch-rendered variants from variable data
- graphic-heavy standalone intro, outro, bumper, or explainer segments

An agent should not reach for Hyperframes for ordinary cuts, ASR, contact sheets, static cards that Pillow can handle, subtitle translation, color grading, loudness normalization, or final EDL verification.

## Validation Checklist

Before a Hyperframes render is used in a media-tooling output:

- Run `hyperframes check . --snapshots --at-transitions`, read its findings, and inspect the PNGs
- Confirm the browser audit ran; skipped browser checks are incomplete verification
- Review playback for reading time, transition continuity, and audio synchronization
- Render the intended delivery format with `hyperframes render .`
- If the render is part of an EDL, run `media-edl-render` and `media-verify`
- Keep composition files and working renders (drafts, masters, alpha overlays) under `$PROJECT_DIR/edit/hyperframes/<slot>/`
- Write each finished standalone video to `$PROJECT_DIR/renders/<slot>.mp4` (or the project root), with a version or variant suffix for revisions


## Narration and audio in HyperFrames workflows

- **Narration:** synthesize all narration with media-tooling. Use
  `media-tts-frames SCRIPT.md --hyperframes .` for a film built frame by frame:
  it writes per-frame clips and a frame-keyed `audio_meta.json` (host voices with
  word timings). Time each frame to its `voices[].duration_s`. HyperFrames
  retired the workflow skills whose scripts used to do that
  (heygen-com/hyperframes#5651). Use `media-tts` for a single take. Both default
  to `eleven_v4`; see the `media-tts` skill.
- **Cues:** mark where a visual should land with `{@name}` in the spoken text.
  `audio_meta.json` then carries each frame's `cues[]` with frame-relative times,
  so frame builders can time reveals to the narration without a project script.
- **Re-voicing:** if frames were already built against an older take, re-time
  them with `media-motion-graphics/scripts/retime_frames.py`.
- **Music and sound effects:** add them only on request. `media-video-music`
  scores the finished cut and returns separate music and SFX stems.

## Reference-led motion workflow

Use the packaged [media-motion-graphics skill](../.agents/skills/media-motion-graphics/SKILL.md)
for product videos, branded graphics, storyboard alternatives, scene stills, and
director notes. It connects the project to upstream HyperFrames authoring:

| Need | Upstream capability |
| --- | --- |
| Plan a film by type, or resume an existing project | `hyperframes` skill and its `references/types/` |
| Product capture and promo planning | `hyperframes capture` and `references/types/launch.md` |
| Brand design and static storyboard sketches | `references/look.md`, `spec.md` and `storyboard.md` |
| Named effects, components, and transitions | `hyperframes-registry` with `catalog` / `add` |
| Seekable timing, motion and camera moves | `references/format.md` and `motion.md` |
| Runtime, layout, motion, and contrast checks | `hyperframes-cli` with `check` |
| Stills from the built composition | `snapshot --at` |

The toolkit keeps the following artifacts in the project:

- `edit/hyperframes/<slot>/motion-references.md`: reference URLs/paths, timecoded observations,
  and the proposed pacing, type, camera, transition, and sound adaptations.
- `edit/hyperframes/<slot>/motion-directions.md`: 2-3 distinct options when direction is open.
- `edit/hyperframes/<slot>/`: the upstream composition root, or the parent of its
  required `videos/<project>` directory. Keep `BRIEF.md`, `frame.md`,
  `STORYBOARD.md`, `storyboard.html`, assets, composition source, and snapshots
  in the owning upstream project; retain its formats and relative paths.
- `edit/hyperframes/<slot>/DECISIONS.md`: review scope, chosen direction, and
  significant revision decisions. Shared project context lives in `edit/project.md`
  when it is within the run's scope.

Use real product screens and supplied brand assets. Analyze reference layouts
with contact sheets and inspect selected moments with timeline views or playable
clips. Record which motion properties were observed; identify inaccessible
references explicitly. Search HyperFrames' catalog before building a named
visual treatment from scratch.

Use upstream's branded static `storyboard.html` sketch pass before animation,
one key frame per scene. Include real copy, fonts, colors, and available assets;
label missing assets. This pass uses static HTML cells and does not invoke the
render CLI. Carry confirmed placement and hierarchy into the animated build.
A user can explicitly skip this review or request the storyboard as the deliverable.

After building, capture representative moments from the actual composition:

```bash
# Run inside the owning HyperFrames composition root.
# Choose times from this composition's scene IDs and timing, rather than a grid.
hyperframes snapshot . --at 1.5,4.0,7.25 --describe false
hyperframes check . --snapshots --at-transitions
```

Inspect the PNGs against the confirmed layouts and watch the preview for pacing
and sound. `--describe false` keeps snapshots local without optional vision-model
analysis. `check` includes lint and the browser audits; `inspect` is deprecated
upstream. Motion intent sidecars let the check verify scene-specific assertions.
Follow the selected review mode for final preview and rendering within the user's authorization.
For a standalone MP4, verify duration, resolution, fps, and audio against the brief.
For overlays or assembled segments, return to media-tooling's EDL render and
verification workflow.

## Director notes

Use stable scene IDs and output timestamps to locate revisions. Edit existing
source and shared timing values, preserve approved layouts, and update affected
storyboard and motion intent records. Review the changed scene and neighboring
seams before checking the assembled composition.

For example, a 1.4-second zoom slowed to 0.7x speed takes 2 seconds. Decide whether
the extra 0.6 seconds replaces hold time or shifts later beats; keep fixed voice
or music cues synchronized. A hard visual cut removes the transition at the named
boundary while preserving appropriate audio fades. A button push-in targets the
real button's bounds through a visual wrapper so timing and text remain stable.


## Autonomous review

Set `review-mode: auto` in the composition's `BRIEF.md` when the user requests
autonomous production; default to `review-mode: revision` for human review.
This is a media-tooling extension alongside the upstream brief fields. Use the
upstream autonomous configuration for authoring, and run the toolkit's visual
review step before continuing. Existing permission to produce the agreed video
covers local previews and final rendering; publishing needs separate permission.

Capture readable images of every static storyboard cell with a browser screenshot
facility. Pass those actual images to an available multimodal LLM along with the
brief, transcript excerpts, brand constraints, scene IDs, and durations. The
current agent can serve as the reviewer when it accepts image input. Ask for a
pass/revise decision and scene-specific feedback on copy accuracy, legibility,
speaker/subtitle placement, brand consistency, and reading time. Record the images,
feedback, and disposition in `review.md` next to the storyboard.

Apply targeted corrections and review again until no blocking finding remains.
Stop early only when two passes in a row clear none of the remaining findings, or
after eight passes. Unavailable visual review or blocking findings left when the
loop stops end delivery with artifacts preserved. Optional
style suggestions are advisory. This mode needs no separate service or rubric
configuration.

## Encoded-output checks and overlay offsets

For HyperFrames 0.8.142, author an explicit
`<head><meta charset="utf-8"></head>` before `<body>` in the main `index.html`.
The local render assembler appends extracted sub-composition styles to an
existing head. Without one, a browser preview can show styled scenes while the
MP4 contains tiny unstyled content at the top left. Keep each nested scene's
styles and scripts inside its `<template>`; its own head does not replace the
main document's head. Verify the fix in decoded MP4 frames before changing the
design or capture mode.

Timed `class="clip"` elements with `data-start` / `data-duration` own scene
visibility; GSAP adds polish inside their windows. Check the actual draft encode
at scene midpoints and immediately around entries/exits. The pilot found GSAP
visibility differences between snapshots and rendered video, so clean snapshots
and `check` results alone cannot establish render parity. In auto mode, send
sampled draft frames through the same multimodal review before delivery; inspect
boundary clips for timing and sound. Use distinct iteration output paths.

Each EDL source overlay starts at source time zero by default. Optional
`source_start` selects a source offset in seconds:

```json
{
  "source": "hyperframes/product/render.mov",
  "source_start": 14,
  "start": 14,
  "end": 28,
  "duration_type": "sync"
}
```

This plays source 14s-28s at output 14s-28s. Reusing a file without the offset
replays its beginning. `source_start` is a finite non-negative number for video
sources; images and generated cards do not support seeking. `duration_type: sync`
limits each window to 3-14s, and `beat` to 0.5-2s. Omit the optional type for a
full-length overlay. See the rough-cut assembly skill for an all-intra chunk
recipe when using older toolkit versions.

Before using ASR text in graphics, follow the subtitle skill's project glossary
and cached-transcript correction pass. Preserve real word timestamps and speaker
labels; regenerate downstream subtitle and packed artifacts from verified copy.

## Assembly lessons from vertical pilots

Use EDL `reframe` for source-pixel crop/scale/pad filters. It runs before draft
scaling; reserve `grade` for color correction. Set `transcripts` to map EDL source
names to existing transcript JSON paths. The renderer reads flat word lists and
segment-nested words, including `word` text fields and whitespace spacers.
Use `subtitles.rechunk: false` for a reviewed SRT whose copy and timing should
survive styling. See the rough-cut assembly skill for the EDL fields.

Check transparent overlays on the assembled video. A HyperFrames contrast audit
reporting `0/0` supplies no contrast measurements. Sample the first and last
encoded frames and inspect endpoint clips, along with scene boundaries. Cover
the actual padded assembly duration, including frame rounding. Check speaker
handoffs by listening; a 30 ms fade does not certify isolation from another voice.

Keep GSAP and other runtime assets local when offline rendering is required,
using the installed upstream loading contract. Consult current CLI help for
language options. Sub-composition lint suggestions need judgment about reuse
and composition size.

`media-verify` checks duration, internal cuts (visual discontinuity and audio
pops), and grade consistency. Subtitle readability, overlay placement, endpoint
coverage, face obstruction, and loudness require separate recorded review or
measurement. The CLI and JSON report list these under separate review coverage. A single-segment edit has no internal cuts to analyze.

For an external library that downloads audio only, acquire video with that
library's documented video workflow or `yt-dlp`, then point EDL `sources` at the
file. Use the library's supported registration API when available; do not assume
media-tooling manages the library database. Retain the source URL, format, and
reacquisition command in the slot so releasing a source does not prevent another
render. Keep download/release behavior within the project's media policy.

Record sizes and superseded iteration paths in the handoff. Large ProRes overlay
renders warrant a retention decision; preserve approved renders and composition
source until the project's cleanup policy permits removal.

## Cloud rendering

`media-render <slot>` renders a composition locally with the project's pinned CLI and records the render;
`media-render <slot> --at 5,40` takes stills. The storyboard process scripts HyperFrames' skills no longer ship
(duration sync, captions track, index assembly, transitions) are in this toolkit: see
[HYPERFRAMES-SCRIPTS.md](HYPERFRAMES-SCRIPTS.md).

Long compositions can render on Google Cloud Run in parallel chunks with `media-cloud-render render <slot>`; a render
profile decides which GCP project pays. See [`CLOUD-RENDER.md`](./CLOUD-RENDER.md).
