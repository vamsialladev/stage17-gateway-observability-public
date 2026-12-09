# Security

This repository holds a load test that runs a gateway with **mock** model providers. It needs no API key and holds
no secrets: tenant keys are generated for each run and never written down.

- Secrets are never committed (`.env` is git-ignored); gitleaks scans the full history in CI.
- The workflows have read-only permissions and run only on pull requests or by hand.
- The documents under `corpus/raw` are synthetic hotel documents of a fictional hotel group.

To report a problem, open an issue without any sensitive details, or use the email address on the owner's GitHub
profile.
