# Browser integration and security validation

CI adds Chromium via pytest-playwright, with a loopback FastAPI server and disposable SQLite databases. Browser checks exercise actual signup and email-code verification using in-memory mail, Nigeria profile and hosted verification link without visiting the provider, wallet creation, blocked pre-KYC active rule and permitted draft, dashboard overflow checks at 320/375/768/1440 widths, memory-only session state, role-separated admin profile and sign-out, and manual allocation of a signed synthetic credit independently verified by a mock. No external KYC, payment or email requests. Test-only eligibility in the funded fixture is not provider approval.

Run locally:
```sh
python -m pip install -r requirements-dev.txt -r requirements-auth.txt "pytest-playwright>=0.7,<1"
python -m playwright install chromium
python -m pytest -q browser_checks/journey.py --browser chromium
```
The normal test suite is unchanged; explicit browser CI runs separately. Actual browser checks are pending until the workflow completes.

Security changes: limit credential-mode v1 mutation bodies to 64 KiB before JSON parsing, including streamed input; existing webhook raw-body limits remain in place. Oversized requests return sanitized 413. No-store remains enforced. Loading/error states and stale unauthorized response handling improved; signed-out layout and narrow-screen constraints adjusted. Health now identifies wallet sandbox mode. Existing security headers, server authorization, hashed sessions and independent financial verification retained.

Remaining: real provider and SMTP setup, trusted beneficiary resolution and fee ceiling, actual sandbox pay-in, browser download and full accessibility testing, Figma comparison, edge request/time/rate limits, PII retention, deployment and acceptance sign-off. No release-readiness claim until actual CI and external gates pass.
