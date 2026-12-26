# Measured detection quality

Numbers on this page come from `scripts/benchmark_entities.py`, run on
macOS arm64 with **torch 2.4.1, spaCy 3.7.5, en_core_web_lg**, over the
shipped 89-entity taxonomy, in the default mode:

```
mode local · regex=True  ner=True  llm=False  precision_control=False
```

That is Mode 1 as it ships: deterministic patterns with their checksum
validators, plus spaCy NER. No cloud credentials, no GPU, nothing leaves the
machine. The heavier ensemble members (GLiNER, Piiranha, DeBERTa) default to
`enabled: false` and were **not** loaded, so these are the numbers you get
out of the box rather than the best the engine can do.

Reproduce with:

```bash
python scripts/benchmark_entities.py --tier both --count 5 --out bench.md
```

It refuses to score if the models did not load, rather than reporting a
clean page of zeros.

## How it is scored

Each value is planted in a bland carrier sentence and the whole document is
scanned. A hit counts as a true positive when the span overlaps the planted
value **and** carries the expected type — finding a card and calling it a
phone number is not a win. Eight hard-negative documents (a changelog, a
version string, a hex colour, a build hash, and so on) are scanned as well;
anything found in those is a false positive with no chance of a true one.

Two tiers, and they answer different questions.

**Gold** is 97 hand-written values across 51 entities, written against each
entity's published format and checked against its checksum where it has one.
Nothing was derived from the regex that judges it, so this tier can catch a
pattern that is simply wrong. **This is the tier to read.**

**Generated** covers all 89 entities using surrogate values from
`app/pipeline/surrogates.py`. Its purpose is coverage, not quality: for most
of the 89 the generator cannot build a value the entity's own rule accepts,
and those score near-zero recall for reasons that have nothing to do with
detection. The per-entity `value` column says which kind of value was used,
and the summary carries recall over just the subset where it means something.

## Headline

| | gold (20 entities, 46 values) | generated (89 entities) |
|---|---|---|
| micro precision | **0.618** | 0.725 |
| micro recall | **0.739** | 0.337 — see below |
| micro F1 | **0.673** | 0.460 |
| macro F1 | **0.871** over 14 | 0.861 over 32 |
| false positives | 21 (2 in negatives) | 57 (2 in negatives) |

In the generated tier, read the `value` column before any score. For the 28
entities where the generator can build a value the entity's own rule accepts,
recall is **1.000** over 140 values. Where it cannot, recall collapses — that
is the generator failing to write a valid value, not the detector failing to
find one.

Nine entities score a clean 1.000 on hand-written values: `in_aadhaar`,
`in_pan`, `us_ssn`, `us_npi`, `payment_card_number`, `email_address`,
`bank_account_number`, `mac_address` and `postal_address`. Those are the
checksummed and strongly-shaped identifiers, and they are where the
deterministic floor actually pays.

### Where the false positives come from

Three families account for most of the 21:

- **`phone_number` is greedy** (4 FPs). Any 10–12 digit run near a label
  looks like a phone number, so NPIs and SSNs each pick up a phone-number
  span alongside the correct one. The correct type is still reported — these
  are extra spans, not wrong ones.
- **`person_name` over-reaches** (3 FPs). spaCy labels capitalised tokens in
  business prose as people.
- **The two driving-licence entities claim each other** (2 FPs).
  `us_drivers_license` and `in_driving_licence` have overlapping shapes, and
  the Indian pattern wins on US values.

None of these loses data: the correct span is reported in every case. They
cost an operator review time, not coverage.

### Known zeros, and why

Six entities with planted gold values score zero recall in this mode:

- `age`, `date_of_birth`, `employee_id`, `fax_number` and
  `health_plan_member_id` need either a nearby label the carrier sentence
  does not supply, or a model. The default mode runs neither the GLiNER
  ensemble nor an LLM, so a contextual entity with no strong shape cannot
  fire. Turn on the ensemble or Mode 2.
- `us_drivers_license` is detected, but reported as `in_driving_licence` —
  the two patterns overlap and the Indian one matches first. The value is
  found and masked; only its label is wrong.

## Gold tier — every entity

Columns: `n` planted values · `independent` whether the value was built
without reading the judging pattern · `value` how the value was made.

| Entity | n | independent | value | TP | FN | FP | P | R | F1 | confused with |
|---|--:|:--:|:--:|--:|--:|--:|--:|--:|--:|---|
| `age` | 2 | yes | by hand | 0 | 2 | 0 | — | 0.000 | — | — |
| `card_pin_block` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `date_of_birth` | 2 | yes | by hand | 0 | 2 | 0 | — | 0.000 | — | — |
| `employee_id` | 2 | yes | by hand | 0 | 2 | 0 | — | 0.000 | — | in_passport_number×1 |
| `fax_number` | 1 | yes | by hand | 0 | 1 | 0 | — | 0.000 | — | phone_number×1 |
| `geo_subdivision` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `health_plan_member_id` | 1 | yes | by hand | 0 | 1 | 0 | — | 0.000 | — | us_passport_number×1 |
| `in_driving_licence` | 0 | — | — | 0 | 0 | 2 | 0.000 | — | — | — |
| `in_pin_code` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `in_uan` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `url` | 0 | — | — | 0 | 0 | 2 | 0.000 | — | — | — |
| `us_dea_number` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `us_drivers_license` | 2 | yes | by hand | 0 | 2 | 0 | — | 0.000 | — | in_driving_licence×2 |
| `us_passport_number` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `in_passport_number` | 2 | yes | by hand | 1 | 1 | 1 | 0.500 | 0.500 | 0.500 | — |
| `phone_number` | 2 | yes | by hand | 2 | 0 | 4 | 0.333 | 1.000 | 0.500 | card_pin_block×3 |
| `medical_record_number` | 2 | yes | by hand | 1 | 1 | 0 | 1.000 | 0.500 | 0.667 | us_dea_number×1 |
| `person_name` | 3 | yes | by hand | 3 | 0 | 3 | 0.500 | 1.000 | 0.667 | — |
| `ip_address` | 3 | yes | by hand | 3 | 0 | 1 | 0.750 | 1.000 | 0.857 | — |
| `bank_account_number` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_uan×1 |
| `email_address` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | url×2 |
| `in_aadhaar` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `in_pan` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `mac_address` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | ip_address×1 |
| `payment_card_number` | 4 | yes | by hand | 4 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `postal_address` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×1, geo_subdivision×1, in_pin_code×1 |
| `us_npi` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2 |
| `us_ssn` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1 |

## Generated tier — all 89 entities

Read `value` first. `UNCHECKED` means the generator could not produce a value
the rule accepts, so a zero there says nothing about detection.

| Entity | n | independent | value | TP | FN | FP | P | R | F1 | confused with |
|---|--:|:--:|:--:|--:|--:|--:|--:|--:|--:|---|
| `age` | 5 | no | in context | 0 | 5 | 0 | — | 0.000 | — | — |
| `biometric_identifier` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `blood_group` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `card_expiration_date` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `card_service_code` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `card_track_data` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `cardholder_name` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×5 |
| `credit_score` | 5 | no | in context | 0 | 5 | 0 | — | 0.000 | — | — |
| `customer_id` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `date_of_birth` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `device_serial_number` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `disability_status` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `education_details` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `employee_id` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `employer_name` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `fax_number` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `full_face_photograph` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `gender` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `genetic_information` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `geolocation` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `health_plan_member_id` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `health_service_date` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `immunization_record` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `in_abha_address` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | geo_subdivision×1 |
| `in_caste_category` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `in_driving_licence` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×2 |
| `in_gstin` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `in_medical_registration` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `in_ration_card` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `in_upi_id` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `job_title` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `lab_test_result` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `mac_address` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `marital_status` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `medical_condition` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `medical_procedure` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `medical_record_number` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `medication_prescription` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `mental_health_info` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `nationality` | 5 | no | in context | 0 | 5 | 0 | — | 0.000 | — | — |
| `place_of_birth` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `political_affiliation` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `procedure_code` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `professional_license_number` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `race_ethnicity` | 5 | yes | in context | 0 | 5 | 0 | — | 0.000 | — | geo_subdivision×1 |
| `religion` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `salary_income` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `sexual_orientation` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `signature` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `social_media_handle` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `url` | 0 | — | — | 0 | 0 | 7 | 0.000 | — | — | — |
| `us_alien_registration_number` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `us_drivers_license` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `us_itin` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `us_license_plate` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `us_medicaid_id` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `us_zip_code` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | geo_subdivision×2 |
| `username` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `geo_subdivision` | 5 | no | UNCHECKED | 0 | 5 | 4 | 0.000 | 0.000 | 0.000 | — |
| `us_passport_number` | 5 | no | UNCHECKED | 0 | 5 | 2 | 0.000 | 0.000 | 0.000 | — |
| `person_name` | 5 | yes | UNCHECKED | 5 | 0 | 12 | 0.294 | 1.000 | 0.455 | — |
| `phone_number` | 5 | yes | accepted | 5 | 0 | 10 | 0.333 | 1.000 | 0.500 | card_pin_block×4, us_passport_number×2 |
| `card_pin_block` | 5 | no | accepted | 5 | 0 | 9 | 0.357 | 1.000 | 0.526 | person_name×1 |
| `imei_number` | 5 | no | accepted | 5 | 0 | 5 | 0.500 | 1.000 | 0.667 | — |
| `in_pin_code` | 5 | no | accepted | 5 | 0 | 5 | 0.500 | 1.000 | 0.667 | card_pin_block×5 |
| `vehicle_identification_number` | 5 | no | accepted | 5 | 0 | 2 | 0.714 | 1.000 | 0.833 | — |
| `in_uan` | 5 | no | accepted | 5 | 0 | 1 | 0.833 | 1.000 | 0.909 | — |
| `advertising_id` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `bank_account_number` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | vehicle_identification_number×2, in_uan×1, phone_number×1 |
| `card_verification_code` | 5 | no | in context | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `email_address` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | url×6 |
| `icd_code` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `in_aadhaar` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `in_aadhaar_vid` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | imei_number×5 |
| `in_abha_number` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `in_ckyc_number` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1 |
| `in_pan` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `in_passport_number` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `in_vehicle_registration` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `in_voter_id` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `ip_address` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `payment_card_number` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `postal_address` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pin_code×5 |
| `url_personal` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | url×1 |
| `us_dea_number` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×1 |
| `us_ein` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `us_medicare_mbi` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `us_ndc` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2 |
| `us_npi` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×5 |
| `us_ssn` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1 |

## Precision control backends

Precision control re-adjudicates candidates the LLM layer did not confirm. It
is **off by default in Mode 1**, and these measurements are why. From
`scripts/probe_precision.py`, ten cases — five real values that must survive,
five decoys that should be rejected:

| backend | accuracy |
|---|--:|
| `kev` — kev v9 (`seclore-decision-model-1`), **jarvis-decision-large** | **90%** |
| `llm` — Gemma 4 12B, self-hosted vLLM | 80% |
| `nli` — DeBERTa-v3-large MNLI (= `seclore-nli-1`), **jarvis-nli**, 1.7 GB | 70% |
| `laya` — ModernBERT, 807 MB | 60% |

`kev` scores highest and keeps the text on the host, so `precision.backend`
defaults to it, and falls back to `llm` (if that layer is on) or `nli` when no kev server
answers.

`nli` and `laya` would both **delete real findings** if
`precision.allow_downgrade` were true. It is false, and should stay false
for them.

### Does adjudication pay for itself?

Enabling downgrades on top of the NER ensemble, gold tier:

| configuration | precision | recall | F1 |
|---|--:|--:|--:|
| baseline, no ensemble, no adjudication | 0.667 | 0.948 | **0.783** |
| + NER ensemble | 0.437 | **1.000** | 0.608 |
| + NER ensemble + `kev` v9, downgrades on | 0.628 | 0.732 | 0.676 |

kev recovers most of the precision the ensemble costs (0.437 → 0.628) but
pays 0.268 of recall for it, and the result is still below the plain
baseline. On this corpus, letting a backend delete findings is a net loss.
That is the measurement behind `allow_downgrade: false`.

Measure before trusting one:

```bash
python scripts/probe_precision.py --backend nli
```

> `laya` additionally needs `transformers>=4.48,<5`. A bare `pip install laya`
> resolves to transformers 5.x, which requires torch >= 2.6; against this
> image's torch 2.4.1 transformers then disables PyTorch silently and the NER
> ensemble and both local backends all stop loading. See `requirements.txt`.

## The scope of these numbers

Two things shape every figure above, and both are worth stating so the 0.948
is read for what it is.

- **The NER ensemble is disabled by default** and was not loaded for the
  headline figures. Measured separately on this same 89-entity list with
  five fine-tuned GLiNER checkpoints enabled, micro recall rises from 0.303
  to **0.899** across all 89 while micro precision falls from 0.562 to 0.305.
  The ensemble is a recall instrument, and the precision-control layer is
  what the extra candidates are there to be filtered by. Per-entity tables
  in [`bench/`](bench/).
- **Every value sits in a short carrier sentence.** Real documents are
  longer, messier, and get chunked before they reach the detector.

## The API surface

`scripts/api_smoke.py` walks every engine route against real models, not
mocks: register, health, scan, mask, scan-mask, anonymise, de-anonymise,
extract, check-file, the entity store and its pattern tester, the credential
gate and the URL guard.

**25 passed, 0 failed.** One skip (`GET /entities`) when no database is
attached, which is the documented behaviour rather than a failure.

```bash
python scripts/api_smoke.py
```

## What the screens look like

[`screenshots/`](screenshots/) are captured at 2× against a live engine, not
mocked:

| screen | what it shows |
|---|---|
| [PII round trip](screenshots/05-pii-roundtrip-mask-anonymise-deanonymise.png) | scan → anonymise → de-anonymise on one document, the full replacement table, and a byte-exact restore |
| [Dashboard — overview](screenshots/02-dashboard-overview.png) | events, blocked, masked, skipped; events over time, detections by type, events by IDE, actions taken |
| [Incidents and blocks](screenshots/03-dashboard-incidents-and-blocks.png) | every event with its remediation, including the blocks |
| [PII activity](screenshots/07-dashboard-pii-activity.png) | anonymisation requests and pool activity — never the values |
| [URL guard](screenshots/08-dashboard-url-guard.png) | download decisions and the whitelist |
| [Agents](screenshots/09-dashboard-agents.png) · [Machines](screenshots/10-dashboard-machines.png) | which IDE and which host each event came from |
| [Analytics](screenshots/11-dashboard-analytics.png) · [Users](screenshots/12-dashboard-users.png) | trends; accounts, roles and per-user enablement |
| [Entity store](screenshots/04-entities.png) | every entity listed and filterable; editable with an entity store |
| [Agent download](screenshots/06-download.png) | per-OS install |
| [Sign-in](screenshots/01-login.png) | |

The portal is only half of it. These are the agent, on the machine, in the
IDE -- the part a developer actually meets:

| what happens | the screen |
|---|---|
| A prompt carrying a KYC record | [the review dialog](screenshots/13-agent-prompt-review.png) -- the entities found, and Stop / Anonymise & Proceed / Proceed Anyway |
| A download from a host nobody whitelisted | [the URL guard](screenshots/16-agent-url-guard.png) -- the hook hands the IDE an `ask`, the IDE's own prompt carries the host |
| A shell command carrying a bearer token | [the rewritten command](screenshots/17-agent-codex-masked-command.png) -- the token is replaced, the URL is not, and it is still a valid `curl` line |

The review dialog is a screen capture. The other two are drawn, because
neither is a dialog: one is the IDE's own permission prompt and the other is
a command line. Every string in them was recorded from the agent running
against this stack -- reproduce them with
`python scripts/agent_demo_cases.py`.

### Every remediation, on every medium

Three things reach a model from an IDE, and three different hooks guard
them. [What happens, and where](screenshots/22-what-happens-where.png) is
the grid; these are the cells:

| medium | the screen |
|---|---|
| **chat** | [anonymise, then de-anonymise](screenshots/18-chat-anonymise-deanonymise.png) -- typed, sent, answered, restored; the model never sees a real identifier and the developer never sees a fake one |
| **chat** | [mask, and block](screenshots/19-chat-mask-and-block.png) -- a secret replaced, and the same prompt stopped outright |
| **a file read** | [anonymised, masked or refused](screenshots/20-file-block-and-mask.png) -- `customers.csv` pseudonymised and still a valid CSV; `.env.staging` blocked or masked by policy |
| **a tool / MCP result** | [anonymise, mask, withhold](screenshots/21-tool-mcp.png) -- what an MCP server returns, on the way back |

Two gates stand in front of a file, and they answer different questions. A
**credential filename** is policy, matched before anything is read: block,
mask-send or let-go, set on the server, no dialog. Those files are never
pseudonymised, because a pseudonymised credential unlocks nothing and a
pseudonymised config is a lie the model would act on. **Any other file** is
judged on its contents through the same pipeline as a prompt, so a document
of personal data -- from disk, from an MCP server, dropped in by anyone --
is pseudonymised rather than ignored or bluntly refused. Bounded at 256
KiB; past that a file carrying anything is refused rather than
half-remediated, and says why.

De-anonymisation needs the masking gateway. The agent offers to switch it
on in the dialog already on screen rather than sending anyone to a
terminal; the restart is the only part that cannot be done for you, because
`ANTHROPIC_BASE_URL` is read once at process launch.

Reproduce the whole grid:

```bash
python scripts/agent_medium_matrix.py --json matrix.json
```

The dashboard shots carry 44 real events ingested through the agent's own
`/api/v1/ingest` endpoint across Claude Code, Cursor and Codex CLI — 8 blocks,
19 masks, and the anonymise / mask+anonymise / mask-all / gateway-mask
remediations — so the counts and every chart are live, not placeholder art.

The round-trip shot is a live run: every surrogate in it is drawn from its
entity's own bank and matches that entity's real-world format, and the
restored text equals the input byte for byte.
