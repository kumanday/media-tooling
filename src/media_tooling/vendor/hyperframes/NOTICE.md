# Vendored HyperFrames scripts

The files in this folder come from HyperFrames, Copyright HeyGen, licensed under the Apache License 2.0 (`LICENSE` in
this folder, copied from the same tag).

- Source: https://github.com/heygen-com/hyperframes, tag `v0.8.184`
  (commit `d15a274c198cf18bc1df177cbe20df95392a8947`).
- Copied 2026-11-28.
- Why a copy: HyperFrames retired its workflow skills in heygen-com/hyperframes#5651 (2026-10-21). Its skills now carry
  knowledge only, and `v0.8.184` is the last tag that has these scripts.
- Checked against HyperFrames CLI `0.9.19`.

Each folder here is one upstream `skills/<skill>/scripts/` folder with the same relative layout, so imports between
the files resolve unchanged.

## What was taken

| Here | Upstream path | Files |
| --- | --- | --- |
| `faceless-explainer/` | `skills/faceless-explainer/scripts/` | `audio.mjs`, `captions.mjs`, `assemble-index.mjs`, `transitions.mjs` and their four `*.test.mjs`; `lib/assets.mjs`, `lib/bgm-volume.mjs`, `lib/captured-fonts.mjs`, `lib/dimensions.mjs`, `lib/host-audio.mjs`, `lib/main-module.mjs`, `lib/pad-frame-duration.mjs`, `lib/storyboard.mjs`, `lib/tokens.mjs`, `lib/transition-registry.mjs`, `lib/transitions.json` |
| `faceless-explainer/lib/pad-frame-duration.test.mjs` | `skills/product-launch-video/scripts/lib/pad-frame-duration.test.mjs` | The test of `lib/pad-frame-duration.mjs`, which is byte-identical in the two skills; faceless-explainer ships no copy of the test |
| `hyperframes-animation/` | `skills/hyperframes-animation/scripts/` | `animation-map.mjs`, `animation-map-sampling.mjs`, `package-loader.mjs` and their three `*.test.mjs` |
| `hyperframes-creative/` | `skills/hyperframes-creative/scripts/` | `contrast-report.mjs`, `package-loader.mjs`, `package-loader.test.mjs` |
| `hyperframes-audio/` | `skills/hyperframes-audio/scripts/` | `carve.mjs`, `carve.test.mjs`, `lib/main-module.mjs` |
| `fixtures/caption-skins/<preset>/caption-skin.html` | `skills/hyperframes-creative/frame-presets/<preset>/caption-skin.html` | The `capsule`, `blockframe` and `coral` caption skins, unchanged. `captions.test.mjs` reads them, and any of them works as a project's `.hyperframes/caption-skin.html` |

## What was left out

| Upstream | Why |
| --- | --- |
| `faceless-explainer/scripts/build-frame.mjs` | Builds `frame.md` from a frame preset; it needs the retired `hyperframes-creative` frame presets (design files, fonts and showcase pages), which are not shipped here |
| `faceless-explainer/scripts/frame-packets.mjs`, `lib/frame-packets-core.mjs` (also in `general-video`, `product-launch-video`, `pr-to-video`, `hyperframes`) | Assemble worker packets from the retired skills' prose (`frame-worker-core.md`, `sub-agents/frame-worker.md`, the `hyperframes-animation` rule files) |
| `product-launch-video/scripts/`, `pr-to-video/scripts/` copies of `audio.mjs`, `captions.mjs`, `assemble-index.mjs`, `transitions.mjs` and `lib/` | Duplicates of the faceless-explainer copies (byte-identical by upstream's own tests, or the same script with product-specific staging) |
| `product-launch-video/scripts/stage-assets.mjs`, `pr-to-video/scripts/fetch-pr.mjs`, `fetch-people-avatars.mjs`, `ingest.mjs`, `preflight.mjs`, `project-dir.mjs` | Website-capture and pull-request steps of one product workflow |
| `music-to-video/scripts/` (`analyze-beatgrid.py`, `assemble-index.mjs`, `stage-assets.mjs`, `validate-plan.mjs`) | Tied to that skill's plan format and motion templates; the beat-grid analysis needs librosa and soundfile |
| `embedded-captions/scripts/` | A full caption-compositing pipeline (matting, font fitting, theme files) that depends on the skill's modes and templates |
| `hyperframes-creative/scripts/extract-audio-data.py` | Python with no tests; it would need type annotations to pass this repository's checks |
| `remotion-to-hyperframes/scripts/`, `figma/scripts/` | Conversion helpers for other tools' projects |
| `media-use/**`, `hyperframes/scripts/plugin-cli.mjs` | Still shipped by HyperFrames' own skills |

## Changes from the source

- `faceless-explainer/assemble-index.mjs`: frame hosts get `data-track-kind="graphics"` and the captions host gets
  `data-track-kind="captions"`, because HyperFrames 0.9.x expects one kind per track. A comment marks the change.
- `faceless-explainer/audio.test.mjs`: removed the test that checked `audio.mjs` was byte-identical to the
  `pr-to-video` copy, which is not vendored.
- `faceless-explainer/captions.test.mjs`: the word-state tests read the three skins in `fixtures/caption-skins/`
  instead of every `hyperframes-creative` frame preset. Two tests are removed: "captions.mjs is byte-identical across
  the three workflows that ship it" and "every build-frame.mjs copy stages the style axis it promises". Both read
  copies that are not vendored.
- `hyperframes-animation/animation-map.test.mjs`: the paths to `animation-map.mjs`, `contrast-report.mjs` and the two
  `package-loader.mjs` copies point at the sibling folders here instead of `skills/<skill>/scripts/` under the
  repository root. The byte-identical check between the two `package-loader.mjs` copies is kept.
- `hyperframes-animation/package-loader.test.mjs` and `hyperframes-creative/package-loader.test.mjs`: removed
  "hyperframesPackageSpec: resolvable in-repo version pins it". It reads the HyperFrames repository's own
  `package.json`, which is not around this copy.

Every other file is byte-identical to the tag.

## Notes for use

- `audio.mjs`: only `sync-durations` runs on its own. The default and `fetch-sfx` modes call the `media-use` skill's
  audio engine, found at `../../media-use/audio/scripts/audio.mjs` upstream; set `HF_MEDIA_ENGINE` to that file to use
  them from this copy.
- `animation-map.mjs` and `contrast-report.mjs` import `@hyperframes/producer` (and `@hyperframes/core`, `sharp`).
  When the project does not have them, the scripts offer to install them into a temporary folder with
  `npm install --ignore-scripts`. Set `HYPERFRAMES_SKILL_PKG_VERSION` to the project's HyperFrames version (outside the
  HyperFrames repository the scripts cannot work it out and fall back to `@latest`), and
  `HYPERFRAMES_SKILL_BOOTSTRAP_DEPS=1` to accept the install without a prompt.
- `carve.mjs` needs `ffmpeg` on `PATH` and `@hyperframes/core` resolvable from the composition's project
  (`npm i -D @hyperframes/core`), or `--core <dir>`.

Run the tests with `node --test` over the `*.test.mjs` files in this folder (`tests/test_hyperframes_scripts.py`
does this when `node` is on `PATH`).
