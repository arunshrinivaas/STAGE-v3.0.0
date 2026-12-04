"""Offline schema & Alembic DDL validation tests for migration 0002_core_schema."""
import contextlib
import io
import os
import re

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

BACKEND_DIR = os.path.abspath(os.path.dirname(__file__))
ALEMBIC_INI = os.path.join(BACKEND_DIR, "alembic.ini")

EXPECTED_TABLES = [
    "users",
    "user_sessions",
    "user_settings",
    "performer_profiles",
    "stage_venues",
    "performance_requests",
    "causes",
    "cause_change_history",
    "events",
    "performer_talent_applications",
    "municipal_intimation_documents",
    "bookings",
    "digital_passes",
    "pass_checkins",
    "contributions",
    "financial_settlements",
    "settlement_allocations",
    "settlement_ledger",
    "notifications",
    "user_notification_reads",
    "platform_cache_metadata",
    "event_outbox",
    "outbox_redrive_history",
    "processed_events",
    "event_analytics",
    "consumer_dead_letter_events",
    "user_reminders",
    "user_devices",
    "device_adapter_permissions",
    "ucg_approval_tokens",
    "ucg_audit_ledger",
    "user_saved_events",
]


def _make_offline_config(stdout_buf: io.StringIO) -> Config:
    cfg = Config(ALEMBIC_INI, stdout=stdout_buf)
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "alembic"))
    return cfg


def _generate_upgrade_sql() -> str:
    buf = io.StringIO()
    cfg = _make_offline_config(buf)
    with contextlib.redirect_stdout(buf):
        command.upgrade(cfg, "head", sql=True)
    return buf.getvalue()


def _generate_downgrade_sql() -> str:
    buf = io.StringIO()
    cfg = _make_offline_config(buf)
    with contextlib.redirect_stdout(buf):
        command.downgrade(cfg, "0002_core_schema:0001_enable_pgvector", sql=True)
    return buf.getvalue()


def _extract_table_block(sql: str, table_name: str) -> str:
    pattern = rf"CREATE TABLE {re.escape(table_name)} \((.*?)\n\);"
    match = re.search(pattern, sql, flags=re.DOTALL)
    assert match is not None, f"CREATE TABLE {table_name} not found in generated SQL"
    return match.group(1)


def test_alembic_revision_chain_0001_to_0002():
    cfg = Config(ALEMBIC_INI)
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "alembic"))
    script = ScriptDirectory.from_config(cfg)

    revisions = list(script.walk_revisions())
    rev_ids = [r.revision for r in revisions]
    assert "0002_core_schema" in rev_ids
    assert "0001_enable_pgvector" in rev_ids
    assert rev_ids.index("0002_core_schema") < rev_ids.index("0001_enable_pgvector")

    rev_0002 = script.get_revision("0002_core_schema")
    assert rev_0002.down_revision == "0001_enable_pgvector"


def test_all_32_tables_created_and_dropped_reversibly():
    up_sql = _generate_upgrade_sql()
    down_sql = _generate_downgrade_sql()

    assert "CREATE EXTENSION IF NOT EXISTS vector;" in up_sql

    created_tables = re.findall(r"CREATE TABLE (\w+) \(", up_sql)
    dropped_tables = re.findall(r"DROP TABLE (\w+);", down_sql)

    assert len(EXPECTED_TABLES) == 32
    assert set(created_tables) - {"alembic_version"} == set(EXPECTED_TABLES)
    assert set(dropped_tables) == set(EXPECTED_TABLES)
    # Reverse dependency order: users must be dropped after tables referencing it
    assert dropped_tables.index("bookings") < dropped_tables.index("events")
    assert dropped_tables.index("events") < dropped_tables.index("users")


def test_monetary_columns_use_exact_numeric_14_2():
    up_sql = _generate_upgrade_sql()

    settlements_block = _extract_table_block(up_sql, "financial_settlements")
    for col in [
        "gross_amount",
        "refunds_and_deductions",
        "net_distributable_amount",
        "performer_share",
        "venue_share",
        "cause_share",
        "platform_fee",
        "rounding_remainder",
    ]:
        assert re.search(rf"{col}\s+NUMERIC\(14,\s*2\)", settlements_block), f"{col} must be NUMERIC(14, 2)"

    for pct_col in ["cause_pct", "performer_pct", "venue_pct", "platform_pct"]:
        assert re.search(rf"{pct_col}\s+NUMERIC\(5,\s*2\)", settlements_block), f"{pct_col} must be NUMERIC(5, 2)"

    ledger_block = _extract_table_block(up_sql, "settlement_ledger")
    assert re.search(r"amount\s+NUMERIC\(14,\s*2\)", ledger_block)
    assert re.search(r"balance_after\s+NUMERIC\(14,\s*2\)", ledger_block)

    bookings_block = _extract_table_block(up_sql, "bookings")
    assert re.search(r"total_paid\s+NUMERIC\(14,\s*2\)", bookings_block)
    assert re.search(r"cause_contribution_amount\s+NUMERIC\(14,\s*2\)", bookings_block)
    assert re.search(r"refund_amount\s+NUMERIC\(14,\s*2\)", bookings_block)


def test_event_discriminator_canonical_matrix_and_identity_columns():
    up_sql = _generate_upgrade_sql()

    events_block = _extract_table_block(up_sql, "events")
    assert "ck_events_canonical_matrix" in events_block
    assert "model_1_commercial" in events_block
    assert "model_2_open_talent" in events_block
    assert "model_3_cause_driven" in events_block

    for id_table in ["pass_checkins", "settlement_ledger", "outbox_redrive_history", "event_analytics"]:
        blk = _extract_table_block(up_sql, id_table)
        assert "GENERATED BY DEFAULT AS IDENTITY" in blk, f"{id_table} must use IDENTITY PK"


def test_outbox_passes_ucg_and_notification_constraints():
    up_sql = _generate_upgrade_sql()

    passes_block = _extract_table_block(up_sql, "digital_passes")
    assert "uq_digital_passes_booking_index" in passes_block
    assert "UNIQUE (verification_token)" in passes_block

    processed_block = _extract_table_block(up_sql, "processed_events")
    assert "PRIMARY KEY (consumer_group, event_id)" in processed_block

    outbox_block = _extract_table_block(up_sql, "event_outbox")
    assert "ck_event_outbox_status" in outbox_block
    assert "JSONB" in outbox_block

    ucg_audit_block = _extract_table_block(up_sql, "ucg_audit_ledger")
    assert "UNIQUE (idempotency_key)" in ucg_audit_block

    assert "CREATE UNIQUE INDEX idx_notifications_recipient_dedup" in up_sql
    assert "WHERE recipient_id IS NOT NULL AND dedup_key IS NOT NULL" in up_sql
    assert "CREATE UNIQUE INDEX idx_notifications_role_dedup" in up_sql
    assert "WHERE recipient_id IS NULL AND dedup_key IS NOT NULL" in up_sql


def test_single_consistent_constraint_naming_and_full_downgrade_sql():
    up_sql = _generate_upgrade_sql()

    # Verify zero duplicated prefixes (ck_..._ck_, uq_..._uq_, fk_..._fk_)
    assert not re.search(r"CONSTRAINT\s+ck_\w+_ck_", up_sql), "Duplicated ck_ prefix detected"
    assert not re.search(r"CONSTRAINT\s+uq_\w+_uq_", up_sql), "Duplicated uq_ prefix detected"
    assert not re.search(r"CONSTRAINT\s+fk_\w+_fk_", up_sql), "Duplicated fk_ prefix detected"

    expected_ck_names = [
        "ck_users_role",
        "ck_stage_venues_status",
        "ck_performance_requests_status",
        "ck_causes_status",
        "ck_cause_change_history_type",
        "ck_events_status",
        "ck_events_model",
        "ck_events_ticketing_type",
        "ck_events_canonical_matrix",
        "ck_performer_talent_applications_status",
        "ck_municipal_intimation_documents_status",
        "ck_digital_passes_status",
        "ck_pass_checkins_action",
        "ck_financial_settlements_status",
        "ck_settlement_ledger_entry_type",
        "ck_settlement_ledger_account",
        "ck_event_outbox_status",
        "ck_user_reminders_category",
        "ck_user_reminders_status",
    ]
    for ck_name in expected_ck_names:
        assert f"CONSTRAINT {ck_name} CHECK" in up_sql, f"Missing expected constraint {ck_name}"

    # Verify full downgrade head -> base includes DROP EXTENSION IF EXISTS vector;
    buf = io.StringIO()
    cfg = _make_offline_config(buf)
    with contextlib.redirect_stdout(buf):
        command.downgrade(cfg, "0002_core_schema:base", sql=True)
    full_down_sql = buf.getvalue()
    assert "DROP EXTENSION IF EXISTS vector;" in full_down_sql
    assert len(re.findall(r"DROP TABLE (\w+);", full_down_sql)) == 32
