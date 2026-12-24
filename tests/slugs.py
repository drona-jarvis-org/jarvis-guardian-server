"""Name an entity by what it IS, not by what one taxonomy happens to call it.

Two entity sets ship. The default is the 89-entity trained list, which uses
the ids the NER checkpoints were taught (`in_pan`, `in_aadhaar`,
`email_address`); `JG_TAXONOMY_DIR=config/entities` selects the broader
133-entity set, which uses its own (`pan`, `aadhaar_number`, `email`).

A test that wants "the Aadhaar entity" means the concept, not the spelling.
Hardcoding one vocabulary made the entire suite fail the moment the default
changed -- 43 tests, none of which had found a real defect. Production code
already resolves this way: see `_resolve_aadhaar_slug()` in
app/core/entity_taxonomy.py, which exists because a hardcoded slug took the
whole pattern layer down.

`require()` SKIPS when neither spelling is loaded, which is the honest
outcome: the CSV decides which entities exist, so an entity's absence is a
configuration choice and not a test failure. Skipping is only correct when
the entity really is absent -- never use it to paper over one that is present
and broken.
"""
from __future__ import annotations

import pytest

from app.core.entity_taxonomy import CONCEPT_SPELLINGS as ALIASES


def slug(concept: str) -> str | None:
    """Whatever the LOADED taxonomy calls `concept`, or None if it has no
    entity for it. The table itself lives with the taxonomy, because the
    benchmark's gold corpus needs the same resolution the tests do."""
    from app.core.entity_taxonomy import resolve_concept
    return resolve_concept(concept)


def require(concept: str) -> str:
    """`slug(concept)`, skipping the test when this taxonomy has no such
    entity."""
    found = slug(concept)
    if found is None:
        pytest.skip(f"the loaded taxonomy has no {concept} entity "
                    f"(tried {', '.join(ALIASES[concept])})")
    return found


def with_regex(concept: str) -> str:
    """`require(concept)`, and also skip when the entity carries no pattern --
    for tests that are about the regex layer specifically."""
    found = require(concept)
    from app.pipeline.regex_bank import REGEX_BANK
    if found not in REGEX_BANK:
        pytest.skip(f"'{found}' has no regex in this taxonomy")
    return found


@pytest.fixture
def taxonomy_with_credentials():
    """Load a taxonomy that classifies something as a credential.

    The shipped default is the 89-entity trained list: personal and health
    identifiers for India and the USA, with no `secret` category in it at
    all. The credential gate is a view over the taxonomy -- it blocks on
    `entry.category in guardian_categories` -- so with that list loaded there
    is nothing for it to block, and /health says so.

    Tests ABOUT the gate therefore need a taxonomy that defines credentials.
    This loads the broader 133-entity set for the duration of the test and
    puts the default back afterwards, mutating in place because modules
    imported TAXONOMY_BY_SLUG by value at startup.
    """
    from app.core import entity_taxonomy as t

    def _reset_adapter() -> None:
        """Presidio's recognizers are BUILT from the taxonomy and cached on
        the adapter module, so a swap that leaves them in place changes
        nothing the regex layer does."""
        from app.models import presidio_adapter
        presidio_adapter._loaded = False
        presidio_adapter._analyzer = None

    original = t._SEED_DIR
    t._SEED_DIR = t._ROOT / "config" / "entities"
    t.reload_taxonomy()
    _reset_adapter()
    if not any(e.category == "secret" for e in t.TAXONOMY):
        t._SEED_DIR = original
        t.reload_taxonomy()
        _reset_adapter()
        pytest.skip("no taxonomy on disk defines a `secret` entity")
    try:
        yield
    finally:
        t._SEED_DIR = original
        t.reload_taxonomy()
        _reset_adapter()
