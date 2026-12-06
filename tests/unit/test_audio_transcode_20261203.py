# tests/unit/test_audio_transcode_20261203.py — 音频入库即转码（64kbps 单声道）
"""甲方口径（2026-12-03）：**不管后台上传多大的音频，服务端都自动转成 64kbps 单声道 MP3**，
不按体积拦截（原 20MB 闸已撤）。原文件不保留，1 小时约 28MB。

判据（贴着实测物）：
1. 立体声 128k 输入 → 落库产物 **单声道 / 44.1kHz / ~64kbps**，且比输入更小；
2. 超过旧 20MB 闸的文件能上传成功（证明闸已撤，而不是把阈值调大）；
3. 换音频：旧文件被删、新文件生效、时长按**产物**重算；
4. 坏文件（扩展名是 mp3、内容不是音频）422「转码失败」，且不覆盖已有音频；
5. 输入格式放宽：.wav 也能传，产物仍是 64k 单声道 MP3。
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import get_settings

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="转码用例需要 ffmpeg/ffprobe（CI 与开发机均预装）",
)


def _admin(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _book(client: TestClient, h: dict, isbn: str, title: str = "音频转码") -> dict:
    r = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 1200},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _gen(path: Path, *, seconds: float, channels: int, bitrate: str, fmt: str = "mp3") -> Path:
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={seconds}",
        "-ac",
        str(channels),
        "-ar",
        "44100",
        "-b:a",
        bitrate,
    ]
    if fmt == "wav":
        cmd += ["-f", "wav"]
    cmd.append(str(path))
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def _probe(path: str) -> dict:
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=channels,sample_rate,bit_rate",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            path,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    data = json.loads(out)
    stream = data["streams"][0]
    return {
        "channels": int(stream["channels"]),
        "sample_rate": int(stream["sample_rate"]),
        "bit_rate": int(stream.get("bit_rate") or 0),
        "duration": float(data["format"]["duration"]),
    }


def test_duration_fallback_without_ffprobe(tmp_path: Path):
    """生产静态 ffmpeg 包不带 ffprobe（CentOS 7 用 imageio 静态包）：时长必须能走 ffmpeg -i。"""
    from backend.common.file_storage import _ffmpeg_duration, _ffprobe_duration

    src = _gen(tmp_path / "probe.mp3", seconds=2, channels=1, bitrate="64k")
    assert abs(_ffprobe_duration(str(src)) - 2.0) < 0.2  # 本机有 ffprobe
    assert abs(_ffmpeg_duration(str(src)) - 2.0) < 0.2  # 只有 ffmpeg 的机器


def _upload(client, h, book_id, filename: str, data: bytes):
    return client.post(
        f"/api/admin/books/{book_id}/audio",
        files={"file": (filename, io.BytesIO(data), "audio/mpeg")},
        headers=h,
    )


def _stored_path(rel: str) -> Path:
    return Path(get_settings().UPLOADS_DIR) / rel


def test_stereo_128k_becomes_64k_mono(client: TestClient, tmp_path: Path):
    h = _admin(client)
    book = _book(client, h, "9780000000929")
    src = _gen(tmp_path / "in.mp3", seconds=2, channels=2, bitrate="128k")
    source_size = src.stat().st_size

    r = _upload(client, h, book["id"], "in.mp3", src.read_bytes())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["audio_duration_seconds"] == 2

    stored = _stored_path(body["audio_path"])
    assert stored.is_file()
    probe = _probe(str(stored))
    assert probe["channels"] == 1, probe
    assert probe["sample_rate"] == 44100
    assert 56000 <= probe["bit_rate"] <= 74000, probe  # 64k ±VBR 头/封装开销
    assert stored.stat().st_size < source_size  # 128k 立体声 → 64k 单声道，必更小

    # 临时文件目录不该留东西
    tmp_dir = Path(get_settings().UPLOADS_DIR) / ".tmp-upload"
    leftovers = list(tmp_dir.glob("*")) if tmp_dir.is_dir() else []
    assert leftovers == [], leftovers


def test_upload_over_old_20mb_gate_is_accepted(client: TestClient, tmp_path: Path):
    """旧实现 20MB 直接拒；现在只受 1GB 平台闸约束（这里用 21MB 证明业务闸已撤）。"""
    h = _admin(client)
    book = _book(client, h, "9780000000936")
    src = _gen(tmp_path / "big.mp3", seconds=540, channels=2, bitrate="320k")
    assert src.stat().st_size > 20 * 1024 * 1024, src.stat().st_size

    r = _upload(client, h, book["id"], "big.mp3", src.read_bytes())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["audio_duration_seconds"] == 540
    stored = _stored_path(body["audio_path"])
    # 9 分钟 64k 单声道 ≈ 4.3MB，远小于输入
    assert stored.stat().st_size < src.stat().st_size / 3


def test_reupload_replaces_and_deletes_old(client: TestClient, tmp_path: Path):
    h = _admin(client)
    book = _book(client, h, "9780000000943")
    first = _upload(
        client,
        h,
        book["id"],
        "a.mp3",
        _gen(tmp_path / "a.mp3", seconds=2, channels=1, bitrate="64k").read_bytes(),
    )
    assert first.status_code == 200, first.text
    old_path = _stored_path(first.json()["audio_path"])

    second = _upload(
        client,
        h,
        book["id"],
        "b.mp3",
        _gen(tmp_path / "b.mp3", seconds=4, channels=1, bitrate="64k").read_bytes(),
    )
    assert second.status_code == 200, second.text
    new_path = _stored_path(second.json()["audio_path"])

    assert second.json()["audio_duration_seconds"] == 4
    assert new_path != old_path
    assert new_path.is_file()
    assert not old_path.exists(), "旧音频应在 commit 后删除"


def test_non_audio_content_rejected_and_keeps_existing(client: TestClient, tmp_path: Path):
    h = _admin(client)
    book = _book(client, h, "9780000000950")
    ok = _upload(
        client,
        h,
        book["id"],
        "ok.mp3",
        _gen(tmp_path / "ok.mp3", seconds=1, channels=1, bitrate="64k").read_bytes(),
    )
    assert ok.status_code == 200, ok.text
    kept = ok.json()["audio_path"]

    bad = _upload(client, h, book["id"], "bad.mp3", b"this is not audio at all")
    assert bad.status_code == 422
    assert "音频" in bad.json()["detail"]

    detail = client.get(f"/api/admin/books/{book['id']}", headers=h).json()
    assert detail["audio_path"] == kept


def test_sub_second_audio_gets_one_second(client: TestClient, tmp_path: Path):
    """亚秒音频 round 到 0 会被误判"解析失败"——>0 一律至少记 1 秒。"""
    h = _admin(client)
    book = _book(client, h, "9780000000974")
    src = _gen(tmp_path / "short.mp3", seconds=0.3, channels=1, bitrate="64k")
    r = _upload(client, h, book["id"], "short.mp3", src.read_bytes())
    assert r.status_code == 200, r.text
    assert r.json()["audio_duration_seconds"] == 1


def test_wav_input_accepted_and_transcoded(client: TestClient, tmp_path: Path):
    h = _admin(client)
    book = _book(client, h, "9780000000967")
    src = _gen(tmp_path / "in.wav", seconds=1, channels=2, bitrate="256k", fmt="wav")
    r = _upload(client, h, book["id"], "in.wav", src.read_bytes())
    assert r.status_code == 200, r.text
    stored = _stored_path(r.json()["audio_path"])
    assert stored.suffix == ".mp3"
    probe = _probe(str(stored))
    assert probe["channels"] == 1
    assert 56000 <= probe["bit_rate"] <= 74000
