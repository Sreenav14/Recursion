"""Shared kernel: the primitives every package used to copy-paste.

Leaf package — imports stdlib + pydantic only, and nothing from
``research.*``. A primitive lives here only when two copies have
already diverged or a third consumer appeared; anything with a single
consumer stays in its package.

Adoption note for Agent A (campaigns/API rewrite): ``campaigns/core.py``
still carries a local ``_fingerprint`` (the ``default=str`` variant —
here: ``fingerprint(value, default=str)``) and a local ``Contract``;
``api/contracts.py`` carries another local ``Contract``, ``api/app.py``
a local ``ApiError`` (here: ``Problem``), and ``api/store.py`` a plain
sha256. Replace those with imports from this package when rewriting
campaigns/api.
"""

from .contracts import Contract
from .fingerprint import fingerprint
from .problem import Problem
from .scope import Scope

__all__ = ["Contract", "Problem", "Scope", "fingerprint"]
