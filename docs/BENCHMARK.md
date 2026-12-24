# Measured detection quality

Numbers on this page come from `scripts/benchmark_entities.py`, run on a
Linux x86_64 host with **torch 2.4.1+cpu, spaCy 3.7.5, en_core_web_lg**, in
the default mode:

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

**Generated** covers all 133 entities using surrogate values from
`app/pipeline/surrogates.py`. Its purpose is coverage, not quality: for 101
of the 133 the generator cannot build a value the entity's own rule accepts,
and those score zero recall for reasons that have nothing to do with
detection. The per-entity `value` column says which kind of value was used,
and the summary carries recall over just the subset where it means something.

## Headline

| | gold (51 entities, 97 values) | generated (133 entities) |
|---|---|---|
| micro precision | **0.667** | 0.513 |
| micro recall | **0.948** | 0.356 — see below |
| micro F1 | **0.783** | 0.421 |
| macro F1 | **0.882** over 50 | 0.726 over 58 |
| false positives | 46 (4 in negatives) | 225 (4 in negatives) |

In the generated tier, recall over the 32 entities whose planted value the
rule accepts is **0.981**. The 0.356 is the generator, not the detector.

**Recall is the number that matters for a DLP tool and it is 0.948.** Of 97
planted values, 92 were found and typed correctly. Precision of 0.667 means
one in three reported spans is noise — the engine over-reports rather than
misses, which is the right way round, and precision control exists to trade
some of it back (see `docs/MODES.md`).

### Where the false positives come from

Three overlapping families account for most of the 46:

- **`phone_number` is greedy** (12 FPs, precision 0.143). Any 10–12 digit run
  near a label looks like a phone number, so Saudi national IDs, Iqama
  numbers, NPIs and SSNs each pick up a phone-number span alongside the
  correct one. The correct type is still reported — these are extra spans,
  not wrong ones.
- **`url` and `domain_name` claim each other** (6 and 5 FPs). A URL contains
  a domain; both fire.
- **`national_identity_number` is a catch-all** (4 FPs) and overlaps
  passports and medical record numbers.

None of these loses data: the correct span is reported in every case. They
cost an operator review time, not coverage.

### Known zeros, and why

- `salary_ctc_amount` and `health_insurance_member_id` have no deterministic
  format. They are NER/LLM entities, and the default mode runs neither the
  ensemble nor an LLM, so they cannot fire. Turn on the ensemble or Mode 2.
- `account_id`, `ckyc_number`, `order_id`, `national_identity_number` have no
  planted values in the gold set; the row shows only false positives.

## Gold tier — every entity

Columns: `n` planted values · `independent` whether the value was built
without reading the judging pattern · `value` how the value was made.

| Entity | n | independent | value | TP | FN | FP | P | R | F1 | confused with |
|---|--:|:--:|:--:|--:|--:|--:|--:|--:|--:|---|
| `account_id` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `ckyc_number` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `national_identity_number` | 0 | — | — | 0 | 0 | 4 | 0.000 | — | — | — |
| `order_id` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `salary_ctc_amount` | 1 | yes | by hand | 0 | 1 | 0 | — | 0.000 | — | — |
| `health_insurance_member_id` | 1 | yes | by hand | 0 | 1 | 1 | 0.000 | 0.000 | 0.000 | — |
| `domain_name` | 2 | yes | by hand | 1 | 1 | 5 | 0.167 | 0.500 | 0.250 | url×2 |
| `phone_number` | 2 | yes | by hand | 2 | 0 | 12 | 0.143 | 1.000 | 0.250 | otp_or_pin×3 |
| `url` | 2 | yes | by hand | 2 | 0 | 6 | 0.250 | 1.000 | 0.400 | domain_name×2 |
| `otp_or_pin` | 2 | yes | by hand | 2 | 0 | 3 | 0.400 | 1.000 | 0.571 | address×1 |
| `passport_number` | 2 | yes | by hand | 2 | 0 | 3 | 0.400 | 1.000 | 0.571 | national_identity_number×2 |
| `currency_amount` | 2 | yes | by hand | 1 | 1 | 0 | 1.000 | 0.500 | 0.667 | — |
| `medical_record_number` | 2 | yes | by hand | 1 | 1 | 0 | 1.000 | 0.500 | 0.667 | national_identity_number×1 |
| `person_name` | 3 | yes | by hand | 3 | 0 | 3 | 0.500 | 1.000 | 0.667 | — |
| `email` | 3 | yes | by hand | 3 | 0 | 2 | 0.600 | 1.000 | 0.750 | url×2, domain_name×1 |
| `address` | 2 | yes | by hand | 2 | 0 | 1 | 0.667 | 1.000 | 0.800 | — |
| `bank_account` | 2 | yes | by hand | 2 | 0 | 1 | 0.667 | 1.000 | 0.800 | ckyc_number×1 |
| `iban` | 2 | yes | by hand | 2 | 0 | 1 | 0.667 | 1.000 | 0.800 | — |
| `payment_card` | 4 | yes | by hand | 4 | 0 | 1 | 0.800 | 1.000 | 0.889 | — |
| `aadhaar_number` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `account_password` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `age` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `api_key_client_secret` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `authentication_token` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `aws_access_key_id` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `aws_secret_access_key` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `bank_routing_code` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1, passport_number×1, person_name×1 |
| `basic_authentication_header` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `cusip` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | passport_number×1, phone_number×1 |
| `cvv` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `database_connection_string` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | email×2, domain_name×2, url×2 |
| `date_of_birth` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `driving_licence_number` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `employee_id` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | national_identity_number×1, passport_number×1 |
| `fax_number` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1 |
| `gstin` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `ifsc_code` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `imei` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | payment_card×1 |
| `ipv4_address` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `ipv6_address` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `isin` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `jwt_token` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `mac_address` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `national_provider_identifier_npi` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2 |
| `pan` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `private_key_block` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `saudi_iban` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | iban×1 |
| `saudi_iqama_number` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2 |
| `saudi_mobile_number` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2, health_insurance_member_id×1 |
| `saudi_national_id` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2 |
| `ssn` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1 |
| `swift_bic_code` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `uan` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | bank_account×1 |
| `upi_vpa` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `voter_id` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |

## Generated tier — all 133 entities

Read `value` first. `UNCHECKED` means the generator could not produce a value
the rule accepts, so a zero there says nothing about detection.

| Entity | n | independent | value | TP | FN | FP | P | R | F1 | confused with |
|---|--:|:--:|:--:|--:|--:|--:|--:|--:|--:|---|
| `abha_number` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | aadhaar_number×1 |
| `account_password` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `authentication_token` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `azure_storage_credential` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `background_check_reference` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×2 |
| `bank_identification_number_bin` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | address×5, driving_licence_number×5 |
| `bank_routing_code` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `basic_authentication_header` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `blank_legal_form_or_template` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `calendar_date` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `cardholder_name` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×5 |
| `ccpa_request` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | ifsc_code×1 |
| `cgp_controlled_goods_data` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `corporate_bank_name` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×5 |
| `corporate_financial_result` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | isin×2 |
| `court_order_ruling_or_decision` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `credit_card_track_data` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `critical_illness_or_cod` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | isin×1, swift_bic_code×1 |
| `crown_jewel_system_data` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `currency_amount` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `database_backup` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `database_connection_string` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `device_metrics` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `dicom_medical_image_file` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | swift_bic_code×1 |
| `drug_enforcement_administration_dea_number` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | national_identity_number×4 |
| `education_level` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `electronic_serial_number_esn` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `ethnic_group` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | swift_bic_code×1 |
| `fax_number` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `fda_approved_prescription_drug_name` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×5 |
| `finance_regulatory_document` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `financial_balance` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `financial_metrics` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `gcp_service_account_key` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `gdpr_reference` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×2, isin×1 |
| `gender_marital_status` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `gps_coordinates` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | address×1 |
| `health_vitals` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `http_cookie` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `inactive_object` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `income` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | address×1, person_name×1 |
| `invoice_details` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `ipv4_address` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | address×5 |
| `ipv6_address` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | address×5 |
| `itar_controlled_technical_data` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `jwt_token` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | url×1 |
| `law_document` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `legal_brief` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `mac_address` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | address×7, phone_number×1 |
| `medical_context` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | swift_bic_code×1, person_name×1 |
| `medical_diagnosis_code` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | swift_bic_code×1 |
| `medical_record_number` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | swift_bic_code×1 |
| `medication_dosage` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `national_provider_identifier_npi` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | phone_number×5, health_insurance_member_id×2 |
| `nationality` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `nominee_beneficiary_details` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `patent_document` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `payment_method` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `pleading` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | address×2, time_of_day×1 |
| `police_case_reference` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `policy_number` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | swift_bic_code×1 |
| `resume_or_cv` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `salary_ctc_amount` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | isin×1 |
| `saudi_unified_national_number` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | address×1 |
| `saudi_vat_number` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | tax_id×2 |
| `sec_filing` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | address×1 |
| `source_code` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1, isin×1 |
| `state_or_province_name` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×5 |
| `storage_signed_policy_document` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | person_name×1 |
| `storage_signed_url` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | url×5, domain_name×3, person_name×1 |
| `system_log` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `toll_free_phone_number` | 5 | yes | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | phone_number×5, otp_or_pin×5, saudi_mobile_number×2 |
| `transaction_details` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | address×1 |
| `unmodified_bucket` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `upi_vpa` | 5 | no | UNCHECKED | 0 | 5 | 0 | — | 0.000 | — | — |
| `domain_name` | 5 | no | UNCHECKED | 0 | 5 | 8 | 0.000 | 0.000 | 0.000 | ifsc_code×1 |
| `driving_licence_number` | 5 | no | UNCHECKED | 0 | 5 | 5 | 0.000 | 0.000 | 0.000 | person_name×1 |
| `health_insurance_member_id` | 5 | no | UNCHECKED | 0 | 5 | 2 | 0.000 | 0.000 | 0.000 | swift_bic_code×1 |
| `saudi_iqama_number` | 5 | no | UNCHECKED | 0 | 5 | 1 | 0.000 | 0.000 | 0.000 | person_name×1 |
| `tax_id` | 5 | no | UNCHECKED | 0 | 5 | 2 | 0.000 | 0.000 | 0.000 | isin×2, swift_bic_code×1 |
| `time_of_day` | 5 | no | UNCHECKED | 0 | 5 | 1 | 0.000 | 0.000 | 0.000 | swift_bic_code×1 |
| `person_name` | 5 | yes | UNCHECKED | 5 | 0 | 59 | 0.078 | 1.000 | 0.145 | — |
| `address` | 5 | yes | accepted | 5 | 0 | 36 | 0.122 | 1.000 | 0.217 | — |
| `phone_number` | 5 | yes | accepted | 5 | 0 | 28 | 0.152 | 1.000 | 0.263 | otp_or_pin×4, saudi_mobile_number×3, passport_number×1 |
| `card_expiry_date` | 5 | yes | UNCHECKED | 1 | 4 | 0 | 1.000 | 0.200 | 0.333 | person_name×1 |
| `national_identity_number` | 5 | no | UNCHECKED | 4 | 1 | 9 | 0.308 | 0.800 | 0.444 | — |
| `url` | 5 | yes | accepted | 5 | 0 | 12 | 0.294 | 1.000 | 0.455 | domain_name×3 |
| `swift_bic_code` | 5 | no | accepted | 5 | 0 | 11 | 0.312 | 1.000 | 0.476 | — |
| `otp_or_pin` | 5 | no | accepted | 5 | 0 | 9 | 0.357 | 1.000 | 0.526 | address×2 |
| `passport_number` | 5 | no | accepted | 5 | 0 | 9 | 0.357 | 1.000 | 0.526 | national_identity_number×5 |
| `isin` | 5 | no | accepted | 5 | 0 | 8 | 0.385 | 1.000 | 0.556 | person_name×2 |
| `bank_account` | 5 | no | accepted | 5 | 0 | 5 | 0.500 | 1.000 | 0.667 | phone_number×2, ckyc_number×1, passport_number×1 |
| `iban` | 5 | yes | accepted | 5 | 0 | 5 | 0.500 | 1.000 | 0.667 | person_name×1 |
| `saudi_mobile_number` | 5 | yes | accepted | 5 | 0 | 5 | 0.500 | 1.000 | 0.667 | phone_number×5, passport_number×2 |
| `ckyc_number` | 5 | no | accepted | 5 | 0 | 4 | 0.556 | 1.000 | 0.714 | phone_number×1 |
| `user_agent` | 5 | no | UNCHECKED | 3 | 2 | 0 | 1.000 | 0.600 | 0.750 | person_name×2 |
| `account_id` | 5 | no | UNCHECKED | 4 | 1 | 1 | 0.800 | 0.800 | 0.800 | person_name×1 |
| `order_id` | 5 | no | UNCHECKED | 4 | 1 | 1 | 0.800 | 0.800 | 0.800 | person_name×1, address×1, swift_bic_code×1 |
| `ifsc_code` | 5 | yes | accepted | 5 | 0 | 2 | 0.714 | 1.000 | 0.833 | person_name×3 |
| `age` | 5 | no | UNCHECKED | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | — |
| `api_key_client_secret` | 5 | yes | UNCHECKED | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | — |
| `aws_secret_access_key` | 5 | yes | in context | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | — |
| `business_unit` | 5 | no | UNCHECKED | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | — |
| `cheque_number` | 5 | no | UNCHECKED | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | phone_number×2 |
| `cusip` | 5 | no | UNCHECKED | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | — |
| `employee_id` | 5 | no | UNCHECKED | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | address×1, person_name×1 |
| `imei` | 5 | no | UNCHECKED | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | ckyc_number×3 |
| `merchant_id` | 5 | no | UNCHECKED | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | — |
| `price` | 5 | no | UNCHECKED | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | — |
| `saudi_commercial_registration` | 5 | no | in context | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | phone_number×4, saudi_iqama_number×1, saudi_national_id×1 |
| `saudi_passport_number` | 5 | no | in context | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | passport_number×5 |
| `site_id` | 5 | no | UNCHECKED | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | person_name×1 |
| `xsrf_token` | 5 | yes | UNCHECKED | 4 | 1 | 0 | 1.000 | 0.800 | 0.889 | — |
| `aadhaar_number` | 5 | yes | accepted | 5 | 0 | 1 | 0.833 | 1.000 | 0.909 | — |
| `saudi_national_id` | 5 | yes | accepted | 5 | 0 | 1 | 0.833 | 1.000 | 0.909 | phone_number×2, person_name×1 |
| `advertising_id` | 5 | no | UNCHECKED | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `aws_access_key_id` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×1 |
| `chassis_vin` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `cin` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `cvv` | 5 | yes | in context | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `date_of_birth` | 5 | yes | UNCHECKED | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `date_of_death` | 5 | yes | UNCHECKED | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `email` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | url×6, domain_name×2 |
| `gstin` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `pan` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `payment_card` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `private_key_block` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `saudi_iban` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | iban×5 |
| `ssn` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `tan` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×1 |
| `uan` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | bank_account×5, phone_number×1 |
| `vehicle_registration_number` | 5 | no | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | address×1 |
| `voter_id` | 5 | yes | accepted | 5 | 0 | 0 | 1.000 | 1.000 | 1.000 | address×2 |

## Precision control backends

Precision control re-adjudicates candidates the LLM layer did not confirm. It
is **off by default in Mode 1**, and these measurements are why. From
`scripts/probe_precision.py`, ten cases — five real values that must survive,
five decoys that should be rejected:

| backend | correct | real values wrongly rejected | decoys wrongly confirmed | undecided |
|---|--:|--:|--:|--:|
| `llm` — Gemma 4 12B, self-hosted vLLM | **10/10** | **0** | 0 | 0 |
| `kev` — kev v9 (`seclore-decision-model-1`) | 7/10 | **0** | 2 | 1 |
| `nli` — DeBERTa-v3-**large** MNLI (= `seclore-nli-1`), 1.7 GB | 7/10 | 1 | 1 | 1 |
| `nli` — DeBERTa-v3-base zero-shot, 369 MB | 5/10 | 1 | 1 | 3 |
| `laya` — ModernBERT, 807 MB | 4/10 | 3 | 2 | 1 |

The column that decides the default is **real values wrongly rejected**: a
precision check that deletes a true finding is worse than no precision check
at all. Only `llm` and `kev` scored a zero there, and of those only `kev`
keeps the text on the host — so `precision.backend` defaults to `kev`, and
falls back to `llm` (if that layer is on) or `nli` when no kev server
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
  headline figures. Measured separately with five fine-tuned GLiNER
  checkpoints enabled, gold-tier recall reaches **1.000** — no gold entity is
  missed, and all 51 are covered against 50 — while micro precision falls to
  0.437 on 125 false positives. The ensemble is a recall instrument. Of those
  125, **44 come from ten label names that appear in no gold document at all**
  (`national identity number` alone accounts for 18), which is taxonomy
  overlap rather than detection failure. Per-entity tables in
  [`bench/`](bench/).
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
| [Entity store](screenshots/04-entities.png) | all 133 entities, editable |
| [Agent download](screenshots/06-download.png) | per-OS install |
| [Sign-in](screenshots/01-login.png) | |

The dashboard shots carry 44 real events ingested through the agent's own
`/api/v1/ingest` endpoint across Claude Code, Cursor and Codex CLI — 8 blocks,
19 masks, and the anonymise / mask+anonymise / mask-all / gateway-mask
remediations — so the counts and every chart are live, not placeholder art.

The round-trip shot is also the evidence for two anonymisation defects found
and fixed while taking it: a PAN was being replaced by a person's name, and a
policy number by the string `SSS`. Both are described in the commit history
and covered by regression tests.
