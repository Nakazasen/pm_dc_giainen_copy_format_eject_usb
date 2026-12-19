"""Headless JSON CLI for USB verification, folder compare, and check history audits."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from services.file_manager import read_software_list_file
from services.folder_compare import compare_folders_once
from services.history_store import HistoryStore
from services.pipeline_service import run_independent_usb_check


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="USB Software Manager headless CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_cmp = sub.add_parser("compare-folders", help="Compare two directories once and return OK/NG")
    p_cmp.add_argument("--target", required=True)
    p_cmp.add_argument("--reference", required=True)
    p_cmp.add_argument("--no-hash", action="store_true")
    p_cmp.add_argument("--json", action="store_true")

    p_ver = sub.add_parser("verify-usb", help="Verify USB drives directly against original .zip archives")
    p_ver.add_argument("--source", required=True)
    p_ver.add_argument("--list-file", required=True)
    p_ver.add_argument("--drives", nargs="+", required=True)
    p_ver.add_argument("--no-hash", action="store_true")
    p_ver.add_argument("--json", action="store_true")

    p_his = sub.add_parser("audit-history", help="List recent check history records")
    p_his.add_argument("--limit", type=int, default=50)
    p_his.add_argument("--db-path", default=None)
    p_his.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "compare-folders":
        rep = compare_folders_once(args.target, args.reference, check_hash=not args.no_hash)
        payload = {
            "ok": rep.is_ok,
            "target": rep.target_path,
            "reference": rep.reference_path,
            "count_target": rep.count_target,
            "count_ref": rep.count_ref,
            "size_target": rep.size_target,
            "size_ref": rep.size_ref,
            "only_in_target": rep.only_in_target,
            "only_in_ref": rep.only_in_ref,
            "size_diffs": rep.size_diffs,
            "hash_diffs": rep.hash_diffs,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else rep.summary_text)
        return 0 if rep.is_ok else 2

    if args.command == "verify-usb":
        codes = read_software_list_file(args.list_file)
        res = run_independent_usb_check(
            source_root=args.source,
            software_list=codes,
            usb_drives=args.drives,
            auto_eject=False,
            check_hash=not args.no_hash,
        )
        if res.aborted_reason:
            print(json.dumps({"ok": False, "error": res.aborted_reason}, ensure_ascii=False))
            return 3
        payload = {
            "ok": res.all_ok,
            "missing": res.stage.missing_items,
            "drives": {d: r.is_ok for d, r in res.reports.items()},
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if res.all_ok else 2

    if args.command == "audit-history":
        store = HistoryStore(local_db_path=args.db_path, shared_dir="")
        rows = [e.__dict__ for e in store.list_recent(limit=args.limit)]
        print(json.dumps({"count": len(rows), "rows": rows}, ensure_ascii=False, indent=2))
        return 0

    return 3


if __name__ == "__main__":
    raise SystemExit(main())
