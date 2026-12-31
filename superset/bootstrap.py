"""Идемпотентная инициализация admin-пользователя и подключения ClickHouse в Superset."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote_plus

from superset.app import create_app


def ensure_admin(app: Any) -> None:
    """Создать admin-пользователя из env, если его ещё нет."""

    security_manager = app.appbuilder.sm
    username = os.environ["SUPERSET_ADMIN_USER"]
    if security_manager.find_user(username=username) is not None:
        return

    role = security_manager.find_role("Admin")
    if role is None:
        raise RuntimeError("Superset Admin role is missing after `superset init`.")
    created = security_manager.add_user(
        username=username,
        first_name="Taxi",
        last_name="Analytics Admin",
        email=os.environ["SUPERSET_ADMIN_EMAIL"],
        role=role,
        password=os.environ["SUPERSET_ADMIN_PASSWORD"],
    )
    if not created:
        raise RuntimeError("Superset could not create the configured admin user.")


def clickhouse_uri() -> str:
    """Собрать SQLAlchemy URI диалекта ``clickhouse-connect`` (``clickhousedb://``)."""

    username = quote_plus(os.environ.get("CLICKHOUSE_USER", "default"))
    password = os.environ.get("CLICKHOUSE_PASSWORD", "")
    auth = f"{username}:{quote_plus(password)}"
    host = os.environ.get("CLICKHOUSE_HOST", "clickhouse")
    port = os.environ.get("CLICKHOUSE_PORT", "8123")
    database = quote_plus(os.environ.get("CLICKHOUSE_DATABASE", "taxi"))
    return f"clickhousedb://{auth}@{host}:{port}/{database}"


def ensure_clickhouse_database() -> None:
    """Создать или обновить подключение ClickHouse в metadata DB."""

    from superset.extensions import db
    from superset.models.core import Database

    name = os.environ.get("SUPERSET_CLICKHOUSE_NAME", "Taxi ClickHouse")
    database = db.session.query(Database).filter_by(database_name=name).one_or_none()
    if database is None:
        database = Database(database_name=name)
        db.session.add(database)
    database.sqlalchemy_uri = clickhouse_uri()
    database.expose_in_sqllab = True
    database.allow_ctas = True
    database.allow_run_async = False
    db.session.commit()


def main() -> None:
    """Выполнить bootstrap внутри app context Superset."""

    app = create_app()
    with app.app_context():
        ensure_admin(app)
        ensure_clickhouse_database()
    print("[superset] admin and ClickHouse connection are ready")


if __name__ == "__main__":
    main()
