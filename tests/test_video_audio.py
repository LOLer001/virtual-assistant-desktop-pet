import json
import os
from pathlib import Path
import struct
from subprocess import TimeoutExpired
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import wave

from desktop_pet import video_audio as audio


_BVID = "BV1FNb366Epi"
_CID = 41679064296
_CDN = "https://upos-sz-mirrorcos.bilivideo.com/asset.m4s?public-playback-token=discard"
_BACKUP = "https://upos-sz-mirrorhw.bilivideo.com/asset.m4s"


def _box(kind, payload):
    return struct.pack(">I4s", len(payload) + 8, kind) + payload


def _index(fragments, first_tick=0):
    header = struct.pack(">IIIQQHH", 0x01000000, 1, 1000, first_tick, 0, 0, len(fragments))
    return _box(b"sidx", header + b"".join(struct.pack(">III", size, ticks, 0) for size, ticks in fragments))


def _tool_files(directory):
    result = []
    for filename in ("FFmpeg Program.exe", "Whisper CLI.exe", "Chinese model.bin"):
        path = directory / filename
        path.touch()
        path.chmod(0o700)
        result.append(path)
    return result


def _manifest(primary, backups):
    return json.dumps({"code": 0, "data": {"dash": {"audio": [{
        "codecs": "mp4a.40.2", "base_url": primary, "backup_url": backups, "bandwidth": 40_000,
        "SegmentBase": {"Initialization": "0-834", "indexRange": "835-1100"},
    }]}}}).encode()


class VideoAudioTests(unittest.TestCase):
    def test_segment_index_stops_before_ninety_seconds_or_byte_cap(self):
        index = _index([(10, 40_000), (12, 49_000), (14, 2000)])
        first, last, start, end = audio._indexed_sample(index, 200, 100)
        self.assertEqual((first, last, start, end), (200 + len(index), 221 + len(index), 0, 89))
        self.assertEqual(audio._indexed_sample(index, 200, 10)[2:], (0, 40))
        with self.assertRaises(ValueError):
            audio._indexed_sample(_index([(10, 5000)], first_tick=89_000), 200, 100)

    def test_audio_host_requires_https_and_known_cdn_domain(self):
        self.assertEqual(audio._cdn_url(_CDN), _CDN)
        for url in (
            "https://bilivideo.com.example.org/file.m4s", "https://a.bilivideo.com:443/file.m4s",
            "https://x@a.bilivideo.com/file.m4s", "http://a.bilivideo.com/file.m4s",
            "https://a.bilivideo.com/file.m4s#redirect", "https://a.bilivideo.com/path.json",
        ):
            with self.subTest(url=url):
                self.assertIsNone(audio._cdn_url(url))

    @patch.object(audio, "build_opener")
    def test_unexpected_range_or_full_download_is_rejected(self, build):
        response = build.return_value.open.return_value.__enter__.return_value
        response.headers = {"Content-Range": "bytes 0-8/9100"}
        response.status = 206
        request = audio.Request(_CDN)
        with self.assertRaises(ValueError):
            audio._read(request, 9, audio.monotonic() + 10, (0, 9))
        response.status = 200
        with self.assertRaises(ValueError):
            audio._read(request, 10, audio.monotonic() + 10, (0, 9))
        response.read1.assert_not_called()
        self.assertIsNone(build.call_args.args[0].redirect_request(None, None, 307, None, None, "https://invalid.test"))

    @patch.object(audio, "_read")
    def test_only_public_aac_initialization_and_complete_fragments_are_downloaded(self, read):
        init = _box(b"ftyp", b"isom") + _box(b"moov", b"AAC iso2")
        fragment = _box(b"moof", b"sample") + _box(b"mdat", b"audio")
        index = _index([(len(fragment), 4000)])
        body = {"code": 0, "data": {"dash": {"audio": [{
            "codecs": "mp4a.40.2", "baseUrl": _CDN, "bandwidth": 40_000,
            "segment_base": {"initialization": f"0-{len(init) - 1}",
                             "index_range": f"{len(init)}-{len(init) + len(index) - 1}"},
        }]}}}
        read.side_effect = [json.dumps(body).encode(), init + index, fragment]
        sample = audio._fetch_audio(_BVID, _CID)
        self.assertEqual((sample.data, sample.start_seconds, sample.end_seconds), (init + fragment, 0, 4))
        self.assertEqual(read.call_count, 3)
        request, _, _ = read.call_args_list[0].args
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.get_header("Cookie"))
        self.assertEqual(read.call_args_list[1].args[3], (0, len(init) + len(index) - 1))
        self.assertEqual(read.call_args_list[2].args[3], (len(init) + len(index), len(init) + len(index) + len(fragment) - 1))
        read.reset_mock()
        read.side_effect = [json.dumps(body).encode(), init.replace(b"iso2", b"pssh") + index]
        self.assertIsNone(audio._fetch_audio(_BVID, _CID))
        self.assertEqual(read.call_count, 2)

    @patch.object(audio, "_read")
    def test_restricted_preview_does_not_fetch_cdn_audio(self, read):
        for body in ({"code": -352}, {"code": 0, "data": {"is_preview": 1}}):
            with self.subTest(body=body):
                read.reset_mock()
                read.return_value = json.dumps(body).encode()
                self.assertIsNone(audio._fetch_audio(_BVID, _CID))
                read.assert_called_once()
        read.reset_mock()
        self.assertIsNone(audio._fetch_audio(_BVID, True))
        read.assert_not_called()

    @patch.object(audio, "_read_track")
    @patch.object(audio, "_read")
    def test_unapproved_primary_is_skipped_for_an_approved_manifest_backup(self, read, read_track):
        read.return_value = _manifest("https://edge.mountaintoys.cn:4483/file.m4s", [_BACKUP])
        read_track.return_value = audio._AudioSample(b"sample", 0, 4)
        self.assertEqual(audio._fetch_audio(_BVID, _CID), read_track.return_value)
        read_track.assert_called_once()
        self.assertEqual(read_track.call_args.args[1], _BACKUP)

    @patch.object(audio, "_read_track")
    @patch.object(audio, "_read")
    def test_only_normal_cdn_failure_uses_next_approved_source(self, read, read_track):
        read.return_value = _manifest(_CDN, ["https://wrong.example/path.m4s", _BACKUP])
        sample = audio._AudioSample(b"sample", 0, 4)
        read_track.side_effect = [HTTPError(_CDN, 503, "unavailable", {}, None), sample]
        self.assertEqual(audio._fetch_audio(_BVID, _CID), sample)
        self.assertEqual([call.args[1] for call in read_track.call_args_list], [_CDN, _BACKUP])
        self.assertEqual(read_track.call_args_list[0].args[-1], read_track.call_args_list[1].args[-1])
        for status in (401, 403, 412, 429):
            with self.subTest(status=status):
                read_track.reset_mock()
                read_track.side_effect = HTTPError(_CDN, status, "restricted", {}, None)
                self.assertIsNone(audio._fetch_audio(_BVID, _CID))
                read_track.assert_called_once()

    def test_rejects_unreliable_repetition_and_sound_cues_without_speech(self):
        for text in ("(咖啡)\n(咖啡)\n(咖啡)", "[音乐] ♪", "拉一遍，拉一遍，拉一遍。"):
            with self.subTest(text=text):
                self.assertEqual(audio._transcript_text(text.encode()), "")
        result = audio._transcript_text("这里先拆外壳。 [音乐] 再把螺丝取下来。".encode())
        self.assertIn("把螺丝取下来", result)

    def test_absent_tools_prevent_network(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(audio, "_fetch_audio") as fetch:
            missing = Path(temp) / "unconfigured.exe"
            self.assertFalse(audio.transcribe_video(_BVID, _CID, ffmpeg=missing, whisper=missing, model=missing))
            fetch.assert_not_called()

    def test_local_tool_flow_has_actual_coverage_no_secrets_and_cleans_temp(self):
        directories = []

        def run(command, **kwargs):
            directory = kwargs["cwd"]
            directories.append(directory)
            self.assertTrue(directory.is_dir())
            self.assertIs(kwargs["shell"], False)
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            self.assertNotIn("DESKTOP_PET_QQ_TOKEN", kwargs["env"])
            self.assertNotIn(_CDN, command)
            if command[0] == str(ffmpeg):
                self.assertEqual(kwargs["timeout"], 15)
                self.assertEqual(command[command.index("-protocol_whitelist") + 1], "file")
                self.assertEqual((directory / "sample.m4a").read_bytes(), b"untrusted public audio")
                with wave.open(command[-1], "wb") as output:
                    output.setparams((1, 2, 16_000, 0, "NONE", "not compressed"))
                    output.writeframes(b"\0" * 32_000)
            else:
                self.assertEqual(command[0], str(whisper))
                self.assertEqual(command[command.index("--language") + 1], "zh")
                self.assertEqual(kwargs["timeout"], 55)
                output = Path(command[command.index("--output-file") + 1]).with_suffix(".txt")
                output.write_text("这里先拆外壳。\n密码：example-hidden-credential", encoding="utf-8")

        with (tempfile.TemporaryDirectory() as temp,
              patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "DESKTOP_PET_QQ_TOKEN": "test-token"}),
              patch.object(audio, "_fetch_audio", return_value=audio._AudioSample(b"untrusted public audio", 0, 4)),
              patch.object(audio.subprocess, "run", side_effect=run) as runner):
            ffmpeg, whisper, model = _tool_files(Path(temp).resolve())
            result = audio.transcribe_video(_BVID, _CID, ffmpeg=ffmpeg, whisper=whisper, model=model)
        self.assertEqual(result, "0.0–1.0 秒语音转录：这里先拆外壳。 [已隐藏]")
        self.assertEqual(runner.call_count, 2)
        self.assertTrue(all(not directory.exists() for directory in directories))

    def test_decoder_timeout_does_not_continue_and_cleans_temp(self):
        with (tempfile.TemporaryDirectory() as temp,
              patch.object(audio, "_fetch_audio", return_value=audio._AudioSample(b"public audio", 0, 4)),
              patch.object(audio.subprocess, "run", side_effect=TimeoutExpired("ffmpeg", 15)) as runner):
            ffmpeg, whisper, model = _tool_files(Path(temp).resolve())
            self.assertFalse(audio.transcribe_video(_BVID, _CID, ffmpeg=ffmpeg, whisper=whisper, model=model))
        runner.assert_called_once()
        self.assertFalse(runner.call_args.kwargs["cwd"].exists())


if __name__ == "__main__":
    unittest.main()
