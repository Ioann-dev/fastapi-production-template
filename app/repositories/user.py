import uuid
from datetime import timedelta

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User, UserRole


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self, *, email: str, password_hash: str, role: UserRole = UserRole.USER
    ) -> User:
        user = User(email=email, password_hash=password_hash, role=role)
        self._session.add(user)
        await self._session.flush()
        await self._session.refresh(user)
        return user

    async def get(self, user_id: uuid.UUID) -> User | None:
        return await self._session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        return await self._session.scalar(select(User).where(User.email == email))

    async def list(self, *, limit: int, offset: int) -> list[User]:
        stmt = select(User).order_by(User.created_at, User.id)
        return list(
            (await self._session.scalars(stmt.limit(limit).offset(offset))).all()
        )

    async def set_password_hash(self, user: User, password_hash: str) -> None:
        user.password_hash = password_hash
        await self._session.flush()

    async def record_failed_login(
        self, user_id: uuid.UUID, *, max_failures: int, lockout: timedelta
    ) -> None:
        """Count a failed attempt; lock the account when the limit is reached.

        One atomic UPDATE, so concurrent guesses cannot slip past the counter.
        The counter restarts after a lock so each lock period allows a fresh
        batch of attempts.
        """
        reaches_limit = User.failed_login_count + 1 >= max_failures
        await self._session.execute(
            update(User)
            .where(User.id == user_id)
            .values(
                failed_login_count=case(
                    (reaches_limit, 0), else_=User.failed_login_count + 1
                ),
                locked_until=case(
                    (reaches_limit, func.now() + lockout), else_=User.locked_until
                ),
                updated_at=User.updated_at,  # bookkeeping must not touch updated_at
            )
            .execution_options(synchronize_session=False)
        )

    async def reset_failed_logins(self, user_id: uuid.UUID) -> None:
        await self._session.execute(
            update(User)
            .where(
                User.id == user_id,
                (User.failed_login_count > 0) | User.locked_until.is_not(None),
            )
            .values(failed_login_count=0, locked_until=None, updated_at=User.updated_at)
            .execution_options(synchronize_session=False)
        )
