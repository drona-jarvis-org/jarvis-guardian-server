# Entity detection benchmark

Generated 2026-12-24 06:19 · `JG_MODE=local`

### Tier: gold

mode `local` · regex=True ner=True llm=False precision=False · 764s

- micro precision **0.437** · recall **1.000** · F1 **0.608**
- macro F1 **0.835** over 51 entities
- 125 false positive(s) in total, of which 24 in the negative documents

| Entity | n | independent | value | TP | FN | FP | P | R | F1 | confused with |
|---|--:|:--:|:--:|--:|--:|--:|--:|--:|--:|---|
| `account_id` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `bank_identification_number_bin` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `blank_legal_form_or_template` | 0 | — | — | 0 | 0 | 9 | 0.000 | — | — | — |
| `cardholder_name` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `ckyc_number` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `invoice_details` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `national_identity_number` | 0 | — | — | 0 | 0 | 18 | 0.000 | — | — | — |
| `order_id` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `saudi_passport_number` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `xsrf_token` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `ipv6_address` | 1 | yes | by hand | 1 | 0 | 11 | 0.083 | 1.000 | 0.154 | — |
| `saudi_iban` | 1 | yes | by hand | 1 | 0 | 8 | 0.111 | 1.000 | 0.200 | iban×1 |
| `phone_number` | 2 | yes | by hand | 2 | 0 | 15 | 0.118 | 1.000 | 0.211 | otp_or_pin×3 |
| `url` | 2 | yes | by hand | 2 | 0 | 6 | 0.250 | 1.000 | 0.400 | domain_name×2 |
| `domain_name` | 2 | yes | by hand | 2 | 0 | 5 | 0.286 | 1.000 | 0.444 | url×2 |
| `passport_number` | 2 | yes | by hand | 2 | 0 | 5 | 0.286 | 1.000 | 0.444 | national_identity_number×2, saudi_passport_number×2 |
| `bank_account` | 2 | yes | by hand | 2 | 0 | 4 | 0.333 | 1.000 | 0.500 | saudi_iban×2, account_id×2, ckyc_number×1 |
| `otp_or_pin` | 2 | yes | by hand | 2 | 0 | 4 | 0.333 | 1.000 | 0.500 | address×1, phone_number×1 |
| `saudi_national_id` | 2 | yes | by hand | 2 | 0 | 4 | 0.333 | 1.000 | 0.500 | phone_number×2, national_identity_number×2 |
| `iban` | 2 | yes | by hand | 2 | 0 | 3 | 0.400 | 1.000 | 0.571 | saudi_iban×2 |
| `api_key_client_secret` | 2 | yes | by hand | 2 | 0 | 2 | 0.500 | 1.000 | 0.667 | — |
| `health_insurance_member_id` | 1 | yes | by hand | 1 | 0 | 1 | 0.500 | 1.000 | 0.667 | saudi_national_id×1, employee_id×1, national_identity_number×1 |
| `person_name` | 3 | yes | by hand | 3 | 0 | 3 | 0.500 | 1.000 | 0.667 | cardholder_name×3 |
| `payment_card` | 4 | yes | by hand | 4 | 0 | 3 | 0.571 | 1.000 | 0.727 | saudi_iban×2, bank_account×2, national_identity_number×2 |
| `email` | 3 | yes | by hand | 3 | 0 | 2 | 0.600 | 1.000 | 0.750 | url×2, domain_name×1, phone_number×1 |
| `account_password` | 2 | yes | by hand | 2 | 0 | 1 | 0.667 | 1.000 | 0.800 | xsrf_token×1, passport_number×1, otp_or_pin×1 |
| `address` | 2 | yes | by hand | 2 | 0 | 1 | 0.667 | 1.000 | 0.800 | — |
| `bank_routing_code` | 2 | yes | by hand | 2 | 0 | 1 | 0.667 | 1.000 | 0.800 | phone_number×2, national_identity_number×1, passport_number×1 |
| `employee_id` | 2 | yes | by hand | 2 | 0 | 1 | 0.667 | 1.000 | 0.800 | national_identity_number×1, passport_number×1 |
| `aadhaar_number` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `age` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `authentication_token` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `aws_access_key_id` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `aws_secret_access_key` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `basic_authentication_header` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `currency_amount` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `cusip` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1, passport_number×1 |
| `cvv` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `database_connection_string` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | email×2, domain_name×2, url×2 |
| `date_of_birth` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `driving_licence_number` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | saudi_national_id×1, national_identity_number×1 |
| `fax_number` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1 |
| `gstin` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `ifsc_code` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | bank_routing_code×1, bank_identification_number_bin×1 |
| `imei` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | payment_card×1, national_identity_number×1 |
| `ipv4_address` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | ipv6_address×11 |
| `isin` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | iban×2 |
| `jwt_token` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `mac_address` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `medical_record_number` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | national_identity_number×2, passport_number×1, saudi_passport_number×1 |
| `national_provider_identifier_npi` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2 |
| `pan` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `private_key_block` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | xsrf_token×1 |
| `salary_ctc_amount` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `saudi_iqama_number` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2, saudi_iban×2, national_identity_number×2 |
| `saudi_mobile_number` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×2, health_insurance_member_id×1 |
| `ssn` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1, national_identity_number×1 |
| `swift_bic_code` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `uan` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | bank_account×1 |
| `upi_vpa` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `voter_id` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | national_identity_number×1 |
