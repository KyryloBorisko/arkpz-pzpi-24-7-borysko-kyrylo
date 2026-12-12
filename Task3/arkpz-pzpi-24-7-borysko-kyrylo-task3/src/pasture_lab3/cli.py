"""Локальні команди; секрети вводяться getpass, не аргументами командного рядка."""
import argparse
from getpass import getpass
import sys
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from pasture_db.database import Database
from pasture_db.models import User
from pasture_db.api_errors import ApiError
from .config import configured_url
from .core_reference import check_core
from .services import bootstrap_operator, revoke_user_tokens


def main(argv=None, *, database_factory=Database, password_reader=getpass):
    parser = argparse.ArgumentParser(description="ЛБ №3: локальна інфраструктура")
    sub = parser.add_subparsers(dest="command", required=True)
    bootstrap = sub.add_parser("bootstrap-operator")
    bootstrap.add_argument("--email", required=True)
    bootstrap.add_argument("--display-name")
    bootstrap.add_argument("--existing-user", action="store_true")
    revoke = sub.add_parser("revoke-tokens")
    revoke.add_argument("--operator-email", required=True)
    revoke.add_argument("--user-email", required=True)
    sub.add_parser("check-core")
    args = parser.parse_args(argv)
    try:
        check_core()
        if args.command == "check-core":
            print("Локальна залежність Task2 незмінна.")
            return 0
        with database_factory(configured_url()) as database, database.transaction() as session:
            if args.command == "bootstrap-operator":
                user = session.scalar(select(User).where(User.email == args.email.strip().lower()))
                if args.existing_user and user is None:
                    raise ValueError("Існуючого користувача не знайдено.")
                if user is not None and not args.existing_user:
                    raise ValueError("Для чинного облікового запису потрібен --existing-user; пароль не змінюється.")
                password = None
                if user is None:
                    password = password_reader("Пароль нового оператора (12+ символів): ")
                    if password != password_reader("Повторіть пароль: "):
                        raise ValueError("Паролі не збігаються.")
                user, created = bootstrap_operator(session, email=args.email, display_name=args.display_name, password=password)
                message = f"Системний оператор {'створений' if created else 'вже налаштований'}: {user.id}"
            else:
                actor = session.scalar(select(User).where(User.email == args.operator_email.strip().lower()))
                target = session.scalar(select(User).where(User.email == args.user_email.strip().lower()))
                if actor is None or target is None:
                    raise ValueError("Обліковий запис не знайдено.")
                state = revoke_user_tokens(session, actor_id=actor.id, user_id=target.id)
                message = f"Токени відкликано; мінімальний iat нового токена: {state.token_cutoff} (UTC Unix seconds)."
        # Успіх друкуємо лише після commit.
        print(message)
        return 0
    except (ValueError, ApiError) as exc:
        print(getattr(exc, "message", None) or str(exc), file=sys.stderr)
        return 1
    except SQLAlchemyError:
        print("Помилка PostgreSQL; транзакцію відкочено. Перевірте підключення, міграції та права.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
