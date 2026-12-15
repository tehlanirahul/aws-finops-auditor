"""Parsing and analysis logic for cost exports and resource inventories.

The tool is deliberately offline: it never calls AWS APIs and needs no
credentials. Feed it a Cost Explorer style CSV export and/or a JSON
inventory snapshot and it produces a Markdown report.
"""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

# Illustrative unit prices (USD per GB-month) used only when an inventory
# record carries no monthly cost of its own. They are heuristics for
# prioritisation, not billing figures.
EBS_GP2_PER_GB = 0.10
EBS_GP3_PER_GB = 0.08
SNAPSHOT_PER_GB = 0.05
OLD_SNAPSHOT_DAYS = 90


@dataclass(frozen=True)
class CostRow:
    """One normalised row from a cost export."""

    day: date
    service: str
    cost: float


@dataclass
class Finding:
    """A single waste / hygiene finding from the inventory rules."""

    resource: str
    rule: str
    detail: str
    estimated_monthly_saving: float = 0.0


@dataclass
class CostSummary:
    """Aggregated view over a set of cost rows."""

    total: float
    by_service: list[tuple[str, float]]
    by_month: list[tuple[str, float]]
    mom_change_pct: float | None
    first_day: date | None
    last_day: date | None


def _normalise_header(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", header.lower())


_DATE_HEADERS = {"date", "day", "startdate", "usagedate", "billingdate", "month"}
_SERVICE_HEADERS = {"service", "product", "servicename", "productname", "awsservice"}
_COST_HEADERS = {
    "cost", "amount", "unblendedcost", "blendedcost", "amortizedcost",
    "netamortizedcost", "totalcost", "costusd", "charges",
}


def _parse_date(value: str) -> date:
    value = value.strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d-%b-%Y", "%Y-%m"):
        try:
            parsed = datetime.strptime(value, fmt)
            return parsed.date().replace(day=1) if fmt == "%Y-%m" else parsed.date()
        except ValueError:
            continue
    # ISO timestamps such as 2026-11-01T00:00:00Z
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError as exc:
        raise ValueError(f"Unrecognised date value: {value!r}") from exc


def _parse_money(value: str) -> float:
    cleaned = value.strip().replace("$", "").replace(",", "").replace("USD", "").strip()
    if cleaned in {"", "-"}:
        return 0.0
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    return float(cleaned)


def load_cost_csv(path: str | Path) -> list[CostRow]:
    """Load a Cost Explorer style CSV, tolerating common header variants."""
    rows: list[CostRow] = []
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("Cost CSV has no header row")
        mapping: dict[str, str] = {}
        for header in reader.fieldnames:
            key = _normalise_header(header)
            if key in _DATE_HEADERS:
                mapping.setdefault("date", header)
            elif key in _SERVICE_HEADERS:
                mapping.setdefault("service", header)
            elif key in _COST_HEADERS:
                mapping.setdefault("cost", header)
        missing = {"date", "service", "cost"} - mapping.keys()
        if missing:
            raise ValueError(
                f"Cost CSV is missing required column(s): {', '.join(sorted(missing))}. "
                f"Found headers: {reader.fieldnames}"
            )
        for line in reader:
            service = (line[mapping["service"]] or "").strip()
            if not service or service.lower() in {"total", "grand total"}:
                continue
            rows.append(
                CostRow(
                    day=_parse_date(line[mapping["date"]]),
                    service=service,
                    cost=_parse_money(line[mapping["cost"]] or "0"),
                )
            )
    if not rows:
        raise ValueError("Cost CSV contained no data rows")
    return rows


def summarise_costs(rows: Iterable[CostRow]) -> CostSummary:
    """Aggregate cost rows by service and month, with month-over-month change."""
    rows = list(rows)
    by_service: dict[str, float] = defaultdict(float)
    by_month: dict[str, float] = defaultdict(float)
    for row in rows:
        by_service[row.service] += row.cost
        by_month[row.day.strftime("%Y-%m")] += row.cost
    months = sorted(by_month.items())
    mom: float | None = None
    if len(months) >= 2 and months[-2][1] != 0:
        mom = (months[-1][1] - months[-2][1]) / abs(months[-2][1]) * 100.0
    days = [r.day for r in rows]
    return CostSummary(
        total=sum(r.cost for r in rows),
        by_service=sorted(by_service.items(), key=lambda kv: kv[1], reverse=True),
        by_month=months,
        mom_change_pct=mom,
        first_day=min(days) if days else None,
        last_day=max(days) if days else None,
    )


def load_inventory(path: str | Path) -> list[dict[str, Any]]:
    """Load an inventory JSON file (a list, or an object with ``resources``)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        resources = data.get("resources")
        if not isinstance(resources, list):
            raise ValueError('Inventory JSON object must contain a "resources" list')
        return resources
    if isinstance(data, list):
        return data
    raise ValueError("Inventory JSON must be a list or an object with a resources list")


def _resource_name(resource: dict[str, Any]) -> str:
    for key in ("id", "name", "resource_id", "arn"):
        if resource.get(key):
            return str(resource[key])
    return "<unnamed>"


def _resource_type(resource: dict[str, Any]) -> str:
    return str(resource.get("type") or resource.get("resource_type") or "").lower()


def _monthly_cost(resource: dict[str, Any]) -> float | None:
    for key in ("monthly_cost", "cost", "monthlyCost"):
        if resource.get(key) is not None:
            return float(resource[key])
    return None


def _size_gb(resource: dict[str, Any]) -> float:
    for key in ("size_gb", "sizeGB", "size"):
        if resource.get(key) is not None:
            return float(resource[key])
    return 0.0


def _has_tags(resource: dict[str, Any]) -> bool:
    tags = resource.get("tags")
    if isinstance(tags, dict):
        return bool(tags)
    if isinstance(tags, list):
        return bool(tags)
    return False


def audit_inventory(resources: Iterable[dict[str, Any]]) -> list[Finding]:
    """Apply waste/hygiene rules to inventory records.

    Savings are estimates. Where a record has no monthly cost, an
    illustrative per-GB price is used (see module constants); the report
    states the heuristic next to every figure.
    """
    findings: list[Finding] = []
    for resource in resources:
        name = _resource_name(resource)
        rtype = _resource_type(resource)
        state = str(resource.get("state") or resource.get("status") or "").lower()
        cost = _monthly_cost(resource)
        size = _size_gb(resource)
        is_volume = "ebs" in rtype or "volume" in rtype
        is_snapshot = "snapshot" in rtype
        is_instance = "ec2" in rtype or "instance" in rtype

        if is_volume and (resource.get("attached") is False or state == "available"):
            saving = cost if cost is not None else size * EBS_GP3_PER_GB
            findings.append(Finding(
                name, "unattached-ebs-volume",
                f"Volume is not attached to any instance ({size:g} GB). "
                "Snapshot it if needed, then delete.",
                round(saving, 2),
            ))
        if is_instance and state == "stopped":
            saving = cost if cost is not None else size * EBS_GP3_PER_GB
            findings.append(Finding(
                name, "stopped-instance-storage",
                "Instance is stopped but its EBS storage still bills. "
                "Terminate it or snapshot-and-delete the volumes if it is no longer needed.",
                round(saving, 2),
            ))
        if is_snapshot:
            age = resource.get("age_days", resource.get("created_days_ago"))
            if age is not None and float(age) > OLD_SNAPSHOT_DAYS:
                saving = cost if cost is not None else size * SNAPSHOT_PER_GB
                findings.append(Finding(
                    name, "old-snapshot",
                    f"Snapshot is {int(float(age))} days old (threshold {OLD_SNAPSHOT_DAYS}). "
                    "Confirm retention requirements, then delete.",
                    round(saving, 2),
                ))
        if is_volume and str(resource.get("volume_type", "")).lower() == "gp2":
            if cost is not None:
                saving = cost * (1 - EBS_GP3_PER_GB / EBS_GP2_PER_GB)
            else:
                saving = size * (EBS_GP2_PER_GB - EBS_GP3_PER_GB)
            findings.append(Finding(
                name, "gp2-to-gp3",
                f"gp2 volume ({size:g} GB) can move to gp3 for roughly 20% less "
                "per GB at equal or better baseline performance.",
                round(saving, 2),
            ))
        if not _has_tags(resource):
            findings.append(Finding(
                name, "untagged-resource",
                "No tags found. Untagged resources cannot be allocated to a "
                "team, application, or cost centre in showback reporting.",
                0.0,
            ))
    return sorted(findings, key=lambda f: f.estimated_monthly_saving, reverse=True)


def render_report(
    summary: CostSummary | None,
    findings: list[Finding] | None,
    resource_count: int | None = None,
) -> str:
    """Render the Markdown FinOps report."""
    lines: list[str] = ["# AWS FinOps Audit Report", ""]
    if summary is not None:
        lines += [
            "## Spend summary",
            "",
            f"- Period: {summary.first_day} to {summary.last_day}",
            f"- Total spend in export: **${summary.total:,.2f}**",
        ]
        if summary.mom_change_pct is not None and len(summary.by_month) >= 2:
            prev, latest = summary.by_month[-2], summary.by_month[-1]
            lines.append(
                f"- Month-over-month: {prev[0]} ${prev[1]:,.2f} -> "
                f"{latest[0]} ${latest[1]:,.2f} "
                f"({summary.mom_change_pct:+.1f}%)"
            )
        lines += ["", "### Spend by service", "",
                  "| Service | Cost (USD) | Share |", "| --- | ---: | ---: |"]
        for service, cost in summary.by_service:
            share = (cost / summary.total * 100.0) if summary.total else 0.0
            lines.append(f"| {service} | ${cost:,.2f} | {share:.1f}% |")
        lines += ["", "### Top cost drivers", ""]
        for rank, (service, cost) in enumerate(summary.by_service[:5], start=1):
            share = (cost / summary.total * 100.0) if summary.total else 0.0
            lines.append(f"{rank}. **{service}** — ${cost:,.2f} ({share:.1f}% of spend)")
        lines.append("")
    if findings is not None:
        total_saving = sum(f.estimated_monthly_saving for f in findings)
        lines += ["## Waste and hygiene findings", ""]
        if resource_count is not None:
            lines.append(f"Resources audited: {resource_count}. Findings: {len(findings)}.")
            lines.append("")
        if findings:
            lines += ["| Resource | Rule | Est. saving / month | Detail |",
                      "| --- | --- | ---: | --- |"]
            for finding in findings:
                saving = (
                    f"${finding.estimated_monthly_saving:,.2f}"
                    if finding.estimated_monthly_saving else "—"
                )
                lines.append(
                    f"| {finding.resource} | {finding.rule} | {saving} | {finding.detail} |"
                )
            lines += [
                "",
                f"**Total estimated saving: ${total_saving:,.2f}/month "
                f"(${total_saving * 12:,.2f}/year).**",
                "",
                "> Savings are estimates for prioritisation. Where an inventory "
                "record had no monthly cost, illustrative prices were used "
                f"(gp3 ${EBS_GP3_PER_GB:.2f}/GB-month, gp2 ${EBS_GP2_PER_GB:.2f}/GB-month, "
                f"snapshots ${SNAPSHOT_PER_GB:.2f}/GB-month). Findings on the same "
                "resource may overlap, so validate before booking any saving.",
            ]
        else:
            lines.append("No waste or hygiene findings. Nice and tidy.")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
