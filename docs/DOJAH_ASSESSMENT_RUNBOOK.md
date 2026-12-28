# Dojah assessment runbook

**Scope:** PaySplit's current assessment/demo submission. Dojah is the sole active KYC provider. Prembly is deferred. Smile ID is a contingency only if the Dojah sandbox cannot support the required test journey.

This is a test demonstration, not a production identity-verification service. Use only provider-authorized synthetic test identities and fixtures. Never use a real person's BVN/NIN, selfie or identity document. Never describe a sandbox pass as real identity verification.

## Provider path and order

1. **Hosted Dojah EasyOnboard (default).** This is the intended path for the demo. The customer saves a Nigerian phone profile, chooses one supported identity method, completes Dojah's hosted sandbox flow, then returns to PaySplit and refreshes the saved verification.
2. **Direct Dojah sandbox (optional contingency).** Use only if the hosted sandbox returns unusable/mismatched synthetic identity evidence and Dojah has supplied an authorized synthetic biometric fixture. It is deliberately disabled by default. It calls the sandbox face-match and liveness endpoints and accepts only documented test identifiers. Follow [Direct Dojah API sandbox verification](DIRECT_KYC_SANDBOX.md). Do not substitute a real selfie or create a fake liveness image.
3. **Smile ID (not active).** Consider only after recording a reproducible Dojah blocker: sandbox credentials rejected, widget cannot be published/configured, no authorized test identity/fixture is available, or the provider's actual response contract cannot satisfy the required test flow. Recheck Smile ID's current sandbox onboarding, business verification, wallet/funding and test-data requirements before implementing it. Do not add a second provider pre-emptively.
4. **Prembly (deferred).** No Prembly adapter, credentials or UI should be part of this submission.

## Local setup

Use the existing private sandbox setup in the repository README. Keep credentials in the local `.env` file only. Required Dojah settings:

- `DOJAH_SANDBOX_APP_ID`
- `DOJAH_SANDBOX_SECRET_KEY`
- `DOJAH_SANDBOX_WIDGET_ID`

The widget ID must refer to a published Dojah sandbox EasyOnboard flow. Confirm in the Dojah dashboard that the flow is in sandbox mode and that the required identity, liveness, face-match and user-data checks are enabled.

Run the sanitized preflight:

```powershell
.\.venv\Scripts\python.exe -m paysplit.preflight --env-file .env
```

The preflight validates configuration format; it does not prove Dojah connectivity or a successful verification. Do not paste credentials or raw provider responses into chat, GitHub issues, screenshots or the demo video.

## Hosted demo sequence

1. Start PaySplit using the sandbox commands in the README.
2. Sign in as the existing verified-email synthetic test customer.
3. Open **Onboarding** and save the Nigeria phone profile.
4. Choose BVN or NIN, start verification and open the hosted Dojah verification link.
5. Complete the provider's documented synthetic sandbox journey. Ensure the test identity's first and last names match the synthetic PaySplit customer record exactly. Do not alter PaySplit's customer name to force a match.
6. Return to PaySplit and select **Refresh verification**.
7. Show the resulting state. Only a complete, reference-bound record with the selected ID type, successful government check, successful selfie/liveness evidence and matching customer names can become approved.
8. Only after approval, request the HePaid test salary account. If the provider does not return an intact, unmasked verified identifier required by the wallet provider, PaySplit must remain blocked. Do not manually approve or invent an identifier.

The browser cannot submit an approval result. PaySplit reads the authoritative result from Dojah using the saved reference. Pending, in-progress, rejected and action-required states should be shown honestly.

## Failure triage

| Observed result | What to check | Correct response |
|---|---|---|
| Provider unavailable | App ID, secret, network access and sandbox credentials | Fix credentials/access; do not weaken validation |
| Hosted link missing | Published sandbox widget ID and initiation response | Correct widget setup and restart the session |
| Stays in progress | Complete the hosted test flow and check the saved reference | Refresh after completion |
| Name mismatch | Provider's synthetic identity name vs PaySplit test customer name | Use the matching provider-authorized synthetic test profile |
| Action required / missing evidence | Actual sandbox response shape and enabled widget checks | Preserve fail-closed behavior; collect sanitized contract evidence |
| Approved but account provisioning blocked | Whether the provider returns the exact verified, unmasked identifier HePaid requires | Keep account creation blocked; do not infer or reconstruct identifiers |

For private diagnosis, use the existing `kyc-check` command. It reports sanitized status and evidence availability only. It does not update eligibility, create a new verification session or expose raw identity data.

## Evidence required before considering Smile ID

Do not switch providers based on a hunch or one successful anecdote. First capture:

- The exact Dojah sandbox operation that fails and its sanitized status.
- Confirmation that the configured Dojah app and published widget are sandbox-enabled.
- Whether the test identity and biometric fixture are provider-authorized.
- The expected vs observed response fields, with all names, identifiers, images, tokens and secrets removed.
- Confirmation that the blocker prevents the PRD demo rather than only a production-only capability outside the assessment scope.

If those checks establish a hard Dojah sandbox blocker, evaluate Smile ID's current sandbox prerequisites and test data before changing the adapter. Keep the provider interface isolated and preserve the same fail-closed eligibility and wallet-provisioning rules.

## What the demo can claim

The video may demonstrate onboarding, the Dojah sandbox handoff, provider-backed test verification states, eligibility gating and (if the sandbox returns the required evidence) test salary-account provisioning.

It must not claim production KYC, live bank funding, real-money transfers, regulatory approval or readiness for public customers. The README and release-readiness documents remain authoritative for other system limitations.
