# Entity detection benchmark

Generated 2026-12-24 09:05 · `JG_MODE=local`

### Tier: generated

mode `local` · regex=True ner=True llm=False precision=False · 866s

- micro precision **0.305** · recall **0.899** · F1 **0.456**
- macro F1 **0.743** over 83 entities
- 546 false positive(s) in total, of which 15 in the negative documents
- recall over the 30 entities whose planted value the entity's own rule accepts: **0.933**. The rest of the recall figure above is the surrogate generator failing to build a conforming value, not the detector failing to see one.

| Entity | n | independent | value | TP | FN | FP | P | R | F1 | confused with |
|---|--:|:--:|:--:|--:|--:|--:|--:|--:|--:|---|
| `credit_score` | 3 | no | in context | 0 | 3 | 0 | — | 0.000 | — | phone_number×2, in_aadhaar×1 |
| `lab_test_result` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | in_pan×3, in_gstin×2, cardholder_name×1 |
| `place_of_birth` | 3 | yes | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | date_of_birth×3 |
| `procedure_code` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | in_pan×2, in_gstin×2, cardholder_name×1 |
| `race_ethnicity` | 3 | yes | in context | 0 | 3 | 0 | — | 0.000 | — | in_abha_address×18, postal_address×18, in_vehicle_registration×3 |
| `reference_id` | 0 | — | — | 0 | 0 | 5 | 0.000 | — | — | — |
| `social_media_handle` | 3 | no | UNCHECKED | 0 | 3 | 0 | — | 0.000 | — | in_pan×3, in_gstin×2, in_abha_address×1 |
| `url` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `medical_record_number` | 3 | no | UNCHECKED | 0 | 3 | 2 | 0.000 | 0.000 | 0.000 | icd_code×2, in_pan×1, person_name×1 |
| `postal_address` | 3 | yes | accepted | 3 | 0 | 78 | 0.037 | 1.000 | 0.071 | in_abha_address×12, in_pin_code×3, in_vehicle_registration×1 |
| `in_pan` | 3 | no | accepted | 3 | 0 | 66 | 0.043 | 1.000 | 0.083 | person_name×2 |
| `in_gstin` | 3 | no | UNCHECKED | 3 | 0 | 62 | 0.046 | 1.000 | 0.088 | us_license_plate×2 |
| `in_abha_address` | 3 | yes | UNCHECKED | 3 | 0 | 61 | 0.047 | 1.000 | 0.090 | postal_address×13 |
| `us_license_plate` | 3 | no | UNCHECKED | 3 | 0 | 40 | 0.070 | 1.000 | 0.130 | in_driving_licence×3, in_vehicle_registration×3 |
| `person_name` | 3 | yes | UNCHECKED | 3 | 0 | 36 | 0.077 | 1.000 | 0.143 | cardholder_name×2 |
| `payment_card_number` | 3 | no | UNCHECKED | 2 | 1 | 16 | 0.111 | 0.667 | 0.190 | cardholder_name×3, in_pan×1, in_gstin×1 |
| `cardholder_name` | 3 | yes | UNCHECKED | 3 | 0 | 18 | 0.143 | 1.000 | 0.250 | person_name×3 |
| `mac_address` | 3 | yes | UNCHECKED | 3 | 0 | 16 | 0.158 | 1.000 | 0.273 | postal_address×13, in_vehicle_registration×1 |
| `in_abha_number` | 3 | no | accepted | 3 | 0 | 14 | 0.176 | 1.000 | 0.300 | payment_card_number×1, health_plan_member_id×1, us_license_plate×1 |
| `in_vehicle_registration` | 3 | no | accepted | 3 | 0 | 13 | 0.188 | 1.000 | 0.316 | us_license_plate×3 |
| `phone_number` | 3 | yes | accepted | 3 | 0 | 11 | 0.214 | 1.000 | 0.353 | card_pin_block×4 |
| `date_of_birth` | 3 | yes | UNCHECKED | 3 | 0 | 9 | 0.250 | 1.000 | 0.400 | — |
| `icd_code` | 3 | no | accepted | 3 | 0 | 9 | 0.250 | 1.000 | 0.400 | us_license_plate×1, us_medicaid_id×1 |
| `in_driving_licence` | 3 | no | UNCHECKED | 3 | 0 | 9 | 0.250 | 1.000 | 0.400 | us_license_plate×3, person_name×1, in_vehicle_registration×1 |
| `us_ein` | 3 | no | accepted | 3 | 0 | 8 | 0.273 | 1.000 | 0.429 | us_license_plate×3, medical_record_number×1 |
| `card_pin_block` | 3 | no | accepted | 3 | 0 | 7 | 0.300 | 1.000 | 0.462 | in_upi_id×3, phone_number×1, person_name×1 |
| `card_expiration_date` | 3 | yes | UNCHECKED | 1 | 2 | 0 | 1.000 | 0.333 | 0.500 | date_of_birth×6 |
| `in_aadhaar` | 3 | no | accepted | 3 | 0 | 6 | 0.333 | 1.000 | 0.500 | us_license_plate×3, in_uan×1 |
| `in_aadhaar_vid` | 3 | no | accepted | 3 | 0 | 6 | 0.333 | 1.000 | 0.500 | imei_number×3, full_face_photograph×1 |
| `in_upi_id` | 3 | no | UNCHECKED | 3 | 0 | 6 | 0.333 | 1.000 | 0.500 | cardholder_name×1 |
| `card_track_data` | 3 | no | UNCHECKED | 3 | 0 | 4 | 0.429 | 1.000 | 0.600 | person_name×1, in_pan×1 |
| `health_plan_member_id` | 3 | no | UNCHECKED | 3 | 0 | 4 | 0.429 | 1.000 | 0.600 | in_pan×3, in_abha_address×1, in_gstin×1 |
| `imei_number` | 3 | no | accepted | 3 | 0 | 4 | 0.429 | 1.000 | 0.600 | in_aadhaar_vid×3, us_license_plate×2, device_serial_number×1 |
| `us_ndc` | 3 | no | accepted | 3 | 0 | 4 | 0.429 | 1.000 | 0.600 | us_license_plate×2, phone_number×1 |
| `bank_account_number` | 3 | no | accepted | 3 | 0 | 3 | 0.500 | 1.000 | 0.667 | reference_id×3, in_uan×1, us_ein×1 |
| `in_passport_number` | 3 | no | accepted | 3 | 0 | 3 | 0.500 | 1.000 | 0.667 | us_passport_number×3 |
| `in_pin_code` | 3 | no | accepted | 3 | 0 | 3 | 0.500 | 1.000 | 0.667 | card_pin_block×3, us_license_plate×3, card_track_data×1 |
| `us_dea_number` | 3 | no | accepted | 3 | 0 | 3 | 0.500 | 1.000 | 0.667 | us_license_plate×3, health_plan_member_id×2 |
| `us_medicaid_id` | 3 | no | UNCHECKED | 3 | 0 | 3 | 0.500 | 1.000 | 0.667 | payment_card_number×3, in_gstin×3, us_medicare_mbi×1 |
| `us_passport_number` | 3 | no | UNCHECKED | 3 | 0 | 3 | 0.500 | 1.000 | 0.667 | in_passport_number×3, person_name×1 |
| `in_uan` | 3 | no | accepted | 3 | 0 | 2 | 0.600 | 1.000 | 0.750 | us_medicaid_id×2, card_track_data×1, in_aadhaar×1 |
| `blood_group` | 3 | no | UNCHECKED | 2 | 1 | 0 | 1.000 | 0.667 | 0.800 | in_abha_number×3, mac_address×2, in_aadhaar×1 |
| `medication_prescription` | 3 | no | UNCHECKED | 2 | 1 | 0 | 1.000 | 0.667 | 0.800 | in_abha_number×2, us_ndc×2, in_aadhaar×1 |
| `url_personal` | 3 | yes | UNCHECKED | 2 | 1 | 0 | 1.000 | 0.667 | 0.800 | person_name×3, cardholder_name×2 |
| `customer_id` | 3 | no | UNCHECKED | 3 | 0 | 1 | 0.750 | 1.000 | 0.857 | us_dea_number×1, us_ein×1, cardholder_name×1 |
| `device_serial_number` | 3 | no | UNCHECKED | 3 | 0 | 1 | 0.750 | 1.000 | 0.857 | mac_address×3, person_name×1, vehicle_identification_number×1 |
| `employer_name` | 3 | yes | UNCHECKED | 3 | 0 | 1 | 0.750 | 1.000 | 0.857 | person_name×3, us_ein×3 |
| `fax_number` | 3 | no | UNCHECKED | 3 | 0 | 1 | 0.750 | 1.000 | 0.857 | in_pan×2, in_vehicle_registration×1, in_gstin×1 |
| `full_face_photograph` | 3 | no | UNCHECKED | 3 | 0 | 1 | 0.750 | 1.000 | 0.857 | mac_address×2, in_pan×2, card_track_data×1 |
| `us_medicare_mbi` | 3 | no | accepted | 3 | 0 | 1 | 0.750 | 1.000 | 0.857 | — |
| `us_npi` | 3 | no | accepted | 3 | 0 | 1 | 0.750 | 1.000 | 0.857 | phone_number×3, us_license_plate×1 |
| `us_ssn` | 3 | no | accepted | 3 | 0 | 1 | 0.750 | 1.000 | 0.857 | fax_number×1, phone_number×1, medical_record_number×1 |
| `vehicle_identification_number` | 3 | no | accepted | 3 | 0 | 1 | 0.750 | 1.000 | 0.857 | reference_id×1 |
| `advertising_id` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_aadhaar_vid×1 |
| `age` | 3 | no | in context | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `biometric_identifier` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | mac_address×3, in_aadhaar_vid×1 |
| `card_service_code` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | payment_card_number×3 |
| `card_verification_code` | 3 | no | in context | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | us_license_plate×1, payment_card_number×1 |
| `disability_status` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×3, mac_address×1, in_abha_number×1 |
| `education_details` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_gstin×3, in_pan×2, in_abha_address×1 |
| `email_address` | 3 | yes | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×11, in_upi_id×3, url×3 |
| `employee_id` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×2, in_gstin×2, us_ein×1 |
| `gender` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_gstin×3, in_pan×2, person_name×1 |
| `genetic_information` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_gstin×3, mac_address×2, in_pan×1 |
| `geo_subdivision` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×3, in_gstin×3, postal_address×1 |
| `geolocation` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_gstin×3, postal_address×2 |
| `health_service_date` | 3 | yes | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `immunization_record` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_abha_address×3, in_gstin×3, in_pan×2 |
| `in_caste_category` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×2, in_gstin×2 |
| `in_ckyc_number` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_abha_number×2, payment_card_number×1, in_aadhaar_vid×1 |
| `in_medical_registration` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_gstin×3, in_abha_address×2, us_ein×1 |
| `in_ration_card` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | payment_card_number×3, us_ndc×1, in_pan×1 |
| `in_voter_id` | 3 | no | accepted | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | health_plan_member_id×1, us_license_plate×1 |
| `ip_address` | 3 | yes | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | postal_address×13 |
| `job_title` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×2, in_gstin×2 |
| `marital_status` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×3, in_gstin×2, cardholder_name×1 |
| `medical_condition` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | icd_code×3, in_pan×1, in_gstin×1 |
| `medical_procedure` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×3, in_abha_number×3, in_abha_address×1 |
| `mental_health_info` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_abha_address×3, in_gstin×3, in_pan×2 |
| `nationality` | 3 | no | in context | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_gstin×1, cardholder_name×1, in_pan×1 |
| `political_affiliation` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×3, in_gstin×2 |
| `professional_license_number` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_driving_licence×3, in_gstin×3 |
| `religion` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×3, in_gstin×3, us_dea_number×2 |
| `salary_income` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×3, in_gstin×3, us_license_plate×2 |
| `sexual_orientation` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×3, us_ssn×1, mac_address×1 |
| `signature` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_pan×2, in_aadhaar×1, in_abha_address×1 |
| `us_alien_registration_number` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | us_license_plate×2 |
| `us_drivers_license` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_driving_licence×3 |
| `us_itin` | 3 | no | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `us_zip_code` | 3 | yes | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | in_abha_address×18, postal_address×18, in_vehicle_registration×3 |
| `username` | 3 | yes | UNCHECKED | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×3 |
