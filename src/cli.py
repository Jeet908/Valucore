"""
Command-Line Interface (CLI) for the Automated Financial Modeling & Valuation Engine.

Usage:
    finmodel run --input <file_or_dir> [--output <dir>]
    py -m src.cli run --input <file_or_dir> [--output <dir>]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Ensure required workspace folders exist
INBOX_DIR = PROJECT_ROOT / "client_inbox"
OUTBOX_DIR = PROJECT_ROOT / "client_outbox"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"
INBOX_DIR.mkdir(parents=True, exist_ok=True)
OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)

from financial_engine.core.fiscal_years import year_notes
from src.ingestion.accounts import in_chosen_units, read_accounts
from src.ingestion.units import CHOICES
from src.engine.balance_check import check_record, largest_balance_difference
from src.engine.history import AccountsIncomplete, UnitNotStated, last_reported
from src.engine.orchestrator import ModelOrchestrator, _to_hist_dict
from src.exporters.executive_pack import ExecutivePackCompiler
from src.exporters.formula_checker import FormulaChecker

SUPPORTED_EXTS = {".xlsx", ".xls", ".csv", ".json", ".pdf"}


def process_file(
    file_path: str,
    output_dir: str = "outputs",
    scenarios: list[str] | None = None,
    n_years: int = 5,
    metadata_override: dict | None = None,
    valuation_inputs_override: dict | None = None,
    assumption_overrides: list | None = None,
) -> dict:
    """
    Ingests financial statement file, runs 3-statement + DCF engine, and
    compiles synchronized 3-deliverable Client Valuation Pack (.xlsx, .pdf, .pptx, .zip).
    """
    if scenarios is None:
        scenarios = ["Base", "Bull", "Bear"]

    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Input file not found: {file_path}")

    print(f"[*] Ingesting: {path.name}")
    accounts = in_chosen_units(read_accounts(path), metadata_override or {})
    normalized = accounts.figures
    metadata = {**accounts.metadata, **(metadata_override or {}),
                "currency": accounts.metadata["currency"], "unit": accounts.metadata["unit"]}

    # Every deliverable shows the same worked-out lines the model was run on.
    history = _to_hist_dict(normalized)
    worked_out = {key: history[key] for key in ("ebitda", "ebit", "pbt", "capex")}
    years = [str(period) for period in history.get("periods") or []]
    notes = [*accounts.notes, *year_notes(years), *history["history_notes"]]
    normalized = {**normalized, **worked_out, "history_notes": notes} if isinstance(normalized, dict) \
        else normalized.model_copy(update={**worked_out, "history_notes": notes})

    print(f"[*] Calibrating drivers & running 3-statement + DCF engine ({', '.join(scenarios)})...")
    orchestrator = ModelOrchestrator()
    engine_output = orchestrator.run(
        normalized,
        scenarios=scenarios,
        n_years=n_years,
        valuation_inputs=valuation_inputs_override,
        assumption_overrides=assumption_overrides,
    )
    # Asked only now, so that nobody is asked about accounts that could not be valued anyway.
    if metadata["unit"] is None:
        raise UnitNotStated(
            f"'{path.name}' does not clearly say what unit its amounts are in. Write it in the file, for example "
            f"\"Rs in lakhs\" in the heading, or state it for the run: --unit {', '.join(CHOICES)}.",
            metadata["currency"], accounts.currency_named, float(history["revenue"][last_reported(history["revenue"])]),
        )

    os.makedirs(output_dir, exist_ok=True)
    clean_name = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in metadata.get("name", path.stem))
    if not clean_name:
        clean_name = path.stem

    # Compute unified 4-stage provenance & BS audit before compiling deliverables
    base_eng = engine_output.get("Base") or engine_output.get("base") or {}
    mo = base_eng.get("model_output")
    dcf_b = base_eng.get("dcf") or base_eng.get("dcf_results") or {}
    balance_record = check_record(largest_balance_difference(history, mo))

    from financial_engine.audit.provenance import build_provenance_ledger

    coa_map = (
        normalized.get("coa_mapping_report")
        if isinstance(normalized, dict)
        else getattr(normalized, "coa_mapping_report", None)
    ) or {"format": path.suffix, "standard": str(metadata.get("standard", "IND_AS"))}

    try:
        raw_bytes = path.read_bytes()
    except Exception:
        raw_bytes = str(path).encode("utf-8")
        # The ledger still needs an input, but this digest is of the path, not the file.
        metadata["source_hash_unavailable"] = True

    model_metrics = {
        "revenue": float(getattr(mo, "is_revenue", [0.0])[-1]) if mo and getattr(mo, "is_revenue", None) else 0.0,
        "ebitda": float(getattr(mo, "is_ebitda", [0.0])[-1]) if mo and getattr(mo, "is_ebitda", None) else 0.0,
        "bs_total_assets": float(getattr(mo, "bs_total_assets", [0.0])[-1]) if mo and getattr(mo, "bs_total_assets", None) else 0.0,
        "cf_operating": float(mo.cf_cfo[-1]) if mo and getattr(mo, "cf_cfo", None) else None,
        "enterprise_value": float(dcf_b.get("enterprise_value", 0.0) or 0.0),
        "equity_value": float(dcf_b.get("equity_value", 0.0) or 0.0),
        "value_per_share": float(dcf_b.get("price_per_share", 0.0) or 0.0),
        "currency": metadata["currency"],
        "unit": metadata["unit"],
        # Valuer overrides and their reasons are hashed into the solve stage.
        "assumption_overrides": list(base_eng.get("assumption_log") or []),
    }
    provenance = build_provenance_ledger(
        job_id=str(metadata.get("job_id") or f"JOB-{clean_name[:16].upper()}"),
        raw_input=raw_bytes,
        coa_mapping=coa_map,
        model_data=model_metrics,
        invariant_status=balance_record,
    )
    metadata["provenance_ledger"] = provenance
    metadata["merkle_root_sha256"] = provenance.stage_4_merkle_root_sha256
    metadata["audit_passed"] = balance_record["all_passed"]
    metadata["max_discrepancy"] = balance_record["max_discrepancy"]

    print(f"[*] Compiling institutional 3-deliverable valuation pack into: {output_dir}")
    compiler = ExecutivePackCompiler()
    pack_res = compiler.compile_pack(
        engine_output=engine_output,
        normalized_financials=normalized,
        metadata=metadata,
        output_dir=output_dir,
        clean_name=clean_name,
    )

    print("[*] Scanning generated formulas for integrity...")
    checker = FormulaChecker()
    check_result = checker.scan(pack_res["xlsx_path"])
    if check_result.has_errors:
        print(f"[!] Warning: Formula errors detected in {pack_res['xlsx_path']}: {check_result.error_cells}")
    else:
        print(f"[+] Workbook verified: {check_result.total_formulas_scanned} formulas checked, 0 errors.")

    print(f"[OK] Successfully generated valuation pack for {path.name}:")
    print(f"    - Excel Model: {pack_res['xlsx_path']}")
    print(f"    - PDF Tear-Sheet: {pack_res['pdf_path']}")
    print(f"    - PowerPoint: {pack_res['pptx_path']}")
    print(f"    - Client Valuation Pack: {pack_res['zip_path']}")

    pack_res["metadata"] = metadata
    pack_res["engine_output"] = engine_output
    pack_res["normalized"] = normalized
    pack_res["provenance_ledger"] = provenance
    pack_res["audit_passed"] = balance_record["all_passed"]
    pack_res["max_discrepancy"] = balance_record["max_discrepancy"]
    pack_res["balance_record"] = balance_record
    pack_res["coa_mapping_report"] = (
        normalized.get("coa_mapping_report")
        if isinstance(normalized, dict)
        else getattr(normalized, "coa_mapping_report", None)
    )
    return pack_res


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Automated Financial Modeling & Valuation Engine CLI (finmodel)"
    )

    subparsers = parser.add_subparsers(dest="command")

    # Command: run
    run_parser = subparsers.add_parser("run", help="Run ingestion, forecast, and pack compilation")
    _add_run_args(run_parser)

    # Command: watch
    watch_parser = subparsers.add_parser("watch", help="Watch folder for new incoming files")
    watch_parser.add_argument("--watch-dir", default="client_inbox", help="Directory to watch")
    watch_parser.add_argument("--output-dir", "--output", default="client_outbox", help="Directory for compiled packs")
    watch_parser.add_argument("--interval", type=float, default=2.0, help="Polling interval in seconds")

    # Also support direct arguments without 'run' subcommand
    _add_run_args(parser)

    return parser


def _add_run_args(p: argparse.ArgumentParser):
    p.add_argument(
        "--input", "-i", help="Input financial statement file or directory (.xlsx, .xls, .csv, .json, .pdf)"
    )
    p.add_argument(
        "--output", "--output-dir", "-o", dest="output", default=None,
        help="Output directory for generated client valuation packs (.xlsx, .pdf, .pptx, .zip)"
    )
    p.add_argument(
        "--scenarios", "-s", nargs="+", default=["Base", "Bull", "Bear"], help="Scenarios to run"
    )
    p.add_argument(
        "--n-years", "-n", type=int, default=5, help="Number of forecast years"
    )
    p.add_argument(
        "--unit", choices=list(CHOICES), default=None,
        help="Unit the amounts are in, for a file that does not say. It overrides what a file does say"
    )
    p.add_argument(
        "--currency", default=None, help="Currency of the amounts as a three-letter code, such as INR"
    )


def main():
    parser = _build_parser()
    args = parser.parse_args()

    # Handle watch command
    if args.command == "watch":
        from src.watcher import run_watcher
        run_watcher(
            watch_dir=args.watch_dir,
            output_dir=args.output_dir,
            poll_interval=args.interval,
        )
        return

    # Handle run command or default
    if not args.input:
        parser.print_help()
        sys.exit(1)

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"[!] Error: Path does not exist: {input_path}")
        sys.exit(1)

    # Determine default output dir
    output_dir = args.output
    if not output_dir:
        if "inbox" in str(input_path).lower():
            output_dir = "client_outbox"
        else:
            output_dir = "outputs"

    os.makedirs(output_dir, exist_ok=True)
    options = {
        "output_dir": output_dir, "scenarios": args.scenarios, "n_years": args.n_years,
        "metadata_override": {key: value for key, value in (("unit", args.unit), ("currency", args.currency)) if value},
    }

    if input_path.is_dir():
        files = [
            p for p in input_path.iterdir()
            if p.suffix.lower() in SUPPORTED_EXTS
            and not p.name.startswith("~")
            and not p.name.startswith(".")
        ]
        if not files:
            print(f"[*] No financial files found in directory {input_path}")
            return

        print(f"[*] Batch processing {len(files)} files from {input_path} -> {output_dir}")
        success_count = 0
        for f in files:
            try:
                process_file(str(f), **options)
                success_count += 1
            except Exception as e:
                print(f"[!] Error processing {f.name}: {e}")

        print(f"\n[OK] Batch complete: {success_count}/{len(files)} packs compiled successfully in '{output_dir}'.")
    else:
        try:
            pack_res = process_file(str(input_path), **options)
        except AccountsIncomplete as exc:
            sys.exit(f"[!] {exc}")
        print(f"\n[OK] Successfully compiled financial valuation pack: {pack_res['zip_path']}")


if __name__ == "__main__":
    main()
