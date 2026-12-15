"""Unit tests for the non-GUI parts of FFConverter.

Run with: python3 -m unittest discover -s tests -v
No X display is required because no Tk root is created.
"""

import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

import ffc


class Var:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


class BaseAppTest(unittest.TestCase):
    def make_app(self):
        app = object.__new__(ffc.FFConverterApp)
        app.video_format = Var("MP4")
        app.video_quality_mode = Var("ORIGINAL (COPY)")
        app.video_quality_value = Var("1080P (5M)")
        app.video_remove_audio = Var(False)
        app.video_remove_video = Var(False)
        app.video_deinterlace = Var(False)
        app.video_frame_rate = Var("ORIGINAL (COPY)")
        app.video_keep_aspect_ratio = Var(True)

        app.audio_format = Var("MP3")
        app.audio_quality = Var("192K")
        app.audio_dithering = Var(False)
        app.audio_limiter = Var(False)
        app.mp3_mode = Var("CBR")

        app.image_format = Var("JPG")
        app.image_size = Var("ORIGINAL (COPY)")
        app.custom_image_dims = None
        app.image_keep_aspect_ratio = Var(True)
        app.image_visual_filter = Var("ORIGINAL (NO FILTER)")
        app.image_compress = Var(False)
        return app


class HelperTests(unittest.TestCase):
    def test_unique_output_path_avoids_collisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            reserved = set()
            first = ffc.unique_output_path(directory, "clip", "MP4", reserved)
            second = ffc.unique_output_path(directory, "clip", "mp4", reserved)
            self.assertEqual(first.name, "clip_converted.mp4")
            self.assertEqual(second.name, "clip_converted_1.mp4")
            self.assertNotEqual(first, second)

    def test_unique_output_path_skips_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "clip_converted.mp4").write_text("x")
            path = ffc.unique_output_path(directory, "clip", "mp4")
            self.assertEqual(path.name, "clip_converted_1.mp4")

    def test_parse_progress(self):
        self.assertAlmostEqual(
            ffc.parse_ffmpeg_progress("out_time_us=1500000")["seconds"], 1.5
        )
        self.assertEqual(
            ffc.parse_ffmpeg_progress("progress=end")["progress"], "end"
        )
        self.assertEqual(ffc.parse_ffmpeg_progress("not a key/value line"), {})

    def test_tab_for_path(self):
        self.assertEqual(ffc.tab_for_path("movie.MTS"), "Video")
        self.assertEqual(ffc.tab_for_path("song.flac"), "Audio")
        self.assertEqual(ffc.tab_for_path("photo.PNG"), "Image")
        self.assertIsNone(ffc.tab_for_path("notes.txt"))


class VideoArgsTests(BaseAppTest):
    def test_copy_mode(self):
        app = self.make_app()
        cmd = []
        self.assertEqual(app._build_video_args(cmd), "mp4")
        self.assertIn("copy", cmd)
        self.assertIn("-movflags", cmd)

    def test_copy_mode_rejects_filters(self):
        app = self.make_app()
        app.video_deinterlace = Var(True)
        with self.assertRaises(ValueError):
            app._build_video_args([])

    def test_bitrate_preset_scales_to_resolution(self):
        app = self.make_app()
        app.video_quality_mode = Var("BITRATE (CBR/VBR AVG)")
        app.video_quality_value = Var("1080P (5M)")
        cmd = []
        app._build_video_args(cmd)
        self.assertIn(f"scale=-2:1080:flags={ffc.SCALE_FLAGS}", cmd)
        self.assertIn("5M", cmd)
        self.assertIn("aac", cmd)

    def test_crf_for_x264(self):
        app = self.make_app()
        app.video_quality_mode = Var("CRF (CONSTANT QUALITY)")
        app.video_quality_value = Var("23 (GOOD - DEFAULT)")
        cmd = []
        app._build_video_args(cmd)
        self.assertIn("-crf", cmd)
        self.assertIn("23", cmd)
        self.assertIn("-preset", cmd)

    def test_crf_is_not_passed_to_mpeg1(self):
        app = self.make_app()
        app.video_format = Var("MPG")
        app.video_quality_mode = Var("CRF (CONSTANT QUALITY)")
        app.video_quality_value = Var("23 (GOOD - DEFAULT)")
        cmd = []
        app._build_video_args(cmd)
        self.assertNotIn("-crf", cmd)
        self.assertIn("-q:v", cmd)

    def test_remove_video_extracts_wav(self):
        app = self.make_app()
        app.video_remove_video = Var(True)
        cmd = []
        self.assertEqual(app._build_video_args(cmd), "wav")
        self.assertIn("pcm_s16le", cmd)
        self.assertNotIn("copy", cmd)


class AudioArgsTests(BaseAppTest):
    def test_wav_with_filter_uses_pcm_not_aac(self):
        app = self.make_app()
        app.audio_format = Var("WAV")
        app.audio_quality = Var("48000 HZ")
        app.audio_limiter = Var(True)
        cmd = []
        self.assertEqual(app._build_audio_args(cmd), "wav")
        self.assertIn("pcm_s16le", cmd)
        self.assertNotIn("aac", cmd)
        self.assertIn("-ar", cmd)

    def test_alac_uses_m4a_container(self):
        app = self.make_app()
        app.audio_format = Var("ALAC")
        app.audio_quality = Var("44100 HZ")
        cmd = []
        self.assertEqual(app._build_audio_args(cmd), "m4a")
        self.assertIn("alac", cmd)

    def test_amr_forces_8khz_mono(self):
        app = self.make_app()
        app.audio_format = Var("AMR")
        app.audio_quality = Var("12.2K")
        cmd = []
        app._build_audio_args(cmd)
        self.assertIn("8000", cmd)
        self.assertIn("-ac", cmd)

    def test_mp3_vbr(self):
        app = self.make_app()
        app.mp3_mode = Var("VBR")
        app.audio_quality = Var("V2 (HIGH QUALITY)")
        cmd = []
        app._build_audio_args(cmd)
        self.assertIn("-q:a", cmd)
        self.assertIn("2", cmd)

    def test_ogg_cli_does_not_offer_broken_320k(self):
        self.assertNotIn("320K", ffc.AUDIO_SETTINGS["OGG"]["options"])


class ImageArgsTests(BaseAppTest):
    def test_jpeg_compress_is_applied(self):
        app = self.make_app()
        app.image_compress = Var(True)
        cmd = []
        self.assertEqual(app._build_image_args(cmd), "jpg")
        self.assertIn("-q:v", cmd)

    def test_resize_keeps_ratio_with_even_dimensions(self):
        app = self.make_app()
        app.image_size = Var("1280X720 (HD)")
        cmd = []
        app._build_image_args(cmd)
        self.assertIn(f"scale=1280:-2:flags={ffc.SCALE_FLAGS}", cmd)

    def test_ico_is_limited_to_256(self):
        app = self.make_app()
        app.image_format = Var("ICO")
        cmd = []
        app._build_image_args(cmd)
        self.assertIn(
            f"scale=256:256:force_original_aspect_ratio=decrease:flags={ffc.SCALE_FLAGS}",
            cmd,
        )

    def test_all_scaling_uses_lanczos_flags(self):
        app = self.make_app()
        app.image_size = Var("1920X1080 (FULL HD)")
        cmd = []
        app._build_image_args(cmd)
        scale_filters = [part for part in cmd if part.startswith("scale=")]
        self.assertTrue(scale_filters)
        for scale in scale_filters:
            self.assertIn(f"flags={ffc.SCALE_FLAGS}", scale)

    def test_animated_png_gets_single_frame(self):
        app = self.make_app()
        cmd = []
        app._build_image_args(cmd)
        self.assertIn("-frames:v", cmd)


class ValidationTests(BaseAppTest):
    def test_mts_is_valid_video_input(self):
        app = self.make_app()
        valid, rejected = app._validate_files(["/tmp/camera.MTS"], "Video")
        self.assertEqual(valid, ["/tmp/camera.MTS"])
        self.assertEqual(rejected, [])

    def test_psd_is_valid_image_input(self):
        app = self.make_app()
        valid, rejected = app._validate_files(["/tmp/scan.psd"], "Image")
        self.assertEqual(valid, ["/tmp/scan.psd"])
        self.assertEqual(rejected, [])

    def test_unknown_extension_is_rejected(self):
        app = self.make_app()
        valid, rejected = app._validate_files(["/tmp/notes.txt"], "Video")
        self.assertEqual(valid, [])
        self.assertEqual(rejected, ["/tmp/notes.txt"])


class FrozenPathTests(unittest.TestCase):
    def setUp(self):
        self.exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.current_dir = self.root / "app" / "current"
        self.current_dir.mkdir(parents=True)
        self.exe_dir = self.root / "portable"
        self.exe_dir.mkdir()
        self.meipass = self.root / "internal"
        self.meipass.mkdir()
        self.executable = self.exe_dir / "FFConverter.exe"

    def _patched_paths(self, meipass, frozen=False):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(
            mock.patch.object(ffc, "CURRENT_DIR", self.current_dir, create=True)
        )
        stack.enter_context(
            mock.patch.object(
                sys, "executable", str(self.executable), create=True
            )
        )
        stack.enter_context(
            mock.patch.object(sys, "_MEIPASS", meipass, create=True)
        )
        stack.enter_context(
            mock.patch.object(sys, "frozen", frozen, create=True)
        )
        stack.enter_context(mock.patch.object(ffc.shutil, "which", return_value=None))
        env = dict(os.environ)
        env.pop("APPDIR", None)
        stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
        return stack

    def _touch_ffmpeg(self, directory):
        path = directory / self.exe_name
        path.write_text("x")
        return str(path)

    def test_executable_dir_found_when_meipass_is_empty(self):
        expected = self._touch_ffmpeg(self.exe_dir)
        with self._patched_paths(str(self.meipass)):
            self.assertEqual(ffc._get_ffmpeg_path(), expected)

    def test_meipass_found(self):
        expected = self._touch_ffmpeg(self.meipass)
        with self._patched_paths(str(self.meipass)):
            self.assertEqual(ffc._get_ffmpeg_path(), expected)

    def test_meipass_wins_over_executable_dir(self):
        self._touch_ffmpeg(self.exe_dir)
        expected = self._touch_ffmpeg(self.meipass)
        with self._patched_paths(str(self.meipass)):
            self.assertEqual(ffc._get_ffmpeg_path(), expected)

    def test_executable_dir_ignored_when_not_frozen(self):
        self._touch_ffmpeg(self.exe_dir)
        with self._patched_paths(None, frozen=False):
            self.assertEqual(ffc._get_ffmpeg_path(), self.exe_name)

    def test_executable_dir_found_when_frozen_without_meipass(self):
        expected = self._touch_ffmpeg(self.exe_dir)
        with self._patched_paths(None, frozen=True):
            self.assertEqual(ffc._get_ffmpeg_path(), expected)


class CancelTests(unittest.TestCase):
    def make_app(self):
        app = object.__new__(ffc.FFConverterApp)
        app.conversion_running = True
        app.cancel_requested = False
        app.conversion_mode = "Video"
        app.active_conversion_process = None
        app.output_dir = Var("/tmp/out")

        app._post = mock.Mock(side_effect=lambda callback: callback())
        app._set_status = mock.Mock()
        app._set_progress = mock.Mock()
        app._set_convert_button = mock.Mock()
        app._conversion_finished = mock.Mock()
        return app

    def make_job(self, name):
        return {
            "input_path": f"/tmp/{name}",
            "output_file": mock.MagicMock(),
            "cmd": ["ffmpeg", "-i", f"/tmp/{name}", "/tmp/out.mp4"],
        }

    def test_cancel_during_duration_probe_skips_ffmpeg(self):
        app = self.make_app()
        job = self.make_job("clip.mp4")

        def probe(path):
            app.cancel_requested = True
            return 10.0

        app._get_file_duration = mock.Mock(side_effect=probe)
        app._run_ffmpeg = mock.Mock(return_value=(0, ""))

        app._conversion_worker("Video", [job])

        app._get_file_duration.assert_called_once_with("/tmp/clip.mp4")
        app._run_ffmpeg.assert_not_called()
        app._set_status.assert_not_called()
        app._conversion_finished.assert_called_once_with("Video", 1, 0, [])

    def test_cancel_before_first_job_skips_probe_and_ffmpeg(self):
        app = self.make_app()
        app.cancel_requested = True
        app._get_file_duration = mock.Mock()
        app._run_ffmpeg = mock.Mock()

        app._conversion_worker("Video", [self.make_job("clip.mp4")])

        app._get_file_duration.assert_not_called()
        app._run_ffmpeg.assert_not_called()
        app._conversion_finished.assert_called_once_with("Video", 1, 0, [])

    def test_without_cancel_runs_ffmpeg_and_completes(self):
        app = self.make_app()
        app._get_file_duration = mock.Mock(return_value=10.0)
        app._run_ffmpeg = mock.Mock(return_value=(0, ""))

        app._conversion_worker("Video", [self.make_job("clip.mp4")])

        app._run_ffmpeg.assert_called_once()
        app._conversion_finished.assert_called_once_with("Video", 1, 1, [])
        app._set_progress.assert_called_with("Video", 1.0)
        statuses = [call.args[1] for call in app._set_status.call_args_list]
        self.assertTrue(any("Converting 1/1" in status for status in statuses))
        self.assertTrue(any("Completed 1/1" in status for status in statuses))

    def test_cancel_after_failed_ffmpeg_breaks_loop(self):
        app = self.make_app()
        first = self.make_job("first.mp4")
        second = self.make_job("second.mp4")
        app._get_file_duration = mock.Mock(return_value=10.0)

        def run_ffmpeg(job, index, total, duration, mode):
            app.cancel_requested = True
            return 1, "boom"

        app._run_ffmpeg = mock.Mock(side_effect=run_ffmpeg)

        app._conversion_worker("Video", [first, second])

        self.assertEqual(app._run_ffmpeg.call_count, 1)
        app._conversion_finished.assert_called_once_with("Video", 2, 0, [])


class DialogHelperTests(unittest.TestCase):
    def make_app(self):
        return object.__new__(ffc.FFConverterApp)

    def _patch_darwin(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(ffc.os, "name", "posix"))
        stack.enter_context(
            mock.patch.object(
                ffc.os,
                "uname",
                return_value=mock.Mock(sysname="Darwin"),
                create=True,
            )
        )
        return stack

    def _mock_run(self, stdout="", returncode=0):
        runner = mock.Mock(
            return_value=mock.Mock(stdout=stdout, returncode=returncode)
        )
        patcher = mock.patch.object(ffc.subprocess, "run", runner)
        patcher.start()
        self.addCleanup(patcher.stop)
        return runner

    def _script(self, runner):
        cmd = runner.call_args.args[0]
        self.assertEqual(cmd[:2], ["osascript", "-e"])
        return cmd[2]

    def test_applescript_escape_handles_backslash_before_quote(self):
        self.assertEqual(
            ffc._applescript_escape('a\\b "c"'),
            'a\\\\b \\"c\\"',
        )

    def test_file_dialog_returns_multiple_paths(self):
        app = self.make_app()
        with self._patch_darwin():
            runner = self._mock_run("/tmp/clip one.mp4\n/tmp/clip two.mkv\n")
            result = app._native_file_dialog("Open Files", "/tmp")
        self.assertEqual(result, ["/tmp/clip one.mp4", "/tmp/clip two.mkv"])
        runner.assert_called_once()

    def test_file_dialog_keeps_comma_space_in_path(self):
        app = self.make_app()
        with self._patch_darwin():
            runner = self._mock_run("/tmp/clip, part 2.mp4\n/tmp/other.mp4\n")
            result = app._native_file_dialog("Open Files", "/tmp")
        self.assertEqual(result, ["/tmp/clip, part 2.mp4", "/tmp/other.mp4"])
        self.assertEqual(runner.call_count, 1)

    def test_file_dialog_keeps_unicode_line_separator_in_path(self):
        app = self.make_app()
        with self._patch_darwin():
            runner = self._mock_run("/tmp/a\u2028b.mp4\n/tmp/c.mp4\n")
            result = app._native_file_dialog("Open Files", "/tmp")
        self.assertEqual(result, ["/tmp/a\u2028b.mp4", "/tmp/c.mp4"])
        runner.assert_called_once()

    def test_file_dialog_escapes_title_and_initial_dir(self):
        app = self.make_app()
        title = 'Open "video" \\ files'
        initial_dir = '/tmp/My "Clips" \\ 2026'
        with self._patch_darwin():
            runner = self._mock_run("/tmp/a.mp4\n")
            result = app._native_file_dialog(title, initial_dir)
        self.assertEqual(result, ["/tmp/a.mp4"])
        script = self._script(runner)
        self.assertIn('prompt "Open \\"video\\" \\\\ files"', script)
        self.assertIn('POSIX file "/tmp/My \\"Clips\\" \\\\ 2026"', script)
        self.assertNotIn('prompt "Open "video"', script)
        self.assertNotIn('POSIX file "/tmp/My "Clips"', script)
        self.assertIn(
            "set AppleScript's text item delimiters to linefeed", script
        )

    def test_file_dialog_cancel_returns_none(self):
        app = self.make_app()
        with self._patch_darwin():
            self._mock_run("", returncode=1)
            result = app._native_file_dialog("Open Files", "/tmp")
        self.assertIsNone(result)

    def test_directory_dialog_returns_path_and_escapes_labels(self):
        app = self.make_app()
        title = 'Pick "folder" \\ here'
        initial_dir = '/tmp/My "Clips" \\ 2026'
        with self._patch_darwin():
            runner = self._mock_run("/tmp/My Clips\n")
            result = app._native_directory_dialog(title, initial_dir)
        self.assertEqual(result, "/tmp/My Clips")
        script = self._script(runner)
        self.assertIn('prompt "Pick \\"folder\\" \\\\ here"', script)
        self.assertIn('POSIX file "/tmp/My \\"Clips\\" \\\\ 2026"', script)
        self.assertNotIn('prompt "Pick "folder"', script)
        self.assertNotIn('POSIX file "/tmp/My "Clips"', script)

    def test_directory_dialog_cancel_returns_none(self):
        app = self.make_app()
        with self._patch_darwin():
            self._mock_run("", returncode=1)
            result = app._native_directory_dialog("Pick folder", "/tmp")
        self.assertIsNone(result)


class FakeFfmpegProcess:
    def __init__(
        self,
        stdout_lines,
        stderr_lines,
        returncode=0,
        poll_result=None,
    ):
        self.stdout = list(stdout_lines)
        self.stderr = list(stderr_lines)
        self.returncode = returncode
        self._poll_result = poll_result
        self.terminated = False
        self.killed = False

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return self._poll_result

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


class RunFfmpegTests(unittest.TestCase):
    def make_app(self):
        app = object.__new__(ffc.FFConverterApp)
        app.cancel_requested = False
        app.active_conversion_process = None
        app._post = mock.Mock(side_effect=lambda callback: callback())
        app._set_progress = mock.Mock()
        return app

    def make_job(self):
        return {"cmd": ["ffmpeg", "-i", "/tmp/clip.mp4", "/tmp/out.mp4"]}

    def test_error_text_comes_from_stderr_not_progress(self):
        app = self.make_app()
        process = FakeFfmpegProcess(
            stdout_lines=[
                "frame=1\n",
                "out_time_us=5000000\n",
                "speed=1.5x\n",
                "progress=continue\n",
            ],
            stderr_lines=[
                "ffmpeg version 6.0\n",
                "[in#0] Error opening input: Invalid data found\n",
                "Conversion failed!\n",
            ],
            returncode=1,
        )
        with mock.patch.object(
            ffc.subprocess, "Popen", return_value=process
        ) as popen:
            return_code, error_text = app._run_ffmpeg(
                self.make_job(), 0, 1, 10.0, "Video"
            )

        self.assertEqual(return_code, 1)
        self.assertIn("Error opening input", error_text)
        self.assertIn("Conversion failed!", error_text)
        for token in ("out_time_us=", "speed=", "progress="):
            self.assertNotIn(token, error_text)
        kwargs = popen.call_args.kwargs
        self.assertEqual(kwargs["stdout"], ffc.subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], ffc.subprocess.PIPE)
        self.assertIsNone(app.active_conversion_process)

    def test_stdout_progress_updates_progress(self):
        app = self.make_app()
        process = FakeFfmpegProcess(
            stdout_lines=[
                "out_time_us=5000000\n",
                "progress=end\n",
            ],
            stderr_lines=[],
            returncode=0,
        )
        with mock.patch.object(ffc.subprocess, "Popen", return_value=process):
            return_code, error_text = app._run_ffmpeg(
                self.make_job(), 0, 1, 10.0, "Video"
            )

        self.assertEqual(return_code, 0)
        self.assertEqual(error_text, "")
        self.assertEqual(app._set_progress.call_count, 1)
        mode, progress = app._set_progress.call_args.args
        self.assertEqual(mode, "Video")
        self.assertAlmostEqual(progress, 0.5)

    def test_stderr_tail_keeps_last_50_lines(self):
        app = self.make_app()
        stderr_lines = [f"err-{index:03d}\n" for index in range(1, 61)]
        process = FakeFfmpegProcess(
            stdout_lines=[],
            stderr_lines=stderr_lines,
            returncode=1,
        )
        with mock.patch.object(ffc.subprocess, "Popen", return_value=process):
            _, error_text = app._run_ffmpeg(
                self.make_job(), 0, 1, 10.0, "Video"
            )

        lines = error_text.splitlines()
        self.assertEqual(len(lines), 50)
        self.assertEqual(lines[0], "err-011")
        self.assertEqual(lines[-1], "err-060")
        self.assertNotIn("err-010", lines)

    def test_empty_stderr_falls_back_to_non_progress_stdout(self):
        app = self.make_app()
        process = FakeFfmpegProcess(
            stdout_lines=[
                "out_time_us=5000000\n",
                "speed=1.5x\n",
                "progress=continue\n",
                "some non-progress message\n",
            ],
            stderr_lines=[],
            returncode=1,
        )
        with mock.patch.object(ffc.subprocess, "Popen", return_value=process):
            _, error_text = app._run_ffmpeg(
                self.make_job(), 0, 1, 10.0, "Video"
            )

        self.assertIn("some non-progress message", error_text)
        for token in ("out_time_us=", "speed=", "progress="):
            self.assertNotIn(token, error_text)

    def test_summarize_ffmpeg_error_keeps_tail_within_limit(self):
        text = (
            "ffmpeg version 6.0\n"
            "  configuration: "
            + ("x" * 300)
            + "\n\nError opening input: Invalid data found\n"
            "Conversion failed!\n"
        )
        summary = ffc.summarize_ffmpeg_error(text, limit=80)
        self.assertLessEqual(len(summary), 80)
        self.assertIn("Error opening input", summary)
        self.assertIn("Conversion failed!", summary)
        self.assertNotIn("ffmpeg version", summary)
        self.assertNotIn("\n", summary)

    def test_summarize_ffmpeg_error_normalizes_whitespace(self):
        self.assertEqual(
            ffc.summarize_ffmpeg_error("  Error\n\n  bad   input \n"),
            "Error bad input",
        )
        self.assertEqual(ffc.summarize_ffmpeg_error(""), "")
        self.assertEqual(ffc.summarize_ffmpeg_error("Error", limit=0), "")


if __name__ == "__main__":
    unittest.main()
