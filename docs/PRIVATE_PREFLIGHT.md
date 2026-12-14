# Private service activation diagnostics

This guide uses operator-controlled credentials only. No secrets are needed for code review, unit tests or Chromium tests. The preflight command never prints a configured value, provider payload, email address or exception detail. It does not create accounts, initiate KYC, resolve bank accounts, send mail, accept a webhook, migrate a database or transfer money.

## Prepare your local environment (Windows PowerShell)

From the PaySplit repository root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-sandbox.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
git check-ignore -- .env
git ls-files -- .env
code .env
```

The first Git check must print .env; the second should print nothing. If .env is already tracked, do not commit or push it. Resolve the exposure privately and rotate any credentials previously exposed. Fill the file in VS Code yourself. Never run commands that print the entire .env or share its contents.

Set PAYSPLIT_AUTH_MODE=smtp and PAYSPLIT_WALLET_SANDBOX=1. Fill each service group only as it becomes available. For hosted use, configure PAYSPLIT_ALLOWED_EMAILS and the separate hosted acknowledgment as described in SANDBOX_DEPLOYMENT.md. Environment values already set in your terminal take precedence over .env; use a clean terminal if that is unintended. Preflight reads the file without variable interpolation.

## Step 1: offline configuration check

```powershell
.\.venv\Scripts\python.exe -m paysplit.preflight --env-file .env
```

Missing groups identify variable names only. FORMAT_OK_NOT_CONNECTED means basic local format validation, not authenticated or available. A nonzero exit code indicates an incomplete or rejected configuration. Other configured groups are still reported when one group is missing. No network connections are attempted.

## Step 2: database

Use a dedicated direct PostgreSQL connection with sslmode=verify-full and an appropriate trusted CA. The probe is deliberately stricter than the local fixture mode.

```powershell
.\.venv\Scripts\python.exe -m paysplit.preflight --env-file .env --database
```

CONNECTED_SCHEMA_INCOMPLETE means a connection was made but one of the checked schema tables was absent. It is not an instruction to use an existing production database. Once all service settings are configured, run the reviewed sandbox migration command against the dedicated sandbox only, then repeat the check. CONNECTED_SCHEMA_PRESENT checks a small list of required tables and the base schema version, not all schema constraints or data integrity. The probe uses a read-only transaction.

## Step 3: SMTP

```powershell
.\.venv\Scripts\python.exe -m paysplit.preflight --env-file .env --smtp-auth
```

AUTHENTICATED_NO_MAIL_SENT confirms TLS SMTP login, not verified sender status or inbox delivery. The operator must separately authorize a test message through the application. On Render free, use a relay with documented TLS support on port 2525; the local probe does not test Render's network.

## Step 4: HePaid

Only after confirming GET /product is free for your test product:

```powershell
.\.venv\Scripts\python.exe -m paysplit.preflight --env-file .env --hepaid-read
```

READ_ACCEPTED_SCOPE_NOT_VERIFIED confirms the documented sandbox read returned a successful envelope. The supplied API reference does not specify the product response contract, so the probe does not assert the configured product/organization match. Compare those privately in the console. AUTH_REJECTED or PROBE_FAILED is a reason to check configuration; do not blindly retry. No balance, transfer, identity, bank-name or other operation is called.

## Step 5: Dojah and webhook

These groups intentionally have no remote probe. FORMAT_OK_NOT_CONNECTED validates local input format only. A real hosted sandbox verification requires an authorized synthetic identity and a published widget. Webhook signing requires a genuine signed provider ping after HTTPS deployment. Neither should be inferred from a local format check.

## Sharing diagnostics

Share only the resulting JSON status report, if you choose. Do not share raw service exceptions, shell environment listings, .env, dashboard credential screens or screenshots containing keys, tokens, personal information or connection strings. Preflight is not an automatic release certification. Actual sandbox behavior, fee ceilings, provider scope and Figma fidelity remain open.
