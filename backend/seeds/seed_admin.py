# backend/seeds/seed_admin.py — 后台账号种子（幂等）
"""用法：SEED_ADMIN_PASSWORD=... python -m backend.seeds.seed_admin

创建：admin（超管）、staff01（运营专员），两者使用**同一口令来源**。
已存在同用户名则跳过（幂等）。

X-01（2026-12-06 终审 P0）：口令**不再写死在仓库里**。
- 生产：`is_production_env` 直接拒跑（生产账号应由 .env 注入强口令后手工创建/改密）；
- 开发/测试：读 `SEED_ADMIN_PASSWORD`；未设置时回落 `DEV_SEED_PASSWORD`
  （仅本地可猜口令；该值不是任何生产口令，且不在 `.env` 生产中复用）。
"""

from backend.common.security import hash_password
from backend.database import get_session
from backend.domain.admin.models import AdminUser
from backend.domain.admin.repository import AdminUserRepository

#: 本地/测试专用回落口令。**只允许开发态**；生产模式在 `seed()` 入口直接拒跑。
#: 改成非空明文是故意的：本地一条命令能起服务；但它与任何生产口令无关。
DEV_SEED_PASSWORD = "dmkwords-dev-only"

SEED_ACCOUNTS = [
    {
        "username": "admin",
        "display_name": "超级管理员",
        "role": AdminUser.ROLE_SUPER_ADMIN,
    },
    {
        "username": "staff01",
        "display_name": "运营专员01",
        "role": AdminUser.ROLE_STAFF,
    },
]


def _password() -> str:
    """种子口令来源：`SEED_ADMIN_PASSWORD` 优先，开发态回落 `DEV_SEED_PASSWORD`。"""
    from backend.config import get_settings

    # `getattr`：旧用例用 SimpleNamespace 桩 settings（没有新键）也要能跑
    return (getattr(get_settings(), "SEED_ADMIN_PASSWORD", "") or "").strip() or DEV_SEED_PASSWORD


def seed() -> list[str]:
    # C-1/2（外部审计 20260903）：生产模式拒绝播种——防止默认弱口令超管进生产；
    # 生产口令经 .env 环境变量注入后手工建号（或改密），不走本脚本。
    # P1-12（2026-10-09 审查）：判据从 `DEBUG` 改为 **`APP_ENV`**——与 `validate_production`
    # 同一个开关。原先 `.env.example` 默认 `DEBUG=true`：操作员照抄模板 + 设 APP_ENV=production
    # 就能把弱口令超管播种进生产（启动校验也不拦，它只看支付/短信/CORS/SECRET_KEY）。
    # 第八轮审查 P2-15：判据改为 `is_production_env`（**唯一来源**）——原先写死
    # `== "production"`，`APP_ENV=prod`（拼错）时默认弱口令超管照样播种进"生产"。
    from backend.config import get_settings, is_production_env

    if is_production_env(get_settings().APP_ENV):
        raise RuntimeError(
            "生产环境禁止播种默认口令（默认账号）——请用 .env 的 SEED_ADMIN_PASSWORD 注入强口令后手工建号/改密"
        )
    password = _password()
    db = get_session()
    created: list[str] = []
    try:
        repo = AdminUserRepository(db)
        for account in SEED_ACCOUNTS:
            if repo.get_by_username(account["username"]):
                continue
            repo.create(
                AdminUser(
                    username=account["username"],
                    password_hash=hash_password(password),
                    display_name=account["display_name"],
                    role=account["role"],
                    status=AdminUser.STATUS_ACTIVE,
                )
            )
            created.append(account["username"])
        db.commit()
        return created
    finally:
        db.close()


if __name__ == "__main__":
    result = seed()
    print(f"账号种子完成，新建: {result or '无（均已存在）'}")
