# tests/unit/test_r14_wechat_gaps_20261130.py — R14 专家复审：微信支付 V3 测试盲区
"""R14（2026-11-30）专家复审：B5-6 的 31 条判据是真的，但留了四个盲区。

本文件只补盲区，不重复既有判据（复用 `test_b5_6_wechat_integration_20261127` 的
`keys` / `gateway` / `_FakeClient` / `_Resp` / `_patch_http`，不另起一套假 HTTP）。

四个盲区与对应判据：
  ① **待签串逐字节**：既有用例只验"签名能被公钥验过"，而签名串是**自己按同样规则拼的**
     ——实现若少一个 `\\n`，两边一起错仍然绿。这里把时间戳/随机串冻死，用 `==` 锁定
     `METHOD\\nURL\\n时间戳\\n随机串\\nbody\\n` 的完整字符串（下单/退款/无 body 的 GET 各一条）；
  ② **body 参与签名**：同一请求改 1 个 body 字节 → 签名必须变；`""` 与 `"{}"` 的签名必须不同
     （否则"签名只覆盖 method+url"这种致命实现会一路绿）；
  ③ **access_token TTL 边界**：既有用例只测"过期 1 秒后刷新"，没测剩余 60 秒 / 正好到点；
  ④ **损坏密文**：AES-GCM 改密文、改 tag、截断都必须抛 `InvalidTag`（受控异常），且回调
     入口 `PaymentNotifyMixin._decrypt` 必须把它变成 `None`（→ 400 拒收），不许静默接受。

纪律：断言行为，不 grep 源码；冻结时钟而不是 sleep；每条断言在实现改坏时应变红。
"""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.common.gateways.payment.types import PaymentRefundRequest
from backend.domain.identity.payment_notify import PaymentNotifyMixin
from backend.integrations.wechat import pay_v3

# 复用 B5-6 的夹具与假 HTTP（同一套密钥/证书/网关构造，不重复造轮子）
from tests.unit.test_b5_6_wechat_integration_20261127 import (
    _patch_http,
    _Resp,
)
from tests.unit.test_b5_6_wechat_integration_20261127 import (
    gateway as gateway,
)
from tests.unit.test_b5_6_wechat_integration_20261127 import (
    keys as keys,
)

MCH = "1900000109"
APPID = "wxaabbccddeeff0011"
KEY_V3 = "dev-api-key-v3-32bytes-padding!!"  # AES-256 需要 32 字节

#: 冻结的时钟/随机串：把"待签串"从随机变量变成可逐字节比对的常量。
FIXED_TS = 1_800_000_000
FIXED_NONCE = "0123456789abcdef0123456789abcdef"

#: access_token 用例的冻结"现在"（不用 date/datetime 字面量，避开时间炸弹规则）。
FROZEN_NOW = datetime.fromtimestamp(1_800_000_000)


class _FrozenTime:
    """最小时间垫片：pay_v3 只用到 `time.time()`。"""

    @staticmethod
    def time() -> int:
        return FIXED_TS


class _FixedUUID:
    """最小 uuid 垫片：`_build_auth_header` 只用到 `uuid.uuid4().hex`。"""

    @staticmethod
    def uuid4() -> SimpleNamespace:
        return SimpleNamespace(hex=FIXED_NONCE)


class _FrozenDateTime(datetime):
    """冻结 `datetime.now()`（WeChatService 的 TTL 判定只用到它）。"""

    @classmethod
    def now(cls, tz=None):
        return FROZEN_NOW


def _freeze_wire(monkeypatch) -> None:
    """冻死签名串里的时间戳与随机串（只作用于 pay_v3 模块命名空间）。"""
    monkeypatch.setattr(pay_v3, "time", _FrozenTime)
    monkeypatch.setattr(pay_v3, "uuid", _FixedUUID)


def _install_sign_spy(monkeypatch, gw) -> list[str]:
    """记录 `_sign()` 的入参（spy 仍走真签名，签名可被公钥验证）。"""
    seen: list[str] = []
    real_sign = type(gw)._sign.__get__(gw)

    def spy(message: str) -> str:
        seen.append(message)
        return real_sign(message)

    monkeypatch.setattr(gw, "_sign", spy)
    return seen


_AUTH_PREFIX = "WECHATPAY2-SHA256-RSA2048 "


def _auth_parts(header: str) -> dict[str, str]:
    return dict(piece.split("=", 1) for piece in header[len(_AUTH_PREFIX) :].split(","))


def _auth_signature(header: str) -> str:
    return _auth_parts(header)["signature"].strip('"')


def _verify_rsa(public_key, message: str, signature_b64: str) -> None:
    """公钥真验：签名字节确实是 message 的签名（验不过会抛 InvalidSignature）。"""
    public_key.verify(
        base64.b64decode(signature_b64),
        message.encode(),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )


# ---------------------------------------------------------------- ① 待签串逐字节


@pytest.mark.asyncio
async def test_create_order_signed_message_is_byte_exact(gateway, keys, monkeypatch):
    """下单：待签串 = `POST\\n/v3/pay/transactions/jsapi\\n{ts}\\n{nonce}\\n{body}\\n`。

    body 用**字面量**逐字节比对（键序/空格/中文编码全锁死），而不是从实参反推——
    否则实现把 body 换了，测试跟着一起换，永远绿。
    """
    _freeze_wire(monkeypatch)
    signed = _install_sign_spy(monkeypatch, gateway)
    client = _patch_http(monkeypatch, [_Resp(200, {"prepay_id": "wx_prepay_r14"})])

    await gateway.create_jsapi_order("openid-r14", "ORD-R14-1", 199, "会员费")

    expected_body = (
        '{"appid": "wxaabbccddeeff0011", "mchid": "1900000109", "description": "会员费", '
        '"out_trade_no": "ORD-R14-1", '
        '"notify_url": "https://example.test/api/pay/wechat/notify", '
        '"amount": {"total": 199, "currency": "CNY"}, "payer": {"openid": "openid-r14"}}'
    )
    expected_auth = (
        f"POST\n/v3/pay/transactions/jsapi\n{FIXED_TS}\n{FIXED_NONCE}\n{expected_body}\n"
    )
    # 两条签名：先鉴权头（method+url+body），再小程序支付参数（appid+package）
    assert signed == [
        expected_auth,
        f"{APPID}\n{FIXED_TS}\n{FIXED_NONCE}\nprepay_id=wx_prepay_r14\n",
    ]

    method, url, kwargs = client.calls[0]
    assert method == "POST" and url == "/v3/pay/transactions/jsapi"
    assert kwargs["content"] == expected_body, "线上 body 与参与签名的 body 必须同一份字节"
    header = kwargs["headers"]["Authorization"]
    assert _auth_parts(header)["timestamp"].strip('"') == str(FIXED_TS)
    assert _auth_parts(header)["nonce_str"].strip('"') == FIXED_NONCE
    _verify_rsa(keys["merchant_public"], expected_auth, _auth_signature(header))


@pytest.mark.asyncio
async def test_refund_signed_message_is_byte_exact(gateway, keys, monkeypatch):
    """退款：同样的五段式，body 含可选 notify_url 时也必须逐字节一致。"""
    _freeze_wire(monkeypatch)
    signed = _install_sign_spy(monkeypatch, gateway)
    client = _patch_http(monkeypatch, [_Resp(200, {"refund_id": "r-r14", "status": "PROCESSING"})])

    await gateway.refund(
        PaymentRefundRequest(
            out_trade_no="ORD-R14-2",
            out_refund_no="RF-R14-2",
            refund_amount=Decimal("100"),
            total_amount=Decimal("500"),
            reason="商品质量问题",
            notify_url="https://example.test/api/pay/wechat/refund-notify",
        )
    )

    expected_body = (
        '{"out_trade_no": "ORD-R14-2", "out_refund_no": "RF-R14-2", '
        '"amount": {"refund": 100, "total": 500, "currency": "CNY"}, '
        '"reason": "商品质量问题", '
        '"notify_url": "https://example.test/api/pay/wechat/refund-notify"}'
    )
    expected_auth = (
        f"POST\n/v3/refund/domestic/refunds\n{FIXED_TS}\n{FIXED_NONCE}\n{expected_body}\n"
    )
    assert signed == [expected_auth], "退款只签一次鉴权头，且拼串必须与预期完全相等"

    _, _, kwargs = client.calls[0]
    assert kwargs["content"] == expected_body
    _verify_rsa(
        keys["merchant_public"],
        expected_auth,
        _auth_signature(kwargs["headers"]["Authorization"]),
    )


@pytest.mark.asyncio
async def test_get_request_without_body_signs_trailing_empty_body(gateway, keys, monkeypatch):
    """无 body 的 GET：签名串仍以第五段空 body 结尾 = 串尾 `\\n\\n`（微信 V3 的固定形状）。"""
    _freeze_wire(monkeypatch)
    signed = _install_sign_spy(monkeypatch, gateway)
    _patch_http(monkeypatch, [_Resp(404, {"code": "RESOURCE_NOT_EXISTS"})])

    result = await gateway.query_refund("RF-R14-1")

    assert result.found is False
    expected = f"GET\n/v3/refund/domestic/refunds/RF-R14-1\n{FIXED_TS}\n{FIXED_NONCE}\n\n"
    assert signed == [expected], "GET 无 body 也必须有第五段（空），串尾 `\\n\\n`"
    assert expected.endswith("\n\n") and not expected.endswith("\n\n\n")
    assert expected.split("\n") == [
        "GET",
        "/v3/refund/domestic/refunds/RF-R14-1",
        str(FIXED_TS),
        FIXED_NONCE,
        "",
        "",
    ]

    # 直接调 `_build_auth_header` 的默认空 body 形状同样锁死
    header = gateway._build_auth_header("GET", "/v3/certificates")
    assert signed[1] == f"GET\n/v3/certificates\n{FIXED_TS}\n{FIXED_NONCE}\n\n"
    _verify_rsa(keys["merchant_public"], signed[1], _auth_signature(header))


# ---------------------------------------------------------------- ② body 参与签名


def test_body_bytes_participate_in_signature(gateway, keys, monkeypatch):
    """动 1 个 body 字节 → 签名必须变；`""` 与 `"{}"` 的签名必须不同。

    若实现"签名只覆盖 method+url+timestamp+nonce"（漏 body），冻结 nonce/ts 后两次
    签名会完全相同 → 本条变红。
    """
    _freeze_wire(monkeypatch)
    signed = _install_sign_spy(monkeypatch, gateway)
    url = "/v3/pay/transactions/jsapi"

    h1 = gateway._build_auth_header("POST", url, '{"a": 1}')
    h2 = gateway._build_auth_header("POST", url, '{"a": 2}')
    h_empty = gateway._build_auth_header("POST", url)
    h_brace = gateway._build_auth_header("POST", url, "{}")

    assert signed == [
        f'POST\n{url}\n{FIXED_TS}\n{FIXED_NONCE}\n{{"a": 1}}\n',
        f'POST\n{url}\n{FIXED_TS}\n{FIXED_NONCE}\n{{"a": 2}}\n',
        f"POST\n{url}\n{FIXED_TS}\n{FIXED_NONCE}\n\n",
        f"POST\n{url}\n{FIXED_TS}\n{FIXED_NONCE}\n{{}}\n",
    ]
    assert _auth_signature(h1) != _auth_signature(h2), "1 字节 body 差异必须改变签名"
    assert _auth_signature(h_empty) != _auth_signature(h_brace), "空 body 与 `{}` 不能同签名"
    assert signed[2].endswith("\n\n") and signed[3].endswith("{}\n")

    # 两个签名各自可被商户公钥在其对应报文上验证通过（不是"随便换了个串"）
    _verify_rsa(keys["merchant_public"], signed[0], _auth_signature(h1))
    _verify_rsa(keys["merchant_public"], signed[3], _auth_signature(h_brace))


@pytest.mark.asyncio
async def test_refund_body_change_changes_wire_signature(gateway, keys, monkeypatch):
    """端到端：同一退款单只改 reason 一个字节 → 线上 Authorization 的签名必须不同。"""
    _freeze_wire(monkeypatch)
    signed = _install_sign_spy(monkeypatch, gateway)
    client = _patch_http(
        monkeypatch,
        [
            _Resp(200, {"refund_id": "r-a", "status": "PROCESSING"}),
            _Resp(200, {"refund_id": "r-b", "status": "PROCESSING"}),
        ],
    )

    async def _refund(reason: str):
        return await gateway.refund(
            PaymentRefundRequest(
                out_trade_no="ORD-R14-3",
                out_refund_no="RF-R14-3",
                refund_amount=Decimal("100"),
                total_amount=Decimal("500"),
                reason=reason,
            )
        )

    assert (await _refund("拒收理由-A")).success is True
    assert (await _refund("拒收理由-B")).success is True

    body_a = client.calls[0][2]["content"]
    body_b = client.calls[1][2]["content"]
    assert body_a != body_b
    assert sum(a != b for a, b in zip(body_a, body_b, strict=True)) == 1, "只改 1 字节"

    header_a = client.calls[0][2]["headers"]["Authorization"]
    header_b = client.calls[1][2]["headers"]["Authorization"]
    assert _auth_signature(header_a) != _auth_signature(header_b), "body 变了签名必须变"
    # spy 记录的被签串 == 线上 body 所在的那份串（正文段逐字节一致）
    assert signed[0].split("\n")[4] == body_a
    assert signed[1].split("\n")[4] == body_b
    _verify_rsa(keys["merchant_public"], signed[0], _auth_signature(header_a))
    _verify_rsa(keys["merchant_public"], signed[1], _auth_signature(header_b))


# ---------------------------------------------------------------- ③ access_token TTL


def _fresh_token_service(monkeypatch):
    from backend.integrations.wechat import service as wx_service

    monkeypatch.setattr(wx_service.WeChatService, "_token", None)
    monkeypatch.setattr(wx_service.WeChatService, "_token_expires_at", None)
    monkeypatch.setattr(wx_service, "datetime", _FrozenDateTime)
    s = wx_service.get_settings()
    monkeypatch.setattr(s, "WECHAT_APP_ID", APPID)
    monkeypatch.setattr(s, "WECHAT_APP_SECRET", "secret-r14")
    return wx_service, wx_service.WeChatService()


def _install_token_http(monkeypatch, wx_service, calls: list):
    class _TokenResp:
        def json(self):
            return {"access_token": "tok-new", "expires_in": 7200}

    def _get(url, **kwargs):
        calls.append((url, kwargs))
        return _TokenResp()

    monkeypatch.setattr(wx_service.httpx, "get", _get)


@pytest.mark.parametrize(
    ("remaining_s", "should_refresh"),
    [
        (61, False),
        (60, False),  # 实现没有 60 秒安全窗：只看 `expires_at > now`
        (1, False),
        (0, True),  # 正好到点：`expires_at > now` 为假 → 刷新
        (-1, True),
    ],
    ids=["61s_left", "60s_left", "1s_left", "exactly_expired", "1s_past_expiry"],
)
def test_access_token_ttl_boundary(monkeypatch, remaining_s, should_refresh):
    """TTL 判定是严格 `expires_at > now`：剩余 1 秒仍用缓存，等于/早于现在才刷新。"""
    wx_service, svc = _fresh_token_service(monkeypatch)
    calls: list = []
    _install_token_http(monkeypatch, wx_service, calls)
    monkeypatch.setattr(svc, "_token", "tok-cached")
    monkeypatch.setattr(svc, "_token_expires_at", FROZEN_NOW + timedelta(seconds=remaining_s))

    assert svc.get_access_token() == ("tok-new" if should_refresh else "tok-cached")
    assert len(calls) == (1 if should_refresh else 0)

    # 第二次调用：刷新的新值必须被缓存住（TTL 没被写成"永不过期"或"每次都刷"）
    assert svc.get_access_token() == ("tok-new" if should_refresh else "tok-cached")
    assert len(calls) == (1 if should_refresh else 0)

    if should_refresh:
        assert svc._token == "tok-new"
        # 缓存 110 分钟 = expires_in 7200 − 600
        assert svc._token_expires_at == FROZEN_NOW + timedelta(seconds=6600)


# ---------------------------------------------------------------- ④ 时间戳 ±300 边界


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("offset", "expected"),
    [(-300, True), (300, True), (-301, False), (301, False)],
    ids=["300s_ago_passes", "300s_ahead_passes", "301s_ago_rejected", "301s_ahead_rejected"],
)
async def test_callback_timestamp_window_boundary(gateway, keys, monkeypatch, offset, expected):
    """±300 秒是**闭区间**：`abs(now-ts) == 300` 通过，`301` 拒绝（早/晚两侧各一遍）。"""
    monkeypatch.setattr(pay_v3, "time", _FrozenTime)
    body, nonce = '{"id":"evt-r14"}', "nonce-r14"
    ts = str(FIXED_TS + offset)
    raw = f"{ts}\n{nonce}\n{body}\n"
    signature = base64.b64encode(
        keys["platform_key"].sign(raw.encode(), padding.PKCS1v15(), hashes.SHA256())
    ).decode()

    # 先证明签名字节本身是有效的（否则 False 可能只是"签名不对"，窗口判据没被测到）
    _verify_rsa(keys["platform_public"], raw, signature)

    assert await gateway.verify_callback_signature(body, signature, ts, nonce) is expected, (
        f"ts 偏移 {offset}s 的窗口判定错了"
    )


# ---------------------------------------------------------------- ④ 损坏密文

_GCM_NONCE = "abcdefghijkl"
_GCM_AD = "transaction"
_GCM_PAYLOAD = {
    "out_trade_no": "ORD-R14-GCM",
    "transaction_id": "txn-r14",
    "trade_state": "SUCCESS",
    "amount": {"total": 101},
    "mchid": MCH,
    "appid": APPID,
}


def _seal(payload: dict) -> bytes:
    return AESGCM(KEY_V3.encode()).encrypt(
        _GCM_NONCE.encode(), json.dumps(payload).encode(), _GCM_AD.encode()
    )


def _tampered_variants(raw: bytes) -> dict[str, bytes]:
    """三种真实破坏形态：改密文 1 字节 / 改 tag 1 字节 / 截断 8 字节。"""
    return {
        "ciphertext_byte_flipped": bytes([raw[0] ^ 0xFF]) + raw[1:],
        "tag_byte_flipped": raw[:-1] + bytes([raw[-1] ^ 0xFF]),
        "truncated_8_bytes": raw[:-8],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "variant",
    ["ciphertext_byte_flipped", "tag_byte_flipped", "truncated_8_bytes"],
)
async def test_decrypt_rejects_tampered_ciphertext(gateway, variant):
    """AES-GCM 自校验：三种破坏都必须抛 `InvalidTag`（受控异常），不许返回半份明文。"""
    raw = _seal(_GCM_PAYLOAD)
    encoded = base64.b64encode(raw).decode()
    control = await gateway.decrypt_callback_data(encoded, _GCM_NONCE, _GCM_AD)
    assert control.out_trade_no == "ORD-R14-GCM", "对照组必须能正常解开（否则下面的红是假象）"

    mutated = _tampered_variants(raw)[variant]
    with pytest.raises(InvalidTag):
        await gateway.decrypt_callback_data(base64.b64encode(mutated).decode(), _GCM_NONCE, _GCM_AD)


@pytest.mark.asyncio
async def test_decrypt_rejects_wrong_associated_data(gateway):
    """AAD 不匹配同样拒收（防"换了 associated_data 还能解"）。"""
    encoded = base64.b64encode(_seal(_GCM_PAYLOAD)).decode()
    with pytest.raises(InvalidTag):
        await gateway.decrypt_callback_data(encoded, _GCM_NONCE, "transaction-tampered")


def test_decrypt_failure_is_converted_to_rejection_by_notify_path(gateway):
    """回调入口把 `InvalidTag` 收敛成 None（→ 400「回调数据无法解密」），不是裸崩/静默接受。

    `PaymentNotifyMixin._decrypt` 是纯静态方法（不需要 db），可以直接调用真实实现的异常
    收敛分支——若这里去掉 try/except，`InvalidTag` 会冒出去，本条变红。
    """

    def _envelope(ciphertext: str) -> dict:
        return {
            "resource": {
                "ciphertext": ciphertext,
                "nonce": _GCM_NONCE,
                "associated_data": _GCM_AD,
            }
        }

    raw = _seal(_GCM_PAYLOAD)
    good = PaymentNotifyMixin._decrypt(gateway, _envelope(base64.b64encode(raw).decode()))
    assert good is not None and good.out_trade_no == "ORD-R14-GCM"

    for name, mutated in _tampered_variants(raw).items():
        assert (
            PaymentNotifyMixin._decrypt(gateway, _envelope(base64.b64encode(mutated).decode()))
            is None
        ), f"{name} 必须走拒收分支（None），不许返回解密结果"
