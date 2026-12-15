from enum import StrEnum

from sqlalchemy import Enum


def string_enum(enum_cls: type[StrEnum], name: str) -> Enum:
    """Portable enum: VARCHAR plus a CHECK constraint (easy to migrate)."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=20,
        values_callable=lambda e: [m.value for m in e],
    )
