#!/usr/bin/env python3
"""Regenerate config/ner_entity_f1.json from the published model-card scores.

    python scripts/gen_entity_f1.py

SOURCE. config/ner_entity_f1_source.tsv is the per-entity F1 published on the
seclore-ai-labs model cards, one row per entity: name, group, best F1, and
the repo that scored it. Those repos are private, so the table is checked in
rather than fetched -- update it from the cards when the models are retrained.

These supersede an earlier table built from the training runs on the training
host. Those were partial (74 of 89) and measured mid-training, which put
person_name at 0.031 and would have made it undetectable under any sane
floor; the published figure is 0.978.

MAPPING. The cards name entities as humans do ("Full Name", "CVV / CVC") and
the taxonomy uses slugs (person_name, card_verification_code). Most rows match
once punctuation and case are ignored; the rest are spelled out in ALIASES.
A row that matches nothing, or a taxonomy entity no row covers, is a hard
error -- an unmapped entity would silently lose its score and, with
unmeasured_keeps=false, stop being reported at all. That failure must be loud.
"""
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "config" / "ner_entity_f1_source.tsv"
TAXONOMY = ROOT / "config" / "entities_trained" / "trained89.csv"
DEST = ROOT / "config" / "ner_entity_f1.json"

# model-card name -> taxonomy slug, for the rows that do not match by name
ALIASES = {
    "Precise Geolocation": "geolocation",
    "Magnetic Stripe Track Data": "card_track_data",
    "ITIN (Individual Taxpayer Identification Number)": "us_itin",
    "Cookie / Advertising ID": "advertising_id",
    "EIN / FEIN (Employer Identification Number)": "us_ein",
    "PAN (Permanent Account Number)": "in_pan",
    "Vehicle Identification Number (VIN)": "vehicle_identification_number",
    "Driving Licence Number": "in_driving_licence",
    "Credit / Debit Card Number": "payment_card_number",
    "Device ID / IMEI": "imei_number",
    "Device ID": "device_serial_number",
    "Genetic Test Result / Genomic Data": "genetic_information",
    "Immunization / Vaccination": "immunization_record",
    "Lab / Pathology Test Result": "lab_test_result",
    "CVV / CVC": "card_verification_code",
    "Caste / Category": "in_caste_category",
    "Full Name": "person_name",
    "Postal PIN Code (India)": "in_pin_code",
    "Disability / Functional Status": "disability_status",
    "Gender": "gender",
    "CIBIL / Credit Score": "credit_score",
    "Biometric Data": "biometric_identifier",
    "Salary / Compensation Details": "salary_income",
    "Professional / Trade Licence Number": "professional_license_number",
    "State Driver's License / ID Card Number": "us_drivers_license",
    "Medication": "medication_prescription",
    "Religious / Philosophical Beliefs": "religion",
    "Postal / Residential Address": "postal_address",
    "UAN (Universal Account Number)": "in_uan",
    "Card Expiry Date": "card_expiration_date",
    "Diagnosis / Medical Condition": "medical_condition",
    "Mental / Behavioural Health": "mental_health_info",
    "CPT / HCPCS / CDT Procedure Code": "procedure_code",
    "Card PIN / PIN Block": "card_pin_block",
    "TPA Health Card / Member ID": "health_plan_member_id",
    "Educational Qualification Details": "education_details",
    "Medical Practitioner Registration Number (NMC / State Council)":
        "in_medical_registration",
    "Medical Procedure": "medical_procedure",
    "Vehicle License Plate Number": "us_license_plate",
    "CKYC Number (KIN)": "in_ckyc_number",
    "Customer Account Number / Customer ID": "customer_id",
}


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def main() -> int:
    with open(TAXONOMY) as fh:
        taxonomy = list(csv.DictReader(fh))
    slugs = {r["slug"] for r in taxonomy}
    by_name = {norm(r["entity_name"]): r["slug"] for r in taxonomy}

    entities: dict[str, dict] = {}
    unmapped: list[str] = []
    with open(SOURCE) as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            name = row["entity"].strip()
            slug = (ALIASES.get(name)
                    or by_name.get(norm(name))
                    or (name if name in slugs else None))
            if slug is None:
                unmapped.append(name)
                continue
            entities[slug] = {"f1": round(float(row["f1"]), 4),
                              "model": row["model"].strip(),
                              "group": row["group"].strip().lower()}

    uncovered = sorted(slugs - set(entities))
    if unmapped or uncovered:
        for n in unmapped:
            print(f"  ERROR: source row matches no taxonomy entity: {n}",
                  file=sys.stderr)
        for s in uncovered:
            print(f"  ERROR: taxonomy entity has no score: {s}", file=sys.stderr)
        print("\nRefusing to write a partial table: an entity with no score is "
              "dropped entirely when unmeasured_keeps=false.", file=sys.stderr)
        return 1

    out = {
        "_comment": (
            "Per-entity F1 published on the seclore-ai-labs model cards, "
            "consumed by app/pipeline/ensemble_vote.py. Regenerate with "
            "scripts/gen_entity_f1.py from config/ner_entity_f1_source.tsv."
        ),
        "_source": "seclore-ai-labs model cards (private repos; table checked in)",
        "entities": {k: entities[k] for k in sorted(entities)},
        "unmeasured": [],
    }
    with open(DEST, "w") as fh:
        json.dump(out, fh, indent=2)
        fh.write("\n")

    lo = min(v["f1"] for v in entities.values())
    print(f"{DEST}: {len(entities)} entities, lowest F1 {lo:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
