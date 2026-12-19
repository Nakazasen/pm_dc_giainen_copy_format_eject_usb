"""Root launcher forwarder for USB Software Manager."""

from __future__ import annotations

import sys
from pathlib import Path

root_dir = Path(__file__).resolve().parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

from scripts.update_launcher import main

if __name__ == "__main__":
    raise SystemExit(main())
