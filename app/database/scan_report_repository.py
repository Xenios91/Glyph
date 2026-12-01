"""Repository for ScanReport entity database operations."""

import json
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy import exc as sa_exc
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import ScanReport
from app.database.scan_report_repository_base import ScanReportRepositoryBase
from app.database.session_handler import close_async_session, get_async_session


class ScanReportRepository(ScanReportRepositoryBase):
    """Repository for ScanReport CRUD operations.

    All methods manage their own database sessions via
    get_async_session/close_async_session (inherited from
    :class:`ScanReportRepositoryBase`).
    """

    model = ScanReport
    label = "scan report"
    supports_taint_json = True

    @classmethod
    async def update_taint_results(
        cls,
        target_name: str,
        taint_results: list[dict[str, Any]],
        user_id: int | None = None,
    ) -> bool:
        """Store batch taint analysis results on the target's scan report.

        The results are serialized as a JSON array in the ``taint_json``
        column. Only the taint column is touched; the scan results and
        severity counts are left as-is.

        Args:
            target_name: Stable name of the scanned target.
            taint_results: Batch taint result dicts (one per finding).
            user_id: Owner of the report (None for legacy/unowned).

        Returns:
            True when a report row was updated, False when the target has no
            stored report yet.

        Raises:
            sa_exc.SQLAlchemyError: On database failure (rolled back).

        """
        taint_json = json.dumps(taint_results or [], ensure_ascii=False)
        session: AsyncSession = await get_async_session("intelligence")
        try:
            row = (
                await session.execute(
                    select(cls.model).where(
                        cls.model.target_name == target_name,
                        cls._save_owner_clause(user_id),
                    ),
                )
            ).scalar_one_or_none()
            if row is None:
                return False
            row.taint_json = taint_json
            await session.commit()
            logger.info("Saved taint results for target '{}'", target_name)
            return True
        except sa_exc.SQLAlchemyError:
            await session.rollback()
            logger.exception("Failed to save taint results for target '{}'", target_name)
            raise
        finally:
            await close_async_session(session)
