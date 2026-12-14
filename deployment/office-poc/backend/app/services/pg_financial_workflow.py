"""PostgreSQL-backed Contribution & Financial Settlement Workflow Service (Task 18B).

Orchestrates CausesRepository, ContributionsRepository, FinancialSettlementsRepository,
EventsRepository, StageVenuesRepository, NotificationRepository, and OutboxRepository
inside a single caller-owned AsyncSession transaction without SQLite fallback.
"""
from __future__ import annotations

import secrets
import time
import uuid
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories import (
    CauseContributionSummary,
    CausesRepository,
    ContributionCreate,
    ContributionRecord,
    ContributionsRepository,
    EventsRepository,
    FinancialSettlementCreate,
    FinancialSettlementsRepository,
    NotificationRepository,
    OutboxRepository,
    SettlementAllocationRecord,
    SettlementLedgerRecord,
    SettlementRecord,
    SettlementStatus,
    StageVenuesRepository,
    UserRecord,
)
from app.schemas.contribution import ContributionResponse, VoluntaryContributionCreate
from app.services.financial_settlement import (
    DEFAULT_CAUSE_PCT,
    DEFAULT_MODEL_1_ALLOCATION,
    DEFAULT_PERFORMER_PCT,
    DEFAULT_VENUE_PCT,
    calculate_exact_allocation,
    validate_model_1_percentages,
)

_CENT = Decimal("0.01")


def _quantize_money(val: Decimal | int | float | str) -> Decimal:
    return Decimal(str(val)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _to_contribution_response(
    rec: ContributionRecord,
    *,
    payment_method: Optional[str] = None,
    transaction_ref: Optional[str] = None,
) -> ContributionResponse:
    return ContributionResponse(
        id=rec.id,
        causeId=rec.cause_id,
        causeTitle=rec.cause_title,
        eventId=rec.event_id,
        eventTitle=rec.event_title,
        performerName=rec.performer_name,
        venueName=rec.venue_name,
        date=rec.date,
        ticketsSold=rec.tickets_sold,
        grossProceeds=float(rec.gross_proceeds),
        pledgedPercentage=float(rec.pledged_percentage),
        impactAmount=float(rec.impact_amount),
        currency=rec.currency,
        isSimulated=rec.is_simulated,
        campaignEligibility="verified_eligible",
        paymentStatus="simulated_cleared",
        settlementStatus="simulated_escrow",
        verificationStatus="verified",
        contributionType=rec.contribution_type,
        paymentMethod=payment_method,
        transactionRef=transaction_ref,
    )


class PostgresFinancialWorkflowService:
    """PostgreSQL-backed orchestrator for voluntary contributions and financial settlements."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.causes = CausesRepository(session)
        self.contributions = ContributionsRepository(session)
        self.settlements = FinancialSettlementsRepository(session)
        self.events = EventsRepository(session)
        self.venues = StageVenuesRepository(session)
        self.notifications = NotificationRepository(session)
        self.outbox = OutboxRepository(session)

    async def make_voluntary_contribution(
        self,
        *,
        cause_id: str,
        payload: VoluntaryContributionCreate,
        authenticated_user: UserRecord,
    ) -> Tuple[ContributionResponse, SettlementRecord]:
        """Execute Model 3 100% voluntary donation + settled cause-endowment settlement + outbox."""
        cause = await self.causes.get_by_id(cause_id)
        if cause is None:
            raise HTTPException(status_code=404, detail="Campaign not found")

        if not cause.organizer_verified:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Campaign organizer is not platform-vetted. "
                    "Organiser credential verification required before public contributions can be accepted."
                ),
            )
        if cause.status == "paused":
            raise HTTPException(
                status_code=400,
                detail=f"Campaign '{cause.title}' is currently paused and cannot accept new contributions.",
            )
        if cause.status == "withdrawn":
            raise HTTPException(
                status_code=400,
                detail=f"Campaign '{cause.title}' has been withdrawn and is closed to contributions.",
            )
        if cause.status != "active":
            raise HTTPException(
                status_code=400,
                detail=f"Campaign '{cause.title}' is not active (status: {cause.status}).",
            )

        amount = _quantize_money(payload.amount)
        if payload.payment_amount is not None:
            got_amt = _quantize_money(payload.payment_amount)
            if got_amt != amount:
                raise HTTPException(
                    status_code=400,
                    detail=f"Contribution payment amount mismatch: expected ₹{amount:.2f}, got ₹{got_amt:.2f}.",
                )

        if payload.simulated_outcome == "failed":
            raise HTTPException(
                status_code=402,
                detail="Simulated donation payment failed. No funds were credited to the cause.",
            )
        if payload.simulated_outcome == "cancelled":
            raise HTTPException(
                status_code=400,
                detail="Simulated donation payment was cancelled.",
            )

        # Lock cause row so concurrent duplicate idempotency_key checks serialize cleanly
        await self.session.execute(
            text("SELECT id FROM causes WHERE id = :cid FOR UPDATE"),
            {"cid": cause_id},
        )

        if payload.idempotency_key:
            dup_res = await self.session.execute(
                text(
                    """
                    SELECT event_id
                    FROM event_outbox
                    WHERE aggregate_type = 'donation_idempotency'
                      AND aggregate_id = :idem_key
                    LIMIT 1
                    """
                ),
                {"idem_key": payload.idempotency_key},
            )
            if dup_res.scalar_one_or_none() is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Duplicate donation payment blocked: this contribution has already been processed.",
                )

        # Resolve target event_id in PostgreSQL (no SQLite fallback)
        target_event = None
        if payload.event_id:
            target_event = await self.events.get_by_id(payload.event_id)
            if target_event is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Referenced event '{payload.event_id}' not found in PostgreSQL.",
                )
        else:
            linked = await self.events.list_events(cause_id=cause_id, limit=1)
            if linked:
                target_event = linked[0]
            else:
                any_events = await self.events.list_events(limit=1)
                if any_events:
                    target_event = any_events[0]

        if target_event is None:
            raise HTTPException(
                status_code=400,
                detail="No PostgreSQL event record is available to anchor the contribution ledger.",
            )

        donor_display = (
            payload.donor_name.strip()
            if payload.donor_name and payload.donor_name.strip()
            else authenticated_user.name
        )
        contrib_id = f"vol-{int(time.time() * 1000)}-{secrets.token_hex(4)}"
        tx_ref = f"SIM-DON-{int(time.time() * 1000)}-{contrib_id[-4:].upper()}"

        # 1. Atomically increment cause current_amount
        await self.causes.increment_current_amount(cause_id=cause.id, amount=amount)

        # 2. Create 100% Model 3 contribution record (tickets_sold=0, booking_id=None)
        contrib = await self.contributions.create_contribution(
            ContributionCreate(
                id=contrib_id,
                cause_id=cause.id,
                cause_title=cause.title,
                event_id=target_event.id,
                event_title=target_event.title,
                performer_name=donor_display,
                venue_name="Direct Impact Endowment",
                booking_id=None,
                tickets_sold=0,
                gross_proceeds=amount,
                pledged_percentage=Decimal("100.00"),
                impact_amount=amount,
            )
        )

        # 3. Create 100% Model 3 settlement + allocation + cause_endowment ledger credit
        settlement = await self.settlements.create_settlement(
            FinancialSettlementCreate(
                contribution_id=contrib.id,
                campaign_id=cause.id,
                event_id=target_event.id,
                gross_amount=amount,
                event_model="model_3_cause_driven",
                status="settled",
                calculation_version="v1.0_direct_donation",
            )
        )

        # 4. Outbox events (donation idempotency + contribution.recorded + settlement.completed)
        if payload.idempotency_key:
            await self.outbox.record_event(
                event_id=f"ev-don-{uuid.uuid4().hex[:12]}",
                event_type="donation.simulated_transaction",
                aggregate_type="donation_idempotency",
                aggregate_id=payload.idempotency_key,
                payload={
                    "contribution_id": contrib.id,
                    "cause_id": cause.id,
                    "donor_user_id": authenticated_user.id,
                    "amount": str(amount),
                    "transaction_ref": tx_ref,
                },
            )
        await self.outbox.record_event(
            event_id=f"ev-con-{uuid.uuid4().hex[:12]}",
            event_type="contribution.recorded",
            aggregate_type="contribution",
            aggregate_id=contrib.id,
            payload={
                "id": contrib.id,
                "cause_id": cause.id,
                "event_id": target_event.id,
                "tickets_sold": 0,
                "gross_proceeds": str(amount),
                "impact_amount": str(amount),
                "contribution_type": "voluntary_donation",
            },
        )
        await self.outbox.record_event(
            event_id=f"ev-stl-{uuid.uuid4().hex[:12]}",
            event_type="settlement.completed",
            aggregate_type="financial_settlement",
            aggregate_id=settlement.id,
            payload={
                "settlement_id": settlement.id,
                "contribution_id": contrib.id,
                "cause_share": str(settlement.cause_share),
                "performer_share": str(settlement.performer_share),
                "venue_share": str(settlement.venue_share),
                "status": settlement.status,
            },
        )

        # 5. Organiser notification (if cause has an organiser)
        if cause.organizer_id:
            await self.notifications.create_notification(
                role="organiser",
                recipient_id=cause.organizer_id,
                title="New Cause Contribution",
                message=f"₹{amount:.2f} contributed to '{cause.title}' by {donor_display}.",
                notif_type="cause",
                source_entity_id=contrib.id,
                source_entity_type="contribution",
                dedup_key=f"contribution.recorded:{cause.organizer_id}:{contrib.id}",
            )

        return (
            _to_contribution_response(
                contrib,
                payment_method=payload.payment_method or "simulated_direct",
                transaction_ref=tx_ref,
            ),
            settlement,
        )

    async def list_contributions_for_user(
        self,
        *,
        authenticated_user: UserRecord,
        cause_id: Optional[str] = None,
        event_id: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[ContributionResponse]:
        if authenticated_user.role == "admin":
            if cause_id:
                rows = await self.contributions.list_by_cause(
                    cause_id=cause_id, limit=limit, offset=offset
                )
            elif event_id:
                rows = await self.contributions.list_by_event(
                    event_id=event_id, limit=limit, offset=offset
                )
            else:
                res = await self.session.execute(
                    text("SELECT id FROM causes ORDER BY created_at DESC LIMIT 50")
                )
                rows = []
                for cid in res.scalars().all():
                    rows.extend(
                        await self.contributions.list_by_cause(cause_id=cid, limit=limit)
                    )
        elif authenticated_user.role == "organiser":
            rows = await self.contributions.list_by_organiser(
                organiser_id=authenticated_user.id, limit=limit, offset=offset
            )
        else:
            rows = await self.contributions.list_by_user(
                user_id=authenticated_user.id, limit=limit, offset=offset
            )

        if cause_id:
            rows = [r for r in rows if r.cause_id == cause_id]
        if event_id:
            rows = [r for r in rows if r.event_id == event_id]
        return [_to_contribution_response(r) for r in rows]

    async def get_cause_contribution_summary(
        self, *, cause_id: str
    ) -> CauseContributionSummary:
        cause = await self.causes.get_by_id(cause_id)
        if cause is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return await self.contributions.get_cause_summary(cause_id=cause_id)

    async def _assert_settlement_access(
        self,
        *,
        settlement: SettlementRecord,
        authenticated_user: UserRecord,
    ) -> None:
        if authenticated_user.role == "admin":
            return
        event = await self.events.get_by_id(settlement.event_id)
        cause = await self.causes.get_by_id(settlement.campaign_id)
        if authenticated_user.role == "organiser":
            owns_event = event is not None and event.organiser_id == authenticated_user.id
            owns_cause = cause is not None and cause.organizer_id == authenticated_user.id
            if owns_event or owns_cause:
                return
        elif authenticated_user.role == "provider" and event and event.venue_id:
            venue = await self.venues.get_by_id(event.venue_id)
            if venue is not None and venue.provider_id == authenticated_user.id:
                return

        raise HTTPException(
            status_code=403,
            detail="Forbidden: You do not have permission to access this financial settlement.",
        )

    async def list_event_settlements(
        self, *, event_id: str, authenticated_user: UserRecord
    ) -> List[SettlementRecord]:
        event = await self.events.get_by_id(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail="Event not found")
        if authenticated_user.role != "admin":
            if authenticated_user.role == "organiser":
                if event.organiser_id != authenticated_user.id:
                    raise HTTPException(
                        status_code=403,
                        detail="Forbidden: You do not own this event.",
                    )
            elif authenticated_user.role == "provider" and event.venue_id:
                venue = await self.venues.get_by_id(event.venue_id)
                if venue is None or venue.provider_id != authenticated_user.id:
                    raise HTTPException(
                        status_code=403,
                        detail="Forbidden: You do not own this event's venue.",
                    )
            else:
                raise HTTPException(status_code=403, detail="Forbidden")

        return await self.settlements.list_by_event(event_id=event_id)

    async def get_settlement_details(
        self, *, settlement_id: str, authenticated_user: UserRecord
    ) -> Tuple[
        SettlementRecord,
        Optional[SettlementAllocationRecord],
        List[SettlementLedgerRecord],
    ]:
        settlement = await self.settlements.get_by_id(settlement_id)
        if settlement is None:
            raise HTTPException(status_code=404, detail="Settlement not found")
        await self._assert_settlement_access(
            settlement=settlement, authenticated_user=authenticated_user
        )
        allocation = await self.settlements.get_allocation(settlement.id)
        ledger = await self.settlements.list_ledger_entries(settlement_id=settlement.id)
        return settlement, allocation, ledger

    async def execute_settlement_disbursement(
        self, *, settlement_id: str, authenticated_user: UserRecord
    ) -> SettlementRecord:
        settlement = await self.settlements.get_by_id(settlement_id)
        if settlement is None:
            raise HTTPException(status_code=404, detail="Settlement not found")
        await self._assert_settlement_access(
            settlement=settlement, authenticated_user=authenticated_user
        )

        if settlement.status == "settled":
            return settlement
        if settlement.status in ("reversed", "failed"):
            raise HTTPException(
                status_code=400,
                detail=f"Settlement has status '{settlement.status}' and cannot be disbursed.",
            )

        net_amt = settlement.net_distributable_amount or settlement.gross_amount
        await self.settlements.append_ledger_entry(
            settlement_id=settlement.id,
            entry_type="debit",
            account="escrow",
            amount=net_amt,
            currency=settlement.currency,
            balance_after=Decimal("0.00"),
            narrative=f"Escrow funds released for disbursement ({settlement.calculation_version})",
        )
        if settlement.cause_share > Decimal("0.00"):
            await self.settlements.append_ledger_entry(
                settlement_id=settlement.id,
                entry_type="allocation",
                account="cause_endowment",
                amount=settlement.cause_share,
                currency=settlement.currency,
                balance_after=settlement.cause_share,
                narrative=f"Disbursed cause share ({settlement.cause_share})",
            )
        if settlement.performer_share > Decimal("0.00"):
            await self.settlements.append_ledger_entry(
                settlement_id=settlement.id,
                entry_type="allocation",
                account="performer_payout",
                amount=settlement.performer_share,
                currency=settlement.currency,
                balance_after=settlement.performer_share,
                narrative=f"Disbursed performer share ({settlement.performer_share})",
            )
        if settlement.venue_share > Decimal("0.00"):
            await self.settlements.append_ledger_entry(
                settlement_id=settlement.id,
                entry_type="allocation",
                account="venue_payout",
                amount=settlement.venue_share,
                currency=settlement.currency,
                balance_after=settlement.venue_share,
                narrative=f"Disbursed venue share ({settlement.venue_share})",
            )

        updated = await self.settlements.transition_status(
            settlement_id=settlement.id, status="settled"
        )
        assert updated is not None

        await self.outbox.record_event(
            event_id=f"ev-stldone-{uuid.uuid4().hex[:12]}",
            event_type="settlement.completed",
            aggregate_type="financial_settlement",
            aggregate_id=updated.id,
            payload={
                "settlement_id": updated.id,
                "contribution_id": updated.contribution_id,
                "net_distributable_amount": str(net_amt),
                "cause_share": str(updated.cause_share),
                "performer_share": str(updated.performer_share),
                "venue_share": str(updated.venue_share),
                "status": updated.status,
                "actor_id": authenticated_user.id,
            },
        )
        return updated

    async def transition_settlement_status(
        self,
        *,
        settlement_id: str,
        target_status: SettlementStatus,
        authenticated_user: UserRecord,
    ) -> SettlementRecord:
        if target_status == "settled":
            return await self.execute_settlement_disbursement(
                settlement_id=settlement_id, authenticated_user=authenticated_user
            )
        settlement = await self.settlements.get_by_id(settlement_id)
        if settlement is None:
            raise HTTPException(status_code=404, detail="Settlement not found")
        await self._assert_settlement_access(
            settlement=settlement, authenticated_user=authenticated_user
        )
        try:
            updated = await self.settlements.transition_status(
                settlement_id=settlement_id, status=target_status
            )
            assert updated is not None
            return updated
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @staticmethod
    def preview_model1_allocation(
        *,
        gross_amount: Decimal,
        refunds_and_deductions: Decimal = Decimal("0.00"),
        cause_pct: Optional[Decimal] = None,
        performer_pct: Optional[Decimal] = None,
        venue_pct: Optional[Decimal] = None,
        platform_pct: Decimal = Decimal("0.00"),
    ) -> Dict[str, Any]:
        c_val = float(cause_pct) if cause_pct is not None else DEFAULT_CAUSE_PCT
        p_val = float(performer_pct) if performer_pct is not None else DEFAULT_PERFORMER_PCT
        v_val = float(venue_pct) if venue_pct is not None else DEFAULT_VENUE_PCT
        is_valid, err_msg = validate_model_1_percentages(
            c_val, p_val, v_val, float(platform_pct)
        )
        if not is_valid:
            raise HTTPException(status_code=400, detail=err_msg)
        rule = {
            "version": DEFAULT_MODEL_1_ALLOCATION["version"],
            "cause_pct": Decimal(str(c_val)),
            "performer_pct": Decimal(str(p_val)),
            "venue_pct": Decimal(str(v_val)),
            "platform_pct": Decimal("0.00"),
        }
        try:
            return calculate_exact_allocation(
                Decimal(str(gross_amount)),
                split_rule=rule,
                refunds_and_deductions=Decimal(str(refunds_and_deductions)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
