# Import all models so Alembic can detect them
import os
import sys
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from backend.common.admin_notification_models import AdminNotification  # noqa: E402, F401

# Import domain models to register them with Base.metadata
# （新域模型落地时在此追加 import）
from backend.common.notification_models import (  # noqa: E402, F401
    DeadLetter,
    Notification,
    TaskRunLog,
)
from backend.database import Base  # noqa: E402
from backend.domain.activity.models import (  # noqa: E402, F401
    Activity,
    ActivityEnrollment,
    ActivityVisitorEnrollment,
)
from backend.domain.admin.media_models import (  # noqa: E402, F401
    MediaCensus,
    MediaTrashEntry,
)
from backend.domain.admin.models import (  # noqa: E402, F401
    AdminUser,
    AuditLog,
    SystemConfig,
    SystemMetric,
)
from backend.domain.billing.models import Deposit, DepositLedger  # noqa: E402, F401
from backend.domain.catalog.models import Book, BookCopy, QuizQuestion  # noqa: E402, F401
from backend.domain.catalog.operation_slots import OperationSlot  # noqa: E402, F401
from backend.domain.circulation.models import BorrowRecord  # noqa: E402, F401
from backend.domain.growth.models import (  # noqa: E402, F401
    CheckinStreakRecord,
    ChildGrowthState,
    MilestoneAward,
    PointLedger,
    QuizAttempt,
    WordsLedger,
)
from backend.domain.identity.models import (  # noqa: E402, F401
    Child,
    ObservationReport,
    Order,
    Parent,
    RefundRequest,
    TransferRequest,
    WithdrawalRequest,
)
from backend.domain.identity.payment_models import PaymentReconciliation  # noqa: E402, F401
from backend.domain.reading.models import (  # noqa: E402, F401
    CheckIn,
    DictionaryWord,
    Favorite,
    PlaybackTrace,
    ReadingProgress,
    Reservation,
    Vocabulary,
)
from backend.domain.reading_circle.models import CircleLike, CirclePost  # noqa: E402, F401

# this is the Alembic Config object
config = context.config

# DATABASE_URL env 显式优先（CI）；否则回落 backend 配置（.env，开发机）
db_url = os.environ.get("DATABASE_URL")
if not db_url:
    from backend.config import get_settings  # noqa: E402

    db_url = get_settings().database_url
# 2026-12-08：`database_url` 现为 SQLAlchemy URL 对象（密码字符由 URL.create 转义）。
# configparser 只接受字符串且会用 `%` 做插值 → 先渲染成字符串，再把 `%` 转义成 `%%`。
if not isinstance(db_url, str):
    db_url = db_url.render_as_string(hide_password=False)
config.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))

# Interpret the config file for Python logging
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Set target metadata to our Base
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        # 与 online 分支同口径（P3 第一百一十四批）
        compare_server_default=True,
        compare_type=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        # P3 门禁族（2026-10-22 第一百一十四批）：原先没开这两项 → `alembic check`
        # **看不见 server_default 与列类型的漂移**（模型侧有 7 处 server_default）。
        # 开了之后 gate [6] 的 `alembic check` 才真的覆盖「模型 vs 库」全貌。
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_server_default=True,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
