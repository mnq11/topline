# UX / interface audit (optional, needs Playwright)

Not part of `unittest discover` (the project itself is stdlib-only). Run against a dev server with demo data:

    pip install playwright && playwright install chromium
    TOPLINE_DEV=1 TOPLINE_DEMO=1 PORT=8099 python server/app.py          # terminal 1
    UX_BASE=http://127.0.0.1:8099 python tests/ux/ux_journeys.py          # terminal 2: ~95 journey / a11y checks
    UX_BASE=http://127.0.0.1:8099 python tests/ux/ux_matrix.py en         # every page, 6 roles x 3 screen sizes
    UX_BASE=http://127.0.0.1:8099 python tests/ux/ux_matrix.py ar

`UX_CHROME` points at a system Chrome (default `/usr/bin/google-chrome`; falls back to Playwright's Chromium), `UX_OUT` is where
screenshots / JSON results go. The matrix records, per page: horizontal overflow, broken images, raw translation keys,
"null/undefined/NaN" text, unnamed buttons, unlabelled fields, small touch targets, wrong lang/dir, load time, JS/HTTP errors.
The journey script covers login, keyboard focus, dialogs, mobile menu, contrast (WCAG AA), browsing, ordering,
printed documents, PWA assets and offline behaviour. Use the demo database: it creates two orders.
