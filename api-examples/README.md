# api-examples: one committed example per private API answer

The private `/api/options/*` answers are typed by hand in `web/lib` and built separately in Python. These files are the agreement between the two:
**the API's tests build every answer here from fixed synthetic inputs and fail if it differs from its file; the web's tests load the same files,
check them against the TypeScript types and play them back through the page's clients.** A field changed on one side fails a test on that side.
All of it is made up (prices, dates, ids, an account): never put a real close, an account detail or a private result in a file here.

Not covered, on purpose: the public routes (`/api/backtest` ...), and any OpenAPI document (decided against).

## A file

```json
{ "request": "POST /api/options/paper/start", "sent": {"amount": 80000, "strategy": "SPY_30D_95_110_COLLAR"}, "status": 200, "body": { ... } }
```

`request` is the method and address the page uses, `sent` the JSON body (POST only), `status` and `body` the answer. Errors and waiting states have their own file
(`paper/start-pending`, `composer/run-queued`, `options/meta-worker-down`, `errors/unauthorized` ...): the pages depend on them as much as on the happy path.
Keys are sorted and short lists stay on one line; floats are rounded to 6 places.

| Folder | Examples |
|---|---|
| `options/` | `meta` (composer off), `meta-worker-down`, `meta-with-saved` (saved strategies with their runs), `meta-unavailable` (503), `result`, `result-saved`, `result-unknown-strategy` (422) |
| `composer/` | `templates`, `preview-collar` / `-mix` / `-psc` / `-qqq-collar` / `-no-spot`, `preview-refused` (422 with facts), `run-queued` / `-done` / `-failed` / `-unknown` (404), `strategies-empty` / `-running` / `-done-and-failed`, `strategy-saved` (201), `-name-taken` / `-already-saved` (409), `-deleted`, `save-unavailable` (503) |
| `paper/` | `state`, `state-trader-silent`, `-out-of-sync`, `-needs-reinit`, `-unavailable` (503); `start-accepted` / `-pending` / `-below-minimum` (422) / `-refused-by-trader` (422) / `-trader-silent` (503), `stop-accepted` / `-stopped` / `-unknown-book`, `reinit-accepted` / `-not-needed` (409) |
| `futures/` | `board`, `board-unavailable` (503), `market`, `market-single` (no front series, no funds), `market-unknown` (422), `front`, `front-none` (404), `closes`, `closes-unavailable` (503) |
| `errors/` | `unauthorized` (401), `forbidden` (403): the same for every private route |

## Who checks them

- **API:** `api/tests/api/test_examples.py` (in `just check api`). `api/tests/examples_kit.py` builds each answer through the real app: real routes, real Access check, real composer and options code,
  and for runs and saved strategies a real worker server with a fake runner (`tests/worker_kit.py`). Paper answers use the paper bridge on a fixed clock with counting command ids and a trader reply written before the request.
  What the API makes up is pinned: `created`, `generated_at`, the saved strategies' random ids (`MINE_0000000A`), the worker's job ids, a run's seconds. Python 3.12 (Docker) and the host's Python give the same answers.
  The composer's run and saved-strategy examples need `worker/` in the tree, so they are skipped in the API's Docker test image (the rest run there).
- **Web:** `web/tests/api-examples.test.ts` (in `just check web`): `fits<Type>(example.body)` does not compile when a type and an example disagree (a missing key, another kind of value),
  `replay(example, () => client())` answers the page's `fetch` with the example and checks the client asked at the address, with the method and the JSON the example says. `tests/compose-draft.test.ts` and `compose-state.test.ts` build their previews from the examples.
  `tsc` reads TypeScript string unions as plain strings in a JSON file: the words a union allows (statuses, `kind`, `side`) are pinned by the tests that read them. A type may lack keys the API sends and may require keys the API sometimes leaves out (optional ones): only keys a type **requires** are checked. `npm test` alone does not type-check; `just check web` does (`npm run typecheck`). Every example must be read by some web test (a test pins it), and every example's request is sent through the real proxy handlers.
- **Paper trader:** `paper/tests/test_state_example.py` builds a real snapshot and compares its shape with `paper/state.json`, so the trader writes what the example shows.

## Change one

- **Adding a private feature:** root `CLAUDE.md`, "Adding a private feature". Short version: write and commit the example first, then build API and page in parallel against it.
- **The API changed on purpose:** `just examples` (repo root) rewrites the files from what the API answers now and prints the diff. Read it: the page has to follow every line of it.
- The API's test shows a diff and the command when an example is out of date. Never edit a result to make a test pass.
- **Agreed before built:** a new example the API does not build yet goes in `api-examples/pending.txt` (one name per line); the API's test accepts it there, and fails if the name is both there and in the kit. `just examples` lists a file nobody builds and deletes it only with `just examples --prune`.

## Docker test builds

The folder is outside the API's and the web's build contexts, so the test stages take it as a named context and copy it to `/api-examples` (the same place relative to the code as here):

```
docker build --target test --build-context examples=api-examples -t x api      # also web, paper
```

The production images are built as before, from `api/` and `web/` alone (nothing in them reads the folder; the web's production tsconfig leaves `tests/` out).
