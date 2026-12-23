"""
The gold corpus for scripts/benchmark_entities.py — tier 1.

Written by hand, from each identifier's published format, NOT by running a
detection pattern backwards. That independence is the whole point: a value
derived from the regex under test proves almost nothing about that regex,
whereas a value written from the spec is a real question.

Every checksummed value here satisfies the real algorithm — Luhn for cards,
Verhoeff for Aadhaar, mod-97 for IBAN, the NPI and ABA checks — because a
detector that rejects a valid checksum and a detector that accepts an invalid
one are different bugs and the corpus has to be able to tell them apart.

All values are fictional. Where a widely published example exists for a
format (the AWS documentation key, the GB82 WEST IBAN, the 4111 test card)
it is used deliberately: those strings are the canonical "this is not real"
values for their formats, and any tool that handles them wrongly handles the
real thing wrongly too.
"""
from __future__ import annotations

GOLD: dict[str, list[str]] = {
    # ── Identity, checksummed ────────────────────────────────────────────
    # Aadhaar never begins with 0 or 1; all three satisfy Verhoeff.
    "aadhaar_number": ["621874998311", "2518 6497 5797", "970907095845"],
    "pan": ["ABCPD1234E", "AAAPZ1234C", "BNZPM2501F"],
    "ssn": ["536-90-4588", "457-55-5462", "078-05-1120"],
    "saudi_national_id": ["1948219934", "1787789328"],
    "saudi_iqama_number": ["2786579751", "2518190935"],
    "national_provider_identifier_npi": ["NPI: 1234567893", "NPI 1932102084"],

    # ── Payment ──────────────────────────────────────────────────────────
    "payment_card": ["4111111111111111", "5425186091390990",
                     "4532590830166137", "378282246310005"],
    "iban": ["GB82WEST12345698765432", "DE89370400440532013000"],
    "saudi_iban": ["SA0380000000608010167519"],
    "bank_routing_code": ["ABA routing number 021000021",
                          "routing number 011401533"],
    "ifsc_code": ["HDFC0001234", "SBIN0011513"],
    "swift_bic_code": ["HDFCINBBXXX", "DEUTDEFF"],
    "upi_vpa": ["ravi.kulkarni@okhdfcbank", "s.hassan@ybl"],
    "gstin": ["27AAPFU0939F1ZV", "29AABCU9603R1ZM"],

    # ── Contact and person ───────────────────────────────────────────────
    "email": ["ravi.kulkarni@northwind.example", "s.hassan@contoso.example",
              "priya.nair@example.org"],
    "person_name": ["Ravindra Kulkarni", "Sarah Whitfield", "Omar Al-Harbi"],
    "phone_number": ["+91 98765 43210", "+1 415-555-0132"],
    "saudi_mobile_number": ["+966 512345678", "0512345678"],
    "fax_number": ["+1 415-555-0177"],

    # ── Technical ────────────────────────────────────────────────────────
    "ipv4_address": ["192.168.14.201", "10.44.3.9", "172.16.254.1"],
    "ipv6_address": ["2001:0db8:85a3:0000:0000:8a2e:0370:7334"],
    "mac_address": ["00:1B:44:11:3A:B7", "3C-22-FB-8E-11-04"],
    "imei": ["490154204323192", "356938035643809"],
    "url": ["https://intranet.example.com/reports/q4",
            "http://files.example.org/export.csv"],
    "domain_name": ["internal.example.com", "reports.contoso.example"],

    # ── Secrets ──────────────────────────────────────────────────────────
    # The AWS documentation's own example credentials.
    "aws_access_key_id": ["AKIAIOSFODNN7EXAMPLE", "ASIAY34FZKBOKMUTVV7A"],
    "aws_secret_access_key": ["wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"],
    "jwt_token": [
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIiwiaWF0IjoxNTE2MjM5MDIyfQ."
        "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
    ],
    "private_key_block": [
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIEowIBAAKCAQEAx3Hh7Qm2kLpVnTqYwUeJdMcR4sPzVbGfKtLwNxAoEiUvBhDm\n"
        "-----END RSA PRIVATE KEY-----",
    ],
    "database_connection_string": [
        "postgres://appuser:s3cr3tpw@db.internal.example:5432/billing",
        "mongodb://svc:Pa55word@cluster0.example.net:27017/orders",
    ],
    "account_password": ['password: "Hunter2!xQ9f"', "passwd=Tr0ub4dor&3"],
    "api_key_client_secret": ["api_key=EXAMPLEKEYc39HqLyjWDarjtT1zdp7dc",
                              "client_secret: 9f8c2b1a7d4e6f0b3c5a8e2d1f7b4c60"],
    "basic_authentication_header": ["Authorization: Basic YWRtaW46czNjcjN0cHc="],
    "authentication_token": ["Authorization: Bearer 7f3c9a1b5e2d8c4f6a0b9d3e1c7f5a28"],

    # ── Label-required shapes ────────────────────────────────────────────
    # These are not evidence on their own, so the carrier supplies the label
    # the entity itself declares. That is the behaviour being tested.
    "bank_account": ["50100294837162", "000123456789"],
    "cvv": ["482", "7391"],
    "otp_or_pin": ["448213", "9021"],

    # ── Dates, documents, people-data ────────────────────────────────────
    "date_of_birth": ["14/03/1987", "1987-03-14"],
    "passport_number": ["M8234567", "Z1947265"],
    "driving_licence_number": ["MH1220110012345", "DL0420110149646"],
    "uan": ["101234567890"],
    "voter_id": ["ABC1234567"],
    "employee_id": ["EMP-4821", "E0093412"],
    "medical_record_number": ["MRN-4472019", "MR0098231"],
    "health_insurance_member_id": ["HIM-882310045"],
    "isin": ["US0378331005", "INE002A01018"],
    "cusip": ["037833100"],
    "salary_ctc_amount": ["CTC 18,50,000 per annum"],
    "currency_amount": ["SAR 42,300.00", "INR 1,25,000"],
    "age": ["42", "67"],
    "address": ["221B Baker Street, London NW1 6XE",
                "14 Maple Road, Pune 411001"],
}
