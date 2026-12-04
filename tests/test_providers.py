from pathlib import Path

import pytest

from src import cli
from src.adapters.chatgpt_manual import ChatGPTManualAdapter
from src.adapters.gemini_manual import GeminiManualAdapter
from src.adapters.perplexity_manual import PerplexityManualAdapter
from src.adapters.registry import get_adapter, list_adapters
from src.db import TrackerDB
from src.export_web import build_dashboard_payload

ROOT = Path(__file__).resolve().parents[1]


def test_registry_lists_three_providers():
    ids = {a["cli_id"] for a in list_adapters()}
    assert "codex-jsonl" in ids
    assert "perplexity-manual" in ids
    assert "gemini-manual" in ids


def test_perplexity_subscription(tmp_path: Path):
    ad = PerplexityManualAdapter()
    res = ad.run(monthly_usd=20.0, period="2026-08")
    assert len(res.events) == 1
    e = res.events[0]
    assert e.source_product == "perplexity"
    assert e.money_rail == "subscription"
    assert e.grain == "subscription_period"
    assert e.cost_usd == 20.0
    assert e.input_tokens is None


def test_subscription_reingest_updates_amount(tmp_path: Path):
    """Correcting --monthly-usd must update the seat row, not double-count."""
    ad = PerplexityManualAdapter()
    db = TrackerDB(tmp_path / "t.db")
    first = ad.run(monthly_usd=20.0, period="2026-08")
    second = ad.run(monthly_usd=22.0, period="2026-08")
    assert first.events[0].event_id == second.events[0].event_id
    db.upsert_events(first.events)
    db.upsert_events(second.events)
    payload = build_dashboard_payload(db)
    assert payload["totals"]["events_n"] == 1
    assert payload["totals"]["cost_by_rail"]["subscription"] == 22.0
    db.close()


def test_gemini_csv(tmp_path: Path):
    ad = GeminiManualAdapter()
    csv_path = ROOT / "tests" / "fixtures" / "gemini_sample.csv"
    res = ad.run(csv_path=csv_path)
    assert len(res.events) == 2
    assert all(e.source_product == "gemini" for e in res.events)
    assert res.events[0].money_rail == "api_metered"


def test_plane_export_multi_provider(tmp_path: Path):
    db = TrackerDB(tmp_path / "t.db")
    p = PerplexityManualAdapter().run(monthly_usd=20.0, period="2026-08")
    g = GeminiManualAdapter().run(csv_path=ROOT / "tests" / "fixtures" / "gemini_sample.csv")
    db.upsert_events(p.events + g.events)
    for m in p.session_metas:
        db.upsert_session_meta(m)
    payload = build_dashboard_payload(db)
    assert "perplexity" in payload["totals"]["providers"]
    assert "gemini" in payload["totals"]["providers"]
    assert payload["totals"]["cost_by_rail"]["subscription"] == 20.0
    assert payload["totals"]["cost_by_product"]["perplexity"] == 20.0
    db.close()


def test_get_adapter_codex():
    a = get_adapter("codex-jsonl")
    assert a.product == "codex"


def test_chatgpt_subscription_and_invoice_idempotence(tmp_path: Path, monkeypatch, capsys):
    db_path = tmp_path / "tracker.db"
    monkeypatch.setattr(cli, "DB_PATH", db_path)
    fixture = ROOT / "tests" / "fixtures" / "chatgpt_invoice_sample.csv"
    assert cli.main(["ingest", "list"]) == 0
    assert "chatgpt-manual" in capsys.readouterr().out
    args = ["ingest", "chatgpt-manual", "--monthly-usd", "9", "--period", "2024-01",
            "--csv", str(fixture), "--no-export"]
    assert cli.main(args) == 0
    assert cli.main(args) == 0
    assert cli.main(["reprice"]) == 0
    db = TrackerDB(db_path)
    rows = [dict(row) for row in db.conn.execute("SELECT * FROM usage_events")]
    assert len(rows) == 3
    seat = next(row for row in rows if row["money_rail"] == "subscription")
    assert seat["grain"] == "subscription_period"
    assert seat["cost_usd"] == 9
    assert all(seat[field] is None for field in (
        "input_tokens", "output_tokens", "total_tokens", "unit_price_in_per_1m",
        "unit_price_out_per_1m", "pricing_as_of"))
    invoices = [row for row in rows if row["money_rail"] == "invoice_line"]
    assert len(invoices) == 2
    assert all(row["input_tokens"] is None and row["output_tokens"] is None for row in invoices)
    assert next(row for row in invoices if row["currency"] == "EUR")["cost_usd"] is None
    assert all(row["raw_ref"] is None for row in invoices)
    payload = build_dashboard_payload(db)
    assert payload["totals"]["cost_by_rail"]["subscription"] == 9
    assert payload["totals"]["cost_by_rail"]["invoice_line"] == 12.34
    db.close()


def test_chatgpt_corrected_imports_keep_identity(tmp_path: Path):
    path = tmp_path / "invoice.csv"
    path.write_text("line_id,date,amount,currency,description\none,2024-01-01,3,USD,Example\n")
    adapter = ChatGPTManualAdapter()
    first = adapter.run(monthly_usd=5, period="2024-01", csv_path=path)
    path.write_text("line_id,date,amount,currency,description\none,2024-01-02,4,EUR,Corrected\n")
    second = adapter.run(monthly_usd=6, period="2024-01", csv_path=path)
    assert [e.event_id for e in first.events] == [e.event_id for e in second.events]
    db = TrackerDB(tmp_path / "tracker.db")
    db.upsert_events(first.events)
    db.upsert_events(second.events)
    assert db.count_events() == 2
    rows = [dict(row) for row in db.conn.execute("SELECT * FROM usage_events")]
    assert next(row for row in rows if row["money_rail"] == "subscription")["cost_usd"] == 6
    invoice = next(row for row in rows if row["money_rail"] == "invoice_line")
    assert invoice["amount_native"] == 4 and invoice["currency"] == "EUR"
    db.close()


@pytest.mark.parametrize("period", [None, "2024-1", "2024-13", "2024-00", "9999-12"])
def test_chatgpt_invalid_period(period):
    with pytest.raises(ValueError, match="period"):
        ChatGPTManualAdapter().run(monthly_usd=1, period=period)


@pytest.mark.parametrize("amount", [float("nan"), float("inf"), -1])
def test_chatgpt_invalid_monthly_amount(amount):
    with pytest.raises(ValueError, match="amount"):
        ChatGPTManualAdapter().run(monthly_usd=amount, period="2024-01")


@pytest.mark.parametrize("invalid", [
    "2024-02-30,1,USD,Example",
    "2024-01-01,NaN,USD,Example",
    "2024-01-01,1e9999,USD,Example",
    "2024-01-01,1,US1,Example",
    "2024-01-01,,USD,Example",
    "2024-01-01,1,USD,",
    ",1,USD,Example",
])
def test_chatgpt_invalid_csv_is_atomic(tmp_path: Path, monkeypatch, capsys, invalid):
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "tracker.db")
    path = tmp_path / "invoice.csv"
    path.write_text("date,amount,currency,description\n2024-01-01,1,USD,Valid\n" + invalid + "\n")
    assert cli.main(["ingest", "chatgpt-manual", "--monthly-usd", "1",
                     "--period", "2024-01", "--csv", str(path), "--no-export"]) == 2
    assert "CSV row 3" in capsys.readouterr().err
    assert not (tmp_path / "tracker.db").exists()


def test_chatgpt_invoice_fallback_identity_and_duplicate_ids(tmp_path: Path):
    path = tmp_path / "invoice.csv"
    adapter = ChatGPTManualAdapter()
    path.write_text("date,amount,currency,description\n2024-01-01,1,USD,Example\n"
                    "2024-01-01,2,USD,Example\n")
    original = adapter.run(csv_path=path)
    path.write_text("date,amount,currency,description\n2024-01-01,3,USD,Example\n"
                    "2024-01-01,4,USD,Example\n")
    corrected = adapter.run(csv_path=path)
    assert len({e.event_id for e in original.events}) == 2
    assert [e.event_id for e in original.events] == [e.event_id for e in corrected.events]
    path.write_text("line_id,date,amount,currency,description\nx,2024-01-01,1,USD,A\n"
                    "x,2024-01-02,2,USD,B\n")
    with pytest.raises(ValueError, match="duplicate line_id"):
        adapter.run(csv_path=path)
