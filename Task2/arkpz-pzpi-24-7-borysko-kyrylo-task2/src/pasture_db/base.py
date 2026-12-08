"""Спільна декларативна основа та стабільні імена обмежень."""
from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.sql.schema import BLANK_SCHEMA


class Base(DeclarativeBase):
    metadata = MetaData(schema="public", naming_convention={
        "pk": "pk_%(table_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
    })


def comparison_metadata():
    """public == default schema: нормалізація лише для Alembic reflection.

    PostgreSQL приховує public у pg_get_constraintdef, коли вона в search_path.
    Без нормалізації Alembic пропонує видалити/створити ті самі FK повторно.
    Колонки, цілі FK, опції RESTRICT, CHECK та індекси не відкидаються.
    """
    result = MetaData(naming_convention=Base.metadata.naming_convention)
    for table in Base.metadata.sorted_tables:
        table.to_metadata(result, schema=None, referred_schema_fn=lambda *_: BLANK_SCHEMA)
    return result
