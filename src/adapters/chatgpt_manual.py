"""Local ChatGPT subscription periods and manually supplied invoice lines."""

from __future__ import annotations

import csv
import json
import math
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Optional

from src.adapters.base import IngestResult, stable_hash
from src.adapters.manual_common import session_meta_for_sub, subscription_event
from src.models import UsageEvent

CHANNEL_ID = "chatgpt_manual"


def _amount(raw: str, where: str) -> float:
    try:
        value = Decimal(str(raw).strip())
        amount = float(value)
    except (InvalidOperation, ValueError, OverflowError):
        raise ValueError(f"{where}: invalid amount") from None
    if not value.is_finite() or not math.isfinite(amount) or (value != 0 and amount == 0):
        raise ValueError(f"{where}: amount must be finite and representable")
    return amount


def _invoice_events(path: Path) -> list[UsageEvent]:
    events: list[UsageEvent] = []
    seen_ids: set[str] = set()
    occurrences: dict[tuple[str, str], int] = defaultdict(int)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        fields = reader.fieldnames or []
        required = {"date", "amount", "currency", "description"}
        missing = required - set(fields)
        if missing:
            raise ValueError(f"CSV missing columns: {', '.join(sorted(missing))}")
        if len(fields) != len(set(fields)):
            raise ValueError("CSV contains duplicate column names")
        for row_number, row in enumerate(reader, start=2):
            where = f"CSV row {row_number}"
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{where}: incorrect number of columns")
            day = row["date"].strip()
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    raise ValueError
                date.fromisoformat(day)
            except ValueError:
                raise ValueError(f"{where}: date must be a valid YYYY-MM-DD") from None
            currency = row["currency"].strip().upper()
            if not re.fullmatch(r"[A-Z]{3}", currency):
                raise ValueError(f"{where}: currency must be a 3-letter code")
            amount = _amount(row["amount"], where)
            description = row["description"].strip()
            if not description:
                raise ValueError(f"{where}: description is required")
            line_id = (row.get("line_id") or "").strip()
            if line_id:
                identity = ["id", line_id]
            else:
                key = (day, description)
                occurrences[key] += 1
                identity = ["row", day, description, occurrences[key]]
            eid = stable_hash(CHANNEL_ID, "invoice_line", json.dumps(identity, ensure_ascii=True))
            if eid in seen_ids:
                raise ValueError(f"{where}: duplicate line_id")
            seen_ids.add(eid)
            events.append(
                UsageEvent(
                    event_id=eid,
                    source_product="chatgpt",
                    source_surface="csv",
                    session_id=f"chatgpt-invoice-{eid}",
                    ts_utc=f"{day}T00:00:00+00:00",
                    model="invoice_line",
                    grain="day",
                    money_rail="invoice_line",
                    cost_usd=amount if currency == "USD" else None,
                    amount_native=amount,
                    currency=currency,
                    evidence_class="OBS",
                    ingest_channel=CHANNEL_ID,
                    label=description,
                )
            )
    return events


class ChatGPTManualAdapter:
    id = CHANNEL_ID
    product = "chatgpt"
    description = "ChatGPT seat amount and optional manually supplied invoice CSV"

    def run(
        self,
        monthly_usd: Optional[float] = None,
        period: Optional[str] = None,
        csv_path: Optional[Path] = None,
        **_: Any,
    ) -> IngestResult:
        events: list[UsageEvent] = []
        metas: list[dict[str, Any]] = []
        modes: list[str] = []
        if monthly_usd is not None:
            if not period or not re.fullmatch(r"\d{4}-\d{2}", period):
                raise ValueError("--period YYYY-MM required with --monthly-usd")
            amount = _amount(monthly_usd, "--monthly-usd")
            if amount < 0:
                raise ValueError("--monthly-usd: amount must be non-negative")
            try:
                event = subscription_event(
                    product=self.product,
                    channel=CHANNEL_ID,
                    period=period,
                    monthly_usd=amount,
                    notes="Seat amount — not per-prompt tokens or an invoice",
                )
                meta = session_meta_for_sub(self.product, period)
            except (ValueError, OverflowError):
                raise ValueError("--period must be a valid YYYY-MM") from None
            events.append(event)
            metas.append(meta)
            modes.append("subscription")
        if csv_path is not None:
            try:
                events.extend(_invoice_events(Path(csv_path)))
            except csv.Error as exc:
                raise ValueError(f"Invalid invoice CSV: {exc}") from None
            modes.append("csv")
        if not events:
            raise ValueError("Provide --monthly-usd + --period and/or a nonempty invoice --csv")
        return IngestResult(
            events=events,
            session_metas=metas,
            stats={"files_seen": int(csv_path is not None), "events": len(events), "mode": modes},
        )
