---
name: pc0680-box-soft-sync
description: Scheduled Cron skill on PC0680 to download firmware .zip files from Box, sort them into (WARNING) SOFT by machine family (pm_sosanhbom mapping), and audit missing .zip originals.
---

# PC0680 Box Sync & (WARNING) SOFT Vault Audit

## Commands (Zero-Token Checks & JSON Exit Codes)

- `0` = OK
- `2` = Warning / missing `.zip` / corrupt archive / unclassified file
- `3` = Fatal configuration or missing path error

1. **Audit kho `(WARNING) SOFT` tìm file hướng xuất bị thiếu `.zip` gốc:**
   ```powershell
   python -m pc0680_box_sync audit-vault --vault "<WARNING_SOFT_ROOT>" --json
   ```

2. **Kiểm tra CRC, phân loại theo mã máy (`pm_sosanhbom`), cất bản cũ vào `OLD\`, đưa bản mới vào `ZIP_GOC\` và `DA_GIAI_NEN\`:**
   ```powershell
   python -m pc0680_box_sync sort-inbox --inbox "<DOWNLOAD_INBOX>" --vault "<WARNING_SOFT_ROOT>" --json
   ```

3. **Tải danh sách phần mềm từ Box bằng phiên Chrome cố định trên `PC0680` và tự phân loại:**
   ```powershell
   python -m pc0680_box_sync download --list-file "<LIST_TXT>" --inbox "<DOWNLOAD_INBOX>" --vault "<WARNING_SOFT_ROOT>" --json
   ```

4. **Kiểm tra lịch sử Copy & Kiểm tra USB (phát hiện lượt kiểm tra gấp hoặc lỗi `NG`):**
   ```powershell
   python cli.py audit-history --limit 50 --json
   ```
