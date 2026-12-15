# backend/common/system_actor.py — 系统动作的审计 actor（调度器自动任务等）
"""`publish_audit` 需要一个带 `id`/`display_name` 的 actor；调度器没有登录管理员。

口径：`actor_id=0` 表示"系统自动流转"（`probe_orphans.py` 已把 0 当哨兵，不当作孤儿），
`display_name` 写清具体来源（如"系统任务"），审计页能一眼分辨"人做的"与"机器做的"。
"""

from __future__ import annotations

import types

SYSTEM_ACTOR_NAME = "系统任务"


def system_actor(name: str = SYSTEM_ACTOR_NAME):
    return types.SimpleNamespace(id=0, display_name=name)
