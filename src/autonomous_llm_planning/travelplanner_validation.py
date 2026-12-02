"""Pinned validation CSV (same dataset revision as train). Kept apart from ``travelplanner.py``,
whose bytes are bound by the code hashes of consumed phases.

SHA-256 recorded at the first owner-authorized download (2026-11-09). Validation is
used only with a frozen method; the official evaluator scores final plans offline.
"""
VALIDATION_SHA256 = "0e54b26b13c0b6d50e8683765e930bffca949488c44634e530da899914d40e80"
