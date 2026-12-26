"""CLI runner for the 4-agent autonomous GTM pipeline."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.gtm.gtm_agents import DEFAULT_QUEUE_PATH, run_gtm_pipeline


def main() -> None:
    parser = argparse.ArgumentParser(description="Run ValuCore 4-Agent GTM Pipeline")
    parser.add_argument("--targets", type=Path, default=None, help="Optional JSON file of TargetFirm objects with contact_email")
    parser.add_argument("--send", action="store_true", help="Dispatch emails via configured SMTP (default is dry-run)")
    parser.add_argument("--app-url", default=None, help="Address named in the emails (default: PUBLIC_APP_URL)")
    args = parser.parse_args()

    result = run_gtm_pipeline(
        targets_file=args.targets,
        queue_out_path=DEFAULT_QUEUE_PATH,
        app_url=args.app_url,
        dry_run=not args.send,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
