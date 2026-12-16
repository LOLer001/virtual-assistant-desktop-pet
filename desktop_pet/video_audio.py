"""Sample publicly playable Bilibili audio and transcribe it with local tools."""

from __future__ import annotations

from dataclasses import dataclass
from http.client import HTTPException, IncompleteRead
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import tempfile
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener
import wave

from .connectors import _NoRedirect
from .workflows import private_input, source_text


_PLAYER_API = "https://api.bilibili.com/x/player/playurl"
_BVID = re.compile(r"BV[A-Za-z0-9]{10}")
_BYTE_RANGE = re.compile(r"([0-9]{1,9})-([0-9]{1,9})")
_CONTENT_RANGE = re.compile(r"bytes ([0-9]{1,14})-([0-9]{1,14})/([0-9]{1,14})")
_CDN_SUFFIXES = (".bilivideo.com", ".bilivideo.cn")
_CDN_UNAVAILABLE = {404, 410, 500, 502, 503, 504}
_SOUND_CUE = re.compile(r"\([^()]{0,120}\)|（[^（）]{0,120}）|\[[^\[\]]{0,120}\]|【[^【】]{0,120}】")
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
_MANIFEST_LIMIT = 160 * 1024
_INDEX_LIMIT = 192 * 1024
_AUDIO_LIMIT = 4 * 1024 * 1024
_SAMPLE_SECONDS = 90
_READ_SECONDS = 16
_PCM_RATE = 16_000
_WAV_LIMIT = _SAMPLE_SECONDS * _PCM_RATE * 2 + 4096
_TRANSCRIPT_LIMIT = 16 * 1024
_CHILD_ENV = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL"}


@dataclass(frozen=True, slots=True)
class _AudioSample:
    data: bytes
    start_seconds: float
    end_seconds: float


@dataclass(frozen=True, slots=True)
class _AacTrack:
    urls: tuple[str, ...]
    init_end: int
    index_start: int
    index_end: int


class _AudioRangeError(ValueError):
    pass


def _read(request: Request, limit: int, deadline: float, byte_range: tuple[int, int] | None = None) -> bytes:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("Bilibili audio read timed out")
    if byte_range is not None:
        start, end = byte_range
        request.add_header("Range", f"bytes={start}-{end}")
    with build_opener(_NoRedirect()).open(request, timeout=min(5, remaining)) as response:
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("Unsupported Bilibili audio transfer encoding")
        if byte_range is None:
            if response.status != 200:
                raise ValueError("Unexpected Bilibili audio response status")
        else:
            if response.status not in (200, 206):
                raise ValueError("Unexpected Bilibili audio response status")
            match = _CONTENT_RANGE.fullmatch(response.headers.get("Content-Range", ""))
            if (response.status != 206 or match is None
                    or (int(match[1]), int(match[2])) != byte_range or int(match[3]) <= end):
                raise _AudioRangeError("Bilibili CDN did not serve the requested audio range")
        data = bytearray()
        while remaining_bytes := limit + 1 - len(data):
            if monotonic() >= deadline:
                raise TimeoutError("Bilibili audio read timed out")
            chunk = response.read1(min(64 * 1024, remaining_bytes))
            if not chunk:
                break
            data.extend(chunk)
        if byte_range is not None and len(data) != end - start + 1:
            raise _AudioRangeError("Unexpected Bilibili audio range length")
        if len(data) > limit:
            raise ValueError("Unexpected Bilibili audio response length")
        return bytes(data)


def _cdn_url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 4096 or not value.isascii() or any(
        ord(char) <= 32 or ord(char) == 127 for char in value
    ):
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    host = url.hostname or ""
    if (url.scheme == "https" and url.netloc.lower() == host and host.endswith(_CDN_SUFFIXES)
            and url.path.endswith(".m4s") and not url.fragment):
        return value
    return None


def _range(value: object) -> tuple[int, int] | None:
    if not isinstance(value, str) or not (match := _BYTE_RANGE.fullmatch(value)):
        return None
    start, end = map(int, match.groups())
    return (start, end) if start <= end < _INDEX_LIMIT else None


def _aac_track(data: dict) -> _AacTrack | None:
    dash = data.get("dash")
    if not isinstance(dash, dict) or not isinstance(dash.get("audio"), list):
        return None
    choices = []
    for audio in dash["audio"]:
        if not isinstance(audio, dict) or not str(audio.get("codecs", "")).startswith("mp4a."):
            continue
        segment = audio.get("segment_base") or audio.get("SegmentBase")
        if not isinstance(segment, dict):
            continue
        init = _range(segment.get("initialization") or segment.get("Initialization"))
        index = _range(segment.get("index_range") or segment.get("indexRange"))
        primary = audio.get("baseUrl") or audio.get("base_url")
        backups = audio.get("backupUrl") or audio.get("backup_url")
        sources = [primary, *(backups[:8] if isinstance(backups, list) else [])]
        urls = tuple(dict.fromkeys(url for value in sources if (url := _cdn_url(value))))[:2]
        bandwidth = audio.get("bandwidth")
        if urls and init and index and init[0] == 0 and init[1] < index[0] and type(bandwidth) is int and bandwidth > 0:
            choices.append((bandwidth, _AacTrack(urls, init[1] + 1, index[0], index[1])))
    if choices:
        return min(choices, key=lambda choice: choice[0])[1]
    return None


def _indexed_sample(index: bytes, offset: int, byte_limit: int) -> tuple[int, int, float, float]:
    """Use complete DASH media fragments from the first 90 seconds only."""
    size, kind = struct.unpack_from(">I4s", index)
    if kind != b"sidx" or size != len(index) or index[8] not in (0, 1):
        raise ValueError("Unsupported Bilibili audio index")
    scale = struct.unpack_from(">I", index, 16)[0]
    if not scale:
        raise ValueError("Invalid Bilibili audio clock")
    if index[8] == 1:
        start_ticks, first_offset = struct.unpack_from(">QQ", index, 20)
        position = 36
    else:
        start_ticks, first_offset = struct.unpack_from(">II", index, 20)
        position = 28
    refs = struct.unpack_from(">H", index, position + 2)[0]
    if position + 4 + 12 * refs != size:
        raise ValueError("Invalid Bilibili audio index size")
    length = elapsed = 0
    for i in range(refs):
        fragment, ticks, _ = struct.unpack_from(">III", index, position + 4 + 12 * i)
        if not fragment or not ticks or fragment & 0x80000000:
            raise ValueError("Unsupported Bilibili audio section")
        if length + fragment > byte_limit or start_ticks + elapsed + ticks > _SAMPLE_SECONDS * scale:
            break
        length += fragment
        elapsed += ticks
    if not length:
        raise ValueError("No complete audio fragment within sample bounds")
    start = offset + size + first_offset
    return start, start + length - 1, start_ticks / scale, (start_ticks + elapsed) / scale


def _read_track(track: _AacTrack, url: str, headers: dict[str, str], deadline: float) -> _AudioSample | None:
    prefix = _read(Request(url, headers=headers), track.index_end + 1, deadline, (0, track.index_end))
    init = prefix[:track.init_end]
    if init[4:8] != b"ftyp" or b"moov" not in init or any(marker in init for marker in (b"enca", b"sinf", b"pssh")):
        return None
    start, end, first, last = _indexed_sample(prefix[track.index_start:], track.index_start, _AUDIO_LIMIT - len(init))
    fragments = _read(Request(url, headers=headers), end - start + 1, deadline, (start, end))
    if fragments[4:8] not in (b"moof", b"styp") or b"mdat" not in fragments:
        return None
    return _AudioSample(init + fragments, first, last)


def _fetch_audio(bvid: str, cid: int) -> _AudioSample | None:
    if not isinstance(bvid, str) or not _BVID.fullmatch(bvid) or type(cid) is not int or not 0 < cid < 2**63:
        return None
    deadline = monotonic() + _READ_SECONDS
    headers = {"User-Agent": _UA, "Referer": f"https://www.bilibili.com/video/{bvid}", "Accept-Encoding": "identity"}
    try:
        query = urlencode({"bvid": bvid, "cid": cid, "qn": 16, "fnval": 16, "fnver": 0, "fourk": 0})
        manifest = json.loads(_read(Request(f"{_PLAYER_API}?{query}", headers=headers), _MANIFEST_LIMIT, deadline))
        if not isinstance(manifest, dict) or manifest.get("code") != 0:
            return None
        data = manifest.get("data")
        if not isinstance(data, dict) or data.get("is_preview") or not (track := _aac_track(data)):
            return None
        for url in track.urls:
            try:
                return _read_track(track, url, headers, deadline)
            except HTTPError as exc:
                exc.close()
                if exc.code not in _CDN_UNAVAILABLE:
                    raise
            except URLError as exc:
                if not isinstance(exc.reason, (socket.gaierror, TimeoutError, ConnectionError)):
                    raise
            except (_AudioRangeError, TimeoutError, ConnectionError, IncompleteRead):
                continue
    except (HTTPException, OSError, ValueError, RecursionError, struct.error, IndexError):
        return None
    return None


def _local_file(value: Path, *, executable: bool = False) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise ValueError("Audio tools require local absolute paths")
    path = path.resolve(strict=True)
    if not path.is_file() or str(path).startswith(("\\\\", "//")):
        raise ValueError("Audio tool or model is unavailable")
    if executable and not (path.suffix.lower() == ".exe" if sys.platform == "win32" else os.access(path, os.X_OK)):
        raise ValueError("Audio tool is not an executable")
    return path


def _run_tool(command: list[str], directory: Path, timeout: int) -> None:
    subprocess.run(command, cwd=directory, timeout=timeout, check=True, shell=False,
                   env={key: value for key, value in os.environ.items() if key.upper() in _CHILD_ENV},
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _pcm_duration(path: Path) -> float:
    if path.stat().st_size > _WAV_LIMIT:
        raise ValueError("Decoded audio exceeded its bounds")
    with wave.open(str(path), "rb") as stream:
        frame_count = stream.getnframes()
        if (stream.getnchannels() != 1 or stream.getsampwidth() != 2 or stream.getframerate() != _PCM_RATE
                or frame_count <= 0 or frame_count > _SAMPLE_SECONDS * _PCM_RATE):
            raise ValueError("Unexpected PCM audio format")
    return frame_count / _PCM_RATE


def _transcript_text(raw: bytes) -> str:
    text = source_text(raw.decode("utf-8-sig"), _TRANSCRIPT_LIMIT)
    spoken = "".join(char for char in _SOUND_CUE.sub("", text).casefold() if char.isalnum())
    if not any(char.isalpha() for char in spoken):
        return ""
    for width in range(1, min(80, len(spoken) // 3) + 1):
        repeats, remainder = divmod(len(spoken), width)
        if not remainder and spoken == spoken[:width] * repeats:
            return ""
    text = private_input(text)[:1600]
    return "" if text == "[已隐藏]" else text


def transcribe_video(bvid: str, cid: int, *, ffmpeg: Path, whisper: Path, model: Path) -> str:
    """Transcribe a verified video's first public audio sample with configured local tools."""
    try:
        ffmpeg_path = _local_file(ffmpeg, executable=True)
        whisper_path = _local_file(whisper, executable=True)
        model_path = _local_file(model)
        if not (sample := _fetch_audio(bvid, cid)):
            return ""
        with tempfile.TemporaryDirectory(prefix="desktop-pet-audio-") as temp:
            directory = Path(temp)
            audio, wav, output = (directory / name for name in ("sample.m4a", "sample.wav", "transcript"))
            audio.write_bytes(sample.data)
            _run_tool([str(ffmpeg_path), "-nostdin", "-v", "error", "-f", "mov", "-protocol_whitelist", "file",
                       "-enable_drefs", "0", "-use_absolute_path", "0", "-i", str(audio), "-map", "0:a:0",
                       "-ac", "1", "-ar", str(_PCM_RATE), "-c:a", "pcm_s16le", "-t", str(_SAMPLE_SECONDS),
                       "-fs", str(_WAV_LIMIT), "-n", str(wav)], directory, 15)
            duration = _pcm_duration(wav)
            _run_tool([str(whisper_path), "--model", str(model_path), "--file", str(wav), "--language", "zh",
                       "--threads", "2", "--no-gpu", "--no-prints", "--output-txt", "--output-file", str(output)],
                      directory, 55)
            with output.with_suffix(".txt").open("rb") as transcript:
                raw = transcript.read(_TRANSCRIPT_LIMIT + 1)
            if len(raw) > _TRANSCRIPT_LIMIT:
                return ""
            text = _transcript_text(raw)
            end = min(sample.end_seconds, sample.start_seconds + duration)
            if text:
                return f"{sample.start_seconds:.1f}–{end:.1f} 秒语音转录：{text}"
    except (OSError, ValueError, TypeError, EOFError, subprocess.SubprocessError, wave.Error):
        pass
    return ""
