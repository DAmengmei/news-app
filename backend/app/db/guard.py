"""测试数据库保护：任何测试入口都不得连接业务库。"""

from __future__ import annotations

from sqlalchemy.engine import make_url


class UnsafeTestDatabaseError(RuntimeError):
    """测试库配置不安全时抛出。"""


def assert_safe_test_database(test_url: str | None, business_url: str) -> str:
    """校验 TEST_DATABASE_URL 与业务库隔离，返回通过校验的测试库名。"""
    if not test_url:
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL 未配置，拒绝运行测试")
    try:
        test = make_url(test_url)
        business = make_url(business_url)
    except Exception as exc:  # noqa: BLE001
        raise UnsafeTestDatabaseError("数据库 URL 无法解析，拒绝运行测试") from exc

    if test.drivername != "postgresql+asyncpg":
        raise UnsafeTestDatabaseError("测试库必须使用 PostgreSQL + asyncpg 驱动")
    if test.get_backend_name() != business.get_backend_name():
        raise UnsafeTestDatabaseError("测试库与业务库必须使用相同数据库后端")

    test_name = test.database or ""
    business_name = business.database or ""
    if not test_name.endswith("_test"):
        raise UnsafeTestDatabaseError(f"测试库名必须以 _test 结尾（当前：{test_name!r}）")
    if test_name == business_name:
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL 指向了业务库，拒绝运行测试")
    return test_name


def main() -> None:
    from app.config import get_settings

    settings = get_settings()
    name = assert_safe_test_database(settings.test_database_url, settings.database_url)
    print(f"test database guard OK: {name}")


if __name__ == "__main__":
    main()
