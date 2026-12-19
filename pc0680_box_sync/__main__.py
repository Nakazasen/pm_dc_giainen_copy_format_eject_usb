"""CLI entry point for PC0680 Box download and (WARNING) SOFT vault sorting."""

from __future__ import annotations

import argparse
import json
from typing import List, Optional

from pc0680_box_sync.box_downloader import PersistentBoxDownloader
from pc0680_box_sync.inbox_sorter import audit_warning_soft_vault, sort_inbox_into_vault
from services.file_manager import read_software_list_file


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PC0680 Box Sync & Vault Sorter")
    sub = parser.add_subparsers(dest="command", required=True)

    p_sort = sub.add_parser("sort-inbox", help="Classify and extract .zip files into <vault>/<Machine>")
    p_sort.add_argument("--inbox", required=True)
    p_sort.add_argument("--vault", required=True)
    p_sort.add_argument("--delete-inbox", action="store_true")
    p_sort.add_argument("--json", action="store_true")

    p_audit = sub.add_parser("audit-vault", help="Verify shipment .txt files have original .zip archives")
    p_audit.add_argument("--vault", required=True)
    p_audit.add_argument("--json", action="store_true")

    p_dl = sub.add_parser("download", help="Download list from Box using persistent Chrome profile and sort")
    p_dl.add_argument("--list-file", required=True)
    p_dl.add_argument("--inbox", required=True)
    p_dl.add_argument("--vault", required=True)
    p_dl.add_argument("--json", action="store_true")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "sort-inbox":
        rep = sort_inbox_into_vault(args.inbox, args.vault, delete_from_inbox=args.delete_inbox)
        payload = {
            "ok": not rep.corrupt_zips and not rep.unclassified,
            "sorted": rep.sorted_items,
            "archived_old": rep.archived_old,
            "unclassified": rep.unclassified,
            "corrupt_zips": rep.corrupt_zips,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["ok"] else 2

    if args.command == "audit-vault":
        res = audit_warning_soft_vault(args.vault)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 2

    if args.command == "download":
        codes = read_software_list_file(args.list_file)
        downloader = PersistentBoxDownloader(download_dir=args.inbox)
        try:
            downloader.start()
            downloader.ensure_logged_in()
            downloaded = downloader.download_list(codes)
        finally:
            downloader.stop()
        rep = sort_inbox_into_vault(args.inbox, args.vault)
        payload = {
            "ok": bool(downloaded) and not rep.corrupt_zips,
            "downloaded": downloaded,
            "sorted": rep.sorted_items,
            "unclassified": rep.unclassified,
            "corrupt_zips": rep.corrupt_zips,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["ok"] else 2

    return 3


if __name__ == "__main__":
    raise SystemExit(main())
