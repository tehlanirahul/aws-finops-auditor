import json
import tempfile
import unittest
from pathlib import Path

from aws_finops_auditor.analysis import (
    audit_inventory,
    load_cost_csv,
    load_inventory,
    render_report,
    summarise_costs,
)
from aws_finops_auditor.cli import main

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


class CostParsingTests(unittest.TestCase):
    def test_loads_example_costs(self):
        rows = load_cost_csv(EXAMPLES / "costs.csv")
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0].service, "Amazon EC2")

    def test_header_variants_and_money_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.csv"
            path.write_text(
                "Start Date,Product Name,Amount\n"
                "2026-11-01,Amazon EC2,\"$1,234.50\"\n"
                "2026-11-01,Total,1234.50\n",
                encoding="utf-8",
            )
            rows = load_cost_csv(path)
        self.assertEqual(len(rows), 1)  # Total row skipped
        self.assertAlmostEqual(rows[0].cost, 1234.50)

    def test_missing_column_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.csv"
            path.write_text("Date,Amount\n2026-11-01,10\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_cost_csv(path)

    def test_summary_shares_and_mom(self):
        summary = summarise_costs(load_cost_csv(EXAMPLES / "costs.csv"))
        self.assertEqual(summary.by_service[0][0], "Amazon EC2")
        self.assertIsNotNone(summary.mom_change_pct)
        self.assertGreater(summary.mom_change_pct, 0)  # November > October


class InventoryRuleTests(unittest.TestCase):
    def setUp(self):
        self.resources = load_inventory(EXAMPLES / "inventory.json")
        self.findings = audit_inventory(self.resources)
        self.rules = {(f.resource, f.rule) for f in self.findings}

    def test_unattached_volume_flagged(self):
        self.assertIn(("vol-0aaa111", "unattached-ebs-volume"), self.rules)

    def test_gp2_saving_is_twenty_percent(self):
        finding = next(f for f in self.findings if f.rule == "gp2-to-gp3")
        self.assertAlmostEqual(finding.estimated_monthly_saving, 20.00)

    def test_stopped_instance_and_old_snapshot_flagged(self):
        self.assertIn(("i-0ccc333", "stopped-instance-storage"), self.rules)
        self.assertIn(("snap-0ddd444", "old-snapshot"), self.rules)

    def test_untagged_flagged_and_clean_resource_not(self):
        self.assertIn(("i-0eee555", "untagged-resource"), self.rules)
        self.assertNotIn("vol-0fff666", {f.resource for f in self.findings})

    def test_report_renders(self):
        summary = summarise_costs(load_cost_csv(EXAMPLES / "costs.csv"))
        report = render_report(summary, self.findings, len(self.resources))
        self.assertIn("Spend by service", report)
        self.assertIn("Total estimated saving", report)


class CliTests(unittest.TestCase):
    def test_cli_writes_report_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.md"
            code = main([
                "report",
                "--costs", str(EXAMPLES / "costs.csv"),
                "--inventory", str(EXAMPLES / "inventory.json"),
                "--output", str(out),
            ])
            self.assertEqual(code, 0)
            self.assertIn("FinOps Audit", out.read_text(encoding="utf-8"))

    def test_cli_requires_an_input(self):
        self.assertEqual(main(["report"]), 2)


if __name__ == "__main__":
    unittest.main()
