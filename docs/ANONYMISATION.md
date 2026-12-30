# Anonymisation

Replacing a detected value with something else, reversibly.

Substitution is always a deterministic string replace. Even when an LLM is
involved it only *proposes* replacement values — it never rewrites the text.
That is what makes de-anonymisation possible at all: the mapping is exact, so
restoring it is exact.

```
POST /api/v1/anonymise      {text, pool_key?}  -> {anonymised_value, pool_key, mapping, entities}
POST /api/v1/deanonymise    {text, pool_key}   -> {text}
```

The `pool_key` identifies the mapping pool. The same value gets the same
replacement across calls in one pool, which is what keeps a conversation
coherent when each turn is anonymised separately — and what lets the gateway
de-anonymise a model's reply.

---

## The three strategies

Set with `JG_ANONYMISATION_STRATEGY` (or `anonymisation_strategy` in
`config.yml`).

| | Replacement | Needs | Readable |
|---|---|---|---|
| `bank` *(default)* | a realistic value from the entity's surrogate bank | nothing | yes |
| `tag` | `<payment_card>k3f9x1qp<payment_card>` | nothing | no |
| `llm` | whatever the model proposes | a provider | yes |

The same sentence through each:

```
original   Refund the charge on card 5425233430109903 for Priya Nair.
bank       Refund the charge on card 4262659007229196 for Sarah Hassan.
tag        Refund the charge on <payment_card>gws66ppw<payment_card> for
           <person_name>vb04dsvb<person_name>.
```

### Why `bank` is the default

`tag` destroys the document. Anything downstream that reads shape rather than
words — a model, a diff, a reviewer — is no longer looking at the same text.

`llm` reads well but needs a provider, so **mode 1 could never use it**. Worse,
`contextual_anonymisation` defaulted to `true`, so the default install spent an
LLM call per chunk that could not succeed and silently fell back to tags.

A bank is the third option: realistic values, no model, no network. Every mode
can use it.

`contextual_anonymisation` still works and still means "something better than a
tag" — it now selects `bank` rather than `llm`. Setting
`anonymisation_strategy` explicitly overrides it.

---

## What a bank costs you

**An anonymised document still scans as containing that entity type.**

A bank surrogate is built to be indistinguishable from the real thing — a
replaced card number is a well-formed card number that passes Luhn. That is
the point of it, and it is what lets masking be verified by re-scanning. But
it means:

> "The re-scan came back clean" is **not** how you check that anonymisation
> ran. Check the mapping that `/anonymise` returns.

If you need the output to read as obviously redacted, use `tag`.

---

## Filling the banks

```bash
docker compose exec api python -m app.cli banks
```

Generates values for every entity whose bank is empty and leaves the rest
alone. Useful flags: `--count N` (default 12), `--entity slug,slug`,
`--seed STR` for reproducible banks, `--force` to regenerate existing ones.

It is not required — an entity with an empty bank gets values generated on
demand. Running it once makes the values stable, reviewable and editable in
the entity editor.

### How values are generated

To the entity's own definition, not by running its regex backwards. Detection
patterns carry their context — `(?i:\bage\b\s*[:=]\s*)\d{1,3}` — so reversing
one yields `age: 42`, keyword included, rather than the value.

Instead:

1. **A named generator** for identifiers with a real specified format, which
   applies the entity's declared checksum. A generated `payment_card` passes
   Luhn; `aadhaar_number` passes Verhoeff; an IBAN passes mod-97.
2. **A family generator** for the human-readable types — names, organisations,
   addresses, emails, phone numbers — from curated vocabularies. Emails and
   URLs use the reserved `.example` / `example.com` namespaces (RFC 2606), so
   a surrogate address can never reach a real mailbox.
3. **The entity's own pattern**, for the long tail of structured identifiers
   with no family: the value's character classes and lengths are read out of
   the pattern (preferring its `(?P<value>…)` group where it has one) and a
   conforming value built from them.

### Matching the replacement to what it replaces

A surrogate that is the right *type* can still be the wrong *thing*. Drawing
uniformly from one pool per family produced this:

| Original | Replacement | What is wrong with it |
|---|---|---|
| `Ravi Menon` | `Laura Shetty` | Indian male becomes Western female |
| `+91 98200 11009` | `+1 787-555-1435` | India becomes the United States |
| `expiring 09/27` | `14/05/1956` | a card expiry becomes a 1950s birthday |

Each is a valid value of the right entity type, and each makes the document
read as nonsense — which defeats the point of a realistic surrogate. A
corpus anonymised this way also loses the distributions anyone would analyse
it for.

Four of the attributes that must survive need no model at all.

**Region** comes from three places, most certain first. An entity type names
its own country: `in_pan` and `in_aadhaar` are Indian by definition. Then
the **document** votes — a file holding an Aadhaar, an IFSC and a `+91`
number is an Indian document, so a name in it is replaced by an Indian name
*even when the name is one no vocabulary recognises*. That is the case a
lookup table cannot reach and the common one in practice. Only then does the
value speak for itself: dialling code, postcode shape, and last the name.

Entity types vote at double weight, because they are definitional rather
than inferred. A tie yields **no region at all** rather than a winner —
matching the wrong region everywhere is worse than matching none.

**Dates** are parsed into field order, separator, year width and tense, then
regenerated against the same template. `09/27` stays a two-field future
expiry; `14/03/1971` stays a three-field past date in the same decade.

**Numbers** keep the original's own digit layout rather than being rebuilt
from a per-region template, with the dialling prefix held fixed so a `+91`
number does not come back `+52`.

**Written form** — separator grouping and capitalisation — is transferred
from the original at the single point every path converges, so a `NNNN NNNN
NNNN` Aadhaar does not come back as one unbroken run of digits and an
uppercase PAN does not come back lowercase.

Only **non-alphanumeric** characters are ever taken from the original. Every
letter and digit of a surrogate comes from the generated value. Taking every
non-digit instead leaks the original through its own replacement: it
returned the PAN `ABCDE1234F` as `ABCDE8761F`, six of ten characters
disclosed by the step meant to hide them.

**Gender and the finer regional read** still come from vocabularies in
`app/pipeline/attributes.py`. That is the half a lookup table cannot carry
honestly — a name outside the list falls through to a uniform draw — and it
is the place a small character-n-gram classifier belongs. A generative model
is the wrong tool here regardless: it runs per value on the hot path, and it
cannot guarantee a valid Luhn, Verhoeff or mod-97 check digit, which the
purpose-built generators compute by construction.

### What "verified" means in the report

`app.cli banks` reports how each bank was checked, and the distinction is
worth reading rather than rounding off:

| | Meaning |
|---|---|
| confirmed by the entity's own rule | the detector accepts the value on its own — the strongest statement available |
| confirmed with the entity's own context keyword | the rule needs a keyword to fire, and accepts the value placed after it |
| **generated to the definition, NOT machine-checked** | the rule could not be brought to accept a bare value, so this is unchecked |

Most entities land in the third row, and that is honest rather than a defect:
a rule like the CVV's only fires when the word "CVV" precedes the number, so
no bare value could ever satisfy it. Building the probe by mining keywords out
of the pattern would make the check circular — generating from the pattern and
then testing against it — so it is not done.

The entities whose format is fully specified (`payment_card`, `pan`,
`aadhaar_number`, `email`, …) *are* checked, checksums included.

---

## Reversibility

Three things disqualify a candidate surrogate, and each is a de-anonymisation
bug rather than a matter of taste:

- it is **already used** in this mapping — two originals sharing one
  replacement cannot be told apart on the way back;
- it equals one of the **original values** in the text — restoring it would
  overwrite a real value that was never anonymised;
- it already **occurs in the text** — de-anonymisation replaces every
  occurrence, so it would corrupt text that was never a finding.

A bank is finite and a document can hold more distinct values of a type than
the bank has entries. Running out never reuses a value: it falls through to
generating fresh ones, and only then to a tag.

---

## The credential gate

`/api/v1/guardian/mask` uses the same machinery, restricted to findings whose
entity category is a credential one (default `secret`). It deliberately does
**not** offer the `llm` strategy whatever the global setting is: the gate runs
on content already judged to hold credentials, and sending that to a provider
to invent replacements would mail the secret off the host in order to mask it.
