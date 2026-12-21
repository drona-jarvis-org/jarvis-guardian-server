# Compliance mapping

Each entity is tagged with the regulations that govern the kind of data it
describes. This drives the portal's filters and lets a scan be reported as
"what did we find that the DPDPA cares about".

> **This is not legal advice, and a mapping is not compliance.** A tag says
> *this kind of data is in scope for that regulation*. Whether your processing
> of it is lawful depends on your purpose, your legal basis, your contracts
> and your jurisdiction — none of which a scanner can see. Treat the output as
> an input to a control, and have the control reviewed by someone qualified.

---

## Regimes in scope

| Tag | Regulation | Territory | What the mapping covers |
|---|---|---|---|
| `DPDPA` | Digital Personal Data Protection Act, 2023 | India | Digital personal data of a Data Principal. Aadhaar, PAN, voter ID, UAN, CKYC, UPI, ABHA, plus the general personal identifiers. |
| `GDPR` | General Data Protection Regulation | EU / EEA | Personal data of a data subject, including the Article 9 special categories tagged at higher risk. |
| `CCPA` | CCPA as amended by CPRA | California | Personal information, including the "sensitive personal information" subset. |
| `PDPL` | Personal Data Protection Law (Royal Decree M/19, as amended 2023) | Saudi Arabia | Personal data of a data subject. National ID, iqama, Saudi IBAN and mobile, unified national number, passport. |
| `HIPAA` | Health Insurance Portability and Accountability Act | United States | Protected health information, including the 18 HIPAA identifiers. |
| `PCI-DSS` | Payment Card Industry Data Security Standard | Global (contractual) | Cardholder data and sensitive authentication data. |
| `SOX` | Sarbanes-Oxley | United States | Financial reporting records. |
| `ITAR` | International Traffic in Arms Regulations | United States | Controlled technical data. |

Counts per regime are in [ENTITIES.md](ENTITIES.md), generated from the seed.

---

## India — DPDPA

32 entities. The DPDPA has no enumerated list of identifiers, so coverage is
built from what actually identifies a Data Principal in Indian documents.

| Identifier | Entity | Checksum |
|---|---|---|
| Aadhaar | `aadhaar_number` | Verhoeff |
| PAN | `pan` | — |
| Voter ID (EPIC) | `voter_id` | — |
| UAN (EPFO) | `uan` | — |
| CKYC (KIN) | `ckyc_number` | — |
| UPI / VPA | `upi_vpa` | — |
| ABHA (health) | `abha_number` | — |
| GSTIN, TAN, CIN, IFSC | `gstin`, `tan`, `cin`, `ifsc_code` | — |

**Aadhaar deserves particular care.** It is written three ways — twelve
unbroken digits, `4-4-4` spaced, and hyphenated — and all three are the same
number. The validator normalises separators before the Verhoeff check, so all
three forms validate. (They did not always: see the changelog.)

Aadhaar is also the identifier most often confused with something else. The
shipped pattern explicitly excludes a 12-digit run labelled as an account
number, RRN, UTR, IMPS, MID, TID, policy, invoice or employee ID, because
those collide constantly in real payment files.

## Saudi Arabia — PDPL

20 entities. The whole KSA set was added for this release.

| Identifier | Entity | Note |
|---|---|---|
| National ID (Hawiyya) | `saudi_national_id` | 10 digits, **leading 1**, Luhn |
| Iqama | `saudi_iqama_number` | 10 digits, **leading 2**, Luhn |
| IBAN | `saudi_iban` | `SA` + 22, ISO 13616 mod-97 |
| Mobile | `saudi_mobile_number` | `+966 5X …`; landlines excluded |
| Unified national number | `saudi_unified_national_number` | leading 7, label required |
| Passport | `saudi_passport_number` | label required |
| Commercial Registration | `saudi_commercial_registration` | a *company*, not personal data |
| VAT | `saudi_vat_number` | a company |

The national ID and the iqama are the same shape and are distinguished **only
by the leading digit**. Both carry Luhn, so a ten-digit run that fails the
check is neither. `saudi_commercial_registration` is included precisely
because it is also ten digits and is routinely mistaken for a national ID —
tagging it explicitly is what keeps it out of the PDPL report.

PDPL has data-transfer provisions. If that matters to you, run in `local` or
`regex` mode, where the scanned text never leaves the host, or point `llm`
mode at a model inside your own perimeter.

## United States — HIPAA, CCPA

HIPAA's 18 identifiers are covered by a combination of US-specific entities
(`ssn`, `national_provider_identifier_npi`, `drug_enforcement_administration_dea_number`)
and global ones tagged `HIPAA` (`person_name`, `date_of_birth`,
`date_of_death`, `address`, `phone_number`, `fax_number`, `email`,
`medical_record_number`, `health_insurance_member_id`, `ipv4_address`,
`state_or_province_name`, `age`).

The NPI validator is worth knowing about: an NPI is Luhn-checked over the
constant `80840` prefixed to it, not over its own ten digits. Checking the
bare digits rejects every real NPI.

## EU — GDPR

40 entities, the widest mapping, since GDPR's definition of personal data is
the broadest here.

Article 9 special categories — ethnic origin, health, and the rest — are
tagged at `high` or `critical` risk rather than given a separate flag. If you
need Article 9 as its own report, add a `GDPR-ART9` tag to those rows'
`regulations` column; the filter handles any tag you invent.

## PCI DSS

7 entities covering cardholder data and sensitive authentication data:
`payment_card`, `cardholder_name`, `card_expiry_date`, `cvv`,
`credit_card_track_data`, `bank_identification_number_bin`, `merchant_id`.

`payment_card` accepts a **masked** PAN (`4111 **** **** 1111`) on its shape
without a checksum, because most of its digits are gone and a masked PAN is
exactly what turns up in statements, receipts and support tickets. An
unmasked run must satisfy Luhn.

---

## Reporting on a regime

```bash
# every entity the DPDPA covers
curl -H "X-Admin-Token: $JG_ADMIN_TOKEN" \
     "$API/api/v1/entities?regulation=DPDPA"

# the critical ones only
curl -H "X-Admin-Token: $JG_ADMIN_TOKEN" \
     "$API/api/v1/entities?regulation=PDPL&risk=critical"
```

Filters match an exact element of the comma-separated list, so `SA` does not
match `USA`.

---

## Changing the mapping

The mapping is a judgement, and yours may differ — your counsel may hold that
an employee ID is personal data under the DPDPA where this mapping does not.

Edit `regulations` on any entity in the portal, or:

```bash
curl -X PATCH -H "X-Admin-Token: $JG_ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"regulations":"DPDPA,GDPR"}' \
  "$API/api/v1/entities/employee_id"
```

The change is recorded in `entity_revisions` with its previous value and takes
effect immediately. To make it permanent across fresh deployments, edit the
CSV under `config/entities/` and send a pull request — the mapping is in git
precisely so a change to it is reviewable.

Adding a regime is just a new tag: put `LGPD` in the `regulations` column of
the rows it covers and it appears in the filters. Add it to the table above
too, so the next reader knows what it means.
