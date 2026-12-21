"""Print live Nifty gamma exposure.

With a Kotak consumer key this reads live Nifty open interest from the Kotak option chain.
Without that key, or when an expiry is named, it uses the NSE chain.

    python scripts/live_nifty_gex.py
    python scripts/live_nifty_gex.py --expiry 23-Dec-2026
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import nifty_gex as gex  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Live Nifty dealer gamma exposure")
    parser.add_argument("--expiry", default=None, help="NSE expiry text, such as 23-Dec-2026")
    parser.add_argument("--lot", type=int, default=gex.NIFTY_LOT, help="Nifty lot size (default 65)")
    args = parser.parse_args()
    book = gex.live(args.expiry, lot=args.lot)
    print(gex.report(book))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
