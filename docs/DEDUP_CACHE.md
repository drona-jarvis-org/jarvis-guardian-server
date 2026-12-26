# Duplicate-scan cache

A document already scanned is answered from its previous verdict instead of
going through the NER ensemble again. Matching is [jarvis-dedup][jd] —
MinHash shingling, LSH banding, exact-or-near tiers. Nothing here
reimplements it.

[jd]: https://github.com/drona-jarvis-org/jarvis-dedup

## What it stores

An irreversible fingerprint, and the entity **types** a previous scan found.

Never the document, never the extracted text, never a detected value. The
`Deduper` is built with `with_text=False`, so the library does not keep text
either. A cached answer is *"this matched something seen before, and that had
a PAN and an email in it"* — not which PAN, and not which email.

Two tests enforce it: one asserts no detected value can be read back out of
the side-store, another greps every file the cache writes for the document's
own text.

## What that costs

A hit **cannot serve mask or anonymise**. Those rewrite exact spans, and the
spans are precisely what is not kept. Only the reporting endpoints are
short-circuited; `/mask`, `/anonymise` and `/scan-mask` always run the real
pipeline.

On a hit, `entity_value` is empty and `count` is `0` — by necessity, not
because nothing was found. The response carries a `cached` block saying so:

```json
{
  "has_sensitive_data": true,
  "entities": [{"entity_type": "in_pan", "count": 0, "entity_value": []}],
  "cached": {"tier": "same-content", "similarity": 1.0,
             "message": "7 finding(s) across 4 entity type(s)",
             "values_withheld": true}
}
```

A caller that needs the values asks for `?no_cache=1` and pays for the scan.

## The rules

**1000 characters minimum.** Below that the pipeline is already fast, and a
near-duplicate judgement on a sentence is not worth making: two short notices
differing only in a name are near-duplicates by any shingle measure, and that
is exactly the difference that matters.

**Only `identical` and `same-content` answer from cache.** A near-duplicate is
a *different document* — the usual difference between two copies of a form is
the person named on it, so answering a near-miss would report the wrong
person's data as found and the right person's as absent.

**A clean verdict is cached too.** Re-scanning a known-clean export through
seven models buys nothing.

## What it needs from jarvis-dedup

`jarvis-dedup >= 0.4.0`, for the plain-text pair:

- **`Deduper.add_text(key, text, name=...)`** — indexes text the caller
  already holds, with no Tika. Without it the alternatives are writing the
  document to a temp file, which is the one thing a cache that promises not
  to store content must not do, or a Java service on `:9998` to parse a
  string already in memory. The key is ours to choose and is the content
  hash, so re-submitting a document overwrites its entry rather than
  growing a second copy of the same fingerprint.
- **`Deduper.check(text)`** — the read-only twin. A lookup must not index
  the text it is asking about, or every first scan would seed the corpus
  before its verdict existed.

An older release is not an error. The cache checks for both at startup and
reports itself off with one log line naming what is missing, exactly as it
does when the library is absent.

The tier constants (`IDENTICAL`, `SAME_CONTENT`) come from
`jarvis_dedup.api`; they are not re-exported at the package root as of
0.4.0. `Match.tier` is a plain string and the values are hyphenated, so the
cache imports the constants rather than writing `"same_content"`, which
matches nothing while looking perfectly correct.

## Failure behaviour

The cache is an optimisation and can never fail a scan.

- jarvis-dedup not installed → off, one log line, scans run normally
- store unopenable → off, one warning
- lookup raises → scan normally
- remember raises → the scan result is already correct and is returned

## Configuration

```yaml
dedup_cache:
  enabled: ${JG_DEDUP_CACHE:-true}
  dir: "${JG_DEDUP_CACHE_DIR:-data/dedup}"
  threshold: ${JG_DEDUP_THRESHOLD:-0.95}
```

`dir` is resolved to an absolute path before use. It has to be: the store
DSN is `"sqlite://" + path`, and jarvis-dedup strips exactly that prefix, so
a relative `data/dedup` would become `sqlite:///data/dedup/...` and strip
back to `/data/dedup` — an absolute path at the filesystem root. In a
container that is a permission error, and the cache would turn itself off
without anything else looking wrong.

In Docker, point it at the writable volume so the corpus survives a
container restart — otherwise the cache starts cold every deploy:

```yaml
environment:
  JG_DEDUP_CACHE_DIR: /app/db/dedup
```
