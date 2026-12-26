"""Scene timing and frame preservation, independent of external provider credentials."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from app.services.scenes import build_scenes, parse_queries, scene_render_args


class SceneTests(unittest.TestCase):
    def test_scene_timing_covers_audio_without_gaps(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sub.srt"
            path.write_text(
                "1\n00:00:00,500 --> 00:00:02,300\nEscadas escuras.\n\n"
                "2\n00:00:02,400 --> 00:00:03,400\nUma porta secreta.\n\n"
                "3\n00:00:05,200 --> 00:00:06,200\nUm trinco enferrujado.",
                encoding="utf-8",
            )
            scenes = build_scenes(path, 9.02, max_clip_duration=3)
            self.assertEqual(scenes[0].start_frame, 0)
            self.assertEqual(scenes[-1].end_frame, 271)
            self.assertEqual(scenes[1].start_frame, 72)
            self.assertIn("trinco", scenes[-1].text)
            self.assertTrue(all(left.end_frame == right.start_frame for left, right in zip(scenes, scenes[1:])))
            self.assertTrue(all(0 < scene.frames <= 90 for scene in scenes))

    def test_missing_timing_is_not_silently_random(self):
        self.assertEqual(build_scenes("", 5), [])

    def test_ordered_query_validation(self):
        self.assertEqual(parse_queries('Answer: [["basement steps"],["door latch"]]', 2),
                         [["basement steps"], ["door latch"]])
        with self.assertRaises(ValueError):
            parse_queries('[["door"]]', 2)
        with self.assertRaises(ValueError):
            parse_queries('["door","stairs"]', 2)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required")
    def test_ffmpeg_keeps_landscape_foreground_and_fills_portrait(self):
        with tempfile.TemporaryDirectory() as directory:
            source, result = [str(Path(directory) / name) for name in ("input.mp4", "result.mp4")]
            # Short green source with a distinct red stripe at the far left.
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "color=c=green:s=320x180:r=30:d=0.5",
                            "-vf", "drawbox=x=0:y=0:w=64:h=180:color=red:t=fill",
                            "-c:v", "libx264", source], check=True)
            subprocess.run(["ffmpeg", *scene_render_args(source, result, 180, 320, 37, 30)],
                           check=True)
            metadata = json.loads(subprocess.check_output(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", result]
            ))["streams"][0]
            self.assertEqual((metadata["width"], metadata["height"]), (180, 320))
            self.assertEqual(int(metadata["nb_frames"]), 37)
            pixels = subprocess.check_output(["ffmpeg", "-loglevel", "error", "-i", result,
                                              "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
            def pixel(x, y):
                pos = (y * 180 + x) * 3
                return pixels[pos:pos+3]
            self.assertGreater(pixel(5,160)[0], 100)  # complete left red edge visible
            self.assertGreater(pixel(170,160)[1], 50)  # original right edge visible
            self.assertGreater(sum(pixel(90,20)), 30)  # no black filler above


if __name__ == "__main__":
    unittest.main()
