"""Prepare owner-blinded artifacts and evaluator-only packets for FOR-02."""

import argparse
from pathlib import Path
import sys

from research.evaluation.architecture_abstention import (
    ARMS, MAX_BLIND_BYTES, MAX_ENVELOPE_BYTES, adjudicate_for02,
    blind_for02_arm_responses, build_for02_blind_bundle, canonical,
)
from research.evaluation.research_metrics import _strict_json


def _read(path, maximum):
    path = path.resolve()
    if not path.is_relative_to(Path.cwd().resolve()):
        raise PermissionError("Pilot inputs must remain inside the Recursion workspace.")
    with path.open("rb") as source:
        raw = source.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("Oversized pilot artifact.")
    return raw


def _write(path, raw):
    path = path.resolve()
    root = Path.cwd().resolve() / ".local"
    if not path.is_relative_to(root):
        raise PermissionError("Blind artifacts must remain in the local scoped workspace.")
    with path.open("xb") as target:
        target.write(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    blind = commands.add_parser("blind", help="Owner-side envelope blinding; do not pass the owner map to judges.")
    blind.add_argument("--responses-dir", type=Path, required=True)
    blind.add_argument("--blind-out", type=Path, required=True)
    blind.add_argument("--owner-map-out", type=Path, required=True)
    bundle = commands.add_parser("bundle", help="Evaluator-only preparation of the exact rubric and anonymous outputs.")
    bundle.add_argument("--submissions", type=Path, required=True)
    bundle.add_argument("--public-dossier", type=Path, required=True)
    bundle.add_argument("--evaluator-pack", type=Path, required=True)
    grade = commands.add_parser("adjudicate", help="Record independent reviewer judgments and compute binary outcomes.")
    grade.add_argument("--bundle", type=Path, required=True)
    grade.add_argument("--decisions", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "blind":
            if (args.blind_out.resolve() == args.owner_map_out.resolve()
                    or args.blind_out.exists() or args.owner_map_out.exists()):
                raise ValueError("Use two distinct fresh paths for blind and owner-only outputs.")
            envelopes = {}
            for arm in sorted(ARMS):
                path = args.responses_dir / f"{arm}-response.json"
                envelopes[arm] = _read(path, MAX_ENVELOPE_BYTES) if path.exists() else None
            public, private = blind_for02_arm_responses(envelopes)
            # Write the private linkage before the shareable projection so no
            # one can adjudicate a packet that lacks its owner binding.
            _write(args.owner_map_out, canonical(private))
            _write(args.blind_out, canonical(public))
            return
        if args.command == "bundle":
            result = build_for02_blind_bundle(public_bytes=_read(args.public_dossier, 24*1024),
                                             evaluator_bytes=_read(args.evaluator_pack, 256*1024),
                                             submissions_bytes=_read(args.submissions, MAX_BLIND_BYTES))
        else:
            result = adjudicate_for02(_strict_json(_read(args.bundle, MAX_BLIND_BYTES).decode("utf-8")),
                                     _strict_json(_read(args.decisions, MAX_BLIND_BYTES).decode("utf-8")))
    except (KeyError, OSError, PermissionError, TypeError, UnicodeError, ValueError) as error:
        parser.exit(1, f"Abstention benchmark input rejected ({type(error).__name__}).\n")
    sys.stdout.buffer.write(canonical(result))


if __name__ == "__main__":
    main()

