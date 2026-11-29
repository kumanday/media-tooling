from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from media_tooling import captions

SCRIPTS = Path(captions.__file__).parent / "vendor" / "hyperframes" / "faceless-explainer"

STORYBOARD = """---
format: 1920x1080
---

# Demo

## Frame 1 — Hook
- src: compositions/frames/01-hook.html
- duration: 4.2s

## Frame 2 — Point
- src: compositions/frames/02-point.html
- duration: 6s
"""

META = {"voices": [
    {"frame": 1, "path": "voice/01.mp3", "duration_s": 4.2, "words": [
        {"text": "Rivers", "start": 0.5, "end": 0.8}, {"text": "move", "start": 0.85, "end": 1.1},
        {"text": "slowly,", "start": 1.15, "end": 1.6}, {"text": "then", "start": 2.2, "end": 2.4},
        {"text": "fast.", "start": 2.45, "end": 2.9}, {"text": "—", "start": 3.0, "end": 3.1}]},
    {"frame": 2, "path": "voice/02.mp3", "duration_s": 6.0, "words": [
        {"text": "One", "start": 0.2, "end": 0.3}, {"text": "two", "start": 0.32, "end": 0.42},
        {"text": "three", "start": 0.44, "end": 0.55}, {"text": "four", "start": 0.57, "end": 0.68},
        {"text": "five", "start": 0.7, "end": 0.8}, {"text": "six", "start": 0.82, "end": 0.95},
        {"text": "seven", "start": 3.0, "end": 3.4}]},
]}


def write(tmp: Path, storyboard: str = STORYBOARD, meta: dict | None = None) -> tuple[Path, Path]:
    sb, am = tmp / "STORYBOARD.md", tmp / "audio_meta.json"
    sb.write_text(storyboard, encoding="utf-8")
    am.write_text(json.dumps(meta or META), encoding="utf-8")
    return sb, am


class GroupingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def groups(self, *extra: str) -> list[dict]:
        sb, am = write(self.tmp)
        out = self.tmp / "caption_groups.json"
        self.assertEqual(captions.main(["--audio-meta", str(am), "--storyboard", str(sb), "--out", str(out), *extra]), 0)
        return json.loads(out.read_text(encoding="utf-8"))["groups"]

    def test_groups_split_on_clause_silence_frame_and_density(self) -> None:
        texts = [g["text"] for g in self.groups()]
        self.assertEqual(texts[:2], ["Rivers move slowly,", "then fast."])
        self.assertTrue(all("—" not in t for t in texts))
        self.assertEqual(texts[-1], "seven")
        # frame 2 speaks about nine words a second at its start, so its groups hold two words
        self.assertEqual(texts[2:5], ["One two", "three four", "five six"])

    def test_times_are_on_the_film_clock_and_never_overlap(self) -> None:
        groups = self.groups()
        self.assertEqual(groups[0]["start"], 0.5)
        self.assertEqual(groups[2]["start"], 4.4)  # frame 2 starts at 4.2 s
        for a, b in zip(groups, groups[1:]):
            self.assertLessEqual(a["end"], b["start"])
        self.assertEqual(groups[-1]["end"], 7.72)  # 4.2 + 3.4 + the 0.12 s tail

    def test_document_keeps_the_hyperframes_shape(self) -> None:
        sb, am = write(self.tmp)
        out = self.tmp / "g.json"
        captions.main(["--audio-meta", str(am), "--storyboard", str(sb), "--out", str(out)])
        doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual({k: doc[k] for k in ("total_duration_s", "width", "height")},
                         {"total_duration_s": 10.2, "width": 1920, "height": 1080})
        self.assertEqual(doc["groups"][0]["words"][0], {"id": "caption-word-0-0", "text": "Rivers", "start": 0.5, "end": 0.8})

    def test_max_words_lowers_the_cap(self) -> None:
        self.assertTrue(all(len(g["words"]) <= 1 for g in self.groups("--max-words", "1")))

    def test_voiced_frame_without_duration_is_refused(self) -> None:
        sb, am = write(self.tmp, STORYBOARD.replace("- duration: 4.2s\n", ""))
        self.assertEqual(captions.main(["--audio-meta", str(am), "--storyboard", str(sb), "--out", str(self.tmp / "g.json")]), 1)
        self.assertFalse((self.tmp / "g.json").exists())

    def test_voiced_frame_missing_from_the_storyboard_is_refused(self) -> None:
        sb, am = write(self.tmp, STORYBOARD.split("## Frame 2")[0])
        self.assertEqual(captions.main(["--audio-meta", str(am), "--storyboard", str(sb), "--out", str(self.tmp / "g.json")]), 1)

    def test_end_to_end_timeline_uses_lead_and_hold(self) -> None:
        _, am = write(self.tmp)
        out = self.tmp / "g.json"
        self.assertEqual(captions.main(["--audio-meta", str(am), "--lead", "1", "--hold", "0.5", "--out", str(out)]), 0)
        doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(doc["groups"][0]["start"], 1.5)
        self.assertEqual(doc["groups"][2]["start"], 5.9)  # 1 + 4.2 + 0.5 + 0.2
        self.assertEqual(doc["total_duration_s"], 12.2)
        self.assertNotIn("width", doc)

    def test_film_clock_words_with_scenes_and_into_scenes(self) -> None:
        words = self.tmp / "words.json"
        words.write_text(json.dumps([{"text": "Hello", "start": 0.2, "end": 0.5}, {"text": "there", "start": 0.55, "end": 0.9},
                                     {"text": "again", "start": 2.1, "end": 2.5}]), encoding="utf-8")
        scenes = self.tmp / "scenes.json"
        scenes.write_text(json.dumps({"fps": 30, "total": 4.0, "scenes": [{"id": "a", "start": 0, "dur": 2},
                                                                          {"id": "b", "start": 2, "dur": 2}]}), encoding="utf-8")
        self.assertEqual(captions.main(["--words", str(words), "--scenes", str(scenes), "--into-scenes", str(scenes)]), 0)
        doc = json.loads(scenes.read_text(encoding="utf-8"))
        self.assertEqual(doc["captions"], [{"text": "Hello there", "start": 0.2, "end": 1.02},
                                           {"text": "again", "start": 2.1, "end": 2.62}])
        self.assertEqual(doc["fps"], 30)

    def test_srt_and_vtt(self) -> None:
        sb, am = write(self.tmp)
        srt, vtt = self.tmp / "c.srt", self.tmp / "c.vtt"
        captions.main(["--audio-meta", str(am), "--storyboard", str(sb), "--srt", str(srt), "--vtt", str(vtt)])
        self.assertTrue(srt.read_text(encoding="utf-8").startswith("1\n00:00:00,500 --> 00:00:01,720\nRivers move slowly,\n"))
        self.assertTrue(vtt.read_text(encoding="utf-8").startswith("WEBVTT\n\n00:00:00.500 --> 00:00:01.720\n"))

    def test_storyboard_canvas(self) -> None:
        self.assertEqual(captions.storyboard_canvas("format: portrait\n"), (1080, 1920))
        self.assertEqual(captions.storyboard_canvas("format: 1080 × 1350\n"), (1080, 1350))
        self.assertEqual(captions.storyboard_canvas("# no format\n"), (1920, 1080))

    @unittest.skipUnless(shutil.which("node") and (SCRIPTS / "captions.mjs").exists(), "needs node and the vendored script")
    def test_same_groups_as_the_hyperframes_builder(self) -> None:
        sb, am = write(self.tmp)
        js_out = self.tmp / "js.json"
        subprocess.run(["node", str(SCRIPTS / "captions.mjs"), "build", "--storyboard", str(sb), "--audio-meta", str(am),
                        "--hyperframes", str(self.tmp), "--out", str(js_out)], check=True, capture_output=True)
        py_out = self.tmp / "py.json"
        captions.main(["--audio-meta", str(am), "--storyboard", str(sb), "--out", str(py_out)])
        self.assertEqual(json.loads(py_out.read_text(encoding="utf-8")), json.loads(js_out.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
