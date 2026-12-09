from __future__ import annotations

from app.main import app as main_app


def test_task26_2_v3_consolidated_operations_registered() -> None:
    paths = set(main_app.openapi()["paths"].keys())
    required_v3_paths = {
        "/api/v3/auth/login",
        "/api/v3/auth/demo-login",
        "/api/v3/auth/register",
        "/api/v3/auth/me",
        "/api/v3/auth/logout",
        "/api/v3/venues",
        "/api/v3/venues/{venue_id}",
        "/api/v3/events",
        "/api/v3/events/{event_id}",
        "/api/v3/events/{event_id}/cancel",
        "/api/v3/requests",
        "/api/v3/talent/opportunities",
        "/api/v3/talent/applications/my",
        "/api/v3/bookings",
        "/api/v3/bookings/{booking_id}/cancel",
        "/api/v3/passes/my-passes",
        "/api/v3/passes/my-passes/details",
        "/api/v3/passes/check-in",
        "/api/v3/causes",
        "/api/v3/causes/{cause_id}/contribute",
        "/api/v3/contributions",
        "/api/v3/settlements",
        "/api/v3/settlements/calculate-preview",
        "/api/v3/notifications",
        "/api/v3/reminders",
        "/api/v3/users/me/reminders",
        "/api/v3/journeys",
        "/api/v3/journeys/prepare/{booking_id}",
        "/api/v3/journeys/{journey_id}/revoke",
    }
    missing = required_v3_paths - paths
    assert not missing, f"Missing consolidated v3 endpoints: {missing}"


def test_task26_2_superseded_legacy_routes_marked_deprecated() -> None:
    openapi = main_app.openapi()["paths"]
    deprecated_routes = [
        ("/api/venues", "get"),
        ("/api/events", "get"),
        ("/api/bookings", "post"),
        ("/api/causes", "get"),
        ("/api/requests", "get"),
        ("/api/notifications", "get"),
        ("/api/passes/my-passes", "get"),
        ("/api/reminders", "get"),
        ("/api/talent/opportunities", "get"),
        ("/api/settlements", "get"),
    ]
    for path, method in deprecated_routes:
        assert path in openapi, f"Expected legacy compatibility path {path} in OpenAPI"
        op = openapi[path][method]
        assert op.get("deprecated") is True, f"Expected {method.upper()} {path} to be marked deprecated=True"


def test_task26_2_retained_integrations_remain_active_and_non_deprecated() -> None:
    openapi = main_app.openapi()["paths"]
    retained_routes = [
        ("/api/ucg/devices", "get"),
        ("/api/help/faqs", "get"),
        ("/api/ai/command", "post"),
        ("/api/civic/intimation-letters", "get"),
        ("/health", "get"),
    ]
    for path, method in retained_routes:
        assert path in openapi, f"Missing retained route {path}"
        op = openapi[path][method]
        assert op.get("deprecated") is not True, f"Retained route {method.upper()} {path} must not be deprecated"


def test_task26_2_ucg_security_and_financial_helpers_remain_importable() -> None:
    from decimal import Decimal

    from app.services.financial_settlement import (
        DEFAULT_MODEL_1_ALLOCATION,
        calculate_exact_allocation,
    )
    from app.ucg.security import verify_device_permission

    assert callable(verify_device_permission)
    alloc = calculate_exact_allocation(
        gross_amount=Decimal("1000.00"),
        split_rule=DEFAULT_MODEL_1_ALLOCATION,
        refunds_and_deductions=Decimal("0.00"),
    )
    assert Decimal(str(alloc["cause_share"])) == Decimal("700.00")
    assert Decimal(str(alloc["performer_share"])) == Decimal("150.00")
    assert Decimal(str(alloc["venue_share"])) == Decimal("150.00")
