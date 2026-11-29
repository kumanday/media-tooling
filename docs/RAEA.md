# raea (pilot motion-graphics backend)

[raea](https://github.com/shinyobjectz/raea) is a GPU render engine for video written as React and TypeScript
compositions. This pilot tries it as an alternative to [HyperFrames](HYPERFRAMES.md) for motion graphics, narrated
explainers and alpha overlays. It targets two costs: how many tokens an agent spends writing and revising a
composition, and how long a render takes.

The pilot is opt-in. HyperFrames stays the default, and nothing in the HyperFrames workflow changes. An agent
uses the `media-motion-raea` skill only when asked to work on raea.

## Install

```bash
./scripts/install-raea.sh
raea help
```

The script runs raea's own installer pinned to `0.1.12` (the release the pilot was last checked against;
`RAEA_VERSION` picks another). The installer verifies the tarball's checksum and installs `raea` under
`~/.raea` with a link in `~/.local/bin`. By default it leaves raea's agent skills out of `~/.claude/skills`: the
pilot skill reads them from `~/.raea/share/raea/skills/`, so other agent sessions keep loading the same skills.
`RAEA_SKILLS=1` installs them globally as upstream does.

raea runs on Apple Silicon macOS and x86_64 Linux. It releases almost daily, so keep the pinned version until a
newer release has been checked against the list under [Checking a new release](#checking-a-new-release). It is
licensed FSL-1.1-ALv2: free to use for making videos, but not for building a product that competes with raea. Each
version becomes Apache-2.0 two years after release.

## How it fits

| Step | HyperFrames path | raea path |
| --- | --- | --- |
| Narration | `media-tts-frames` → `audio_meta.json` | the same, then `media-raea-timing` → `words.json`, `scenes.json` |
| Captions | `media-hyperframes-scripts run captions build` | `media-captions --into-scenes scenes.json`, or the starter's own grouping |
| Authoring | HTML/CSS/GSAP per scene, sub-compositions | one `edit.tsx`; scenes are components and their own `<Composition>` |
| Stills | `media-render <project> --at <seconds>` (`hyperframes snapshot`) | `media-render <project> --at <seconds>` (`raea render --at <frames>`) |
| Check | `hyperframes lint`, `check --snapshots` | `raea check EDIT.tsx --quick`, `raea check --manifest --words` |
| Render | `media-render <project>` (local or `--backend hyperframes-cloud`) | `media-render <project>` (local GPU) |
| Finish | `finish_delivery.py`, `media-verify`, `renders/<slot>.mp4` | the same |
| Overlays for EDLs | ProRes 4444 with alpha | `media-render <project> --alpha` (ProRes 4444 with alpha) |

`media-raea-timing` reads either a `media-tts-frames` `audio_meta.json` (scenes end to end in frame order,
`--lead` and `--hold` in seconds) or a `narration_timing.py` `timing.json`. It writes:

- `words.json`: film-clock words, which `raea render --words` and `raea check --words` read;
- `words-<scene>.json`: the same words on each scene's clock, for single-scene compositions;
- `scenes.json`: scene windows in seconds and frames (rounded once, so scenes tile exactly), `{@cue}` times
  relative to each scene, voice placements and any caption groups.

It copies voice files into the project's `media/voice/`, since raea serves nothing outside `media/`. The skill
ships a starter composition (`.agents/skills/media-motion-raea/assets/starter/edit.tsx`) already wired to these
files: per-scene compositions, captions (the groups `media-captions --into-scenes` wrote into `scenes.json` when
present, otherwise grouped from the words), vendored fonts, and cue helpers.

[`media-render`](RENDER.md) is the same command for both engines. It follows the project's entry file
(`index.html` → HyperFrames, `edit.tsx` → raea) and writes a record of each render that `media-run-profile` reads.

## Measurements

### Port of a finished short (raea 0.1.0-canary.2, HyperFrames CLI 0.8.142)

The test case was a finished HyperFrames short, ported scene for scene to raea with the same copy, cue
times, video plates and voice clips: 78 s at 1080×1920 and 30 fps, with five scenes, three generated video
plates, 42 caption groups and five narration clips. Both renders ran on the same Apple M3 Max laptop.

| | HyperFrames | raea | raea `--lite` |
| --- | --- | --- | --- |
| Full render, wall clock | 49.7 s | 36.0 s | 22.5 s |
| Full render, CPU (user) | 140 s | 37 s | 23 s |
| Match to the HyperFrames render | — | mean SSIM 0.981 | frame-identical to raea default |

The SSIM minimum (0.886) falls on the three scene cuts, where frame rounding lands each cut one frame apart.
Elsewhere the two renders differ only in antialiasing. `raea check` passed clipping, contrast and freeze checks
on all 96 texts.

What the agent reads and writes:

| | HyperFrames | raea |
| --- | --- | --- |
| Authored source | 38.6 KB: 5 scene files, shared CSS and JS helpers, a build script, the index | 17.6 KB: one `edit.tsx` |
| Generated source the tools report against | 76.8 KB of compiled compositions | none |
| Skill text loaded for a narrated piece | 71 KB (router plus five domain SKILL.md files, before references) | 45 KB (upstream skill plus four guides) |

The HyperFrames slot had already been optimised with its own build script. A stock HyperFrames slot is
closer to the compiled size.

### raea 0.1.12, same laptop

| What | Result |
| --- | --- |
| One 18 s scene (538 frames, 1920×1080) written for canary.2, `--quality master` | 3 s with or without `--lite`; mean SSIM 0.999 against the canary.2 render |
| Two stills of that scene | 1.8 s without `--lite` |
| `raea check EDIT.tsx --quick` (three stills checked for clipped or cramped text) | 2.6 s |
| A transparent composition with `--alpha` | ProRes 4444 `.mov` (and PNG stills) with a correct alpha channel |
| Three stills of an assembled HyperFrames project (`raea render index.html --at`) | 3.4 s, against 8.5 s for `hyperframes snapshot` |
| The whole of that project (119 s, 3,570 frames, HyperFrames CLI 0.9.19 draft for comparison) | raea 219 s; HyperFrames 70 s. Mean SSIM 0.979, minimum 0.876 |

Rendering a HyperFrames page with raea runs the page's own JavaScript on one CPU core, so a whole film is about
three times slower than HyperFrames renders it. Use it for stills. In that test the page's caption track showed
every word in its unspoken colour: the word-by-word highlight did not run.

Frame workers that author one scene each cost about the same number of tokens on either engine: about 38,000
tokens per frame for a raea build pass against about 43,000 for HyperFrames, measured with `media-run-profile`
over 14 raea frames and 135 HyperFrames frames. The saving raea offers today is render time.

## Limits

- **HyperFrames pages.** `raea render index.html` draws an assembled HyperFrames project, but slowly for a whole
  film and without the captions' word states (see above).
- **Fonts.** A family that isn't installed is drawn in Times, with a `font-missing` warning. Google Fonts are not
  fetched for React compositions. Vendor the brand's font files into `media/fonts/` with `@font-face`.
- **CSS differences.** Flex needs `display: flex`, `borderStyle` draws every side, boxes default to
  `content-box`, and `animate` tracks ignore `at`. The skill lists these with fixes.
- **`raea check` on other renders** covers sound, loudness and freezes only. Its text checks need raea's render
  manifest. raea writes that manifest next to every output as `<name>.render.json` (about 1 MB for an 18 s scene),
  so leave those files out of anything you upload.
- **No cloud render.** `media-render --backend hyperframes-cloud` is HyperFrames-only. raea renders on the local
  GPU. Its publisher runs a hosted render service; the public engine does not include it.

## Checking a new release

Before moving the pin, run these against the new release and compare with the tables above:

1. A scene written for the current pin, rendered at `--quality master`, against its old render (SSIM).
2. `--at` stills with and without `--lite`, and `raea check EDIT.tsx --quick`.
3. A transparent composition with `--alpha`: probe the pixel format and one transparent pixel.
4. A missing font family: it should still warn.
5. `media-render <a HyperFrames project> --backend raea --at ...` and a whole-film render, timed against
   `media-render <project> --quality draft`.

Then update the version in `scripts/install-raea.sh`, this page and the skill.
