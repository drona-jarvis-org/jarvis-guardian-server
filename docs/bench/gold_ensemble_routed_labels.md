# Entity detection benchmark

Generated 2026-12-24 07:47 · `JG_MODE=local`

### Tier: gold

mode `local` · regex=True ner=True llm=False precision=False · 526s

- micro precision **0.303** · recall **0.979** · F1 **0.462**
- macro F1 **0.786** over 51 entities
- 219 false positive(s) in total, of which 31 in the negative documents

| Entity | n | independent | value | TP | FN | FP | P | R | F1 | confused with |
|---|--:|:--:|:--:|--:|--:|--:|--:|--:|--:|---|
| `account_id` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `bank_identification_number_bin` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `blank_legal_form_or_template` | 0 | — | — | 0 | 0 | 15 | 0.000 | — | — | — |
| `cardholder_name` | 0 | — | — | 0 | 0 | 18 | 0.000 | — | — | — |
| `ckyc_number` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `corporate_bank_name` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `device_metrics` | 0 | — | — | 0 | 0 | 10 | 0.000 | — | — | — |
| `fda_approved_prescription_drug_name` | 0 | — | — | 0 | 0 | 8 | 0.000 | — | — | — |
| `finance_regulatory_document` | 0 | — | — | 0 | 0 | 5 | 0.000 | — | — | — |
| `invoice_details` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `medical_context` | 0 | — | — | 0 | 0 | 2 | 0.000 | — | — | — |
| `national_identity_number` | 0 | — | — | 0 | 0 | 6 | 0.000 | — | — | — |
| `nationality` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `nominee_beneficiary_details` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `order_id` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `saudi_passport_number` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `toll_free_phone_number` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `user_agent` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `health_insurance_member_id` | 1 | yes | by hand | 0 | 1 | 1 | 0.000 | 0.000 | 0.000 | saudi_national_id×1, employee_id×1, cardholder_name×1 |
| `person_name` | 3 | yes | by hand | 3 | 0 | 62 | 0.046 | 1.000 | 0.088 | employee_id×3, nationality×1, user_agent×1 |
| `phone_number` | 2 | yes | by hand | 2 | 0 | 14 | 0.125 | 1.000 | 0.222 | otp_or_pin×3, toll_free_phone_number×1 |
| `ipv6_address` | 1 | yes | by hand | 1 | 0 | 6 | 0.143 | 1.000 | 0.250 | — |
| `bank_account` | 2 | yes | by hand | 2 | 0 | 10 | 0.167 | 1.000 | 0.286 | account_id×2, ckyc_number×1, iban×1 |
| `salary_ctc_amount` | 1 | yes | by hand | 1 | 0 | 4 | 0.200 | 1.000 | 0.333 | currency_amount×1, employee_id×1 |
| `url` | 2 | yes | by hand | 2 | 0 | 6 | 0.250 | 1.000 | 0.400 | domain_name×2 |
| `domain_name` | 2 | yes | by hand | 2 | 0 | 5 | 0.286 | 1.000 | 0.444 | url×2 |
| `employee_id` | 2 | yes | by hand | 2 | 0 | 5 | 0.286 | 1.000 | 0.444 | person_name×2, national_identity_number×1, passport_number×1 |
| `passport_number` | 2 | yes | by hand | 2 | 0 | 5 | 0.286 | 1.000 | 0.444 | national_identity_number×2, saudi_passport_number×2, person_name×2 |
| `otp_or_pin` | 2 | yes | by hand | 2 | 0 | 4 | 0.333 | 1.000 | 0.500 | person_name×2, address×1, phone_number×1 |
| `iban` | 2 | yes | by hand | 2 | 0 | 3 | 0.400 | 1.000 | 0.571 | cardholder_name×2 |
| `saudi_national_id` | 2 | yes | by hand | 2 | 0 | 3 | 0.400 | 1.000 | 0.571 | phone_number×2, national_identity_number×2, person_name×2 |
| `account_password` | 2 | yes | by hand | 2 | 0 | 2 | 0.500 | 1.000 | 0.667 | person_name×5, passport_number×1, otp_or_pin×1 |
| `jwt_token` | 1 | yes | by hand | 1 | 0 | 1 | 0.500 | 1.000 | 0.667 | — |
| `medical_record_number` | 2 | yes | by hand | 1 | 1 | 0 | 1.000 | 0.500 | 0.667 | medical_context×2, fda_approved_prescription_drug_name×2, national_identity_number×1 |
| `saudi_iban` | 1 | yes | by hand | 1 | 0 | 1 | 0.500 | 1.000 | 0.667 | iban×1, person_name×1, fda_approved_prescription_drug_name×1 |
| `payment_card` | 4 | yes | by hand | 4 | 0 | 3 | 0.571 | 1.000 | 0.727 | bank_account×4, person_name×3, salary_ctc_amount×2 |
| `email` | 3 | yes | by hand | 3 | 0 | 2 | 0.600 | 1.000 | 0.750 | person_name×14, url×2, domain_name×1 |
| `address` | 2 | yes | by hand | 2 | 0 | 1 | 0.667 | 1.000 | 0.800 | — |
| `api_key_client_secret` | 2 | yes | by hand | 2 | 0 | 1 | 0.667 | 1.000 | 0.800 | — |
| `currency_amount` | 2 | yes | by hand | 2 | 0 | 1 | 0.667 | 1.000 | 0.800 | salary_ctc_amount×2 |
| `aadhaar_number` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | bank_account×3, person_name×2 |
| `age` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×2 |
| `authentication_token` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `aws_access_key_id` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×2 |
| `aws_secret_access_key` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `bank_routing_code` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | finance_regulatory_document×4, phone_number×2, passport_number×1 |
| `basic_authentication_header` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×1 |
| `cusip` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | passport_number×1, phone_number×1, person_name×1 |
| `cvv` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | jwt_token×1, person_name×1 |
| `database_connection_string` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | email×2, domain_name×2, url×2 |
| `date_of_birth` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `driving_licence_number` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×2, cardholder_name×1 |
| `fax_number` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1 |
| `gstin` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | fda_approved_prescription_drug_name×2, person_name×1 |
| `ifsc_code` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×2, cardholder_name×2, bank_identification_number_bin×1 |
| `imei` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | device_metrics×2, payment_card×1 |
| `ipv4_address` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | ipv6_address×6 |
| `isin` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×2, fda_approved_prescription_drug_name×1 |
| `mac_address` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | device_metrics×8 |
| `national_provider_identifier_npi` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2, person_name×1 |
| `pan` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×1, fda_approved_prescription_drug_name×1 |
| `private_key_block` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×1 |
| `saudi_iqama_number` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2, person_name×2, iban×1 |
| `saudi_mobile_number` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2, health_insurance_member_id×1 |
| `ssn` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×3, phone_number×1 |
| `swift_bic_code` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×2, cardholder_name×2 |
| `uan` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | bank_account×1, finance_regulatory_document×1 |
| `upi_vpa` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | cardholder_name×7 |
| `voter_id` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | person_name×1 |
