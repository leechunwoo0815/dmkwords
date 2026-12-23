# backend/common/file_storage.py — 文件存储（本地磁盘 ADR-004 + 统一路径 R-316）
"""封面统一转 JPG；音频仅 MP3 并解析时长。存储根目录由 settings.UPLOADS_DIR。

**图片体积纪律（2026-09-17 用户裁定）**：服务器磁盘有限，运营上传多大都必须在服务端
**自动压缩**，目标是"小程序端看得清即够"。所有上传图一律走 `normalize_image()`
（EXIF 摆正 → 长边限幅 → JPEG → 体积兜底降质），数值全部来自 SystemConfig 不写魔数。
"""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import struct
import subprocess
import tempfile
from dataclasses import dataclass
from io import BytesIO

from backend.common.media_paths import is_within
from backend.config import get_settings

_log = logging.getLogger(__name__)

ALLOWED_COVER_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

#: 音频输入格式（2026-12-03）：一律转成 64kbps 单声道 MP3 落库，原文件不保留。
#: 输入放宽到 ffmpeg 能解的主流容器——运营拿到的素材不再被迫先自行转码。
ALLOWED_AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma"}
#: 输出码率（kbps）。语音朗读 64k 单声道足够；配置项 `audio_transcode_bitrate_kbps` 可改。
AUDIO_DEFAULT_BITRATE_KBPS = 64
AUDIO_SAMPLE_RATE = 44100
#: 单次转码超时（秒）：本机实测 mp3→64k 约 310× 实时，10 小时素材 ≈ 2 分钟，留足余量
AUDIO_TRANSCODE_TIMEOUT_SEC = 1800

#: 上传图解码前的像素上限（防解压炸弹：header 即知其尺寸，超限直接拒，不进解码）
MAX_DECODE_PIXELS = 50_000_000


def _uploads_root() -> str:
    root = get_settings().UPLOADS_DIR
    os.makedirs(root, exist_ok=True)
    return root


# ---------------- 图片体积策略（数值全配置化：宪法 §〇 铁律 6） ----------------


@dataclass(frozen=True)
class ImagePolicy:
    """一类上传图的体积口径。"""

    #: 长边上限（px）——超过才缩放，不放大
    max_edge: int
    #: JPEG 质量（1-95）
    quality: int
    #: 单文件输入上限（字节）：超过直接 422，不读进内存
    max_input_bytes: int
    #: 输出上限（字节）：达标前逐档降质/缩边
    max_output_bytes: int


#: 场景 → (长边配置键, 输出上限配置键)；质量统一取 image_jpeg_quality
_POLICY_KEYS = {
    "cover": ("image_cover_max_edge", 1080),
    "activity_cover": ("image_activity_cover_max_edge", 1200),
    # 活动图文详情/往期回顾的配图：与活动封面同档（横竖混合、手机端满宽展示）
    "activity_detail": ("image_activity_cover_max_edge", 1200),
    "doc": ("image_doc_max_edge", 1600),  # 收款凭证 / 观察报告：文档类，要看清小字
}


def read_image_policy(db, scope: str) -> ImagePolicy:
    """按场景读图片体积口径（ConfigService 带 60s 缓存）。"""
    from backend.common.config_service import ConfigService

    if scope not in _POLICY_KEYS:
        raise ValueError(f"未知图片场景: {scope}")
    edge_key, edge_default = _POLICY_KEYS[scope]
    cfg = ConfigService(db)
    return ImagePolicy(
        max_edge=cfg.get_int(edge_key, edge_default),
        quality=cfg.get_int("image_jpeg_quality", 85),
        max_input_bytes=cfg.get_int("image_upload_max_mb", 8) * 1024 * 1024,
        max_output_bytes=cfg.get_int("image_upload_max_output_kb", 600) * 1024,
    )


def generated_jpeg_quality(db=None, default: int = 85) -> int:
    """生成图（阅读圈卡片 / 周报月报）的 JPEG 质量。无 db 上下文（seed/脚本）时用默认值。"""
    if db is None:
        return default
    from backend.common.config_service import ConfigService

    return ConfigService(db).get_int("image_generated_jpeg_quality", default)


def ensure_upload_within_limit(file, policy: ImagePolicy) -> None:
    """解码前拦超大上传：Starlette 已填 `file.size`，不必先读进内存。

    体积硬上限是**防呆**（运营误传上百 MB 的原图/PDF），不是防攻击——上传端点本身要权限。
    """
    size = getattr(file, "size", None)
    if size is not None and size > policy.max_input_bytes:
        from backend.common.exceptions import ValidationError

        raise ValidationError(
            f"图片体积超限（{size / 1024 / 1024:.1f}MB > "
            f"{policy.max_input_bytes / 1024 / 1024:.0f}MB），请先压缩再传"
        )


def ensure_upload_size_within_limit(
    file, *, key: str, default_mb: int, label: str, db=None
) -> None:
    """非图片上传（Excel 导入）的体积硬上限（P1-13，2026-10-09）。

    音频已于 2026-12-03 改为服务端转码、不再走这里（`audio_upload_max_mb` 键已删除）。


    与图片同一条纪律：Starlette 已填 `file.size`，**读进内存前**拦；上限配置化
    （`key` 为 SystemConfig 键，改上限只改配置，不发版）。
    """
    from backend.common.config_service import ConfigService
    from backend.common.exceptions import ValidationError

    limit_mb = ConfigService(db).get_int(key, default_mb) if db is not None else default_mb
    size = getattr(file, "size", None)
    if size is not None and size > limit_mb * 1024 * 1024:
        raise ValidationError(
            f"{label}体积超限（{size / 1024 / 1024:.1f}MB > {limit_mb}MB），请压缩或拆分后再传"
        )


def normalize_image(
    data: bytes,
    *,
    max_edge: int,
    quality: int,
    max_input_bytes: int | None = None,
    max_output_bytes: int | None = None,
) -> bytes:
    """上传图统一规范化 → JPEG 字节（唯一入口，禁各处自己 `img.save`）。

    1. **EXIF 摆正**：手机竖拍照片带 Orientation 标记，不校正会被存成躺着的（历史缺陷）；
    2. **长边限幅**：`max_edge` 内不缩放（不放大、不损清晰度），超出才 LANCZOS 缩；
    3. **JPEG 输出**：`optimize` + `progressive`（体积优先，小程序端友好）；
    4. **体积兜底**：给了 `max_output_bytes` 就逐档降质（-5/-10/-15），仍超再缩边 ×0.8，最多 3 轮。

    解码前先按 **header 尺寸**拒绝超大图（像素上限），避免巨图解码打爆内存。
    """
    from PIL import Image, ImageOps

    from backend.common.exceptions import ValidationError

    # Pillow 自带的解压炸弹阈值与本模块同源（默认约 89.5MP）：本函数之外任何
    # `Image.open(...).load()` 路径也一并受约束（幂等赋值，全局只该有一份口径）。
    Image.MAX_IMAGE_PIXELS = MAX_DECODE_PIXELS

    if max_input_bytes is not None and len(data) > max_input_bytes:
        raise ValidationError(
            f"图片体积超限（{len(data) / 1024 / 1024:.1f}MB > {max_input_bytes / 1024 / 1024:.0f}MB）"
        )
    try:
        img = Image.open(BytesIO(data))
    except Exception as e:  # noqa: BLE001 — Pillow 异常类型多，统一转业务异常
        raise ValidationError("图片文件无法解析") from e
    # 第八轮审查 P1-5：像素闸必须在 `img.load()`（**整图解码**）**之前**——`Image.open()`
    # 是惰性的（只读 header，此时 `.size` 已可用），而 `load()` 会把整幅解码进内存
    # （50MP ≈ 150MB，RGBA/CMYK 更高）。原实现先 load 再判上限 = 闸门在爆炸之后，
    # 而体积闸只卡 8MB——纯色 PNG 可远低于体积闸却撑爆内存（单进程 uvicorn 整站不可用）。
    if img.width * img.height > MAX_DECODE_PIXELS:
        raise ValidationError(f"图片像素过大（{img.width}x{img.height}），请先自行压缩")
    try:
        img.load()
    except Exception as e:  # noqa: BLE001
        raise ValidationError("图片文件无法解析") from e
    try:
        img = ImageOps.exif_transpose(img) or img
        img = img.convert("RGB")
    except Exception as e:  # noqa: BLE001
        raise ValidationError("图片文件无法解析") from e

    def _fit(source, edge: int):
        if max(source.size) <= edge:
            return source
        scale = edge / max(source.size)
        return source.resize(
            (max(1, int(source.width * scale)), max(1, int(source.height * scale))),
            Image.LANCZOS,
        )

    def _encode(source, q: int) -> bytes:
        buf = BytesIO()
        source.save(buf, "JPEG", quality=q, optimize=True, progressive=True)
        return buf.getvalue()

    out = _encode(_fit(img, max_edge), quality)
    if max_output_bytes is None or len(out) <= max_output_bytes:
        return out
    for step in (5, 10, 15):
        q = max(40, quality - step)
        out = _encode(_fit(img, max_edge), q)
        if len(out) <= max_output_bytes:
            return out
    edge = max_edge
    for _ in range(3):  # 极噪图（截图/扫描件）降质仍超标 → 继续缩边
        edge = int(edge * 0.8)
        out = _encode(_fit(img, edge), max(40, quality - 15))
        if len(out) <= max_output_bytes:
            return out
    return out


def remove_book_media(cover_path: str | None, audio_path: str | None) -> None:
    """删除书目关联的媒体文件（软删联动清理）。路径穿越防护与 media 端点一致。"""
    root = os.path.abspath(get_settings().UPLOADS_DIR)
    for rel in (cover_path, audio_path):
        if not rel:
            continue
        full = os.path.abspath(os.path.join(root, rel))
        if not is_within(root, full):
            continue
        if os.path.isfile(full):
            try:
                os.remove(full)
            except OSError:
                # B8（第九轮审查 P3 族）：清理失败原为静默 pass——孤儿文件由媒体体检任务兜底，
                # 但至少留一条可查日志（否则"到底清没清掉"永远无从判断）
                _log.warning("清理文件失败（孤儿文件残留）：%s", full)


def _check_ext(ext: str, what: str) -> None:
    ext = ext.lower()
    if ext and ext not in ALLOWED_COVER_EXTS:
        from backend.common.exceptions import ValidationError

        raise ValidationError(f"{what}格式仅支持 JPG/JPEG/PNG/WebP: {ext}")


def content_tag(data: bytes, length: int = 12) -> str:
    """生成图文件名的**内容指纹**（内容寻址的唯一来源）。

    为什么不用随机 tag（2026-09-23 G7 落地）：门禁/测试与 dev 共库，每轮"清库 + 双 seed"都会把
    演示封面/活动封面/报告图/阅读圈卡图重画一遍——随机名 ⇒ 每轮新增 76 cover + 40 circle 个孤儿文件
    （实测单 ISBN 累积 57~59 个同名变体、uploads 涨到 168MB）。内容寻址后**同内容同名**：落盘即复用
    （连重绘都省），**内容改了才换名 ⇒ URL 变 ⇒ 端上不吃旧图**——破缓存语义与 docs/15 §16.3 第 2 条一致。
    报告图早已按 `sha256(report_data)[:10]` 幂等（同节第 3 条），本函数把它提为统一口径。
    """
    import hashlib

    return hashlib.sha256(data).hexdigest()[:length]


def save_generated_media(rel_dir: str, stem: str, data: bytes, ext: str = ".jpg") -> str:
    """**生成图**按内容指纹落盘（同内容同名复用），返回 uploads/ 下的相对路径。

    `stem` 是语义前缀（例：`thumb_v4_streak` / `card_breakout` / `9780439064873`），指纹加在末尾
    ——`media_version()` 取文件名末段作**破缓存令牌**的契约不变（内容变 ⇒ 令牌变 ⇒ 端上不吃旧图）。
    已存在同名文件时**不重写**（幂等）：这是 G7 的根治点——见 `content_tag` 的说明。
    """
    rel = os.path.join(rel_dir, f"{stem}_{content_tag(data)}{ext}")
    abs_path = os.path.join(_uploads_root(), rel)
    if not os.path.isfile(abs_path):
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        # 原子落盘（专家复审 #10）：回填脚本与服务端自愈可能同时写同一路径，
        # 直接 write 会让读者在 isfile 为真的瞬间读到被截断的文件 → 先写临时文件再 rename。
        tmp = f"{abs_path}.tmp-{os.getpid()}"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, abs_path)
    return rel.replace(os.sep, "/")


def save_cover_jpg(book, data: bytes, ext: str, policy: ImagePolicy) -> str:
    """封面存储：规范化 JPEG（长边 ≤ policy.max_edge）；路径 cover/{isbn前4位}/{code}_{内容指纹}.jpg。"""
    _check_ext(ext, "封面")
    norm = normalize_image(
        data,
        max_edge=policy.max_edge,
        quality=policy.quality,
        max_input_bytes=policy.max_input_bytes,
        max_output_bytes=policy.max_output_bytes,
    )
    tag = content_tag(norm)
    rel = (
        os.path.join("cover", book.isbn[:4], f"{book.isbn}_{tag}.jpg")
        if book.isbn
        else os.path.join("cover", "local", f"{book.book_code}_{tag}.jpg")
    )
    abs_path = os.path.join(_uploads_root(), rel)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    with open(abs_path, "wb") as f:
        f.write(norm)
    return rel.replace(os.sep, "/")


def save_activity_cover_jpg(activity_id: int, data: bytes, ext: str, policy: ImagePolicy) -> str:
    """T45（FEAT-082）：活动封面存储——规范化 JPEG；路径 cover/activity/{id}_{内容指纹}.jpg。"""
    _check_ext(ext, "封面")
    norm = normalize_image(
        data,
        max_edge=policy.max_edge,
        quality=policy.quality,
        max_input_bytes=policy.max_input_bytes,
        max_output_bytes=policy.max_output_bytes,
    )
    rel = os.path.join("cover", "activity", f"{activity_id}_{content_tag(norm)}.jpg")
    abs_path = os.path.join(_uploads_root(), rel)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    with open(abs_path, "wb") as f:
        f.write(norm)
    return rel.replace(os.sep, "/")


def save_activity_series_cover_jpg(
    series_id: int, data: bytes, ext: str, policy: ImagePolicy
) -> str:
    """常驻活动规则封面（批 308）：独立目录 `cover/activity_series/{id}_{内容指纹}.jpg`。

    与活动封面同口径（1200 长边 JPEG），但独立子目录避免与同 id 的普通活动封面撞路径。
    """
    _check_ext(ext, "封面")
    norm = normalize_image(
        data,
        max_edge=policy.max_edge,
        quality=policy.quality,
        max_input_bytes=policy.max_input_bytes,
        max_output_bytes=policy.max_output_bytes,
    )
    rel = os.path.join("cover", "activity_series", f"{series_id}_{content_tag(norm)}.jpg")
    abs_path = os.path.join(_uploads_root(), rel)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    with open(abs_path, "wb") as f:
        f.write(norm)
    return rel.replace(os.sep, "/")


def save_activity_detail_image(activity_id: int, data: bytes, ext: str, policy: ImagePolicy) -> str:
    """活动图文详情配图存储（2026-09-20 B 批）：规范化 JPEG；路径 activity_detail/{id}_{token}.jpg。

    独立目录而非塞进 `cover/`：`cover/` 是清理脚本的**可再生目录**白名单，图集是运营上传的
    不可再生内容，混进去迟早被当孤儿删（`cleanup_uploads.py` 的教训 E-20260915-27 同族）。
    """
    _check_ext(ext, "配图")
    rel = os.path.join("activity_detail", f"{activity_id}_{secrets.token_hex(6)}.jpg")
    abs_path = os.path.join(_uploads_root(), rel)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    # R11-c/C3：先规范化再开文件——校验失败时不留 0 字节孤儿（activity_detail/voucher
    # 都在清理脚本"绝不清理"的保护名单里，孤儿会永久占盘）。
    norm = normalize_image(
        data,
        max_edge=policy.max_edge,
        quality=policy.quality,
        max_input_bytes=policy.max_input_bytes,
        max_output_bytes=policy.max_output_bytes,
    )
    with open(abs_path, "wb") as f:
        f.write(norm)
    return rel.replace(os.sep, "/")


def remove_activity_detail_images(rels: list[str]) -> int:
    """删除被移出图文的配图（编排层传入"新块集合里不再出现"的路径）。

    只删 `activity_detail/` 下的文件且路径必须落在 uploads 内（防路径穿越，同 delete_voice_files 口径）。
    返回值 = 实际删除数。删除失败不抛（孤儿留给清理脚本兜底，不能因为删文件失败让编辑失败）。
    """
    root = os.path.abspath(_uploads_root())
    deleted = 0
    for rel in rels:
        full = os.path.abspath(os.path.join(root, rel or ""))
        if not is_within(root, full):  # P2-5 收口：口径单点（原先手写 root + os.sep）
            continue
        if not rel.replace(os.sep, "/").startswith("activity_detail/"):
            continue
        try:
            if os.path.isfile(full):
                os.remove(full)
                deleted += 1
        except OSError:  # pragma: no cover - 删不掉不算错误
            continue
    return deleted


def save_voucher_jpg(order_no: str, data: bytes, ext: str, policy: ImagePolicy) -> str:
    """收款凭证存储（WM3-B2）：规范化 JPEG（凭证要放大看小字 → 独立 doc 口径）；
    路径 voucher/{order_no}_{token}.jpg（订单号便于归档追溯）。"""
    _check_ext(ext, "凭证")
    rel = os.path.join("voucher", f"{order_no}_{secrets.token_hex(6)}.jpg")
    abs_path = os.path.join(_uploads_root(), rel)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    # R11-c/C3：先规范化再开文件——校验失败时不留 0 字节孤儿（activity_detail/voucher
    # 都在清理脚本"绝不清理"的保护名单里，孤儿会永久占盘）。
    norm = normalize_image(
        data,
        max_edge=policy.max_edge,
        quality=policy.quality,
        max_input_bytes=policy.max_input_bytes,
        max_output_bytes=policy.max_output_bytes,
    )
    with open(abs_path, "wb") as f:
        f.write(norm)
    return rel.replace(os.sep, "/")


def save_observation_image(child_id: int, data: bytes, ext: str, policy: ImagePolicy) -> str:
    """观察期评估报告图（WM10/FEAT-066）：**2026-09-17 起走统一管线**。

    此前是 `open(...,"wb")` 原始字节直存 → 运营传 9 张手机原图可落几十 MB。
    现与凭证同口径（doc 类：家长端要看清报告小字），路径 observation/child_{id}/{内容指纹}.jpg
    （2026-09-23：seed 每次重建演示报告都会重传一次 → 随机名必堆文件，改内容寻址）。
    """
    _check_ext(ext, "图片")
    rel_dir = os.path.join("observation", f"child_{child_id}")
    out_dir = os.path.join(_uploads_root(), rel_dir)
    os.makedirs(out_dir, exist_ok=True)
    norm = normalize_image(
        data,
        max_edge=policy.max_edge,
        quality=policy.quality,
        max_input_bytes=policy.max_input_bytes,
        max_output_bytes=policy.max_output_bytes,
    )
    name = f"{content_tag(norm, 16)}.jpg"
    with open(os.path.join(out_dir, name), "wb") as f:
        f.write(norm)
    return os.path.join(rel_dir, name).replace(os.sep, "/")


def _mp3_duration(data: bytes) -> int:
    """粗略解析 MP3 时长（秒）：优先 Xing/Info 头帧数，否则按首帧比特率估算。
    支持 MPEG1/MPEG2/MPEG2.5 Layer III——lame 低采样率输出是 MPEG2（帧头 fff3），
    只解析 MPEG1 时返回 0，会把真实几秒的音频兜底成 60s（完播判定永远不可达）。"""

    def _frames_to_seconds(frame_count: int, samples: int, sample_rate: int) -> int:
        return int(frame_count * samples / sample_rate) if sample_rate else 0

    # 逐字节找 11 位帧同步字（\xff 后高 3 位为 1），兼容 ID3 头在前
    idx = -1
    for i in range(len(data) - 4):
        if data[i] == 0xFF and (data[i + 1] & 0xE0) == 0xE0:
            idx = i
            break
    if idx == -1:
        return 0
    b1, b2 = data[idx + 1], data[idx + 2]
    version = (b1 >> 3) & 0x03  # 3=MPEG1, 2=MPEG2, 0=MPEG2.5
    layer = (b1 >> 1) & 0x03  # 1=Layer III
    bitrate_idx = (b2 >> 4) & 0x0F
    sr_idx = (b2 >> 2) & 0x03
    if layer != 1 or version == 1 or bitrate_idx == 0 or bitrate_idx == 15 or sr_idx == 3:
        return 0
    if version == 3:  # MPEG1
        bitrate_table = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
        sample_rates = [44100, 48000, 32000]
        samples_per_frame = 1152
    else:  # MPEG2 / MPEG2.5：低速率表、576 samples、采样率减半/再减半
        bitrate_table = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
        sample_rates = {2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}[version]
        samples_per_frame = 576
    sample_rate = sample_rates[sr_idx]
    # Xing/Info 检测（VBR 头在首帧内；帧最大 ~1440B，取 200 余量足够）
    xing = data.find(b"Xing", idx + 4)
    if xing == -1:
        xing = data.find(b"Info", idx + 4)
    if xing != -1 and xing - idx < 200:
        # R11-c/C2：截断/伪造文件里 "Xing" 之后可能不足 8/12 字节——struct.unpack 抛
        # struct.error 会变成 500；这里按"解析不出时长"处理（上层转 422）。
        try:
            flags = struct.unpack(">I", data[xing + 4 : xing + 8])[0]
            if flags & 0x01:  # frames flag
                frames = struct.unpack(">I", data[xing + 8 : xing + 12])[0]
                return _frames_to_seconds(frames, samples_per_frame, sample_rate)
        except struct.error:
            return 0
    # CBR 估算：从同步字起算（剔除前面的 ID3 头）
    bitrate = bitrate_table[bitrate_idx] * 1000
    if bitrate > 0:
        return int((len(data) - idx) * 8 / bitrate)
    return 0


def discard_temp_file(path: str | None) -> None:
    """删除临时文件（失败静默：临时目录残留不影响业务，异常不许冒到路由层）。"""
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


def check_audio_filename(filename: str) -> str:
    """音频扩展名白名单（输入格式放宽，输出恒为 MP3）。返回小写扩展名。"""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in ALLOWED_AUDIO_EXTS:
        from backend.common.exceptions import ValidationError

        raise ValidationError(
            "音频格式仅支持 " + "/".join(sorted(e.lstrip(".").upper() for e in ALLOWED_AUDIO_EXTS))
        )
    return ext


def stage_upload_to_temp(file) -> str:
    """把上传流**分块**落到临时文件，返回路径（调用方负责删除）。

    2026-12-03（甲方：任意大小音频都要能传）：原实现 `file.file.read()` 把整包读进内存，
    一条 200MB 上传就能让单进程 uvicorn 的内存翻倍。这里改为流式落盘，并在每 32MB
    检查一次磁盘余量（少于 2 倍已收字节或 512MB 时中止）——**不设固定体积闸**，
    只防"把磁盘填满"这一种真实风险。
    """
    from backend.common.exceptions import ValidationError

    root = _uploads_root()
    tmp_dir = os.path.join(root, ".tmp-upload")
    os.makedirs(tmp_dir, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix="audio-", suffix=".src", dir=tmp_dir)
    total = 0
    chunk_size = 1024 * 1024
    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                chunk = file.file.read(chunk_size)
                if not chunk:
                    break
                total += len(chunk)
                if total % (32 * chunk_size) < chunk_size:
                    free = shutil.disk_usage(root).free
                    if free < max(2 * total, 512 * 1024 * 1024):
                        raise ValidationError("服务器磁盘空间不足，音频上传已中止")
                out.write(chunk)
    except Exception:
        try:
            os.remove(path)
        except OSError:
            pass
        raise
    if total == 0:
        try:
            os.remove(path)
        except OSError:
            pass
        raise ValidationError("音频文件为空")
    return path


def _ffprobe_duration(path: str) -> float:
    """用 ffprobe 读真实时长（秒）；失败返回 0（由调用方兜底/拒绝）。"""
    try:
        out = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                path,
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
        ).stdout.strip()
        return float(out)
    except (FileNotFoundError, subprocess.SubprocessError, ValueError):
        return 0.0


def _ffmpeg_duration(path: str) -> float:
    """没有 ffprobe 时用 ffmpeg -i 的 stderr 读时长（CentOS 7 静态包常见只有 ffmpeg）。"""
    import re

    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-i", path],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (FileNotFoundError, subprocess.SubprocessError):
        return 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr or "")
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def transcode_to_mp3(
    src_path: str, dst_path: str, *, bitrate_kbps: int = AUDIO_DEFAULT_BITRATE_KBPS
) -> None:
    """任意输入格式 → 64kbps 单声道 44.1kHz MP3（去掉封面/元数据）。"""
    from backend.common.exceptions import ValidationError

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        src_path,
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-b:a",
        f"{int(bitrate_kbps)}k",
        "-map_metadata",
        "-1",
        "-f",
        "mp3",
        dst_path,
    ]
    try:
        subprocess.run(
            cmd, check=True, capture_output=True, text=True, timeout=AUDIO_TRANSCODE_TIMEOUT_SEC
        )
    except FileNotFoundError as e:
        raise ValidationError("服务器缺少 ffmpeg，暂时无法处理音频，请联系管理员") from e
    except subprocess.TimeoutExpired as e:
        raise ValidationError("音频转码超时（文件过长），请拆分后再传") from e
    except subprocess.CalledProcessError as e:
        tail = (e.stderr or "").strip().splitlines()[-1:] or ["未知错误"]
        raise ValidationError(f"音频转码失败：{tail[0][:200]}") from e


def save_audio_mp3(
    book, src_path: str, filename: str, *, bitrate_kbps: int = AUDIO_DEFAULT_BITRATE_KBPS
):
    """音频入库：源文件 → 64kbps 单声道 MP3 → book_audio/{code}/audio_{token}.mp3。

    2026-12-03（甲方口径）：**不管上传多大的音频都在服务端转码**，不按体积拦截；
    原文件删除、只留转码产物（1 小时约 28MB）。先写临时文件再原子改名，
    时长以**转码产物**为准（不是输入声明的时长）。
    """
    from backend.common.exceptions import ValidationError

    check_audio_filename(filename)
    rel = os.path.join("book_audio", book.book_code, f"audio_{secrets.token_hex(6)}.mp3")
    abs_path = os.path.join(_uploads_root(), rel)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    tmp_out = f"{abs_path}.tmp-{os.getpid()}"
    try:
        transcode_to_mp3(src_path, tmp_out, bitrate_kbps=bitrate_kbps)
        seconds = _ffprobe_duration(tmp_out) or _ffmpeg_duration(tmp_out)
        # 亚秒音频（测试夹具/提示音）四舍五入到 0 会被误判"解析失败"；>0 就至少记 1 秒
        duration = max(1, int(round(seconds))) if seconds > 0 else 0
        if duration <= 0:
            # ffprobe 不可用（老镜像）时退回 MP3 头解析；产物是 CBR 64k，估算足够准
            with open(tmp_out, "rb") as f:
                duration = _mp3_duration(f.read())
        if duration <= 0:
            raise ValidationError("音频解析时长为 0，请检查文件")
        os.replace(tmp_out, abs_path)
    finally:
        if os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass
    return rel.replace(os.sep, "/"), duration
