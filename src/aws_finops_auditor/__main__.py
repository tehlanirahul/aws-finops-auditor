"""Allow ``python -m aws_finops_auditor``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
