# Entity detection benchmark

Generated 2026-12-24 08:49 · `JG_MODE=local`

### Tier: generated

mode `local` · regex=True ner=True llm=False precision=False · 6s

- micro precision **0.562** · recall **0.303** · F1 **0.394**
- macro F1 **0.824** over 29 entities
- 63 false positive(s) in total, of which 3 in the negative documents
- recall over the 30 entities whose planted value the entity's own rule accepts: **0.867**. The rest of the recall figure above is the surrogate generator failing to build a conforming value, not the detector failing to see one.

| Entity | n | independent | value | TP | FN | FP | P | R | F1 | confused with |
|---|--:|:--:|:--:|--:|--:|--:|--:|--:|--:|---|
| `age` | 3 | no | in context | 0 | 3 | 0 | — | 0.000 | — | — |
| `biometric_identifier` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `blood_group` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `card_expiration_date` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `card_service_code` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `card_track_data` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | person_name×1 |
| `cardholder_name` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | person_name×3 |
| `credit_score` | 3 | no | in context | 0 | 3 | 0 | — | 0.000 | — | — |
| `customer_id` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `date_of_birth` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `device_serial_number` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | person_name×1 |
| `disability_status` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `education_details` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `employee_id` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `employer_name` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | person_name×3 |
| `fax_number` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `full_face_photograph` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `gender` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | person_name×1 |
| `genetic_information` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `geo_subdivision` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `geolocation` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `health_plan_member_id` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `health_service_date` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `immunization_record` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `in_abha_address` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `in_caste_category` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `in_driving_licence` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | person_name×1 |
| `in_gstin` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `in_medical_registration` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `in_ration_card` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `ip_address` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `job_title` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `lab_test_result` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `mac_address` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `marital_status` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `medical_condition` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `medical_procedure` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `medical_record_number` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | person_name×1 |
| `medication_prescription` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `mental_health_info` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `nationality` | 3 | no | in context | 0 | 3 | 0 | — | 0.000 | — | — |
| `place_of_birth` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `political_affiliation` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `procedure_code` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `professional_license_number` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `race_ethnicity` | 3 | yes | in context | 0 | 3 | 0 | — | 0.000 | — | phone_number×1, reference_id×1 |
| `reference_id` | 0 | — | — | 0 | 0 | 5 | 0.000 | — | — | — |
| `religion` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `salary_income` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `sexual_orientation` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `signature` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `social_media_handle` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `url` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `url_personal` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | person_name×3 |
| `us_alien_registration_number` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `us_drivers_license` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `us_itin` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `us_license_plate` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `us_medicaid_id` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `us_passport_number` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | person_name×1 |
| `us_zip_code` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | — |
| `username` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | person_name×3 |
| `in_upi_id` | 3 | no | UNCHECKED | 0 | 3 | 3 | 0.000 | 0.000 | 0.000 | — |
| `payment_card_number` | 3 | no | UNCHECKED | 0 | 3 | 3 | 0.000 | 0.000 | 0.000 | — |
| `person_name` | 3 | yes | UNCHECKED | 3 | 0 | 23 | 0.115 | 1.000 | 0.207 | — |
| `phone_number` | 3 | yes | accepted | 3 | 0 | 8 | 0.273 | 1.000 | 0.429 | card_pin_block×4 |
| `card_pin_block` | 3 | no | accepted | 3 | 0 | 7 | 0.300 | 1.000 | 0.462 | person_name×1 |
| `imei_number` | 3 | no | accepted | 3 | 0 | 4 | 0.429 | 1.000 | 0.600 | in_aadhaar_vid×3 |
| `in_aadhaar_vid` | 3 | no | accepted | 3 | 0 | 3 | 0.500 | 1.000 | 0.667 | imei_number×3 |
| `in_pin_code` | 3 | no | accepted | 3 | 0 | 3 | 0.500 | 1.000 | 0.667 | card_pin_block×3 |
| `in_uan` | 3 | no | accepted | 3 | 0 | 1 | 0.750 | 1.000 | 0.857 | — |
| `advertising_id` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `bank_account_number` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | reference_id×3, in_uan×1, imei_number×1 |
| `card_verification_code` | 3 | no | in context | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `email_address` | 3 | yes | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_upi_id×3, url×3 |
| `icd_code` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `in_aadhaar` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `in_abha_number` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | payment_card_number×1 |
| `in_ckyc_number` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | payment_card_number×1, phone_number×1 |
| `in_pan` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×2 |
| `in_passport_number` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `in_vehicle_registration` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `in_voter_id` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `postal_address` | 3 | yes | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pin_code×3 |
| `us_dea_number` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `us_ein` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `us_medicare_mbi` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `us_ndc` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1 |
| `us_npi` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×3 |
| `us_ssn` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1 |
| `vehicle_identification_number` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | reference_id×1 |
