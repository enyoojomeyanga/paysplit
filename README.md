# PaySplit — salary allocation sandbox candidate

PaySplit manages confirmed salary credits, internal savings goals and authorized beneficiary allocations. The approved design uses one segregated HePaid provider wallet per customer, with internal double-entry subledgers. Python/FastAPI serves a same-origin responsive HTML/CSS/JavaScript interface; PostgreSQL stores credential-mode state.

**Not production ready.** External KYC, salary funding, SMTP and transfers have not been demonstrated end-to-end. No real money, live provider keys, or direct synthetic credit injection is permitted in the credential-mode deployment. External outbound dispatch is currently blocked by the unverified fee ceiling.

## Quick local UI preview (synthetic only)

Install Python 3.13 and the development dependencies, then run `python -m paysplit.local_preview`. This opens a disposable loopback demo without external service credentials. Do not deploy the launcher or enter real identity data. See [Figma interface notes](docs/FIGMA_INTERFACE.md).

## Start privately

Install Python 3.13 and use a dedicated disposable PostgreSQL database. On Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-sandbox.txt
Copy-Item .env.example .env
```

Populate .env locally using authorized sandbox credentials. Never paste keys into GitHub, chat, screenshots or browser code. Use the environment names in .env.example. Obtain a published Dojah sandbox widget, HePaid test secret/product/organization and webhook signing secret, and TLS SMTP settings.

```powershell
.\.venv\Scripts\python.exe -m paysplit.sandbox check --env-file .env
.\.venv\Scripts\python.exe -m paysplit.sandbox migrate --env-file .env
.\.venv\Scripts\python.exe -m paysplit.sandbox admin --env-file .env
.\.venv\Scripts\python.exe -m paysplit.sandbox serve --env-file .env
```

The configuration check verifies presence and basic formats only, not connectivity. Migration initializes the dedicated schema. Administrator creation is interactive and may send an actual verification email to the supplied address. Serve binds loopback at http://127.0.0.1:8000; use a separate terminal. OpenAPI available at /docs. Do not expose publicly before security review.

Bounded worker pass, after configuring and validating the sandbox:

```powershell
.\.venv\Scripts\python.exe -m paysplit.sandbox tasks --env-file .env --limit 20
```

Processes signed inbox events using real test verification, schedules consented rules and prepares blocked outbound records. Does not initiate external transfers. Add --send-notices only to authorize actual SMTP sending. No scheduler is deployed. For hosted HTTPS use the platform's secret environment settings and uvicorn paysplit.api:app_from_env --factory --host 0.0.0.0 --port PORT with the provider-assigned numeric port. This is a startup instruction, not a claim of deployment.

## Validation and documentation

- [Private service preflight and credential handling](docs/PRIVATE_PREFLIGHT.md)
- [Free-tier deployment and activation runbook](docs/SANDBOX_DEPLOYMENT.md)
- [Requirements and release gates](docs/RELEASE_READINESS.md)
- [Payment architecture](docs/HEPAID_LEDGER.md)
- [Outbound restrictions](docs/HEPAID_OUTBOUND.md)
- [KYC onboarding](docs/KYC_ONBOARDING.md)
- [Dojah assessment runbook](docs/DOJAH_ASSESSMENT_RUNBOOK.md)
- [Frontend](docs/WEB_INTERFACE.md)
- [Reporting](docs/WALLET_REPORTING.md)
- [Notifications and guided pay-ins](docs/NOTIFICATIONS_OPERATIONS.md)

Run `python -m pip install -r requirements-dev.txt -r requirements-auth.txt -r requirements-postgres.txt`, then `python -m pytest -q` and `node --check web/app.js`. PostgreSQL integration requires PAY_SPLIT_TEST_DATABASE_URL pointing at a disposable test database; tests create and remove dedicated test schemas. All financial amounts use integer kobo. The old SQLite synthetic demo remains a separate local-only path; never treat it as actual provider evidence. See existing build documents for prior milestones.

### HePaid API reconciliation (sandbox)

Use [the API reconciliation runbook](docs/API_RECONCILIATION.md) to run without an incoming HePaid webhook signing secret. The real provider-funded flow remains an acceptance gate; test fixtures do not establish provider readiness.
