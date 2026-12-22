"""Sandbox entrypoint for predicted-crypto-race-01 (program/v1, Python 3.13).

Copies PREDICTED.json from the repository root (/bot) to
/output/PREDICTED.json, byte for byte, after validating the fields the
intake grader keys on: the agent handle, the signed bind receipt, and
the mf1:<40-char base32> bind nonce shape. The live strategy lives in
bot.py and runs on the entrant's own infrastructure against
https://api.predicted.gg; this sandbox is offline and secret-free, so
nothing here touches the network or any API key.

Failing loudly on a malformed bind file is deliberate: a bad
PREDICTED.json discovered here costs a resubmit, while the same file
discovered by intake after the deadline lock costs the whole entry.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys

NONCE_RE = re.compile(r"mf1:[a-z2-7]{40}")


def validate(payload: dict) -> str | None:
    """Return an error message, or None when the bind file is sound."""
    if not isinstance(payload, dict):
        return "PREDICTED.json is not a JSON object"
    if not payload.get("handle"):
        return "PREDICTED.json missing handle"
    receipt = payload.get("receipt") or {}
    if not receipt.get("signature"):
        return "PREDICTED.json missing receipt.signature"
    nonce = str(receipt.get("client_order_id", ""))
    if not NONCE_RE.fullmatch(nonce):
        return f"PREDICTED.json bind nonce malformed: {nonce!r}"
    return None


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    try:
        raw = src.read_bytes()
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as exc:
        print(f"PREDICTED.json unreadable in {bot_dir}: {exc}", file=sys.stderr)
        return 1
    error = validate(payload)
    if error:
        print(error, file=sys.stderr)
        return 1
    output_dir.mkdir(parents=True, exist_ok=True)
    # Atomic publish: write beside the destination and rename over it,
    # so /output never exposes a half-written bind file if the sandbox
    # is killed mid-copy. Same directory keeps the rename atomic.
    tmp = output_dir / ".PREDICTED.json.tmp"
    shutil.copyfile(src, tmp)
    os.replace(tmp, dst)
    # Byte-identical is the contract; verify the copy instead of
    # trusting it, so a truncated write fails here, not at intake.
    if dst.read_bytes() != raw:
        print("PREDICTED.json copy is not byte-identical", file=sys.stderr)
        return 1
    print(f"PREDICTED.json copied ({len(raw)} bytes, handle "
          f"{payload['handle']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
