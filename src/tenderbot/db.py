"""Storage: users, their filters, seen tenders, matches and the feed position.

SQLite by default; nothing here is SQLite-only except the duplicate-ignoring insert, which
picks the dialect at run time.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    ColumnElement,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    and_,
    delete,
    event,
    func,
    select,
    type_coerce,
    update,
)
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tenderbot.matcher import Filter
from tenderbot.models import Tender, parse_tender

INSTANT = "instant"
DIGEST = "digest"


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime | None) -> datetime | None:
    """SQLite hands datetimes back naive; everything is stored in UTC, so say so."""
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012


class User(Base):
    __tablename__ = "users"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    mode: Mapped[str] = mapped_column(String(16), default=INSTANT)
    digest_hour: Mapped[int] = mapped_column(Integer, default=9)
    last_digest: Mapped[date | None] = mapped_column(Date, default=None)


class FilterRow(Base):
    __tablename__ = "filters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.chat_id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    keywords: Mapped[list[str]] = mapped_column(JSON, default=list)
    minus_words: Mapped[list[str]] = mapped_column(JSON, default=list)
    cpv_prefixes: Mapped[list[str]] = mapped_column(JSON, default=list)
    regions: Mapped[list[str]] = mapped_column(JSON, default=list)
    min_amount: Mapped[float | None] = mapped_column(Float, default=None)
    max_amount: Mapped[float | None] = mapped_column(Float, default=None)

    def to_filter(self) -> Filter:
        return Filter(
            keywords=tuple(self.keywords),
            minus_words=tuple(self.minus_words),
            cpv_prefixes=tuple(self.cpv_prefixes),
            regions=tuple(self.regions),
            min_amount=self.min_amount,
            max_amount=self.max_amount,
        )


class TenderRow(Base):
    __tablename__ = "tenders"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tender_id: Mapped[str] = mapped_column(String(32), index=True)
    seen_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    end_date: Mapped[datetime | None] = mapped_column(default=None)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)

    def to_tender(self) -> Tender:
        return parse_tender(self.payload)


class Match(Base):
    __tablename__ = "matches"
    __table_args__ = (UniqueConstraint("user_id", "tender_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.chat_id", ondelete="CASCADE"))
    filter_id: Mapped[int | None] = mapped_column(
        ForeignKey("filters.id", ondelete="SET NULL"), default=None
    )
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(default=None)


class FeedState(Base):
    __tablename__ = "feed_state"

    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    offset: Mapped[str] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


# Engine and schema.


def _sqlite_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
    # SQLite ignores ON DELETE CASCADE / SET NULL unless asked on every connection.
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def make_engine(url: str) -> AsyncEngine:
    parsed = make_url(url)
    sqlite = parsed.get_backend_name() == "sqlite"
    if sqlite and parsed.database not in (None, "", ":memory:"):
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_async_engine(url)
    if sqlite:
        event.listen(engine.sync_engine, "connect", _sqlite_foreign_keys)
    return engine


async def init_db(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


def _insert_ignore(session: AsyncSession, table: type[Base]):
    dialect = session.bind.dialect.name if session.bind else "sqlite"
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert(table).on_conflict_do_nothing()


# Users.


async def get_user(session: AsyncSession, chat_id: int) -> User:
    user = await session.get(User, chat_id)
    if user is None:
        user = User(chat_id=chat_id)
        session.add(user)
        await session.flush()
    return user


async def set_paused(session: AsyncSession, chat_id: int, paused: bool) -> None:
    (await get_user(session, chat_id)).paused = paused


async def set_mode(session: AsyncSession, chat_id: int, mode: str, hour: int | None = None) -> None:
    user = await get_user(session, chat_id)
    user.mode = mode
    if hour is not None:
        user.digest_hour = hour


# Filters.


async def add_filter(session: AsyncSession, chat_id: int, f: Filter) -> int:
    await get_user(session, chat_id)
    row = FilterRow(
        user_id=chat_id,
        keywords=list(f.keywords),
        minus_words=list(f.minus_words),
        cpv_prefixes=list(f.cpv_prefixes),
        regions=list(f.regions),
        min_amount=f.min_amount,
        max_amount=f.max_amount,
    )
    session.add(row)
    await session.flush()
    return row.id


async def list_filters(session: AsyncSession, chat_id: int) -> Sequence[FilterRow]:
    rows = await session.scalars(
        select(FilterRow).where(FilterRow.user_id == chat_id).order_by(FilterRow.id)
    )
    return rows.all()


async def delete_filter(session: AsyncSession, chat_id: int, filter_id: int) -> bool:
    """Delete a user's filter and whatever it matched that was not delivered yet."""
    owned = await session.scalar(
        select(FilterRow.id).where(FilterRow.id == filter_id, FilterRow.user_id == chat_id)
    )
    if owned is None:
        return False
    await session.execute(
        delete(Match).where(Match.filter_id == filter_id, Match.sent_at.is_(None))
    )
    await session.execute(delete(FilterRow).where(FilterRow.id == filter_id))
    return True


@dataclass(frozen=True)
class ActiveFilter:
    user_id: int
    filter_id: int
    filter: Filter


async def active_filters(session: AsyncSession) -> list[ActiveFilter]:
    rows = await session.scalars(
        select(FilterRow).join(User).where(User.paused.is_(False)).order_by(FilterRow.id)
    )
    return [ActiveFilter(r.user_id, r.id, r.to_filter()) for r in rows]


# Tenders and matches.


async def known_tender_ids(session: AsyncSession, ids: Iterable[str]) -> set[str]:
    ids = list(ids)
    if not ids:
        return set()
    return set(await session.scalars(select(TenderRow.id).where(TenderRow.id.in_(ids))))


async def save_tender(session: AsyncSession, tender: Tender, payload: dict[str, Any]) -> None:
    await session.execute(
        _insert_ignore(session, TenderRow).values(
            id=tender.id,
            tender_id=tender.tender_id,
            seen_at=utcnow(),
            end_date=as_utc(tender.end_date),
            payload=payload,
        )
    )


async def add_match(
    session: AsyncSession,
    user_id: int,
    filter_id: int,
    tender_id: str,
    *,
    sent: bool = False,
) -> bool:
    """Record a match; False if the user already had this tender."""
    now = utcnow()
    result = await session.execute(
        _insert_ignore(session, Match).values(
            user_id=user_id,
            filter_id=filter_id,
            tender_id=tender_id,
            created_at=now,
            sent_at=now if sent else None,
        )
    )
    return result.rowcount > 0


def _open_at(now: datetime, days: int = 14) -> ColumnElement[bool]:
    """Seen in the last `days` and still taking offers at `now`."""
    return and_(
        TenderRow.seen_at >= as_utc(now) - timedelta(days=days),
        (TenderRow.end_date.is_(None)) | (TenderRow.end_date > as_utc(now)),
    )


async def open_tender_ids(session: AsyncSession, now: datetime) -> set[str]:
    return set(await session.scalars(select(TenderRow.id).where(_open_at(now))))


async def open_payloads(session: AsyncSession, now: datetime) -> dict[str, Any]:
    """Payloads of the open tenders by id, for `decode_tender`.

    They are not decoded here: thousands of them would hold up the event loop.
    """
    rows = await session.execute(
        select(TenderRow.id, type_coerce(TenderRow.payload, String)).where(_open_at(now))
    )
    return {tender_id: payload for tender_id, payload in rows}


def decode_tender(payload: Any) -> Tender:
    # Some database drivers decode JSON on their own.
    return parse_tender(json.loads(payload) if isinstance(payload, str) else payload)


async def delete_ended_tenders(
    session: AsyncSession, now: datetime, *, days: int = 30, limit: int = 500
) -> int:
    """Delete up to `limit` tenders that ended and were seen over `days` ago, with matches."""
    old = (
        select(TenderRow.id)
        .where(
            TenderRow.seen_at < as_utc(now) - timedelta(days=days),
            TenderRow.end_date < as_utc(now),
        )
        .limit(limit)
    )
    ids = list(await session.scalars(old))
    if ids:
        await session.execute(delete(Match).where(Match.tender_id.in_(ids)))
        await session.execute(delete(TenderRow).where(TenderRow.id.in_(ids)))
    return len(ids)


@dataclass(frozen=True)
class PendingMatch:
    match_id: int
    user_id: int
    tender: Tender


async def pending_matches(
    session: AsyncSession, *, mode: str, user_id: int | None = None
) -> list[PendingMatch]:
    """Unsent matches of active users in the given delivery mode, oldest first."""
    query = (
        select(Match.id, Match.user_id, TenderRow)
        .join(TenderRow, Match.tender_id == TenderRow.id)
        .join(User, Match.user_id == User.chat_id)
        .where(Match.sent_at.is_(None), User.paused.is_(False), User.mode == mode)
        .order_by(Match.id)
    )
    if user_id is not None:
        query = query.where(Match.user_id == user_id)
    rows = await session.execute(query)
    return [PendingMatch(mid, uid, row.to_tender()) for mid, uid, row in rows]


async def mark_sent(session: AsyncSession, match_ids: Iterable[int]) -> None:
    ids = list(match_ids)
    if ids:
        await session.execute(update(Match).where(Match.id.in_(ids)).values(sent_at=utcnow()))


async def users_due_for_digest(session: AsyncSession, today: date, hour: int) -> list[int]:
    rows = await session.scalars(
        select(User.chat_id).where(
            User.mode == DIGEST,
            User.paused.is_(False),
            User.digest_hour <= hour,
            (User.last_digest.is_(None)) | (User.last_digest < today),
        )
    )
    return list(rows)


async def mark_digest_done(session: AsyncSession, chat_id: int, today: date) -> None:
    (await get_user(session, chat_id)).last_digest = today


async def matches_since(
    session: AsyncSession, chat_id: int, since: datetime
) -> list[tuple[datetime, Tender]]:
    rows = await session.execute(
        select(Match.created_at, TenderRow)
        .join(TenderRow, Match.tender_id == TenderRow.id)
        .where(Match.user_id == chat_id, Match.created_at >= as_utc(since))
        .order_by(Match.created_at.desc())
    )
    return [(as_utc(created), row.to_tender()) for created, row in rows]


async def count_matches(session: AsyncSession, chat_id: int) -> int:
    return await session.scalar(
        select(func.count()).select_from(Match).where(Match.user_id == chat_id)
    )


# Feed position.

FEED_KEY = "tenders"


async def get_offset(session: AsyncSession) -> str | None:
    state = await session.get(FeedState, FEED_KEY)
    return state.offset if state else None


async def set_offset(session: AsyncSession, offset: str) -> None:
    state = await session.get(FeedState, FEED_KEY)
    if state is None:
        session.add(FeedState(key=FEED_KEY, offset=offset))
    else:
        state.offset = offset
