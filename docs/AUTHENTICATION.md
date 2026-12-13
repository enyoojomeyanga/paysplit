# PaySplit authentication and SMTP

This candidate implements real password and session authentication (not an external identity-provider mock). It does not grant KYC approval, provision salary accounts or contact a payment provider. Existing fixture APIs remain separately available for automated local tests; credential mode refuses fixture tokens and synthetic webhooks.

## Setup (sandbox)
Install requirements-dev.txt, requirements-postgres.txt and requirements-auth.txt. Set DATABASE_URL and SMTP settings privately through your shell or hosting environment. .env.example documents names only; no dotenv loader is enabled. Require certificate-verified database TLS in hosted environments (sslmode=verify-full with appropriate CA), and HTTPS for the API. Configure your mail provider's authorized sender and either implicit TLS (usually 465) or STARTTLS (usually 587). Do not paste secrets in chat or commit them.

Run:
```sh
python -m paysplit.postgres migrate
python -m paysplit.auth_cli  # only if provisioning a trusted administrator
python -m uvicorn paysplit.api:app_from_env --factory --host 127.0.0.1 --port 8000 --no-proxy-headers
```
Set PAYSPLIT_AUTH_MODE=smtp and omit all fixture settings. Open /docs for the local API. Admin provisioning prompts for a password without echoing it, and sends an email verification code. No public admin signup is offered.

## Lifecycle
POST /v1/auth/register takes first_name, last_name, email, password, confirm_password. Registration creates an ineligible financial identity and empty salary/reservation accounts atomically. Email confirmation is a separate step: POST /v1/auth/verify-email with token from the email. /v1/auth/resend-verification replaces unused tokens. /v1/auth/login issues a short-lived opaque bearer token after password and email checks. /v1/auth/me resolves the session; /v1/auth/logout revokes it. /v1/auth/forgot-password and /v1/auth/reset-password use separate, single-use recovery codes. Reset revokes all sessions. Customer and admin routes enforce their roles at the backend.

## Decision log
- Argon2id, 19 MiB memory, 2 iterations, parallelism 1: OWASP minimum parameters; benchmark under target host load. A per-process semaphore limits concurrent hashes. Passwords use 15–128 characters without forced composition rules.
- Random 32-byte codes and session tokens, stored as SHA-256 digests: secrets have high entropy and are not stored in plaintext. Verification expiry 30 min, reset expiry 15 min, session expiry 8 h; server-side revocation.
- Fixed 15-minute persistent limits: 5 attempts per account and 30 per socket peer per action. These are initial limits, not complete abuse prevention. Configure trusted reverse proxies explicitly; add distributed abuse monitoring, cleanup and stronger global controls before public use.
- SMTP SSL or mandatory STARTTLS with certificate verification. Messages sent after committing identity/challenge state. Failures are logged without PII or secrets; users may request another code. Transport tests use a mocked SMTP client, not real email delivery. Auth responses for registration/recovery are generic but synchronous delivery may create timing side channels; asynchronous delivery and stronger enumeration protection remain outstanding.
- Bearer tokens should stay in memory in the eventual browser client; secure browser session design and HTTPS deployment are still pending. No long-lived credentials in browser storage.
- Self-managed authentication chosen to use the available SMTP service without additional paid infrastructure. No external auth provider has been selected or provisioned. MFA, profile editing, country/phone onboarding, financial KYC, breached-password checks, security-event notification expansion, durable email jobs and formal security review remain outstanding.
- No application access is granted solely by confirming email: financial actions remain gated by eligibility. No automatic admin promotion.

References: https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html and https://cheatsheetseries.owasp.org/cheatsheets/Forgot_Password_Cheat_Sheet.html and https://docs.python.org/3/library/smtplib.html
