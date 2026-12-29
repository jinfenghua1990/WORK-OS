"""Regression test ensuring frontend-called tax_integration routes stay exposed in production app.main."""

from app.main import app


def test_tax_integration_production_routes_exposed():
    paths = app.openapi()["paths"]

    expected = {
        "/api/v1/tax-integration/cloud-finance/default-entity": {"get"},
        "/api/v1/tax-integration/cloud-finance/periods": {"get"},
        "/api/v1/tax-integration/cloud-finance/reports/{kind}": {"get"},
        "/api/v1/tax-integration/cloud-finance/invoice-preview": {"get"},
        "/api/v1/tax-integration/cloud-finance/invoice-confirm": {"post"},
        "/api/v1/tax-integration/cloud-finance/invoice-sync-preview": {"get"},
        "/api/v1/tax-integration/cloud-finance/invoice-sync-confirm": {"post"},
        "/api/v1/tax-integration/cloud-finance/invoice-sync-history": {"get"},
        "/api/v1/tax-integration/cloud-finance/invoice-sync-latest-report": {"get"},
        "/api/v1/tax-integration/cloud-finance/invoice-sync-recent": {"post"},
        "/api/v1/tax-integration/cloud-finance/invoice-sync-queue": {"post"},
        "/api/v1/tax-integration/cloud-finance/invoice-sync-drain/{job_id}": {"post"},
        "/api/v1/tax-integration/cloud-finance/bank-mappings": {"get", "post"},
        "/api/v1/tax-integration/cloud-finance/bank-reconciliation": {"get"},
        "/api/v1/tax-integration/cloud-finance/voucher-push-preview": {"get"},
        "/api/v1/tax-integration/cloud-invoice/items": {"get"},
        "/api/v1/tax-integration/cloud-invoice/items/sync": {"post"},
    }

    missing = []
    for path, methods in expected.items():
        if path not in paths:
            missing.append(f"{path} (missing path)")
            continue
        registered = {m.lower() for m in paths[path].keys()}
        for m in methods:
            if m not in registered:
                missing.append(f"{m.upper()} {path}")

    assert not missing, f"Frontend tax_integration routes missing from app.main: {missing}"


def test_invoice_register_allows_page_size_up_to_200():
    spec = app.openapi()["paths"]["/api/v1/treasury/invoice-register/{direction}"]["get"]
    params = {p["name"]: p["schema"] for p in spec.get("parameters", [])}
    assert "page_size" in params
    assert params["page_size"].get("maximum", 0) >= 200

