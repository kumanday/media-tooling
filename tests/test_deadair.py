from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from media_tooling import deadair

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def still(path: Path, box: tuple[int, int, int, int] | None, size: tuple[int, int] = (640, 360)) -> None:
    im = Image.new("RGB", size, (16, 14, 12))
    if box:
        ImageDraw.Draw(im).rectangle(box, fill=(240, 240, 236))
    im.save(path)


class RuleTests(unittest.TestCase):
    def test_a_stretch_is_frozen_until_a_sample_leaves_its_first_picture(self) -> None:
        a = np.zeros(1000, dtype=np.int16)
        b = a.copy()
        b[:20] = 255   # 2% of the picture changed
        samples = np.stack([a] * 9 + [b] * 3 + [a] * 2)
        self.assertEqual(deadair.sample_freezes(samples, 0.5, 0.002, 3.0), [(0.0, 4.0)])
        self.assertEqual(deadair.sample_freezes(samples, 0.5, 0.002, 5.0), [])

    def test_a_small_change_stays_frozen(self) -> None:
        a = np.zeros(10000, dtype=np.int16)
        b = a.copy()
        b[:10] = 255   # 0.1% of the picture: a counter's digits
        samples = np.stack([a, b] * 6)
        self.assertEqual(deadair.sample_freezes(samples, 0.5, 0.002, 3.0), [(0.0, 5.5)])

    def test_skipped_seconds_cut_a_stretch(self) -> None:
        self.assertEqual(deadair.cut_spans([(1.0, 12.0)], [(4.5, 7.0)], 3.0), [(1.0, 4.5), (7.0, 12.0)])
        self.assertEqual(deadair.cut_spans([(1.0, 12.0)], [(2.0, 10.0)], 3.0), [])
        self.assertEqual(deadair.cut_spans([(1.0, 5.0)], [(8.0, 9.0)], 3.0), [(1.0, 5.0)])


class StillsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def stills(self, boxes: list[tuple[int, int, int, int] | None]) -> Path:
        d = self.tmp / "stills"
        d.mkdir()
        for i, box in enumerate(boxes):
            still(d / f"s{i:03d}.png", box)
        return d

    def test_folder_of_stills(self) -> None:
        big = (40, 40, 400, 300)
        d = self.stills([None] * 8 + [big] * 2 + [None] * 2)
        out = self.tmp / "r.json"
        code = deadair.main([str(d), "--step", "0.5", "--out", str(out)])
        rep = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, 1)
        self.assertEqual([(f["start_s"], f["end_s"]) for f in rep["freezes"]], [(0.0, 3.5)])
        self.assertEqual(len(rep["intervals"]), 11)
        self.assertGreater(rep["intervals"][7]["change_pct"], 10)
        self.assertEqual(rep["intervals"][0]["change_pct"], 0.0)

    def test_change_inside_an_excluded_box_does_not_count(self) -> None:
        d = self.stills([None, (100, 100, 300, 200)] * 5)
        self.assertEqual(deadair.main([str(d), "--step", "0.5", "--json"]), 0)
        self.assertEqual(deadair.main([str(d), "--step", "0.5", "--exclude", "90,90,220,120", "--json"]), 1)

    def test_crop_top_drops_a_caption_band(self) -> None:
        d = self.stills([None, (0, 320, 640, 359)] * 5)   # only the bottom band changes
        self.assertEqual(deadair.main([str(d), "--step", "0.5", "--json"]), 0)
        self.assertEqual(deadair.main([str(d), "--step", "0.5", "--crop-top", "300", "--json"]), 1)

    def test_stills_need_a_step(self) -> None:
        self.assertEqual(deadair.main([str(self.stills([None, None]))]), 2)


@unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg")
class ClipTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def clip(self, x_expr: str, size: str = "16:16") -> Path:
        out = self.tmp / "clip.mp4"
        w, h = size.split(":")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=0x100e0c:s=640x360:r=30:d=9",
                        "-f", "lavfi", "-i", f"color=c=white:s={w}x{h}:r=30:d=9", "-filter_complex",
                        f"[0][1]overlay=x='{x_expr}':y=120", "-pix_fmt", "yuv420p", str(out)], check=True)
        return out

    def test_a_clip_that_stops_moving(self) -> None:
        # a large box moves for 2 s, rests for 5 s, then moves again
        clip = self.clip("if(lt(t,2),t*100,if(lt(t,7),200,200+(t-7)*100))", "200:160")
        out = self.tmp / "r.json"
        self.assertEqual(deadair.main([str(clip), "--out", str(out)]), 1)
        rep = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(len(rep["freezes"]), 1)
        f = rep["freezes"][0]
        self.assertAlmostEqual(f["start_s"], 2.0, delta=0.2)
        self.assertAlmostEqual(f["end_s"], 7.0, delta=0.2)
        self.assertLess(f["max_change_pct"], 0.2)
        self.assertEqual(deadair.main([str(clip), "--skip", "3-6"]), 0)

    def test_a_small_mover_is_still_dead_air(self) -> None:
        clip = self.clip("mod(t*40,600)", "6:6")   # a dot crossing the picture the whole time
        out = self.tmp / "r.json"
        self.assertEqual(deadair.main([str(clip), "--out", str(out)]), 1)
        rep = json.loads(out.read_text(encoding="utf-8"))
        self.assertGreater(rep["frozen_s"], 8.0)

    def test_a_missing_input_is_an_error(self) -> None:
        self.assertEqual(deadair.main([str(self.tmp / "nope.mp4")]), 2)


if __name__ == "__main__":
    unittest.main()
