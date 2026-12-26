# Prembly sandbox compatibility probe

This is a provider-discovery step only. It does not switch the production onboarding adapter or grant identity eligibility. The current hosted Dojah flow remains unchanged until a separately reviewed Prembly adapter, real sandbox contract evidence, migration tests and rollout decision are completed.

This command checks sample response fields only. It cannot verify a customer, create a wallet, or change the app's current Dojah settings. It needs no database, SMTP, Dojah or HePaid credentials.

## Windows PowerShell

From the project root with the existing virtual environment, install dependencies if needed.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-sandbox.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_prembly_probe.py
```

In the [Prembly dashboard](https://app.prembly.com/), select Sandbox and copy the secret key beginning with test_sk_. Add PREMBLY_SANDBOX_SECRET_KEY to the private .env in the project root. Leave existing keys untouched. Never commit .env or share the key.

```powershell
.\.venv\Scripts\python.exe -m paysplit.prembly_probe
```

This explicitly sends up to three requests to Prembly using documented example numbers and a generated blank PNG. No personal photos or account data are read. Prembly may retain request history and trigger configured sandbox webhooks. Use an isolated sandbox. No request follows redirects.

## Reading the result

Exit code zero means both identity samples contain the expected example ID, name fields and positive face result, and the liveness response contains a score in range. A score alone says nothing about a person's liveness. Never use probe results for eligibility.

- PREMBLY_SANDBOX_SECRET_KEY_REQUIRED means the local key is missing or malformed.
- SANDBOX_OR_BILLING_UNCONFIRMED stops further requests. Check the environment and billing in the provider dashboard.
- REQUEST_OR_RESPONSE_ERROR or INVALID_RESPONSE means the HTTP exchange or response could not be processed. Check connectivity and dashboard logs privately.
- REQUEST_REJECTED can indicate the blank PNG failed validation. Do not substitute a personal photo.
- Missing or different sample fields indicate a contract mismatch. Review the provider's sample format before connecting onboarding. Do not weaken name or identifier checks.

Only share the printed status codes. The provider returns fixed samples, so matching fields do not establish a real identity. A separate adapter and end-to-end tests are still required.

[Sandbox behavior](https://docs.prembly.com/developers/sandbox) · [Biometric channels](https://docs.prembly.com/guides/products/biometrics/channels)

