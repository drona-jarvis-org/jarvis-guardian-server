# Sensitivity labels

What *this organisation* calls sensitive, rather than what the taxonomy
happens to ship.

A label groups entity types under a name people here already use — "Customer
identity", "Trading data", "Supplier contracts" — and every scan report is
graded by them. PII, PCI, PHI and Secrets are labels too, not a separate
concept bolted beside them.

![Sensitivity labels](screenshots/27-labels.png)

## What ships

Four builtin labels, seeded on first boot from the taxonomy's own `category`
column, so the page is useful before anyone has configured anything:

| Label | Severity | Covers |
|---|---|---|
| **PII** | high | the 60 entities the taxonomy marks `pii` |
| **PCI** | critical | the 7 marked `pci` |
| **PHI** | critical | the 22 marked `phi` |
| **Secrets** | critical | every credential the secret detector finds |

Secrets maps no entity types and that is correct: credentials are matched by
pattern, not by the entity taxonomy, so there is nothing to point it at.

Builtins can be renamed, re-described, re-coloured and re-scoped. They cannot
be deleted — findings already graded by them would lose their grading on
every report that exists. To stop a label inflating the sensitive-file count
without losing it, untick **counts as sensitive** instead.

## Adding your own

**Labels → New label.** Name it, pick a colour and a severity, and tick the
entity types it claims.

![The label editor](screenshots/28-label-editor.png)

Labels are deployment-wide. There is no tenant table here — one deployment is
one organisation — so every user sees the same set, and only an admin can
change it. Reading them is open to anyone signed in: a label is the
vocabulary every report is written in, and hiding it from the people reading
the reports would be perverse.

An entity may belong to several labels. An Aadhaar number is PII and, to an
Indian insurer, also "Customer identity"; both chips show on the finding.

![Findings carrying two labels](screenshots/29-findings-with-labels.png)

## What a label changes

**Severity.** When a label claims a finding, the label's severity wins over
the taxonomy's `risk`. The taxonomy ships a default; a label is a decision
somebody here made. With several labels, the most severe wins.

**The sensitive-file count.** A file is sensitive when it holds at least one
finding claimed by a label whose `sensitive` flag is set. That is the number
the folder tree reports at every level, so the definition lives in one place
(`labels_service.is_sensitive`) and nowhere else.

**Nothing retroactive is rewritten.** Labels are applied when a report is
read, not when a scan is stored. Change a mapping and every existing report
re-grades on its next load; no backfill, no stale copies.

## Unlabelled findings

A finding nobody has mapped is shown as **unlabelled**, not quietly filed
under PII.

That is deliberate. An unlabelled finding is a gap in the configuration —
either a new entity nobody has classified, or a detector emitting a type the
taxonomy does not list. Guessing a label would hide the gap behind a
plausible answer, and the sensitive-file count would silently include things
nobody agreed were sensitive.

The picker therefore offers two sources: every entity in the taxonomy, and
every type that has actually turned up in a scan (marked *seen in scans*).
Without the second list a finding the report calls unlabelled would have no
way to stop being one — `url` is the case that found this.

## Re-syncing

**Re-sync from taxonomy** tops the builtins up after the taxonomy gains
entities. It only *adds*: mappings made by hand are never removed, so it is
safe to press.

## API

```
GET    /api/v1/labels                  every label and what it claims
GET    /api/v1/labels/catalogue        entity types available to map
POST   /api/v1/labels                  create                    (admin)
PATCH  /api/v1/labels/{id}             rename, recolour, re-grade (admin)
PUT    /api/v1/labels/{id}/entities    replace the mapping        (admin)
DELETE /api/v1/labels/{id}             delete, builtins refuse    (admin)
POST   /api/v1/labels/seed             re-sync from the taxonomy  (admin)
```

`PATCH` and `PUT /entities` are separate on purpose: conflating them would
make "I only renamed it" quietly rewrite the mapping too.

**The ones marked (admin) need a signed-in dashboard session, not an
api_key** — the same rule as user management and everything else admin here.
A key is minted from a password but does not contain one, and copies of it
live on every laptop running the agent; if a key could re-scope a label, one
stolen laptop would be an admin compromise. A key whose role is `admin` is
still refused, and the refusal says so.

## Where it lives

| | |
|---|---|
| Tables | `labels`, `label_entities` |
| Repository | `control_plane/db/repositories/labels_repo.py` |
| Grading | `control_plane/services/labels_service.py` |
| API | `control_plane/api/v1/endpoints/labels.py` |
| Page | `/labels` |
