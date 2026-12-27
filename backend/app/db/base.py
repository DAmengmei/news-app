"""SQLAlchemy 声明式基类；M1-02 的模型将继承它。"""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
