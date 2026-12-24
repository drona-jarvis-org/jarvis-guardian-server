# Entity detection benchmark

Generated 2026-12-24 05:59 · `JG_MODE=local`

### Tier: gold

mode `local` · regex=True ner=True llm=False precision=False · 2s

- micro precision **0.667** · recall **0.948** · F1 **0.783**
- macro F1 **0.882** over 50 entities
- 46 false positive(s) in total, of which 4 in the negative documents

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
