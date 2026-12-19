"""Recursive wildcard file search service."""

from __future__ import annotations

import os
import re
from typing import List, Tuple


def find_files_by_name(root_folder: str, pattern: str) -> List[Tuple[str, str]]:
    """Return list of (full_path, parent_folder) matching case-insensitive wildcard pattern."""
    if not os.path.isdir(root_folder):
        raise FileNotFoundError(f"Không tìm thấy thư mục: {root_folder}")
    clean = str(pattern or "").strip()
    if not clean:
        return []
    regex = re.compile(re.escape(clean).replace(r"\*", ".*"), re.IGNORECASE)
    matches: List[Tuple[str, str]] = []
    for folder, dirs, files in os.walk(root_folder):
        dirs.sort()
        for fname in sorted(files):
            if regex.search(fname):
                matches.append((os.path.join(folder, fname), folder))
    return matches
