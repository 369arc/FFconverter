"""Integration tests that run real FFmpeg conversions.

Run with: python3 -m unittest discover -s tests -v
Skipped automatically when ffmpeg or ffprobe is not installed. No X display is
required because no Tk root is created.
"""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ffc


FFMPEG_READY = ffc.ffmpeg_available() and shutil.which("ffprobe") is not None


class Var:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


@unittest.skipUnless(FFMPEG_READY, "FFmpeg and ffprobe are required")
class FfmpegIntegrationTests(unittest.TestCase):
    def make_app(self):
        app = object.__new__(ffc.FFConverterApp)
        app.audio_format = Var("FLAC")
        app.audio_quality = Var("44100 HZ")
        app.audio_dithering = Var(False)
        app.audio_limiter = Var(False)
        app.mp3_mode = Var("CBR")

        app.image_format = Var("JPG")
        app.image_size = Var("ORIGINAL (COPY)")
        app.custom_image_dims = None
        app.image_keep_aspect_ratio = Var(True)
        app.image_visual_filter = Var("ORIGINAL (NO FILTER)")
        app.image_compress = Var(False)

        app.cancel_requested = False
        app.active_conversion_process = None
        app._post = mock.Mock(side_effect=lambda callback: callback())
        app._set_progress = mock.Mock()
        return app

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

        self.wav = self.tmp / "tone.wav"
        self.png = self.tmp / "red.png"
        self._generate(
            [
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=0.5",
                "-c:a",
                "pcm_s16le",
                str(self.wav),
            ]
        )
        self._generate(
            [
                "-f",
                "lavfi",
                "-i",
                "color=c=red:s=32x32",
                "-frames:v",
                "1",
                str(self.png),
            ]
        )

    def _generate(self, args):
        result = subprocess.run(
            [ffc.FFMPEG_PATH, "-y", *args],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def build_job(self, app, input_path, mode):
        cmd = [ffc.FFMPEG_PATH, "-i", str(input_path), "-y"]
        if mode == "Audio":
            output_format = app._build_audio_args(cmd)
        elif mode == "Image":
            output_format = app._build_image_args(cmd)
        else:
            raise ValueError(f"Unknown mode: {mode}")

        output_file = ffc.unique_output_path(
            self.tmp / "out", input_path.stem, output_format
        )
        output_file.parent.mkdir(parents=True, exist_ok=True)
        cmd.append(str(output_file))
        # Same placement as the real job builder in _start_conversion.
        cmd[-1:-1] = ["-progress", "pipe:1", "-nostats"]
        return {
            "cmd": cmd,
            "input_path": str(input_path),
            "output_file": output_file,
            "output_format": output_format,
        }

    def probe(self, path):
        result = subprocess.run(
            [
                ffc.FFPROBE_PATH,
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_name,width,height",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def assert_output_file(self, job):
        output = job["output_file"]
        self.assertTrue(output.is_file(), f"missing output: {output}")
        self.assertGreater(output.stat().st_size, 0)

    def assert_audio_duration(self, info):
        duration = float(info["format"]["duration"])
        self.assertAlmostEqual(duration, 0.5, delta=0.15)

    def test_wav_to_flac(self):
        app = self.make_app()
        app.audio_format = Var("FLAC")
        job = self.build_job(app, self.wav, "Audio")
        self.assertEqual(job["output_format"], "flac")
        self.assertIn("flac", job["cmd"])
        self.assertIn("-progress", job["cmd"])

        return_code, error_text = app._run_ffmpeg(job, 0, 1, 0.5, "Audio")

        self.assertEqual(return_code, 0, error_text)
        self.assert_output_file(job)
        info = self.probe(job["output_file"])
        self.assertEqual(info["streams"][0]["codec_name"], "flac")
        self.assert_audio_duration(info)
        self.assertTrue(app._set_progress.called)
        for call in app._set_progress.call_args_list:
            mode, value = call.args
            self.assertEqual(mode, "Audio")
            self.assertGreaterEqual(value, 0.0)
            self.assertLessEqual(value, 1.0)

    def test_wav_to_m4a_aac(self):
        app = self.make_app()
        app.audio_format = Var("M4A")
        app.audio_quality = Var("128K")
        job = self.build_job(app, self.wav, "Audio")
        self.assertEqual(job["output_format"], "m4a")
        self.assertIn("aac", job["cmd"])

        return_code, error_text = app._run_ffmpeg(job, 0, 1, 0.5, "Audio")

        self.assertEqual(return_code, 0, error_text)
        self.assert_output_file(job)
        info = self.probe(job["output_file"])
        self.assertEqual(info["streams"][0]["codec_name"], "aac")
        self.assert_audio_duration(info)

    def test_png_to_jpg(self):
        app = self.make_app()
        app.image_format = Var("JPG")
        job = self.build_job(app, self.png, "Image")
        self.assertEqual(job["output_format"], "jpg")
        self.assertIn("-frames:v", job["cmd"])

        return_code, error_text = app._run_ffmpeg(job, 0, 1, None, "Image")

        self.assertEqual(return_code, 0, error_text)
        self.assert_output_file(job)
        info = self.probe(job["output_file"])
        stream = info["streams"][0]
        self.assertEqual(stream["codec_name"], "mjpeg")
        self.assertEqual((stream["width"], stream["height"]), (32, 32))


if __name__ == "__main__":
    unittest.main()
