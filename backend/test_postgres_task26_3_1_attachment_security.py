from __future__ import annotations

import base64
import io
import os
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import text

from app import postgres as pg
from app.repositories.agentic import AgenticRepository
from app.repositories.agentic_comms import AgenticCommsRepository
from app.repositories.users import UserRepository
from app.services.attachment_validator import ALLOWED_EXTENSION_TO_MIME, validate_attachments
from app.services.pg_comms_engine import AutonomousCommsService, encrypt_secret


def _live_postgres_url() -> str | None:
    return os.environ.get("LIVE_POSTGRES_TEST_URL") or None


def _require_live_postgres_url() -> str:
    url = _live_postgres_url()
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


def _build_ooxml_bytes(kind: str, *, include_vba: bool = False, bad_rels: bool = False) -> bytes:
    buf = io.BytesIO()
    if kind == "docx":
        part = "word/document.xml"
        ct = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
    elif kind == "xlsx":
        part = "xl/workbook.xml"
        ct = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
    elif kind == "pptx":
        part = "ppt/presentation.xml"
        ct = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
    else:
        raise ValueError(kind)

    target = "other/part.xml" if bad_rels else part
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/{part}" ContentType="{ct}"/>'
        "</Types>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        f'Target="{target}"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr(part, '<?xml version="1.0" encoding="UTF-8"?><root/>')
        if include_vba:
            zf.writestr("word/vbaProject.bin", b"\x00\x01macro")
    return buf.getvalue()


def _build_arbitrary_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("hello.txt", "just a plain zip")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. OOXML Validation Tests
# ---------------------------------------------------------------------------


def test_ooxml_valid_docx_xlsx_pptx_accepted() -> None:
    for ext, kind in ((".docx", "docx"), (".xlsx", "xlsx"), (".pptx", "pptx")):
        raw = _build_ooxml_bytes(kind)
        res = validate_attachments([{"filename": f"report{ext}", "content_bytes": raw}])
        assert len(res) == 1
        assert res[0].mime_type == ALLOWED_EXTENSION_TO_MIME[ext]


def test_ooxml_rejects_arbitrary_zip_and_malformed_zip() -> None:
    arb_zip = _build_arbitrary_zip_bytes()
    for ext in (".docx", ".xlsx", ".pptx"):
        with pytest.raises(HTTPException) as exc:
            validate_attachments([{"filename": f"fake{ext}", "content_bytes": arb_zip}])
        assert exc.value.status_code == 400

    # Malformed ZIP with PK\x03\x04 prefix
    malformed = b"PK\x03\x04corrupt_not_a_real_zip_stream"
    with pytest.raises(HTTPException) as mal_exc:
        validate_attachments([{"filename": "corrupt.docx", "content_bytes": malformed}])
    assert mal_exc.value.status_code == 400


def test_ooxml_rejects_extension_mismatch_and_macros() -> None:
    docx_bytes = _build_ooxml_bytes("docx")
    with pytest.raises(HTTPException) as mismatch:
        validate_attachments([{"filename": "actually_word.xlsx", "content_bytes": docx_bytes}])
    assert mismatch.value.status_code == 400

    xlsx_bytes = _build_ooxml_bytes("xlsx")
    with pytest.raises(HTTPException) as mismatch2:
        validate_attachments([{"filename": "actually_excel.pptx", "content_bytes": xlsx_bytes}])
    assert mismatch2.value.status_code == 400

    macro_docx = _build_ooxml_bytes("docx", include_vba=True)
    with pytest.raises(HTTPException) as macro_exc:
        validate_attachments([{"filename": "macro.docx", "content_bytes": macro_docx}])
    assert macro_exc.value.status_code == 400


# ---------------------------------------------------------------------------
# 2. Ownership, Cross-Message Substitution & Transaction Consistency (PostgreSQL)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_live_postgres_attachment_ownership_substitution_and_atomicity(monkeypatch) -> None:
    url = _require_live_postgres_url()
    monkeypatch.setenv("STAGE_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    suffix = uuid.uuid4().hex[:8]
    user_a_id = f"usr-sec-a-{suffix}"
    user_b_id = f"usr-sec-b-{suffix}"
    task_id = f"task-sec-{suffix}"
    docx_b64 = base64.b64encode(_build_ooxml_bytes("docx")).decode("utf-8")
    xlsx_b64 = base64.b64encode(_build_ooxml_bytes("xlsx")).decode("utf-8")

    try:
        async with factory() as session:
            users_repo = UserRepository(session)
            user_a = await users_repo.create(
                user_id=user_a_id,
                name="Sec A",
                email=f"sec-a-{suffix}@stage.test",
                role="audience",
                password_hash="x",
            )
            user_b = await users_repo.create(
                user_id=user_b_id,
                name="Sec B",
                email=f"sec-b-{suffix}@stage.test",
                role="audience",
                password_hash="x",
            )
            comms_repo = AgenticCommsRepository(session)
            await comms_repo.upsert_account(
                user_id=user_a_id,
                provider="gmail",
                account_email=f"sec-a-{suffix}@gmail.com",
                display_name="Sec A",
                scopes=["https://www.googleapis.com/auth/gmail.send"],
                encrypted_access_token=encrypt_secret("ya29.mock"),
                encrypted_refresh_token=encrypt_secret("1//mock"),
                token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
            agentic_repo = AgenticRepository(session)
            await agentic_repo.create_task(
                task_id=task_id,
                user_id=user_a_id,
                title="Security Verification",
                objective="Verify attachment ownership and atomicity",
            )
            step = await agentic_repo.create_step(
                task_id=task_id,
                step_order=1,
                specialist_agent="communications",
                title="Prepare drafts",
                description="Prepare drafts with OOXML attachments",
                action_category="external_attachment_send",
            )

            svc = AutonomousCommsService(session)
            msg1 = await svc.prepare_draft(
                current_user=user_a,
                recipient_type="venue",
                recipient_name="Venue A",
                recipient_email="venue-a@example.com",
                subject="Draft 1",
                body_text="Docx attached",
                task_id=task_id,
                step_id=step.id,
                attachments=[{"filename": "doc1.docx", "content_base64": docx_b64}],
            )
            msg2 = await svc.prepare_draft(
                current_user=user_a,
                recipient_type="venue",
                recipient_name="Venue B",
                recipient_email="venue-b@example.com",
                subject="Draft 2",
                body_text="Xlsx attached",
                task_id=task_id,
                step_id=step.id,
                attachments=[{"filename": "sheet2.xlsx", "content_base64": xlsx_b64}],
            )
            att1_id = msg1.attachments_json[0]["attachment_id"]
            att2_meta = msg2.attachments_json[0]

            # Cross-user retrieval & deletion blocked
            assert await comms_repo.get_attachment_for_user(
                attachment_id=att1_id, message_id=msg1.id, user_id=user_b_id
            ) is None
            assert await comms_repo.delete_attachment_for_user(
                attachment_id=att1_id, message_id=msg1.id, user_id=user_b_id
            ) is False

            # Same-user cross-message substitution rejected (409)
            assert msg1.approval_id is not None
            await agentic_repo.decide_approval(
                approval_id=msg1.approval_id,
                status="APPROVED",
                decided_by=user_a_id,
                decision_note="OK",
            )
            await comms_repo.update_message(
                message_id=msg1.id,
                status="APPROVED",
                attachments_json=[att2_meta],
            )
            with pytest.raises(HTTPException) as sub_exc:
                await svc.dispatch_message(message_id=msg1.id, current_user=user_a)
            assert sub_exc.value.status_code == 409

            # Persisted byte modification invalidates approval (409)
            await comms_repo.update_message(
                message_id=msg1.id,
                status="APPROVED",
                attachments_json=[
                    {
                        "attachment_id": att1_id,
                        "filename": "doc1.docx",
                        "mime_type": ALLOWED_EXTENSION_TO_MIME[".docx"],
                        "size_bytes": len(_build_ooxml_bytes("docx")),
                        "sha256_digest": msg1.attachments_json[0]["sha256_digest"],
                    }
                ],
            )
            await session.execute(
                text("UPDATE communication_attachments SET content_bytes = :b WHERE id = :aid"),
                {"b": b"tampered-bytes", "aid": att1_id},
            )
            with pytest.raises(HTTPException) as byte_exc:
                await svc.dispatch_message(message_id=msg1.id, current_user=user_a)
            assert byte_exc.value.status_code == 409

            # Transaction atomicity: partial attachment persistence failure rolls back message & thread
            before_count = (
                await session.execute(
                    text("SELECT COUNT(*) FROM communication_messages WHERE user_id = :uid"),
                    {"uid": user_a_id},
                )
            ).scalar_one()

            async def _boom(**kwargs):
                raise RuntimeError("simulated DB failure during attachment write")

            monkeypatch.setattr(svc.comms_repo, "create_attachment", _boom)
            with pytest.raises(RuntimeError, match="simulated DB failure"):
                await svc.prepare_draft(
                    current_user=user_a,
                    recipient_type="venue",
                    recipient_name="Venue C",
                    recipient_email="venue-c@example.com",
                    subject="Atomic Rollback Test",
                    body_text="Should roll back",
                    attachments=[{"filename": "doc3.docx", "content_base64": docx_b64}],
                )
            after_count = (
                await session.execute(
                    text("SELECT COUNT(*) FROM communication_messages WHERE user_id = :uid"),
                    {"uid": user_a_id},
                )
            ).scalar_one()
            assert after_count == before_count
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
