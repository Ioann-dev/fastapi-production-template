"""Operator commands. Administrators are never created by the public API.

uv run python -m app.cli create-admin --email admin@example.com
uv run python -m app.cli assign-legacy-tasks --email alice@example.com
"""

import argparse
import asyncio
import getpass
import sys

from sqlalchemy import update

from app.core.config import Settings, get_settings
from app.core.security import PasswordManager
from app.db.session import create_engine, create_session_factory
from app.models import Task, UserRole
from app.repositories.refresh_token import RefreshTokenRepository
from app.repositories.user import UserRepository
from app.schemas.auth import RegisterRequest
from app.services.auth import AuthService


async def create_admin(settings: Settings, email: str, password: str) -> None:
    # Reuse the registration schema so operators get the same validation.
    data = RegisterRequest(email=email, password=password)
    engine = create_engine(settings)
    try:
        async with create_session_factory(engine)() as session:
            service = AuthService(
                session,
                UserRepository(session),
                RefreshTokenRepository(session),
                PasswordManager(settings),
                settings,
            )
            await service.create_user(data.email, data.password, UserRole.ADMIN)
    finally:
        await engine.dispose()


async def assign_legacy_tasks(settings: Settings, email: str) -> int:
    """Give every ownerless (pre-authentication) task to one user."""
    engine = create_engine(settings)
    try:
        async with create_session_factory(engine)() as session:
            user = await UserRepository(session).get_by_email(email.strip().lower())
            if user is None:
                raise SystemExit(f"No user with email {email!r}.")
            result = await session.execute(
                update(Task).where(Task.owner_id.is_(None)).values(owner_id=user.id)
            )
            await session.commit()
            return result.rowcount  # type: ignore[attr-defined,no-any-return]
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("create-admin", "assign-legacy-tasks"):
        sub.add_parser(name).add_argument("--email", required=True)
    args = parser.parse_args(argv)
    settings = get_settings()

    if args.command == "create-admin":
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Repeat password: "):
            sys.exit("Passwords do not match.")
        asyncio.run(create_admin(settings, args.email, password))
        print("Administrator created.")
    else:
        count = asyncio.run(assign_legacy_tasks(settings, args.email))
        print(f"Assigned {count} task(s).")


if __name__ == "__main__":
    main()
