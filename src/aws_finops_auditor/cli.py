"""Command line interface for aws-finops-auditor."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .analysis import (
    audit_inventory,
    load_cost_csv,
    load_inventory,
    render_report,
    summarise_costs,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aws-finops-auditor",
        description="Offline FinOps analysis of exported AWS cost and inventory data. "
                    "No AWS credentials required.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    report = sub.add_parser("report", help="Generate a Markdown FinOps report")
    report.add_argument("--costs", help="Cost Explorer style CSV export")
    report.add_argument("--inventory", help="Inventory JSON snapshot")
    report.add_argument("--output", help="Write the report to this file instead of stdout")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "report":
        if not args.costs and not args.inventory:
            print("error: provide --costs and/or --inventory", file=sys.stderr)
            return 2
        try:
            summary = summarise_costs(load_cost_csv(args.costs)) if args.costs else None
            findings = None
            resource_count = None
            if args.inventory:
                resources = load_inventory(args.inventory)
                resource_count = len(resources)
                findings = audit_inventory(resources)
        except (OSError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        report = render_report(summary, findings, resource_count)
        if args.output:
            Path(args.output).write_text(report, encoding="utf-8")
            print(f"Report written to {args.output}")
        else:
            print(report, end="")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
