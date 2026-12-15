# Crosspin AI

**Where your team and AI agents review drawings together.**

Mark up PDF sheets at true scale, overlay disciplines on their gridlines, track every issue to resolution — with AI reviewers checking the whole set alongside you.

A browser tool where a project team and AI agents review PDF drawing sets together, at true scale, and catch a change in one discipline that breaks a drawing in another.

Built for the Fireworks Ultra-fast Buildathon (Startup track). `crosspin.ai`.

> **Every issue needs a person's review.** The tool checks presence and consistency of information on drawings. It does not certify compliance with any code or standard, never edits drawings and never sends messages.

Where to look:

| You want to know | Read |
|---|---|
| How it is built, what is stored where, how agents are limited, what is missing | [`docs/architecture.md`](docs/architecture.md) |
| Every endpoint, with parameters, request body and response | [`docs/api.md`](docs/api.md), or the interactive reference at `http://localhost:8000/docs` when the API runs |
| What each agent may do: rules, limits and the agent × tool table | [`docs/agent-capabilities.md`](docs/agent-capabilities.md) |
| The machine-readable API schema | [`docs/openapi.json`](docs/openapi.json) |

---

## What it does

1. **Upload the PDFs you already have.** No Revit, AutoCAD or Bluebeam licence needed.
2. **A drawing reader** turns each sheet into an element index: title block fields, scale, gridlines, tags (W3, D4, L3), schedule rows, dimensions, references, notes, with real-world positions in millimetres and links between them (tag → schedule row, lintel row → window it sits over).
3. **A CAD-like canvas** shows each sheet at true scale: PDF layers, overlay of an architectural and a structural sheet aligned on their gridlines, measuring with snapping, calibration, pins and comments.
4. **Agents in a chat sidebar** act on the canvas over the [AG-UI protocol](https://docs.ag-ui.com): the architecture agent checks one set for gaps and contradictions; the company assistant reviews against the practice's company knowledge (its requirements, quoting the line each issue comes from, and the problems its past reviews keep raising, with the past comments as "raised before"). Each agent is a [Pydantic AI](https://ai.pydantic.dev) agent defined in Python that decides which of its tools to call; the rule engine is one of those tools, and every call shows on the agent's work card in the chat.
5. **The cross-discipline check:** upload revision B with window W3 widened from 1200 to 1800, and the canvas finds lintel L3 on the structural lintel schedule still sized for a 1200 opening, pins both sheets, and drafts a notice to the structural engineer for a person to edit and send.
6. **A knowledge base** for each practice: the text of the sheets, the practice's own documents, past issues with how they ended, and lessons learned are searchable by meaning and by words. A search then follows the links between elements, so "the lintel over the kitchen window" reaches tag W3, its schedule row, lintel L3 and the open issue about them, each with the path that led there. The chat answers from it and names its sources.
7. **Workspaces and dashboards:** a workspace is a practice's home and holds its projects. Its dashboard, and each project's, shows open and resolved issues, issues by agent and by sheet, which rules are noisy (raised, resolved, dismissed, thumbs up and down), review history, model usage and recent activity, all counted live from the database.

The interface calls them **issues**; the API and the database call them findings.

The full specification is in [`spec/`](spec/README.md); the spec review done at the start of the build is [`spec/review.md`](spec/review.md); the build contracts between workstreams are [`docs/contract.md`](docs/contract.md) and [`docs/contract-v2.md`](docs/contract-v2.md).

## Try the demo

Open the app, click **Open demo project**. You get your own copy of a made-up sample project (five sheets: A-101, A-201, A-501, S-101, S-501), already read. The chat offers the demo steps as one-click prompts:

1. *Check this set before I issue it*: pins appear live as the architecture agent finds planted errors.
2. *Is W3 in the schedule?*: the agent answers from the element index and highlights the tag and the schedule row.
3. *Overlay A-101 on S-101*: the two plans stack on their shared grid; the remaining mismatch is reported in millimetres.
4. *Upload practice QA checklist*: the company assistant proposes rules from it, each with its source line.
5. *Upload revision B*, then *What does revision B affect?*: the lintel issue and a drafted notice.

The top bar switches between **Canvas**, **Dashboard** and **Knowledge**. The first time you open the app it makes a workspace for your browser and puts the demo project in it.

## Run it locally

Requirements: Node 22+, pnpm, [uv](https://docs.astral.sh/uv/), Python 3.12 (uv installs it).

```bash
# API (http://localhost:8000)
cd apps/api
uv sync
uv run uvicorn main:app --port 8000

# Web (http://localhost:3000), in another terminal
cd apps/web
pnpm install
pnpm dev
```

Or run both with `scripts/dev.sh`. With no configuration the API uses SQLite in `apps/api/.data/`, stores uploads on disk, and runs in **offline mode** (see below). Every setting is listed in [`.env.example`](.env.example) and explained in [`docs/architecture.md`](docs/architecture.md#9-configuration).

### Run on Postgres

SQLite is for tests and a quick look. To keep real work, use Postgres with the pgvector extension: one database then holds the app data, the embeddings and the links between elements.

```bash
docker compose up -d        # Postgres 16 + pgvector on port 5433; data in the "drc-pg" volume
```

Then add this line to `apps/api/.env` (or export it) and start the API as above:

```bash
DATABASE_URL=postgresql+psycopg://drc:drc@localhost:5433/drc
```

The API creates and updates the tables itself when it starts, by applying the migrations in `apps/api/migrations/`. `GET /health` reports `"database": "postgresql"` when it is in use. To change the schema, see "how to add a migration" in [`docs/architecture.md`](docs/architecture.md#10-the-database-schema-and-how-to-change-it).

### Where your data lives, and backups

| What | Where |
|---|---|
| Projects, sheets, elements, issues, rules, runs, knowledge chunks with their embeddings: everything except the files | The database: the `drc-pg` Docker volume with the set-up above, or `apps/api/.data/drc.db` on SQLite |
| Uploaded PDFs and company documents | `apps/api/.data/files/` by default (`STORAGE_DIR`); or an S3-compatible bucket with `STORAGE_BACKEND=s3` |
| Agent definitions and built-in rule lists | Python modules in `apps/api/agents/definitions/`, and `rules/*.yaml`, in this repository |

Back up both the database and the files; one without the other is not a backup.

```bash
docker exec drc-db pg_dump -U drc -Fc drc > drc.dump                              # back up
docker exec -i drc-db pg_restore -U drc --no-owner -d drc < drc.dump              # restore into an empty database
```

Nothing schedules backups yet. What each table holds, and what is never stored or logged, is in [`docs/architecture.md`](docs/architecture.md#3-what-is-stored-where).

### Files and embeddings

| Setting | Choices |
|---|---|
| `STORAGE_BACKEND` | `local` (default; files on disk, served by the API) or `s3` (any S3-compatible bucket: AWS S3, Cloudflare R2, Backblaze B2, MinIO). With `s3`, set `S3_BUCKET` and, as needed, `S3_ENDPOINT_URL`, `S3_REGION`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`. The bucket stays private: the browser gets links that stop working after `S3_URL_EXPIRES_S` seconds (default one hour). |
| `EMBEDDING_PROVIDER` | `local` (default; a small model, `BAAI/bge-small-en-v1.5`, run inside the API with no key and downloaded on first use), `fireworks` (the embeddings endpoint at `LLM_BASE_URL`, needs `EMBEDDING_API_KEY`), or `hash` (keyless word-hash vectors, used by the tests). If the chosen provider cannot work, the API falls back to `hash` and the knowledge stats say so. After changing it, rebuild a project's index with `POST /projects/{id}/knowledge/reindex`. |

### Offline mode and Fireworks Nexus

The product's own model requests go to the Fireworks Nexus Auto endpoint (`LLM_BASE_URL=https://api.fireworks.ai/inference/v1`, `LLM_MODEL=auto`), which picks a model per request; the served model is recorded with every issue and shown in the run report. Set `LLM_API_KEY` to enable it.

To test with Claude instead of Nexus, set `LLM_PROVIDER=anthropic`, `LLM_MODEL=claude-haiku-5-5` and `ANTHROPIC_API_KEY` in `apps/api/.env`; the same agents then run on the Claude API through Pydantic AI's Anthropic model.

Without a key the API runs in offline mode: no agent uses a model. The reviewers run their lookup rules (most of the architecture agent's checks and the cross-discipline check) as code, exactly the checks the agents run online with their `run_rule_checks` tool; rules that need a model's judgement are reported as "not completed"; and the chat uses a scripted coordinator that understands the demo requests and the common knowledge questions ("what does our standard say about …", answered from the company knowledge; "what does the certifier usually flag?", answered from the past reviews; "have we seen … before"; "what is linked to W3").

### The agents

Four agents, each a Pydantic AI agent defined in Python in [`apps/api/agents/definitions/`](apps/api/agents/definitions/): the **Coordinator** (chat), the **Architecture agent**, the **Company assistant** and the **Cross-discipline check**. A definition gives the agent's role, colour, instructions, rule lists, the tools it may use and its budget; the API checks every definition at start-up and builds each agent with only its own tools, so its model is never offered another one. In a review the Coordinator calls `start_review` and the reviewers work at the same time, each in its own run: it runs its lookup rules (`run_rule_checks`), judges its judged rules (`judge_rule`), compares revisions (`check_revisions`), reads further when it needs to, and may raise a few issues of its own (`raise_issue`, guarded: elements on current sheets only, no compliance wording, a cap per review, labelled an observation when no rule raised it). Each run has a budget of model requests and seconds; a reviewer that fails or runs out keeps its issues, and the rule engine still runs the lookup rules it did not reach. Who may use which tool, and every agent's instructions, are in [`docs/agent-capabilities.md`](docs/agent-capabilities.md).

**Company knowledge in every project.** Company knowledge is the Company assistant's brain ([`docs/company-knowledge-v2.md`](docs/company-knowledge-v2.md)): requirements tell it what to follow, past reviews (marked-up sets, review letters, RFI registers) what reviewers keep flagging and how they write it. A review runs the project's own rule lists plus the workspace's company lists, except those whose source document the project switched off; the checks suggested by past reviews (a recurring problem's "Check for this in every review") run with them while one of that problem's past reviews is on for the project. All four agents have three read-only tools over the company knowledge as the project uses it: `search_company_knowledge` (passages with document, page, line and a quote, the past review comments that match, and the entities each passage mentions), `company_context` (what the company knows about a tag, element type or product, and what past reviews raised about it) and `past_review_patterns` (the recurring problems, most raised first, with comments as the reviewers wrote them). Rejected entities never appear, and nothing is labelled "unconfirmed": a citation's evidence is its quote. Each issue, from any agent, cites what bears on it: a requirement or clause and up to two "raised before" comments from the matching past review problem (the same check first, else the same category and kind of target, different reviewers and projects first), without a model, so the offline demo shows them too; citations reach the chat and the issue cards as `knowledge.cited` events and the issue's `company_citations`. Online, a reviewer that raises an issue past reviews raised before writes it in those reviewers' voice; `raise_issue` refuses wording that copies the old job's project name, tags or sheet numbers.

### Tests and evaluation

```bash
# API tests on SQLite (reader golden tests, rule engine, agents, checks, data layer, docs)
cd apps/api && DRC_DOTENV=0 EMBEDDING_PROVIDER=hash uv run pytest -q

# The same tests on Postgres (a database kept for tests: every table in it is emptied)
docker exec drc-db createdb -U drc drc_test      # once
cd apps/api && DRC_DOTENV=0 EMBEDDING_PROVIDER=hash \
  DATABASE_URL=postgresql+psycopg://drc:drc@localhost:5433/drc_test uv run pytest -q

cd apps/web && npx vitest run            # coordinates, snapping, AG-UI stream parser, chat state
cd apps/api && uv run python ../../evals/run.py --set set-a   # found / missed / false alarms against the answer key
```

`DRC_DOTENV=0` keeps a local `apps/api/.env` (and any key in it) out of the tests. CI runs the API tests on SQLite and on Postgres, and checks that the models and the migrations agree (`alembic check`).

`docs/api.md`, `docs/agent-capabilities.md` and `docs/openapi.json` are written from the code, and a test fails when they fall behind. After changing an endpoint, a docstring, an agent definition, a rule file or a tool, regenerate them:

```bash
cd apps/api && DRC_DOTENV=0 uv run python scripts/export_docs.py
```

Regenerate the sample drawings with `cd apps/api && uv run python ../../samples/generate.py`.

### Evaluation results

| Set | Mode | Planted errors found | Missed | False alarms | Model requests |
|---|---|---|---|---|---|
| A (used while building) | Offline | 12 of 12 | 0 | 0 | 0 |
| A | Claude Haiku 5.5, reviewers as rule runners | 12 of 12 | 0 | 0 (2 runs; 4 before the judge prompt was fixed) | 30 |
| A | Claude Haiku 5.5, reviewers as Pydantic AI agents | 12 of 12 | 0 | 1 (see below) | 38 |
| B (held out from agent tuning) | Offline | 7 of 7 | 0 | 0 | 0 |
| B | Claude Haiku 5.5, rule runners, run once after the fix | 7 of 7 | 0 | 0 | 3 |

With the reviewers as agents, the first two online runs of set A found 11 of 12 with no false alarm: the checklist item "general notes include a waterproofing note for all wet areas" was compiled by the model as a judged rule, and the judge, which sees a sheet's notes, tags and schedule rows but not its room names, answered "not applicable" on every sheet. The reviewers' instructions now say to read the plan with `get_sheet_text` when a judged rule comes back not applicable everywhere; both reviewers then found that A-101 has BATH and LAUNDRY rooms and no waterproofing note. (A third run, before the duplicate guard was limited to an agent's own issues, refused the company assistant's issue as a copy of the architecture agent's: 11 of 12, 1 false alarm.) The company assistant's issue matches the answer key (12 of 12); the architecture agent's issue on the same note under its built-in wet-areas rule is the same planted error, but the answer key lists it only under the checklist, so it counts as a false alarm. The 38 requests were 10 by the reviewer agents, 18 judged checks, and 10 to propose and compile the checklist rules (128,000 input and 8,800 output tokens in all). Set B was not rerun online.

Not yet measured through Fireworks Nexus (no Nexus key was available).

Reader golden tests (tags, schedule rows, gridlines against hand-checked lists): set A 100 percent. On set B's first and only held-out run the reader found 28 of 30 tags (93 percent), 20 of 20 schedule rows and 27 of 27 gridlines; one rule was fixed afterwards, so later set B reader numbers are no longer held out.

Read these numbers with care: both sets are generated by the same script that the reader was written against, so they test the mechanism, not accuracy on real drawings. In offline mode the judged rules do not run.

**Knowledge retrieval** (recall@5: how often the right passage is in the top five; 17 questions over sample set A; the same on SQLite and Postgres; from `cd apps/api && DRC_DOTENV=0 uv run python ../../evals/knowledge.py`):

| Embeddings | Meaning only | Meaning + words | Meaning + words + following links |
|---|---|---|---|
| `local` (BAAI/bge-small-en-v1.5, runs in the API process) | 0.91 | 0.85 | **0.97** |
| `hash` (keyless fallback) | 0.85 | 0.79 | 0.88 |

Following links is what lifts the result: a question about window W3 also brings back lintel L3's schedule row and the open issue about them. Indexing sample set A (88 passages) takes about 3 s with the local model; one search takes about 50 ms. The questions were written by the same team that built the search, on generated sample drawings, so read these as a check of the mechanism, not as accuracy on real projects. Not yet measured with Fireworks embeddings.

### Known issues

- Not yet run against a real Nexus key. The online path has been run against Claude Haiku 5.5 through the Anthropic provider; the OpenAI-compatible (Nexus) path is covered only by tests with a fake client.
- Online, the chat only receives earlier replies as text, not the tools it used, so it sometimes repeats offers ("I can draft a notice") for things already done.
- Not yet run on a real AutoCAD export (SHX fonts, exploded text, unruled schedules are not read).
- Schedule sheets drawn "NTS" show "Scale not set — calibrate" although they need no scale.
- When a company checklist repeats a built-in rule, both agents raise a finding on the same element.
- Change-region labels can overlap at low zoom.
- On SQLite, a knowledge search reads every chunk in scope and compares vectors in Python. That is fine for tests and small projects; use Postgres for anything larger.
- With `EMBEDDING_PROVIDER=local`, the first upload or search downloads the embedding model. With no network the API falls back to word-hash vectors, which match shared words but not meaning.
- The S3 storage backend is covered by tests with a fake client only; it has not been run against a real bucket. File links from a bucket stop working after an hour, so a page left open longer must be reloaded.
- Postgres has been run locally and in tests with the `pgvector/pgvector:pg16` image only.
- Most endpoints written before the data layer return plain JSON with no declared response model; `docs/api.md` shows the shape the web client declares for those. `GET /health` returns `database` and `storage`, which the web client's type does not list.

## Architecture

```
Browser (Next.js, React)                         API (FastAPI, Python)
┌───────────────────────────────┐   REST    ┌──────────────────────────────────────┐
│ Canvas: PDF.js + Konva        │ ───────── │ Drawing reader (PyMuPDF)             │
│ Panels: sheets, layers,       │           │ Element index + links + revision diff│
│   findings, rules, agents     │  AG-UI    │ Rule engine: lookups, judged rules   │
│ Chat sidebar (AG-UI client)   │ ═══SSE═══ │ Coordinator + reviewer agents        │
│ Zustand canvas state          │           │ Cross-discipline check + notices     │
└───────────────────────────────┘           │ Model client → Fireworks Nexus Auto  │
                                            │ Knowledge: chunks, embeddings,       │
                                            │   search, link graph, lessons        │
                                            └──────────────┬───────────────────────┘
                                    Postgres + pgvector (SQLite for tests), file storage
```

- Agents never read pixels in the normal path: they work from the element index, so findings point at stored coordinates and most checks need no model.
- Rules are hybrid: exact lookups run as code; only rules that need judgement go to a model, one small request each, in parallel. The reviewer agents call the rule engine as a tool, so these checks are the same with or without a model.
- Agents are Pydantic AI agents built with only the tools their Python definition lists: there is no tool that edits a sheet, deletes a person's finding or sends a message.

- One database holds everything: app data, embeddings, and the links that the knowledge search walks as a graph. The dashboards are SQL counts over the same tables.

The system as built, with the data model, what is stored where, the life of an upload, a review, a question and a revision, and what is not there yet: [`docs/architecture.md`](docs/architecture.md). The original design is [`spec/design.md`](spec/design.md); the deviations are in [`docs/contract.md`](docs/contract.md) section 1 and [`docs/contract-v2.md`](docs/contract-v2.md).

## Limits

- Checks presence and consistency; does not judge compliance.
- Works best on PDFs exported from CAD with real text and, ideally, layers. A scanned or flattened sheet (no text layer, e.g. a Bluebeam "stapled" set) is read by OCR (Tesseract, which must be installed on the server: `brew install tesseract` or `apt-get install tesseract-ocr`) and, when a model key is set, by the vision model: the sheet is sent in about six tiles, which are read for the title block, gridlines, callouts, window and door tags, drawing lists and window and door schedules. Every reading is pinned to the sheet itself (a label to the OCR word at that spot, a gridline to the thin line drawn under its bubble, a table row to its OCR line); what the sheet does not confirm is kept at lower confidence and marked, a title block value of that kind is filled in for a person to confirm, and readings of the wrong shape (a paper size as a sheet number, a view name as a callout target) are never used. Each workspace's owner can turn the vision model off (`VISION_READING=0` turns it off for the server). Measured on one real 48-sheet flattened schematic design set (Claude Haiku 5.5, about US$0.25 and 13 seconds a sheet): sheet numbers 48 of 48, drawing list 47 of 47 rows, 286 gridlines on 33 sheets (half pinned exactly to the drawn line), 107 callouts; the review then raised 9 issues, all checked against the sheets by hand: 6 section sheets called up but not in the set, 1 sheet missing from the drawing list, 2 plans with toilets and no waterproofing note. One set is not a benchmark: tags, schedules and the cross-discipline check could not be measured on it, because it has none.
- First version covers architectural and structural sheets; the cross-discipline check runs architectural → structural only.
- The reader has been tested on **generated sample drawings only**, not yet on real AutoCAD exports or live project drawings.
- Agents can miss errors and raise false alarms. Every issue needs a person's review.
- The knowledge base searches text the reader extracted from the sheets and the practice's documents; it does not read images. Lessons are drafted from past issues and wait for a person to accept them.
- **Accounts are email and password (or a 7-day guest), but no email is ever sent:** no address check, no password reset, no invitations or role management yet, no SSO or two-factor sign-in. Every endpoint checks that the person belongs to the workspace; see "Accounts, sessions and who can open what" in [`docs/architecture.md`](docs/architecture.md#34-accounts-sessions-and-who-can-open-what).
- Customers are told apart by workspace and project ids in shared tables; the API checks membership on every request, but the database itself does not enforce the separation.
- No API versioning, no per-customer quotas (hourly limits on reviews per account and on log-ins per address only), no scheduled backups, no monitoring beyond `/health` and logs, and nothing deletes a project or its files. The full list is "Not there yet" in [`docs/architecture.md`](docs/architecture.md#12-not-there-yet).

## Disclosures (buildathon rules)

**Built during the event:** all code in `apps/`, `rules/`, `evals/`, `samples/generate.py` and the generated sample drawings, the build contracts, the spec review, and the documents in `docs/` (`api.md`, `agent-capabilities.md` and `openapi.json` are generated from the code by `apps/api/scripts/export_docs.py`).

**Specification:** the specification in `spec/` is planning only, with no code; the idea and the problem description come from the author's experience as a freelance drafter.

**Sample drawings:** the sample sets in `samples/` are made-up projects generated by code during the event. They stand in for the AutoCAD sets the spec planned (task 2.1) until those are drafted.

**AI assistance:** the repository set-up, the spec review, the build contract and most of the code were produced by Claude Code (Anthropic, model Claude Opus 5.5) with several parallel sub-agents, directed and reviewed by the team. The data layer, knowledge base, dashboards and the documents in `docs/` (build contract part 2) were produced the same way; the sub-agent that finished the data layer and wrote `docs/architecture.md` ran on Claude Fable 5.2. These sessions were not routed through Fireworks Nexus; work done through Nexus by team members is listed in the submission's usage proof.

**Third-party components:** Next.js, React (MIT); PDF.js (Apache-2.0); Konva, react-konva (MIT); Zustand, TanStack Query, rbush, Zod (MIT); Tailwind CSS (MIT); FastAPI, SQLModel, Pydantic (MIT); PyMuPDF (AGPL-3.0); Shapely (BSD-3-Clause); NumPy (BSD-3-Clause); OpenAI Python SDK (Apache-2.0); Anthropic Python SDK (Apache-2.0); Pydantic AI (MIT); AG-UI protocol packages (MIT); python-docx (MIT); PyYAML (MIT); SQLAlchemy, Alembic (MIT); Psycopg 3 (LGPL-3.0); PostgreSQL and the pgvector extension (PostgreSQL License), pgvector for Python (MIT); FastEmbed (Apache-2.0) with the `BAAI/bge-small-en-v1.5` embedding model (MIT); boto3 (Apache-2.0).

## Licence

Apache-2.0 (see `LICENSE`). Note that the drawing reader uses PyMuPDF, which is AGPL-3.0: distributing or network-serving this app may still carry PyMuPDF's obligations unless a commercial PyMuPDF licence is bought or the reader backend is replaced.
