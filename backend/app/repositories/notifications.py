"""PostgreSQL repository for ``notifications`` and ``user_notification_reads``."""
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import (
    DuplicateEntityError,
    RepositoryIntegrityError,
    RepositoryQueryError,
)


class NotificationRecord(BaseModel):
    """Typed representation of a row in ``notifications`` (with effective per-user read state)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    role: str
    title: str
    message: str
    timestamp: str
    read: bool = False
    type: str
    recipient_id: str | None = None
    source_entity_id: str | None = None
    source_entity_type: str | None = None
    dedup_key: str | None = None
    created_at: datetime


class UserNotificationReadRecord(BaseModel):
    """Typed representation of a row in ``user_notification_reads``."""

    model_config = ConfigDict(from_attributes=True)

    user_id: str
    notification_id: str
    read_at: datetime


_NOTIFICATION_COLUMNS = """
    id,
    role,
    title,
    message,
    timestamp,
    read,
    type,
    recipient_id,
    source_entity_id,
    source_entity_type,
    dedup_key,
    created_at
"""


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    if sqlstate == "23505":
        return True
    msg = str(exc).lower()
    return "unique" in msg or "duplicate" in msg


class NotificationRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``notifications`` and ``user_notification_reads``.

    All operations execute on the caller-provided ``AsyncSession`` and never
    call ``commit()`` or ``rollback()``.
    """

    async def create_notification(
        self,
        *,
        role: str,
        title: str,
        message: str,
        notif_type: str,
        recipient_id: str | None = None,
        timestamp: str = "Just now",
        read: bool = False,
        source_entity_id: str | None = None,
        source_entity_type: str | None = None,
        dedup_key: str | None = None,
        notification_id: str | None = None,
        on_conflict_ignore: bool = True,
    ) -> NotificationRecord | None:
        """Create a notification, optionally ignoring deduplication conflicts.

        Returns the created ``NotificationRecord``, or ``None`` if
        ``on_conflict_ignore=True`` and a deduplication/PK conflict occurred.
        Foreign-key violations (e.g. unknown ``recipient_id``) always raise
        ``RepositoryIntegrityError``.
        """
        nid = notification_id or f"notif-{uuid.uuid4().hex[:12]}"
        conflict_clause = "ON CONFLICT DO NOTHING" if on_conflict_ignore else ""
        stmt = text(
            f"""
            INSERT INTO notifications (
                id,
                role,
                title,
                message,
                timestamp,
                read,
                type,
                recipient_id,
                source_entity_id,
                source_entity_type,
                dedup_key
            )
            VALUES (
                :id,
                :role,
                :title,
                :message,
                :timestamp,
                :read,
                :type,
                :recipient_id,
                :source_entity_id,
                :source_entity_type,
                :dedup_key
            )
            {conflict_clause}
            RETURNING {_NOTIFICATION_COLUMNS}
            """
        )
        try:
            result = await self.session.execute(
                stmt,
                {
                    "id": nid,
                    "role": role,
                    "title": title,
                    "message": message,
                    "timestamp": timestamp,
                    "read": read,
                    "type": notif_type,
                    "recipient_id": recipient_id,
                    "source_entity_id": source_entity_id,
                    "source_entity_type": source_entity_type,
                    "dedup_key": dedup_key,
                },
            )
            mapped = result.mappings().first()
            row = dict(mapped) if mapped is not None else None
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEntityError(
                    "Notification",
                    f"id={nid}, dedup_key={dedup_key}",
                ) from exc
            raise RepositoryIntegrityError(
                "create_notification",
                type(exc).__name__,
            ) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError(
                "create_notification",
                type(exc).__name__,
            ) from exc

        return NotificationRecord.model_validate(row) if row is not None else None

    async def get_by_id(self, notification_id: str) -> NotificationRecord | None:
        """Fetch a notification by ``id`` without user-scoped read overrides."""
        stmt = text(
            f"""
            SELECT {_NOTIFICATION_COLUMNS}
            FROM notifications
            WHERE id = :notification_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"notification_id": notification_id},
            operation="get_notification_by_id",
        )
        return NotificationRecord.model_validate(row) if row is not None else None

    async def get_for_user(
        self,
        *,
        notification_id: str,
        user_id: str,
        user_role: str,
    ) -> NotificationRecord | None:
        """Fetch a notification only if visible to ``(user_id, user_role)`` with per-user read state."""
        stmt = text(
            """
            SELECT
                n.id,
                n.role,
                n.title,
                n.message,
                n.timestamp,
                (unr.user_id IS NOT NULL OR (n.recipient_id = :user_id AND n.read = TRUE)) AS read,
                n.type,
                n.recipient_id,
                n.source_entity_id,
                n.source_entity_type,
                n.dedup_key,
                n.created_at
            FROM notifications AS n
            LEFT JOIN user_notification_reads AS unr
                ON unr.notification_id = n.id
               AND unr.user_id = :user_id
            WHERE n.id = :notification_id
              AND (
                  n.recipient_id = :user_id
                  OR (n.recipient_id IS NULL AND (n.role = :user_role OR n.role = 'all' OR :user_role = 'admin'))
                  OR :user_role = 'admin'
              )
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {
                "notification_id": notification_id,
                "user_id": user_id,
                "user_role": user_role,
            },
            operation="get_notification_for_user",
        )
        return NotificationRecord.model_validate(row) if row is not None else None

    async def list_for_user(
        self,
        *,
        user_id: str,
        user_role: str,
        unread_only: bool = False,
        notif_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[NotificationRecord]:
        """List notifications visible to ``(user_id, user_role)`` ordered newest first."""
        stmt = text(
            """
            SELECT
                n.id,
                n.role,
                n.title,
                n.message,
                n.timestamp,
                (unr.user_id IS NOT NULL OR (n.recipient_id = :user_id AND n.read = TRUE)) AS read,
                n.type,
                n.recipient_id,
                n.source_entity_id,
                n.source_entity_type,
                n.dedup_key,
                n.created_at
            FROM notifications AS n
            LEFT JOIN user_notification_reads AS unr
                ON unr.notification_id = n.id
               AND unr.user_id = :user_id
            WHERE (
                n.recipient_id = :user_id
                OR (n.recipient_id IS NULL AND (n.role = :user_role OR n.role = 'all' OR :user_role = 'admin'))
            )
              AND (
                  NOT :unread_only
                  OR NOT (unr.user_id IS NOT NULL OR (n.recipient_id = :user_id AND n.read = TRUE))
              )
              AND (CAST(:notif_type AS text) IS NULL OR n.type = CAST(:notif_type AS text))
            ORDER BY n.created_at DESC, n.id DESC
            LIMIT :limit
            OFFSET :offset
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {
                "user_id": user_id,
                "user_role": user_role,
                "unread_only": unread_only,
                "notif_type": notif_type,
                "limit": limit,
                "offset": offset,
            },
            operation="list_notifications_for_user",
        )
        return [NotificationRecord.model_validate(row) for row in rows]

    async def count_unread_for_user(
        self,
        *,
        user_id: str,
        user_role: str,
    ) -> int:
        """Count unread notifications visible to ``(user_id, user_role)``."""
        stmt = text(
            """
            SELECT COUNT(*) AS unread_count
            FROM notifications AS n
            LEFT JOIN user_notification_reads AS unr
                ON unr.notification_id = n.id
               AND unr.user_id = :user_id
            WHERE (
                n.recipient_id = :user_id
                OR (n.recipient_id IS NULL AND (n.role = :user_role OR n.role = 'all' OR :user_role = 'admin'))
            )
              AND NOT (unr.user_id IS NOT NULL OR (n.recipient_id = :user_id AND n.read = TRUE))
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"user_id": user_id, "user_role": user_role},
            operation="count_unread_notifications_for_user",
        )
        return int(row["unread_count"]) if row is not None else 0

    async def get_read_receipt(
        self,
        *,
        user_id: str,
        notification_id: str,
    ) -> UserNotificationReadRecord | None:
        """Retrieve a ``user_notification_reads`` record if present."""
        stmt = text(
            """
            SELECT user_id, notification_id, read_at
            FROM user_notification_reads
            WHERE user_id = :user_id
              AND notification_id = :notification_id
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"user_id": user_id, "notification_id": notification_id},
            operation="get_notification_read_receipt",
        )
        return UserNotificationReadRecord.model_validate(row) if row is not None else None

    async def mark_as_read(
        self,
        *,
        notification_id: str,
        user_id: str,
        user_role: str,
    ) -> bool:
        """Mark a single eligible notification as read for ``user_id``.

        Returns ``True`` if the notification exists and is visible to
        ``(user_id, user_role)``, or ``False`` otherwise (preventing cross-user
        read-state mutation).
        """
        visible = await self.get_for_user(
            notification_id=notification_id,
            user_id=user_id,
            user_role=user_role,
        )
        if visible is None:
            return False

        receipt_stmt = text(
            """
            INSERT INTO user_notification_reads (user_id, notification_id)
            VALUES (:user_id, :notification_id)
            ON CONFLICT (user_id, notification_id) DO NOTHING
            """
        )
        try:
            await self.session.execute(
                receipt_stmt,
                {"user_id": user_id, "notification_id": notification_id},
            )
            if visible.recipient_id == user_id:
                direct_stmt = text(
                    """
                    UPDATE notifications
                    SET read = TRUE
                    WHERE id = :notification_id
                      AND recipient_id = :user_id
                    """
                )
                await self.session.execute(
                    direct_stmt,
                    {"notification_id": notification_id, "user_id": user_id},
                )
        except IntegrityError as exc:
            raise RepositoryIntegrityError("mark_notification_as_read", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("mark_notification_as_read", type(exc).__name__) from exc

        return True

    async def mark_all_as_read(
        self,
        *,
        user_id: str,
        user_role: str,
    ) -> int:
        """Mark all notifications visible to ``(user_id, user_role)`` as read.

        Strictly scoped to ``user_id`` and visible role broadcasts; never
        mutates other recipients' direct notifications. Returns the number of
        newly recorded ``user_notification_reads`` rows.
        """
        bulk_receipt_stmt = text(
            """
            INSERT INTO user_notification_reads (user_id, notification_id)
            SELECT :user_id, n.id
            FROM notifications AS n
            WHERE n.recipient_id = :user_id
               OR (n.recipient_id IS NULL AND (n.role = :user_role OR n.role = 'all' OR :user_role = 'admin'))
            ON CONFLICT (user_id, notification_id) DO NOTHING
            RETURNING notification_id
            """
        )
        direct_update_stmt = text(
            """
            UPDATE notifications
            SET read = TRUE
            WHERE recipient_id = :user_id
              AND read = FALSE
            """
        )
        try:
            rows = await self._fetch_all_mappings(
                bulk_receipt_stmt,
                {"user_id": user_id, "user_role": user_role},
                operation="mark_all_notifications_read_receipts",
            )
            await self.session.execute(
                direct_update_stmt,
                {"user_id": user_id},
            )
        except IntegrityError as exc:
            raise RepositoryIntegrityError("mark_all_notifications_as_read", type(exc).__name__) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError("mark_all_notifications_as_read", type(exc).__name__) from exc

        return len(rows)
