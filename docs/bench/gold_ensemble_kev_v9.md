# Entity detection benchmark

Generated 2026-12-24 07:19 · `JG_MODE=local`

### Tier: gold

mode `local` · regex=True ner=True llm=False precision=True · 814s

- micro precision **0.628** · recall **0.732** · F1 **0.676**
- macro F1 **0.819** over 44 entities
- 42 false positive(s) in total, of which 15 in the negative documents

| Entity | n | independent | value | TP | FN | FP | P | R | F1 | confused with |
|---|--:|:--:|:--:|--:|--:|--:|--:|--:|--:|---|
| `aws_secret_access_key` | 1 | yes | by hand | 0 | 1 | 0 | — | 0.000 | — | — |
| `bank_identification_number_bin` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `blank_legal_form_or_template` | 0 | — | — | 0 | 0 | 9 | 0.000 | — | — | — |
| `cardholder_name` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `driving_licence_number` | 2 | yes | by hand | 0 | 2 | 0 | — | 0.000 | — | — |
| `health_insurance_member_id` | 1 | yes | by hand | 0 | 1 | 0 | — | 0.000 | — | — |
| `invoice_details` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `isin` | 2 | yes | by hand | 0 | 2 | 0 | — | 0.000 | — | — |
| `national_identity_number` | 0 | — | — | 0 | 0 | 3 | 0.000 | — | — | — |
| `order_id` | 0 | — | — | 0 | 0 | 2 | 0.000 | — | — | — |
| `saudi_national_id` | 2 | yes | by hand | 0 | 2 | 0 | — | 0.000 | — | — |
| `saudi_passport_number` | 0 | — | — | 0 | 0 | 1 | 0.000 | — | — | — |
| `uan` | 1 | yes | by hand | 0 | 1 | 0 | — | 0.000 | — | — |
| `voter_id` | 1 | yes | by hand | 0 | 1 | 0 | — | 0.000 | — | — |
| `xsrf_token` | 0 | — | — | 0 | 0 | 2 | 0.000 | — | — | — |
| `bank_account` | 2 | yes | by hand | 0 | 2 | 1 | 0.000 | 0.000 | 0.000 | — |
| `iban` | 2 | yes | by hand | 0 | 2 | 1 | 0.000 | 0.000 | 0.000 | — |
| `payment_card` | 4 | yes | by hand | 1 | 3 | 0 | 1.000 | 0.250 | 0.400 | bank_account×1 |
| `domain_name` | 2 | yes | by hand | 2 | 0 | 5 | 0.286 | 1.000 | 0.444 | url×1 |
| `passport_number` | 2 | yes | by hand | 1 | 1 | 1 | 0.500 | 0.500 | 0.500 | — |
| `phone_number` | 2 | yes | by hand | 2 | 0 | 4 | 0.333 | 1.000 | 0.500 | — |
| `url` | 2 | yes | by hand | 2 | 0 | 4 | 0.333 | 1.000 | 0.500 | domain_name×2 |
| `api_key_client_secret` | 2 | yes | by hand | 1 | 1 | 0 | 1.000 | 0.500 | 0.667 | — |
| `aws_access_key_id` | 2 | yes | by hand | 1 | 1 | 0 | 1.000 | 0.500 | 0.667 | — |
| `medical_record_number` | 2 | yes | by hand | 1 | 1 | 0 | 1.000 | 0.500 | 0.667 | national_identity_number×1, passport_number×1, saudi_passport_number×1 |
| `national_provider_identifier_npi` | 2 | yes | by hand | 1 | 1 | 0 | 1.000 | 0.500 | 0.667 | — |
| `otp_or_pin` | 2 | yes | by hand | 1 | 1 | 0 | 1.000 | 0.500 | 0.667 | — |
| `saudi_iban` | 1 | yes | by hand | 1 | 0 | 1 | 0.500 | 1.000 | 0.667 | iban×1 |
| `saudi_iqama_number` | 2 | yes | by hand | 1 | 1 | 0 | 1.000 | 0.500 | 0.667 | phone_number×1, saudi_iban×1, national_identity_number×1 |
| `saudi_mobile_number` | 2 | yes | by hand | 1 | 1 | 0 | 1.000 | 0.500 | 0.667 | phone_number×1 |
| `person_name` | 3 | yes | by hand | 3 | 0 | 2 | 0.600 | 1.000 | 0.750 | cardholder_name×3 |
| `bank_routing_code` | 2 | yes | by hand | 2 | 0 | 1 | 0.667 | 1.000 | 0.800 | — |
| `email` | 3 | yes | by hand | 2 | 1 | 0 | 1.000 | 0.667 | 0.800 | domain_name×1, url×1 |
| `aadhaar_number` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `account_password` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `address` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `age` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `authentication_token` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `basic_authentication_header` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `currency_amount` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `cusip` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `cvv` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `database_connection_string` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | domain_name×2, url×2 |
| `date_of_birth` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `employee_id` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `fax_number` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1 |
| `gstin` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `ifsc_code` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | bank_routing_code×1, bank_identification_number_bin×1 |
| `imei` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `ipv4_address` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `ipv6_address` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `jwt_token` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `mac_address` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `pan` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `private_key_block` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | xsrf_token×1 |
| `salary_ctc_amount` | 1 | yes | by hand | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `ssn` | 3 | yes | by hand | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | phone_number×1, national_identity_number×1 |
| `swift_bic_code` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
| `upi_vpa` | 2 | yes | by hand | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | — |
