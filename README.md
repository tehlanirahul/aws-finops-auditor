# aws-finops-auditor

Offline FinOps analysis for AWS. Point it at a Cost Explorer CSV export
and/or a JSON inventory snapshot and get a Markdown report: spend by
service, month-over-month movement, top cost drivers, and waste findings
(unattached EBS volumes, stopped instances still billing for storage, old
snapshots, gp2 volumes that should be gp3, untagged resources).

No AWS credentials, no API calls, no third-party dependencies — Python
3.10+ standard library only. That makes it safe to run on exported data in
restricted environments, and easy to drop into a CI job or a monthly
cost-review ritual.

## Install

```bash
git clone https://github.com/tehlanirahul/aws-finops-auditor.git
cd aws-finops-auditor
pip install -e .
```

## Usage

```bash
aws-finops-auditor report \
  --costs examples/costs.csv \
  --inventory examples/inventory.json \
  --output report.md
```

Either input can be used on its own. Omit `--output` to print to stdout.

### Inputs

**Costs CSV** — a Cost Explorer style export. Header variants are handled
(`Date`/`Start Date`, `Service`/`Product Name`,
`Cost`/`Unblended Cost`/`Amount`, ...). Total rows are skipped.

**Inventory JSON** — a list of resources, or `{"resources": [...]}`. Each
resource may carry `id`, `type`, `state`, `attached`, `size_gb`,
`volume_type`, `age_days`, `monthly_cost`, and `tags`. Every field is
optional; rules only fire on the data present.

### Sample output

```markdown
# AWS FinOps Audit Report

## Spend summary

- Period: 2026-10-01 to 2026-11-01
- Total spend in export: **$13,948.10**
- Month-over-month: 2026-10 $6,676.45 -> 2026-11 $7,271.65 (+8.9%)

### Spend by service

| Service | Cost (USD) | Share |
| --- | ---: | ---: |
| Amazon EC2 | $8,810.75 | 63.2% |
| Amazon RDS | $3,755.40 | 26.9% |
...

## Waste and hygiene findings

| Resource | Rule | Est. saving / month | Detail |
| --- | --- | ---: | --- |
| snap-0ddd444 | old-snapshot | $40.00 | Snapshot is 240 days old ... |
| vol-0aaa111 | unattached-ebs-volume | $40.00 | Volume is not attached ... |
```

Savings are estimates for prioritisation. Where an inventory record has no
monthly cost, illustrative per-GB prices are used and stated in the report.
Validate before booking any saving.

## Features

- Spend by service with percentage share, month-over-month change, and a
  top-5 cost-driver list
- Waste rules: unattached EBS volumes, stopped-instance storage, snapshots
  older than 90 days, gp2 -> gp3 migration saving (~20%/GB), untagged
  resources that break cost allocation
- Tolerant CSV parsing for real-world Cost Explorer exports
- Markdown output that pastes cleanly into wikis, tickets, and PRs

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).
