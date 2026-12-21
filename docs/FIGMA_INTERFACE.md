# Figma-derived responsive interface

Reference: the supplied PaySplit web and mobile PDF exports (64 and 75 pages) and the Figma copy's documented palette. This implementation uses working native HTML, CSS, and JavaScript components, not screenshots as page backgrounds.

## Visual changes

- Desktop navigation: centered top tabs with additional functions under More, as in the web dashboard and destinations frames.
- Mobile navigation: persistent bottom tab bar with Home/Dashboard, Transactions, My wallet, Split rules and a More menu; content remains available at 320px and above.
- Authentication: centered white form on a dark blue desktop backdrop, light full-height mobile form; existing email and password controls remain intact.
- Authentication journey: sign-in, account creation, email verification, resend, forgot password and password reset are independent history-aware screens. Registration and successful unverified-account sign-in direct customers into email verification; resend is available only from that journey. Password recovery directs customers from the email request to a reset-code/new-password form. Completion screens appear only after server confirmation. Codes retain the existing full-length token format rather than the illustrative short OTP in the designs. No tokens or email addresses are included in navigation URLs or browser storage. Password fields have accessible show/hide controls, and the minimum password length is explained before submission. No authentication API or financial provider behavior was changed.
- Dashboard: dark greeting banner, pale blue financial cards, salary-partition ring, recorded activity graph, recent transactions, colored wallet rows, onboarding callout. All financial values come from owner-scoped API responses. The chart uses up to the last 100 recorded transaction rows and explicitly labels that limitation. No design sample money or dates are copied. The expected split date remains an estimate.
- Configuration usability: rule, fee cap and test pay-in amounts use naira; percentages use ordinary percentage values. Conversion to integer kobo or basis points happens before the API. Users can save a destination and continue directly to rule review. Administrator customer search supports name, email and reference. Transaction timestamps display in WAT; date filters remain UTC. This is a functional usability patch, not the final Figma redesign.
- Global components: white rounded cards, subtle gray borders, blue buttons, table overflow within its own region, visible focus indicators, tab menus. Administrator pages retain all previous operational tools.

Reference web pages 5, 12, 27, 32, 35, 39, 45, 56; mobile pages 5, 30, 32, 36–40, 45–56, 61–75. The export includes legacy direct card collection and sample identity fields; those are not implemented as sensitive-input forms because the approved architecture uses a dedicated salary account and hosted Dojah verification. Figma's free integration limit prevented retrieving original asset and font resources. The CSS brand mark and system font are approximations; the hero, chart and modal layouts are adapted to the working application. No claim of pixel-exact parity or complete visual acceptance.

## Run privately

From a clean clone of the latest merged main:

    py -3.13 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -r requirements-auth.txt -r requirements-postgres.txt
    .\.venv\Scripts\python.exe -m paysplit.local_preview

The launcher opens a loopback browser with disposable synthetic customer and administrator accounts. It is not an external sandbox demonstration, must never be hosted, and must not receive genuine personal data. Stop it with Ctrl+C; the temporary database is discarded. Real external activation remains governed by PRIVATE_PREFLIGHT.md and SANDBOX_DEPLOYMENT.md.

For manual responsive inspection, use the browser's developer tools device toolbar at 320, 375, 390, 768 and 1440px. Test menu access, wallet creation, rule review, split preview/confirmation, history and administrator tools. Automated browser assertions cover the dashboard sections and fixed mobile navigation, not pixel-diff acceptance.
