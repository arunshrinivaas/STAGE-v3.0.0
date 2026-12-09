from __future__ import annotations

import base64
from email import policy
from email.parser import BytesParser
import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import text

from app import postgres as pg
from app.repositories.agentic import AgenticRepository
from app.repositories.agentic_comms import AgenticCommsRepository
from app.repositories.users import UserRepository
from app.services.attachment_validator import validate_attachments
from app.services.pg_comms_engine import (
    AutonomousCommsService,
    GmailOAuthProvider,
    build_mime_email,
    compute_message_content_hash,
    encrypt_secret,
)

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


def _live_postgres_url() -> str | None:
    return os.environ.get("LIVE_POSTGRES_TEST_URL") or None


def _require_live_postgres_url() -> str:
    url = _live_postgres_url()
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


# ---------------------------------------------------------------------------
# 1. Validation unit tests
# ---------------------------------------------------------------------------


def test_validate_valid_pdf_and_png_attachments() -> None:
    res = validate_attachments(
        [
            {"filename": "pass.pdf", "mime_type": "application/pdf", "content_bytes": PDF_BYTES},
            {"filename": "qr.png", "mime_type": "image/png", "content_bytes": PNG_BYTES},
        ]
    )
    assert len(res) == 2
    assert res[0].mime_type == "application/pdf"
    assert res[0].sha256_digest == hashlib.sha256(PDF_BYTES).hexdigest()
    assert res[1].mime_type == "image/png"


def test_validate_rejects_oversized_file_and_aggregate_limit() -> None:
    with pytest.raises(HTTPException) as exc:
        validate_attachments(
            [{"filename": "big.pdf", "content_bytes": PDF_BYTES + b"A" * 2048}],
            max_file_bytes=1024,
            max_aggregate_bytes=4096,
        )
    assert exc.value.status_code == 400
    assert "maximum allowed size" in str(exc.value.detail)

    with pytest.raises(HTTPException) as agg_exc:
        validate_attachments(
            [
                {"filename": "a.pdf", "content_bytes": PDF_BYTES + b"A" * 600},
                {"filename": "b.pdf", "content_bytes": PDF_BYTES + b"B" * 600},
            ],
            max_file_bytes=1000,
            max_aggregate_bytes=1100,
        )
    assert agg_exc.value.status_code == 400
    assert "aggregate limit" in str(agg_exc.value.detail)


def test_validate_rejects_mime_spoofing_and_dangerous_content() -> None:
    # Claimed PNG but actually PDF bytes
    with pytest.raises(HTTPException) as spoof:
        validate_attachments(
            [{"filename": "fake.png", "mime_type": "image/png", "content_bytes": PDF_BYTES}]
        )
    assert spoof.value.status_code == 400

    # Executable MZ payload disguised as .pdf
    with pytest.raises(HTTPException) as exe_pdf:
        validate_attachments(
            [{"filename": "trojan.pdf", "mime_type": "application/pdf", "content_bytes": b"MZ\x90\x00\x03\x00"}]
        )
    assert exe_pdf.value.status_code == 400

    # Dangerous extension (.exe, .sh, .html, .svg)
    for bad_name in ("run.exe", "script.sh", "page.html", "icon.svg"):
        with pytest.raises(HTTPException) as bad_ext:
            validate_attachments([{"filename": bad_name, "content_bytes": b"hello"}])
        assert bad_ext.value.status_code == 400


def test_validate_rejects_path_traversal_null_bytes_and_header_injection() -> None:
    for bad_name in ("../secret.pdf", "dir/file.pdf", "bad\x00.pdf", "bad\r\nBcc: x@y.com.pdf"):
        with pytest.raises(HTTPException) as exc:
            validate_attachments([{"filename": bad_name, "content_bytes": PDF_BYTES}])
        assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as hdr:
        build_mime_email(
            to_email="user@example.com",
            subject="Hello\r\nBcc: attacker@evil.test",
            body_text="Body",
        )
    assert hdr.value.status_code == 400


# ---------------------------------------------------------------------------
# 2. MIME construction unit tests
# ---------------------------------------------------------------------------


def test_mime_construction_multipart_base64_non_ascii_and_empty() -> None:
    # Empty attachments -> non-multipart text/plain
    plain = build_mime_email(
        to_email="patron@example.com",
        subject="No Attachments",
        body_text="Plain body",
        rfc_message_id="<stage-empty@stage.local>",
        attachments=[],
    )
    assert plain.get_content_type() == "text/plain"
    assert plain["Message-ID"] == "<stage-empty@stage.local>"

    # Multiple attachments + HTML alternative + non-ASCII filename
    msg = build_mime_email(
        to_email="patron@example.com",
        subject="Your Passes",
        body_text="Plain text body",
        body_html="<p>HTML body</p>",
        rfc_message_id="<stage-att@stage.local>",
        attachments=[
            {"filename": "réservation_pass.pdf", "mime_type": "application/pdf", "content_bytes": PDF_BYTES},
            {"filename": "badge.png", "mime_type": "image/png", "content_bytes": PNG_BYTES},
        ],
    )
    assert msg.get_content_type() == "multipart/mixed"
    parsed = BytesParser(policy=policy.default).parsebytes(msg.as_bytes())
    assert parsed.get_content_type() == "multipart/mixed"
    attachments = list(parsed.iter_attachments())
    assert len(attachments) == 2
    assert attachments[0].get_filename() == "réservation_pass.pdf"
    assert attachments[0].get_payload(decode=True) == PDF_BYTES
    assert attachments[0]["Content-Transfer-Encoding"] == "base64"
    assert attachments[1].get_filename() == "badge.png"
    assert attachments[1].get_payload(decode=True) == PNG_BYTES


# ---------------------------------------------------------------------------
# 3. Live PostgreSQL + Mocked Gmail HTTP Transport Security & Reliability Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_live_postgres_attachments_approval_isolation_and_dispatch_reliability(monkeypatch) -> None:
    url = _require_live_postgres_url()
    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))
    monkeypatch.setenv("GMAIL_MAX_RETRIES", "1")
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:8]
    user_a_id = f"usr-att-a-{suffix}"
    user_b_id = f"usr-att-b-{suffix}"
    acct_id = f"acct-att-{suffix}"
    task_id = f"task-att-{suffix}"

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            user_a = await users_repo.create(
                user_id=user_a_id,
                name="Patron A",
                email=f"patron-a-{suffix}@stage.test",
                role="audience",
                password_hash="not-used",
            )
            user_b = await users_repo.create(
                user_id=user_b_id,
                name="Patron B",
                email=f"patron-b-{suffix}@stage.test",
                role="audience",
                password_hash="not-used",
            )
            comms_repo = AgenticCommsRepository(session)
            await comms_repo.upsert_account(
                user_id=user_a_id,
                provider="gmail",
                account_email=f"patron-a-{suffix}@gmail.com",
                display_name="Patron A",
                scopes=["https://www.googleapis.com/auth/gmail.send"],
                encrypted_access_token=encrypt_secret("ya29.mock-access"),
                encrypted_refresh_token=encrypt_secret("1//mock-refresh"),
                token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
            agentic_repo = AgenticRepository(session)
            await agentic_repo.create_task(
                task_id=task_id,
                user_id=user_a_id,
                title="Send Ticket PDF",
                objective="Send verified pass PDF to recipient",
            )
            step = await agentic_repo.create_step(
                task_id=task_id,
                step_order=1,
                specialist_agent="communications",
                title="Send email with PDF attachment",
                description="Prepare and dispatch email with PDF attachment",
                action_category="external_attachment_send",
            )

            svc = AutonomousCommsService(session)
            msg = await svc.prepare_draft(
                current_user=user_a,
                recipient_type="venue",
                recipient_name="Heritage Stage",
                recipient_email="stage@example.com",
                subject="Booking Pass Attached",
                body_text="Please find the attached booking pass.",
                task_id=task_id,
                step_id=step.id,
                attachments=[
                    {
                        "filename": "ticket_pass.pdf",
                        "mime_type": "application/pdf",
                        "content_base64": base64.b64encode(PDF_BYTES).decode("utf-8"),
                    }
                ],
            )
            assert msg.status == "AWAITING_APPROVAL"
            assert msg.approval_id is not None
            assert len(msg.attachments_json) == 1
            att_id = msg.attachments_json[0]["attachment_id"]

            # Cross-user isolation: User B cannot access or remove User A's attachment
            assert await comms_repo.list_attachments_for_message(message_id=msg.id, user_id=user_b_id) == []
            with pytest.raises(HTTPException) as cross_exc:
                await svc.remove_attachment(message_id=msg.id, attachment_id=att_id, current_user=user_b)
            assert cross_exc.value.status_code == 403

            # Approve original message
            await agentic_repo.decide_approval(
                approval_id=msg.approval_id,
                status="APPROVED",
                decided_by=user_a_id,
                decision_note="Approved",
            )
            await comms_repo.update_message(message_id=msg.id, status="APPROVED")

            # Tampering / substitution test: modify stored digest -> dispatch must reject (409)
            await session.execute(
                text("UPDATE communication_attachments SET sha256_digest = 'deadbeef' WHERE id = :aid"),
                {"aid": att_id},
            )
            with pytest.raises(HTTPException) as sub_exc:
                await svc.dispatch_message(message_id=msg.id, current_user=user_a)
            assert sub_exc.value.status_code == 409

            # Restore digest, then test attachment removal after approval invalidates approval
            await session.execute(
                text("UPDATE communication_attachments SET sha256_digest = :sha WHERE id = :aid"),
                {"sha": hashlib.sha256(PDF_BYTES).hexdigest(), "aid": att_id},
            )
            await comms_repo.update_message(message_id=msg.id, status="APPROVED")
            removed_msg = await svc.remove_attachment(message_id=msg.id, attachment_id=att_id, current_user=user_a)
            assert removed_msg.status == "AWAITING_APPROVAL"
            assert removed_msg.attachments_json == []

            # Re-create draft with attachment, approve, and test mocked Gmail transport:
            # 1) 429 retry -> 200 success with MIME attachment + stable Message-ID
            msg2 = await svc.prepare_draft(
                current_user=user_a,
                recipient_type="venue",
                recipient_name="Heritage Stage",
                recipient_email="stage@example.com",
                subject="Booking Pass #2",
                body_text="Attached pass #2.",
                task_id=task_id,
                step_id=step.id,
                attachments=[
                    {
                        "filename": "pass_2.png",
                        "mime_type": "image/png",
                        "content_base64": base64.b64encode(PNG_BYTES).decode("utf-8"),
                    }
                ],
            )
            assert msg2.approval_id is not None
            await agentic_repo.decide_approval(approval_id=msg2.approval_id, status="APPROVED", decided_by=user_a_id, decision_note="Approved")
            await comms_repo.update_message(message_id=msg2.id, status="APPROVED")

            seen_payloads: list[dict] = []

            def _retry_then_ok_handler(request: httpx.Request) -> httpx.Response:
                import json as _json

                seen_payloads.append(_json.loads(request.content.decode("utf-8")))
                if len(seen_payloads) == 1:
                    return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": {"message": "rate limit"}})
                return httpx.Response(200, json={"id": "gmail-att-msg-1", "threadId": "gmail-thr-1"})

            svc.provider = GmailOAuthProvider(
                transport=httpx.MockTransport(_retry_then_ok_handler),
                max_retries=1,
            )
            sent_msg = await svc.dispatch_message(message_id=msg2.id, current_user=user_a)
            assert sent_msg.status == "SENT"
            assert sent_msg.provider_message_id == "gmail-att-msg-1"
            assert len(seen_payloads) == 2
            # Verify raw MIME sent to Gmail contains our base64-encoded PNG attachment and Message-ID
            raw_bytes = base64.urlsafe_b64decode(seen_payloads[1]["raw"] + "==")
            parsed = BytesParser(policy=policy.default).parsebytes(raw_bytes)
            assert parsed["Message-ID"] == f"<stage-{msg2.id}@stage.local>"
            atts = list(parsed.iter_attachments())
            assert len(atts) == 1
            assert atts[0].get_filename() == "pass_2.png"
            assert atts[0].get_payload(decode=True) == PNG_BYTES

            # 2) Sending lock prevents concurrent dispatch & timeout -> UNKNOWN_OUTCOME blocks resend
            msg3 = await svc.prepare_draft(
                current_user=user_a,
                recipient_type="venue",
                recipient_name="Heritage Stage",
                recipient_email="stage@example.com",
                subject="Timeout Test",
                body_text="Timeout body.",
                task_id=task_id,
                step_id=step.id,
                attachments=[
                    {
                        "filename": "pass_3.pdf",
                        "mime_type": "application/pdf",
                        "content_base64": base64.b64encode(PDF_BYTES).decode("utf-8"),
                    }
                ],
            )
            assert msg3.approval_id is not None
            await agentic_repo.decide_approval(approval_id=msg3.approval_id, status="APPROVED", decided_by=user_a_id, decision_note="Approved")
            await comms_repo.update_message(message_id=msg3.id, status="SENDING")
            with pytest.raises(HTTPException) as lock_exc:
                await svc.dispatch_message(message_id=msg3.id, current_user=user_a)
            assert lock_exc.value.status_code == 409

            await comms_repo.update_message(message_id=msg3.id, status="APPROVED")

            def _timeout_handler(request: httpx.Request) -> httpx.Response:
                raise httpx.ReadTimeout("simulated timeout", request=request)

            svc.provider = GmailOAuthProvider(transport=httpx.MockTransport(_timeout_handler), max_retries=0)
            uncertain = await svc.dispatch_message(message_id=msg3.id, current_user=user_a)
            assert uncertain.status == "UNKNOWN_OUTCOME"

            # Subsequent dispatch must be blocked (no duplicate email)
            with pytest.raises(HTTPException) as dup_exc:
                await svc.dispatch_message(message_id=msg3.id, current_user=user_a)
            assert dup_exc.value.status_code == 409
            await session.commit()
    finally:
        async with factory() as session:
            await session.execute(text("DELETE FROM communication_attachments WHERE user_id IN (:u1, :u2)"), {"u1": user_a_id, "u2": user_b_id})
            await session.execute(text("DELETE FROM communication_messages WHERE user_id IN (:u1, :u2)"), {"u1": user_a_id, "u2": user_b_id})
            await session.execute(text("DELETE FROM communication_threads WHERE user_id IN (:u1, :u2)"), {"u1": user_a_id, "u2": user_b_id})
            await session.execute(text("DELETE FROM communication_accounts WHERE user_id IN (:u1, :u2)"), {"u1": user_a_id, "u2": user_b_id})
            await session.execute(text("DELETE FROM agentic_approvals WHERE user_id IN (:u1, :u2)"), {"u1": user_a_id, "u2": user_b_id})
            await session.execute(text("DELETE FROM agentic_task_steps WHERE task_id = :tid"), {"tid": task_id})
            await session.execute(text("DELETE FROM agentic_tasks WHERE id = :tid"), {"tid": task_id})
            await session.execute(text("DELETE FROM agentic_policies WHERE user_id IN (:u1, :u2)"), {"u1": user_a_id, "u2": user_b_id})
            await session.execute(text("DELETE FROM users WHERE id IN (:u1, :u2)"), {"u1": user_a_id, "u2": user_b_id})
            await session.commit()
        await pg.dispose_postgres_engine()
