"""Local Outlook COM notification mailer with offline pending queue for urgent USB checks."""

from __future__ import annotations

import html
import json
import os
from datetime import datetime
from typing import Any, Callable, List, Optional

from core.config import PENDING_MAILS_FILE
from core.logger import write_log


class OutlookNotifier:
    """Send HTML urgent check notifications via Windows Outlook COM with retry queue."""

    def __init__(
        self,
        com_dispatch: Optional[Callable[[str], Any]] = None,
        queue_file: Optional[str] = None,
    ) -> None:
        self._com_dispatch = com_dispatch
        self.queue_file = queue_file or PENDING_MAILS_FILE

    def _get_outlook(self) -> Any:
        if self._com_dispatch is not None:
            return self._com_dispatch("Outlook.Application")
        import win32com.client  # lazy import so Linux/headless tests stay clean

        return win32com.client.Dispatch("Outlook.Application")

    @staticmethod
    def build_urgent_check_html(
        *,
        employee_code: str,
        full_name: str,
        section: str,
        machine_name: str,
        software_list: List[str],
        usb_results: dict[str, str],
        overall_ok: bool,
        reason: str,
        timestamp: Optional[str] = None,
    ) -> tuple[str, str]:
        """Build plain, readable Vietnamese subject and HTML body for urgent double-check emails."""
        ts = timestamp or datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        status_text = "ĐẠT (OK)" if overall_ok else "KHÔNG ĐẠT (NG)"
        status_color = "#16A34A" if overall_ok else "#DC2626"
        subject = f"[USB Soft][Kiểm tra gấp - {status_text}] {machine_name} - {full_name} ({employee_code})"

        rows_html = "".join(
            f"<tr><td style='border:1px solid #CBD5E1;padding:6px'>{html.escape(drv)}</td>"
            f"<td style='border:1px solid #CBD5E1;padding:6px'>{html.escape(detail)}</td></tr>"
            for drv, detail in usb_results.items()
        )
        soft_html = "<br/>".join(html.escape(s) for s in software_list)
        body = f"""
        <div style="font-family:'Segoe UI',Arial,sans-serif;font-size:13px;color:#0F172A">
          <h3 style="margin:0 0 8px 0;color:{status_color}">
            Thông báo tự kiểm tra gấp phần mềm USB: {status_text}
          </h3>
          <p>Kỹ thuật đã thực hiện đối chiếu USB trực tiếp với file <b>.zip</b> gốc trong thư mục (WARNING) SOFT thay nhóm Quản lý KTCT.</p>
          <table style="border-collapse:collapse;width:100%;max-width:720px">
            <tr><td style="border:1px solid #CBD5E1;padding:6px;width:180px"><b>Thời gian</b></td><td style="border:1px solid #CBD5E1;padding:6px">{html.escape(ts)}</td></tr>
            <tr><td style="border:1px solid #CBD5E1;padding:6px"><b>Người thực hiện</b></td><td style="border:1px solid #CBD5E1;padding:6px">{html.escape(full_name)} ({html.escape(employee_code)}) - {html.escape(section)}</td></tr>
            <tr><td style="border:1px solid #CBD5E1;padding:6px"><b>Loại máy</b></td><td style="border:1px solid #CBD5E1;padding:6px">{html.escape(machine_name)}</td></tr>
            <tr><td style="border:1px solid #CBD5E1;padding:6px"><b>Lý do kiểm tra gấp</b></td><td style="border:1px solid #CBD5E1;padding:6px">{html.escape(reason)}</td></tr>
            <tr><td style="border:1px solid #CBD5E1;padding:6px"><b>Danh sách phần mềm</b></td><td style="border:1px solid #CBD5E1;padding:6px">{soft_html}</td></tr>
          </table>
          <h4 style="margin:12px 0 6px 0">Kết quả từng USB</h4>
          <table style="border-collapse:collapse;width:100%;max-width:720px">
            <tr style="background:#E2E8F0"><th style="border:1px solid #CBD5E1;padding:6px;text-align:left">Ổ USB</th><th style="border:1px solid #CBD5E1;padding:6px;text-align:left">Kết quả</th></tr>
            {rows_html}
          </table>
        </div>
        """
        return subject, body

    def _enqueue(self, payload: dict) -> None:
        os.makedirs(os.path.dirname(self.queue_file), exist_ok=True)
        existing: List[dict] = []
        if os.path.isfile(self.queue_file):
            try:
                with open(self.queue_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    existing = data
            except Exception:
                existing = []
        existing.append(payload)
        with open(self.queue_file, "w", encoding="utf-8") as f:
            json.dump(existing, f, ensure_ascii=False, indent=2)

    def send_email(
        self,
        *,
        to_emails: List[str],
        cc_emails: Optional[List[str]] = None,
        subject: str,
        html_body: str,
        queue_on_failure: bool = True,
    ) -> tuple[bool, str]:
        """Send HTML email via Outlook COM; queue locally if Outlook is unavailable."""
        clean_to = list(dict.fromkeys(e.strip() for e in to_emails if e and "@" in e))
        clean_cc = list(dict.fromkeys(e.strip() for e in (cc_emails or []) if e and "@" in e))
        if not clean_to and not clean_cc:
            return False, "Không có địa chỉ email người nhận hợp lệ."
        if not clean_to:
            clean_to, clean_cc = clean_cc, []

        com_mod = None
        com_initialized = False
        try:
            if self._com_dispatch is None:
                try:
                    import pythoncom

                    pythoncom.CoInitialize()
                    com_mod = pythoncom
                    com_initialized = True
                except Exception:
                    pass
            outlook = self._get_outlook()
            mail = outlook.CreateItem(0)
            mail.To = "; ".join(clean_to)
            if clean_cc:
                mail.CC = "; ".join(clean_cc)
            mail.Subject = subject
            mail.HTMLBody = html_body
            mail.Send()
            write_log(f"Sent email '{subject}' to {clean_to} cc={clean_cc}")
            return True, f"Đã gửi email tới {len(clean_to)} người nhận."
        except Exception as exc:
            write_log(f"Outlook send failed, queueing email: {exc}", error=True)
            if queue_on_failure:
                self._enqueue({
                    "to": clean_to,
                    "cc": clean_cc,
                    "subject": subject,
                    "html_body": html_body,
                    "queued_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                })
                return False, f"Outlook chưa mở hoặc lỗi gửi ({exc}). Đã lưu vào hàng đợi gửi bù."
            return False, str(exc)
        finally:
            if com_initialized and com_mod is not None:
                try:
                    com_mod.CoUninitialize()
                except Exception:
                    pass

    def flush_pending_mails(self) -> tuple[int, int]:
        """Retry sending queued offline emails. Returns (sent_count, remaining_count)."""
        if not os.path.isfile(self.queue_file):
            return 0, 0
        try:
            with open(self.queue_file, "r", encoding="utf-8") as f:
                items = json.load(f)
            if not isinstance(items, list) or not items:
                return 0, 0
        except Exception:
            return 0, 0

        sent = 0
        remaining: List[dict] = []
        for item in items:
            ok, _ = self.send_email(
                to_emails=item.get("to") or [],
                cc_emails=item.get("cc") or [],
                subject=item.get("subject") or "",
                html_body=item.get("html_body") or "",
                queue_on_failure=False,
            )
            if ok:
                sent += 1
            else:
                remaining.append(item)

        with open(self.queue_file, "w", encoding="utf-8") as f:
            json.dump(remaining, f, ensure_ascii=False, indent=2)
        return sent, len(remaining)
