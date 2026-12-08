"""Безпечна діагностика з'єднання, міграції та 15 таблиць."""
import argparse
import sys

from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError

from .config import ConfigurationError
from .database import Database
from .models import Base


def main():
    parser = argparse.ArgumentParser(description="Перевірка PostgreSQL ЛБ №2")
    parser.add_argument("command", choices=["check", "schema"])
    args = parser.parse_args()
    if args.command == "schema":
        for table in Base.metadata.sorted_tables:
            print(f"{table.fullname}: {len(table.columns)} полів")
        return 0
    try:
        with Database() as db, db.transaction() as session:
            connection = session.connection()
            actual = set(inspect(connection).get_table_names(schema="public"))
            required = {t.name for t in Base.metadata.tables.values()}
            missing = sorted(required - actual)
            extension = session.scalar(text("SELECT extname FROM pg_extension WHERE extname='btree_gist'"))
            revision = None
            if "alembic_version" in actual:
                revision = session.scalar(text("SELECT version_num FROM public.alembic_version"))
            print(f"PostgreSQL доступний; timezone={session.scalar(text('SHOW timezone'))}")
            print(f"Таблиць проєкту: {len(required)-len(missing)}/15; btree_gist={bool(extension)}; ревізія={revision}")
            if missing:
                print("Відсутні таблиці: " + ", ".join(missing), file=sys.stderr)
            return 0 if not missing and extension and revision == "0001_initial" else 1
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
    except SQLAlchemyError:
        print("PostgreSQL недоступний або бракує прав. Перевірте сервер, порт, ролі та змінні оточення; DSN приховано.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
