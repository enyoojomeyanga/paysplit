# PaySplit web interface candidate

The frontend is served by FastAPI in explicitly configured wallet mode. It uses native HTML, CSS and ES modules to avoid a separate Node runtime/build/deployment for this first version; Node is only needed in CI to syntax-check JavaScript. No frontend dependencies or external fonts/CDNs. The provisional green/neutral visual direction was chosen without the Figma reference; it is not a claim of design fidelity.

## Screens and API connections
- Register, verify email, resend, sign in, forgot/reset password, sign out.
- Role-separated customer and admin navigation, authenticated identity from server, not browser-controlled role.
- Dashboard with actual gross, available salary, reserved funds, savings, fees and verification/account status.
- Nigeria profile, BVN/NIN selection, hosted Dojah link, authoritative status refresh, requested salary funding account provisioning.
- Wallet/beneficiary destinations and balances, provider-resolved recipient review/consent (trusted resolution remains external to UI).
- Split rules, priority, draft/active state; fee-cap-based preview/confirmation and automatic allocation consent.
- Transaction list, notifications, account/password reset; administrator directory, customer summaries and queue views.
- Responsive layouts, semantic labels, keyboard focus, live errors and empty states; no invented financial figures.

## Local/host activation (not performed)
Use the existing PostgreSQL migration and credential setup. PAYSPLIT_AUTH_MODE=smtp, PAYSPLIT_WALLET_SANDBOX=1 and the private DATABASE_URL, SMTP configuration, HEPAID_TEST_SECRET_KEY, HEPAID_WEBHOOK_SECRET, HEPAID_PRODUCT_ID, HEPAID_ORGANIZATION_ID, DOJAH_SANDBOX_APP_ID, DOJAH_SANDBOX_SECRET_KEY, DOJAH_SANDBOX_WIDGET_ID are required. Do not commit .env or use production keys. Start with uvicorn paysplit.api:app_from_env --factory. Browser workspace at /. Real sandbox flow still needs verified credentials, configured widget, funding and hosted HTTPS. No outbound external dispatch enabled. Do not publicly enable until security/retention review.

The browser keeps its bearer token only in JavaScript memory, not localStorage/sessionStorage/cookies. Refresh requires sign-in. Same-origin requests, no third-party scripts; CSP, no-referrer, no-store, nosniff and frame denial. Customer/admin authorization remains server enforced. No live provider credentials or external calls used in tests.

## Remaining PRD gaps
This is a functional UI foundation, not complete product parity: destination names/category/target/description and edit/delete, beneficiary bank name enquiry interface, expected salary date, wallet return, receipt detail/download, advanced history filtering and pagination, profile edit/notification preferences, full admin totals/configuration/run drilldown and real provider admin test pay-in remain incomplete. Current directory lists paginated IDs; current UI loads first page only. International KYC unavailable. Financial execution/settlement and provisioning depend on outstanding provider setup and verified fee ceilings. Need authoritative Figma and canonical API spec to assess fidelity. Browser interaction, visual and WCAG validation are pending; CI includes JavaScript syntax and server route/auth tests but not a full browser end-to-end suite.
