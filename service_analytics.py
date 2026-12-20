"""Validate and transform ticket exports into reproducible operational metrics."""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import re
from pathlib import Path
from statistics import mean, median
import sys

ROOT = Path(__file__).resolve().parent
TARGET_HOURS = {"P1": 4, "P2": 8, "P3": 24, "P4": 72}
REQUIRED = ("ticket_id", "priority", "queue", "opened_at", "resolved_at")


class InputError(ValueError):
    pass


def timestamp(value: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise InputError("timestamp required")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise InputError("invalid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InputError("explicit time-zone offset required (Z or ±HH:MM)")
    # datetime aceita minutos/segundos fora da faixa no offset e os normaliza.
    offset = re.search(r"[+-]([0-9]{2})(?::?([0-9]{2}))?(?::?([0-9]{2})(?:[.,][0-9]+)?)?$", value.strip())
    if offset and any(int(part) >= limit for part, limit in zip(offset.groups(), (24, 60, 60)) if part is not None):
        raise InputError("invalid time-zone offset")
    return parsed.astimezone(timezone.utc)


def hours(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 3600


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    priority: str
    queue: str
    opened: datetime
    resolved: datetime | None

    @property
    def deadline(self) -> datetime:
        return self.opened + timedelta(hours=TARGET_HOURS[self.priority])

    def is_closed(self, as_of: datetime) -> bool:
        return self.resolved is not None and self.resolved <= as_of


def read_csv(path: Path) -> list[Ticket]:
    """Strict ETL: normalize to UTC, fail entire import on invalid rows."""
    records, seen = [], set()
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames is None or set(reader.fieldnames) != set(REQUIRED) or len(reader.fieldnames) != len(REQUIRED):
            raise InputError("CSV must contain exactly: " + ",".join(REQUIRED))
        for row in reader:
            line = reader.line_num
            try:
                if len(records) >= 100_000:
                    raise InputError("limit is 100,000 tickets per import")
                if None in row or any(row[k] is None for k in REQUIRED):
                    raise InputError("missing or extra columns")
                ticket_id, priority, queue = (row[k].strip() for k in ("ticket_id", "priority", "queue"))
                if not 1 <= len(ticket_id) <= 64 or not 1 <= len(queue) <= 120:
                    raise InputError("ticket_id and queue must be nonempty (max 64/120 characters)")
                if any(ord(c) < 32 for c in ticket_id + queue):
                    raise InputError("ticket_id and queue cannot contain control characters")
                if ticket_id in seen:
                    raise InputError(f"duplicate ticket_id: {ticket_id}")
                if priority not in TARGET_HOURS:
                    raise InputError("priority must be P1, P2, P3 or P4")
                opened = timestamp(row["opened_at"])
                closed = timestamp(row["resolved_at"]) if row["resolved_at"].strip() else None
                if closed is not None and closed < opened:
                    raise InputError("resolution precedes opening")
                records.append(Ticket(ticket_id, priority, queue, opened, closed))
                seen.add(ticket_id)
            except (InputError, OverflowError) as exc:
                raise InputError(f"CSV line {line}: {exc}") from exc
    return records


def metrics(tickets: list[Ticket], as_of: datetime) -> dict:
    """Metrics for tickets opened by an as-of time; no pause deduction."""
    selected = [t for t in tickets if t.opened <= as_of]
    closed = [t for t in selected if t.is_closed(as_of)]
    active = [t for t in selected if not t.is_closed(as_of)]
    durations = [hours(t.opened, t.resolved) for t in closed]
    sla_met = sum(t.resolved <= t.deadline for t in closed)
    sla_breached_closed = len(closed) - sla_met
    # No instante exato do prazo, um chamado aberto ainda não ultrapassou a meta.
    sla_breached_open = sum(as_of > t.deadline for t in active)
    breached = sla_breached_closed + sla_breached_open
    assessed = len(closed) + sla_breached_open
    return {
        "tickets_opened": len(selected), "resolved": len(closed), "backlog": len(active),
        "sla_met": sla_met, "sla_breached_closed": sla_breached_closed,
        "sla_breached_open": sla_breached_open, "sla_breached_total": breached,
        "sla_pending": len(active)-sla_breached_open, "sla_assessed": assessed,
        "breach_rate_pct": round(100*breached/assessed, 2) if assessed else None,
        "resolution_met_rate_pct": round(100*sla_met/len(closed), 2) if closed else None,
        "mttr_hours": round(mean(durations), 2) if durations else None,
        "median_resolution_hours": round(median(durations), 2) if durations else None,
        "oldest_backlog_age_hours": round(max(hours(t.opened, as_of) for t in active), 2) if active else None,
    }


def breakdown(tickets: list[Ticket], as_of: datetime, field: str) -> dict:
    groups: dict[str, list[Ticket]] = {}
    for ticket in tickets:
        if ticket.opened <= as_of:
            groups.setdefault(getattr(ticket, field), []).append(ticket)
    return {key: metrics(groups[key], as_of) for key in sorted(groups)}


def trend(tickets: list[Ticket], as_of: datetime, days: int) -> list[dict]:
    if not 1 <= days <= 366:
        raise InputError("trend days must be 1–366")
    last_day = as_of.date()
    first_day = last_day - timedelta(days=days-1)
    created, closed = {}, {}
    for t in tickets:
        if t.opened <= as_of:
            day = t.opened.date()
            created[day] = created.get(day, 0) + 1
        if t.is_closed(as_of):
            day = t.resolved.date()
            closed[day] = closed.get(day, 0) + 1
    backlog = sum(n for day, n in created.items() if day < first_day) - sum(n for day, n in closed.items() if day < first_day)
    result = []
    for i in range(days):
        day = first_day + timedelta(days=i)
        arrivals, resolutions = created.get(day, 0), closed.get(day, 0)
        backlog += arrivals - resolutions
        result.append({"utc_date": day.isoformat(), "opened": arrivals, "resolved": resolutions,
                       "backlog_end": backlog, "partial_day": day == last_day})
    return result


def report(tickets: list[Ticket], as_of: datetime, trend_days: int) -> dict:
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise InputError("as_of must be timezone-aware")
    as_of = as_of.astimezone(timezone.utc)
    return {
        "as_of_utc": as_of.isoformat(),
        "source_rows": len(tickets),
        "excluded_future_openings": sum(t.opened > as_of for t in tickets),
        "targets_hours": TARGET_HOURS,
        "overall": metrics(tickets, as_of),
        "by_priority": breakdown(tickets, as_of, "priority"),
        "by_queue": breakdown(tickets, as_of, "queue"),
        "daily_utc": trend(tickets, as_of, trend_days),
    }


def text_report(data: dict) -> str:
    m = data["overall"]
    fmt = lambda value: "n/a" if value is None else str(value)
    lines = [
        "SERVICE ANALYTICS — synthetic service desk",
        f"As of (UTC): {data['as_of_utc']}",
        f"Rows imported: {data['source_rows']} | Future openings excluded: {data['excluded_future_openings']}",
        "",
        f"Opened: {m['tickets_opened']}   Resolved: {m['resolved']}   Backlog: {m['backlog']}",
        f"SLA met: {m['sla_met']}   Breached resolved: {m['sla_breached_closed']}   Overdue open: {m['sla_breached_open']}   Pending: {m['sla_pending']}",
        f"Breach rate (assessed): {fmt(m['breach_rate_pct'])}%   Resolved within target: {fmt(m['resolution_met_rate_pct'])}%",
        f"Mean resolution time: {fmt(m['mttr_hours'])} h   Median: {fmt(m['median_resolution_hours'])} h",
        "",
        "Priority | Opened | Resolved | Backlog | Breached",
    ]
    for key, values in data["by_priority"].items():
        lines.append(f"{key:<8} | {values['tickets_opened']:>6} | {values['resolved']:>8} | {values['backlog']:>7} | {values['sla_breached_total']:>8}")
    lines.extend(["", "Queue | Backlog | Overdue open"])
    for key, values in data["by_queue"].items():
        lines.append(f"{key} | {values['backlog']} | {values['sla_breached_open']}")
    lines.extend(["", "UTC daily trends: opened | resolved | ending backlog"])
    for row in data["daily_utc"]:
        marker = " (partial)" if row["partial_day"] else ""
        lines.append(f"{row['utc_date']}{marker}: {row['opened']} | {row['resolved']} | {row['backlog_end']}")
    return "\n".join(lines)


def export_trend(data: dict, path: Path) -> None:
    fields = ("utc_date", "opened", "resolved", "backlog_end", "partial_day")
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(data["daily_utc"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "data" / "tickets.csv")
    parser.add_argument("--as-of", help="Explicit UTC or offset e.g. 2026-12-18T12:00:00Z; default now UTC")
    parser.add_argument("--trend-days", type=int, default=7)
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--export-json", type=Path)
    parser.add_argument("--export-trends", type=Path)
    args = parser.parse_args()
    try:
        paths = [p.resolve() for p in (args.input, args.export_json, args.export_trends) if p is not None]
        # Links físicos podem ter nomes distintos e ainda apontar para o mesmo arquivo.
        for index, path in enumerate(paths):
            for other in paths[index + 1:]:
                if path == other or (path.exists() and other.exists() and path.samefile(other)):
                    raise InputError("input and output file paths must be distinct")
        data = report(read_csv(args.input), timestamp(args.as_of) if args.as_of else datetime.now(timezone.utc),
                      args.trend_days)
        payload = json.dumps(data, indent=2, ensure_ascii=False)
        if args.export_json:
            args.export_json.write_text(payload+"\n", encoding="utf-8")
        if args.export_trends:
            export_trend(data, args.export_trends)
        print(payload if args.format == "json" else text_report(data))
    except (InputError, OSError, UnicodeError, csv.Error, OverflowError) as exc:
        print(f"Import/report failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
