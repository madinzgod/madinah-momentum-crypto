"""Sandbox entrypoint for predicted-crypto-race-01 (program/v1, Python 3.13).

Copies PREDICTED.json from the repository root (/bot) to
/output/PREDICTED.json, byte for byte. The live strategy lives in
bot.py and runs on the entrant's own infrastructure against
https://api.predicted.gg; this sandbox is offline and secret-free.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    try:
        payload = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"PREDICTED.json unreadable in {bot_dir}: {exc}", file=sys.stderr)
        return 1
    # Fail loudly rather than submit a bind file the intake would reject:
    # handle plus a signed receipt are the two fields the grader keys on.
    receipt = payload.get("receipt") or {}
    if not payload.get("handle") or not receipt.get("signature"):
        print("PREDICTED.json missing handle or receipt.signature", file=sys.stderr)
        return 1
    # The bind nonce shape is a hard intake gate; verify it locally so a
    # malformed PREDICTED.json fails here, not after the deadline lock.
    import re

    nonce = str(receipt.get("client_order_id", ""))
    if not re.fullmatch(r"mf1:[a-z2-7]{40}", nonce):
        print(f"PREDICTED.json bind nonce malformed: {nonce!r}", file=sys.stderr)
        return 1
    output_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
