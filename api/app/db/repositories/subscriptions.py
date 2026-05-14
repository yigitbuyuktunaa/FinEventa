"""Repository for Subscription model.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or router) own the transaction.
"""

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Subscription
from app.exceptions import NotFoundError

# Active-equivalent statuses used by get_active_by_user.
_ACTIVE_STATUSES = ("active", "trialing")


class SubscriptionRepository:
    """Data access layer for the subscriptions table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, user_id: int, tier: str, status: str) -> Subscription:
        """Insert a new subscription row and return it with the generated id.

        stripe_customer_id and stripe_subscription_id are left null on creation;
        they are backfilled by update_from_stripe once Stripe confirms the
        subscription.

        The caller must commit the session.
        """
        subscription = Subscription(user_id=user_id, tier=tier, status=status)
        self._session.add(subscription)
        await self._session.flush()
        await self._session.refresh(subscription)
        return subscription

    async def get_by_id(self, subscription_id: int) -> Subscription | None:
        """Return the Subscription with the given primary key, or None."""
        stmt = select(Subscription).where(Subscription.id == subscription_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_active_by_user(self, user_id: int) -> Subscription | None:
        """Return the active or trialing subscription for a user, or None.

        At most one subscription should be in an active-equivalent state at any
        given time; scalar_one_or_none raises MultipleResultsFound if that
        invariant is broken, which surfaces a bug early.
        """
        stmt = select(Subscription).where(
            Subscription.user_id == user_id,
            Subscription.status.in_(_ACTIVE_STATUSES),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_stripe_subscription_id(self, stripe_id: str) -> Subscription | None:
        """Return the Subscription matching the Stripe subscription ID, or None.

        Used by webhook handlers to look up the local row when Stripe sends an
        invoice or subscription update event.  The lookup is idempotent: the
        same stripe_id always returns the same row.
        """
        stmt = select(Subscription).where(
            Subscription.stripe_subscription_id == stripe_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def update_from_stripe(
        self,
        stripe_id: str,
        status: str,
        current_period_end: datetime | None,
        tier: str | None = None,
    ) -> None:
        """Apply a Stripe webhook payload to the matching subscription row.

        Only non-None fields are updated.  tier is optional because most
        webhook events do not change the tier -- only plan-change events do.

        The caller must commit the session.
        """
        values: dict[str, object] = {
            "status": status,
            "current_period_end": current_period_end,
        }
        if tier is not None:
            values["tier"] = tier

        stmt = (
            update(Subscription)
            .where(Subscription.stripe_subscription_id == stripe_id)
            .values(**values)
        )
        result: CursorResult[tuple[()]] = await self._session.execute(stmt)  # type: ignore[assignment]
        if result.rowcount == 0:
            raise NotFoundError(f"Subscription with stripe_subscription_id={stripe_id} not found")
