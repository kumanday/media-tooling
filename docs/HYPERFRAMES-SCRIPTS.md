# HyperFrames process scripts

`media-hyperframes-scripts` finds and runs a set of Node scripts for the mechanical steps of a storyboard-driven
HyperFrames video: write voice durations into the storyboard, build the captions track, assemble `index.html`, inject
transitions, and audit motion, contrast and the music bed.

HyperFrames' workflow skills used to ship these scripts. The skills were retired in October 2026, and HyperFrames' own
skills now carry knowledge only, so media-tooling keeps a copy under `src/media_tooling/vendor/hyperframes/`. The
copy is from HyperFrames `v0.8.184` (Apache-2.0) and was checked against HyperFrames CLI `0.9.19`.
[`NOTICE.md`](../src/media_tooling/vendor/hyperframes/NOTICE.md) lists every file, where it came from, what was left
out and what was changed.

## Commands

```bash
media-hyperframes-scripts list                 # every script, its purpose and its modes
media-hyperframes-scripts path                 # the scripts folder
media-hyperframes-scripts path captions        # one script's file
media-hyperframes-scripts run captions build --storyboard STORYBOARD.md --audio-meta audio_meta.json --hyperframes .
```

`run` needs Node.js on `PATH`. It runs the script in the current folder, passes everything after the script's name to
it, and exits with the script's exit code. Other tools can call a script directly:

```bash
node "$(media-hyperframes-scripts path transitions)" verify --storyboard STORYBOARD.md --index index.html
```

## What the scripts read

- **`STORYBOARD.md`** in the project root. Optional front matter gives the canvas (`format: 1920x1080`). Each frame is a
  `## Frame N` heading (also `Beat` or `Scene`, at `##` or `###`) followed by bullets. The scripts read `- src:` (the
  frame's HTML file), `- duration:` (seconds), `- status:` (`outline`, `built` or `animated`) and `- transition_in:`.
- **`audio_meta.json`** from `media-tts-frames`: `voices[]` with `frame`, `path`, `duration_s` and `words[]` (word
  timings on the frame's own clock), plus optional `bgm` and `sfx`.
- **The built frame files** named by each frame's `src`, as HyperFrames sub-compositions.

## The storyboard steps, in order

| Step | Command | What it does |
| --- | --- | --- |
| Duration sync | `run audio sync-durations --audio-meta audio_meta.json --storyboard STORYBOARD.md` | Writes each voiced frame's real duration into its `- duration:` bullet. Run it after `media-tts-frames` and before anything that reads durations. |
| Caption build | `run captions build --storyboard STORYBOARD.md --audio-meta audio_meta.json --hyperframes . --out caption_groups.json` | Groups the words into captions on the film's clock and writes `compositions/captions.html` and `caption_groups.json`. Frame start times come from the storyboard's durations, so run the duration sync first. With no word timings it writes nothing, and the film has no captions track. |
| Index assembly | `run assemble-index --storyboard STORYBOARD.md --hyperframes . --audio-meta audio_meta.json` | Writes `index.html`: one clip per frame in storyboard order, the captions track, and voice, music and effects audio. It stops when a built frame has no file or no duration, or when a timed element in a frame lacks `class="clip"`. |
| Transition injection | `run transitions inject --storyboard STORYBOARD.md --hyperframes .` | Overlaps neighbouring frames in `index.html` and adds each incoming frame's `transition_in` (`crossfade`, `blur-crossfade`, `push-slide`, `zoom-through`, `squeeze`, optionally with a direction or a length such as `crossfade 0.4s`; `cut` leaves a hard cut). `run transitions verify --storyboard STORYBOARD.md --index index.html` checks the result. |

Run index assembly again after any change to the storyboard or the audio, then inject transitions again: assembly
rewrites `index.html` from scratch.

The caption look comes from `.hyperframes/caption-skin.html` in the project when it exists. Its colours and fonts are
filled from the project's `frame.md`. Three skins ship with the scripts, under `fixtures/caption-skins/` in the scripts
folder (`capsule`, `blockframe`, `coral`); copy one into the project to use it. Without a skin the captions use a
built-in black pill.

`audio` has two more modes, a narration and music generator and `fetch-sfx`. Both call the audio engine of
HyperFrames' `media-use` skill and work only when `HF_MEDIA_ENGINE` points at that skill's `audio/scripts/audio.mjs`.
For narration, use `media-tts-frames`.

## The audits

| Script | Command | What it does |
| --- | --- | --- |
| `animation-map` | `run animation-map <project> --out <dir>` | Lists every GSAP tween in the composition with its timing, the element's bounding boxes over the tween and flags such as off-screen motion and collisions, as `animation-map.json` and a text timeline. Use it to review choreography without rendering the film. |
| `contrast-report` | `run contrast-report <project> --samples 8 --out <dir>` | Measures the WCAG contrast of each text element against the pixels actually behind it at several times, as `contrast-report.json` and `contrast-overlay.png`. Exits 1 when a text element fails AA. |
| `carve` | `run carve --comp index.html` | Finds the frequency bands the voice occupies and writes matching dips and a level match onto the music bed's track. `--dry-run` reports without writing. |

`animation-map` and `contrast-report` drive a browser through the `@hyperframes/producer` package. When the project
does not have it, they offer to install it into a temporary folder. Set `HYPERFRAMES_SKILL_PKG_VERSION` to the
project's HyperFrames version so the packages match the CLI you render with, and `HYPERFRAMES_SKILL_BOOTSTRAP_DEPS=1`
to accept the install without a prompt:

```bash
HYPERFRAMES_SKILL_PKG_VERSION=0.9.19 HYPERFRAMES_SKILL_BOOTSTRAP_DEPS=1 \
  media-hyperframes-scripts run contrast-report . --out qa/contrast
```

`carve` needs `ffmpeg` and the `@hyperframes/core` package in the project (`npm i -D @hyperframes/core`), or
`--core <dir>` to say where it is.

## Tests

`tests/test_hyperframes_scripts.py` covers the command and, when Node.js is installed, runs the scripts' own
`*.test.mjs` files.
