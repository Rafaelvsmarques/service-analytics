# Security

Offline educational CLI. Do not use real customer names, personal data, access tokens, private legal documents or production incident text in public examples. Obtain authorization and follow data classification/retention policies before any real ticket analysis.

CSV import validates fields, input shape, unique IDs, priority domain, limits and timestamps. The tool reads user-supplied paths locally, accesses no network, issues no commands from CSV content and exports only aggregates. Trend CSV output contains generated dates, numeric counts and booleans rather than arbitrary user-controlled strings, reducing spreadsheet formula-injection risk. JSON output includes queue names, which can be sensitive; sanitize these on input. Output path equality with input is blocked; distinct existing output files may be overwritten.

Limits: input files are assumed trusted, not hardened against all malicious files, no authentication, encryption, access control, privacy audit, digital signatures, sanitization of names beyond control characters or retention mechanism. Local file permissions and correct output selection remain user responsibilities.

Report vulnerabilities privately to the repository owner; never include real tickets or secrets in public issues.
