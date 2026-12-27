"""File scanning primitives shared by both tiers.

This package exists because the control plane and the detection engine are
separate images that share almost nothing -- deliberately: the control
plane is ~200 MB and starts instantly because it has no model stack. A
project scan needs code on both sides of that line, so the parts that are
pure Python live here and are copied into both images.

Everything here is STDLIB ONLY and knows nothing about models, the
taxonomy or the database. What varies between the tiers is injected:

  - `detect_entities` -- in the engine, the real pipeline; in the control
    plane, an HTTP call to the engine.
  - `severity_of` -- in the engine, the taxonomy's `risk` column; in the
    control plane, the same values fetched from the engine and cached.

Importing `app.*` from here, or from the control plane, is the mistake
this package was created to fix.
"""
from scanning.secret_bank import mask
from scanning.secret_bank import scan as scan_secrets
from scanning.walk import (
    MAX_FILE_BYTES,
    MIN_FILE_BYTES,
    PROSE_SUFFIXES,
    SKIP_DIRS,
    SKIP_GLOBS,
    ScanProgress,
    discover,
    read_text,
    scan_paths,
    scan_text,
    should_skip,
    summarise,
)

__all__ = [
    "MAX_FILE_BYTES", "MIN_FILE_BYTES", "PROSE_SUFFIXES", "SKIP_DIRS",
    "SKIP_GLOBS", "ScanProgress", "discover", "mask", "read_text",
    "scan_paths", "scan_secrets", "scan_text", "should_skip", "summarise",
]
