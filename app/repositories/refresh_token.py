import uuid
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RefreshToken


class RefreshTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self,
        *,
        user_id: uuid.UUID,
        family_id: uuid.UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> None:
        self._session.add(
            RefreshToken(
                user_id=user_id,
                family_id=family_id,
                token_hash=token_hash,
                expires_at=expires_at,
            )
        )
        await self._session.flush()

    async def consume(self, token_hash: str) -> RefreshToken | None:
        """Atomically revoke a valid token and return it.

        A single conditional UPDATE is the concurrency guard: when two requests
        present the same token, PostgreSQL serializes them on the row lock and
        the second one re-checks `revoked_at IS NULL`, matches nothing and gets
        None. There is no read-then-write window to race through.
        """
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.token_hash == token_hash,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > func.now(),
            )
            .values(revoked_at=func.now())
            .returning(RefreshToken)
            .execution_options(synchronize_session=False)
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        return await self._session.scalar(
            stmt.execution_options(populate_existing=True)
        )

    async def revoke_family(self, family_id: uuid.UUID) -> None:
        await self._session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=func.now())
            .execution_options(synchronize_session=False)
        )

    async def has_active_session(self, family_id: uuid.UUID) -> bool:
        """True while the login session still holds a usable refresh token."""
        stmt = select(
            select(RefreshToken.id)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > func.now(),
            )
            .exists()
        )
        return bool(await self._session.scalar(stmt))
