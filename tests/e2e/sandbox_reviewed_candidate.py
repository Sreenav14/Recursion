"""Execute only the two reviewed QA programs in the pinned native guest."""

import argparse
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from uuid import UUID

from research.experiments.microsandbox_local import MicrosandboxLocal, _IMAGE_DIGEST, _VERSION
from research.experiments.sandbox import ExecutionReceipt, Output


_BOUNDARY = """
test "$(id -u)" -eq 65534
test ! -e /mnt/c && test ! -e /var/run/docker.sock
test -z "$RECURSION_HOLDOUT_CANARY$RECURSION_PRIVATE_EVALUATOR_DSN$RECURSION_EVALUATOR_S3_SECRET_KEY"
"""
_SHARED = """{ result = ""; previous = ""; delete seen
    for (i = 1; i <= NF; i++) {
        value = $i
        if (INCLUDE) result = result (result == "" ? "" : " ") value
        previous = value; seen[value] = 1
    }
    print result
}"""
PROGRAMS = {
    "baseline": _BOUNDARY + "\nexec awk '" + _SHARED.replace("INCLUDE", "i == 1 || value != previous") + "'",
    "candidate": _BOUNDARY + "\nexec awk '" + _SHARED.replace("INCLUDE", "!(value in seen)") + "'",
}


async def run(attempt, program, packet):
    provider = MicrosandboxLocal()
    source = PROGRAMS[program]
    try:
        guest = await provider._create(attempt)
        exit_code, stdout, stderr = await provider._capture(guest, "/bin/sh", ["-ec", source], stdin=packet)
        provenance = json.dumps({"program": program, "program_sha256": sha256(source.encode()).hexdigest(),
                                 "input_sha256": sha256(packet).hexdigest()}, sort_keys=True)
        if exit_code or stderr.size_bytes:
            raise RuntimeError("Reviewed guest failed its boundary or execution checks")
        return ExecutionReceipt(_VERSION, _IMAGE_DIGEST, exit_code, stdout, stderr,
                                Output.capture(provenance.encode()), None, None, None).serialize()
    finally:
        await provider.destroy(attempt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("attempt", type=UUID)
    parser.add_argument("program", choices=PROGRAMS)
    args = parser.parse_args()
    home = Path(os.environ["MSB_HOME"]).resolve()
    if home.name != "home" or home.parent.name != "microsandbox-0.8.4-trial":
        parser.error("Use the isolated Windows trial runtime")
    packet = sys.stdin.buffer.read(4097)
    if not packet or len(packet) > 4096:
        parser.error("Use a public input packet no larger than 4 KiB")
    print(json.dumps(asyncio.run(run(args.attempt, args.program, packet))))


if __name__ == "__main__":
    main()
