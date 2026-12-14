# Free-tier assessment deployment plan

Candidate hosting: Render free Python web service, dedicated Neon Free PostgreSQL, existing TLS SMTP relay if it supports port 2525 (Brevo is one candidate), HePaid test product and Dojah sandbox widget. The selected combination is provisional: accounts and service reachability are not verified. Do not subscribe to paid plans or use real financial/identity data.

## Why these options

- Render supports FastAPI and free web services, but sleeps after 15 minutes without inbound traffic and blocks SMTP ports 25, 465 and 587 on free services. Cold starts can exceed the provider webhook acknowledgment window. Do not treat free hosting as continuously available.
- Neon offers a free PostgreSQL tier. Use a fresh dedicated database, direct connection string and certificate-verifying TLS; avoid connecting to an existing database with real data.
- Brevo documents SMTP relay port 2525 and a free daily sending allowance. Existing SMTP provider may be used if it has an officially supported alternative TLS port. Confirm SMTP account approval, verified sender and actual connectivity before deployment. Do not purchase credits.
- Render's Blueprint supports an explicitly free plan, manually triggered deployment and environment variables whose secret values are entered in the dashboard. render.yaml creates no database or paid resource.

Official references:
- https://render.com/docs/free
- https://render.com/docs/blueprint-spec
- https://neon.com/blog/neon-free-plan-1-gb-per-project
- https://help.brevo.com/hc/en-us/articles/10905415650322-Which-SMTP-port-should-I-use-Port-587-465-or-2525
- https://help.brevo.com/hc/en-us/articles/208580669-FAQs-What-are-the-limits-of-the-Free-plan

## Activation sequence (operator actions, not completed)

1. Create or select a dedicated free PostgreSQL database. Copy the direct connection URL privately, configure sslmode=verify-full with a trusted CA (current libpq supports sslrootcert=system; verify compatibility with your installed client). Never paste the populated URL into a public issue, logs, chat or commit.
2. Obtain SMTP credentials and verified sender; for Render free confirm port 2525 supports STARTTLS. Obtain only HePaid test credentials and published Dojah sandbox widget. Use authorized synthetic identities and only invited test email recipients.
3. Populate local ignored .env from .env.example. Set PAYSPLIT_ALLOWED_EMAILS to comma-separated approved test addresses (up to 20), including the administrator and reviewer. Same list on host. No wildcard or unrestricted public signup on hosted mode. Removing an address denies sign-in and bearer access after restart, but is not an account closure or financial revocation.
4. Run python -m paysplit.sandbox check --env-file .env, then migrate. The check is configuration-only, not proof of provider connectivity. Migrate prepares the dedicated schema. Run the interactive admin command once and verify its email; test normal customer signup privately.
5. Only after CI and provider/security review, use Render Dashboard > New Blueprint and select this repository. Inspect the plan and ensure Free. Enter secret variables privately. Set PAYSPLIT_PUBLIC_SANDBOX_ACK=1 only after review. The hosted entry point refuses missing allowlist, unverified PostgreSQL TLS, standard blocked SMTP ports on Render, fixture mode and non-test HePaid key. It requires the base schema; application factory initializes its additive tables. One Uvicorn worker binds the assigned port. Auto-deploy is disabled.
6. Check the assigned HTTPS URL and /health. Configure the HePaid test webhook to that actual URL plus /v1/hepaid/webhooks. Use the documented test ping. Validate webhook response time and retry behavior, and never send live events.
7. While the demo service is awake, provision the test wallet through real verified KYC only; if Dojah masks the ID, stop and resolve the documented secure handoff. Fund only via the Monnify Bank Simulator. From a trusted local terminal with the same dedicated DB configuration, run the bounded sandbox tasks command to verify the queued event, schedule authorized allocations and prepare blocked outbound records. Run again if necessary. Add --send-notices only when actual test SMTP delivery is authorized. Do not treat preparation as an external transfer.
8. Keep the web service and database in the free quotas. Free web service may sleep/restart, provider webhook retries are finite, and local worker passes are not a continuous hosted scheduler. If a callback is missed, use provider-supported replay after verifying endpoint readiness. External transfer execution is disabled until enforceable fee ceiling and independent provider evidence are established.
9. Demonstrate actual test evidence, browser tests, Figma alignment and PRD outstanding gates before marking assessment complete. Provide the real assigned URL only after verifying it.

## Security boundary

This candidate is invitation-only, not a public production payment service. The startup acknowledgment does not certify security. Use synthetic identity data, sandbox-only credentials, approved recipients and an isolated database. Persisted provider evidence still needs retention, access control and privacy review. Existing raw event bounds and no-store headers remain. No automatic real transfer, continuous worker, live mode, third-party account creation or payment is configured. No deployment has been attempted by this change.
