"""Перевірки без БД: специфікація, мапування, SQL та фіксована міграція."""
import ast
from io import StringIO
from pathlib import Path
import re

from alembic import command
from alembic.config import Config
from sqlalchemy import ForeignKeyConstraint, CheckConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import configure_mappers
from sqlalchemy.schema import CreateTable, CreateIndex

from pasture_db.models import Base, Measurement, StationDeployment

ROOT = Path(__file__).resolve().parents[1]


def specification():
    text = (ROOT / "03-database-specification.md").read_text(encoding="utf-8")
    sections = list(re.finditer(r"^## (\d+)\. ([a-z_]+)", text, re.M))
    for n, match in enumerate(sections):
        content = text[match.end():sections[n+1].start() if n+1 < len(sections) else len(text)]
        table = re.search(r"^\| Поле \|.*?(?=\n\n)", content, re.M | re.S).group()
        fields = [[c.strip() for c in row.split("|")[1:-1]][:3] for row in table.splitlines()[2:]]
        yield match[2], fields


def test_orm_matches_all_specification_columns():
    expected = dict(specification())
    assert len(expected) == len(Base.metadata.tables) == 15
    assert sum(len(t.columns) for t in Base.metadata.tables.values()) == 156
    dialect = postgresql.dialect(paramstyle="named")
    for name, fields in expected.items():
        table = Base.metadata.tables["public." + name]
        assert list(table.columns.keys()) == [c[0] for c in fields]
        for col, sqltype, nulls in fields:
            actual = table.c[col]
            rendered = re.sub(r"\s+", "", str(actual.type.compile(dialect=dialect)).lower())
            wanted = sqltype.replace(" ", "")
            if rendered == "timestampwithtimezone":
                rendered = "timestamptz"
            assert rendered == wanted, (name, col, rendered, wanted)
            assert actual.nullable == (not nulls.startswith("NN"))
            assert actual.primary_key == ("PK" in nulls)


def test_relationship_mappers_and_restrict_foreign_keys():
    configure_mappers()
    for table in Base.metadata.tables.values():
        for constraint in table.constraints:
            assert constraint.name is not None
            if isinstance(constraint, ForeignKeyConstraint):
                assert constraint.ondelete == constraint.onupdate == "RESTRICT"
        for column in table.columns:
            if str(column.type).startswith("DATETIME"):
                assert column.type.timezone
                assert any(isinstance(c, CheckConstraint) and f"isfinite({column.name})" in str(c.sqltext)
                           for c in table.constraints)


def test_measurement_identity_and_exclusion_constraint():
    unique = {tuple(col.name for col in c.columns) for c in Measurement.__table__.constraints
              if isinstance(c, UniqueConstraint)}
    assert ("station_id", "boot_id", "sample_seq", "metric_code") in unique
    assert any(isinstance(c, postgresql.ExcludeConstraint) for c in StationDeployment.__table__.constraints)
    assert any(tuple(c.name for c in i.columns) == ("farm_id", "ingest_revision", "id")
               for i in Measurement.__table__.indexes)


def test_offline_migration_matches_orm_ddl():
    output = StringIO()
    config = Config(str(ROOT / "alembic.ini"), output_buffer=output)
    command.upgrade(config, "head", sql=True)
    sql = output.getvalue()
    normalize = lambda value: re.sub(r"\s+", " ", value).strip().rstrip(";")
    def table_parts(value):
        # PostgreSQL не надає порядку CHECK семантичного значення.
        parts = re.split(r", (?=CONSTRAINT )", normalize(value)[:-1].strip())
        return parts[0], set(parts[1:])
    actual = {}
    for ddl, name in re.findall(r"(CREATE TABLE public\.(\w+)\s*\(.*?\);)", sql, re.S):
        actual[name] = normalize(ddl)
    dialect = postgresql.dialect(paramstyle="named")
    for table in Base.metadata.sorted_tables:
        assert table_parts(actual[table.name]) == table_parts(str(CreateTable(table).compile(dialect=dialect)))
        for index in table.indexes:
            assert normalize(str(CreateIndex(index).compile(dialect=dialect))) in normalize(sql)
    assert "CREATE EXTENSION IF NOT EXISTS btree_gist" in sql
    assert "INSERT INTO public.measurement_types" in sql
    assert "EXCLUDE USING gist" in sql


def test_python_sources_parse():
    files = list((ROOT / "src").rglob("*.py")) + list((ROOT / "alembic").rglob("*.py")) + list((ROOT / "tests").rglob("*.py"))
    for path in files:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
