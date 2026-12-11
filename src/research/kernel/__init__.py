"""Shared contracts and primitives; check dependencies with the kernel boundary test."""

from .contracts import Contract
from .fingerprint import fingerprint
from .problem import Problem
from .scope import Scope

__all__ = ["Contract", "Problem", "Scope", "fingerprint"]
