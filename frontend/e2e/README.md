# Browser scenarios

The site's main journeys, walked in a real browser (Playwright) against the dev
backend. They catch what unit tests cannot: a button that leads nowhere, a
filter that asks the wrong thing, a screen that says one thing while the
backend holds another. Some screens are also compared with saved pictures.

## Before the first run

1. Start the dev stack (`docker compose -f docker-compose.dev.yml up -d`); the
   backend must answer on `http://localhost:8001`.
2. Create the account the scenarios sign in with — once per database:

   ```
   docker cp scripts filamenthub_backend_dev:/tmp/fh-scripts
   docker exec filamenthub_backend_dev python /tmp/fh-scripts/seed_e2e_account.py
   ```

   The account lives in `scripts/e2e_account.json`. It exists only in a local
   database; the script refuses any other.
3. Google Chrome must be installed. No browser is downloaded. On a machine
   without Chrome run `npx playwright install chromium` and set
   `FH_E2E_BROWSER_CHANNEL=chromium`.

## Running

```
npm run e2e                               # everything
npx playwright test spools                # one file
npx playwright test --ui                  # watch it step by step
npm run e2e:update                        # accept new pictures after a deliberate change
```

The run starts its own Vite server on `http://localhost:5173` (an address the
backend lets the live printer channel through from) and stops it afterwards.
The server is started the way the live site is built: the session lives in
cookies the page cannot read (`VITE_AUTH_WEB_MODE=dual`). A Vite server already
listening on that port is reused as it is — make sure it runs in the same mode.
The scenarios go one at a time: one account, one worker.

## What is covered

| File | Journey |
| --- | --- |
| `sign-in.e2e.ts` | Sign in, own profile; a sign-out whose request never reached the server is finished by the next page; a wrong password; sign out through the account menu of the OrcaSlicer panel and close it at once — the server still closes the session |
| `spools.e2e.ts` | Add a spool from the catalogue through the material filter, write filament off by hand, usage history, remove; writing off more than is left |
| `presets.e2e.ts` | Write a filament profile by hand, see it in the profile with the numbers typed, remove it |
| `printer-wizard.e2e.ts` | Printers found through OrcaSlicer, permission, which printer was reached and which was never asked, material system, saved printers |
| `calculator.e2e.ts` | Plain and gzip G-code from 512 KiB to 64 MiB: the real API receives compact metadata without moves or printer scripts; time, weight, temperatures and object count survive |

## What is not covered, and why

- OrcaSlicer itself and real printers. Inside these scenarios OrcaSlicer is the
  page's stand-in (`?orca_dev_mock=1`), which answers by the contract in
  `contracts/plugin-bridge.json`. Filament taken off by a real print and the
  real plugin wait for the printer emulator stand.
- Phone widths and the English and Chinese texts: the scenarios run at
  1280×900 in Russian.
- CI. The scenarios need the backend with a database; for now they are run by
  hand before a release.

## Rules of the house

- Files are named `*.e2e.ts`, so vitest does not pick them up.
- A scenario starts from an empty account (`emptyAccount`) and leaves it empty.
- What a screen claims about data is checked against the backend too
  (`spoolsOnBackend`, `printersOnBackend`). The same goes for the session: a
  header that says "Sign in" is checked with `serverSessionIsOpen`.
- The backend takes five sign-ins a minute from one address. The scenarios sign
  in four times per run; a second run right after the first waits a minute once.
- Pictures live in `e2e/snapshots`. Parts that differ between databases (a
  material's name from the dev catalogue) are masked. A changed picture is a
  question, not noise: look at the difference in `e2e/.results` before accepting.
- Every scenario must be able to fail: after writing one, break the thing it
  describes and see it go red.
