"""One canonical fingerprint: canonical-JSON SHA-256.

Every package used to carry its own copy of this helper, and the copies
had diverged: most serialise strictly (a non-JSON-native value is an
error), while the campaigns copy coerces with ``default=str``. The
strict behaviour is the default here — most copies use it, and the
recorded report and fixture fingerprints were produced with it. The
coercing variant is available as the explicit ``default`` parameter,
mirroring ``json.dumps`` itself: ``fingerprint(value, default=str)``.
"""

import hashlib
import json
from typing import Any, Callable


def fingerprint(value: object, *, default: Callable[[Any], Any] | None = None) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), default=default)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
