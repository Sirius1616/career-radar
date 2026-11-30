"""Postgres-backed request rate limiting."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.security import RateLimitCounter


def window_start(now: datetime, window_seconds: int) -> datetime:
    epoch = int(now.timestamp())
    return datetime.fromtimestamp(epoch - epoch % window_seconds, tz=UTC)


def consume(
    session: Session,
    *,
    bucket: str,
    identity: str,
    limit: int,
    window_seconds: int,
    now: datetime | None = None,
) -> tuple[bool, int, int]:
    moment = now or datetime.now(UTC)
    start = window_start(moment, window_seconds)
    statement = (
        insert(RateLimitCounter)
        .values(
            id=uuid.uuid4(),
            bucket=bucket,
            identity=identity[:255],
            window_start=start,
            count=1,
            created_at=moment,
            updated_at=moment,
        )
        .on_conflict_do_update(
            index_elements=["bucket", "identity", "window_start"],
            set_={"count": RateLimitCounter.count + 1, "updated_at": func.now()},
        )
        .returning(RateLimitCounter.count)
    )
    count = int(session.scalar(statement) or 1)
    retry_after = max(1, int((start + timedelta(seconds=window_seconds) - moment).total_seconds()))
    return count <= limit, count, retry_after
