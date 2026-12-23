# DeltaXI

DeltaXI is a personal Fantasy Premier League (FPL) helper that runs on your own machine. From your FPL entry ID it reads the public FPL API and shows:

- a squad report: form, fixtures, flags, and each player's purchase, current and sale price
- six strategies applied to your squad: template, differentials, fixture swings, captaincy, chips and mini-league
- your private mini-leagues: ownership, effective ownership, differentials, rank threat and squad comparison

Code computes every number. Claude only writes readable summaries from those numbers, and each one is checked against the facts before it is shown. DeltaXI is read-only: it cannot change your team, and it needs no FPL login.

## Quick start

You need Docker with Compose.

### 1. Find your entry ID

Open your points page on the FPL website. The address contains `/entry/<ID>/event/<gameweek>`. The number after `entry/` is your entry ID.

### 2. Create your settings file

```sh
cp .env.example .env
```

In `.env`, uncomment `DELTAXI_ENTRY_ID` and set it to your ID. This example is made up:

```sh
DELTAXI_ENTRY_ID=1234567
```

### 3. Start the stack

```sh
docker compose up --build
```

Then open <http://localhost:3000>. Use `localhost`, not `127.0.0.1`: the backend accepts browser requests from that address only.

### What happens on first start

The scheduler is on by default. Once `DELTAXI_ENTRY_ID` is set, it starts at once, with no command from you. It fetches the players and fixtures, then your squad, then your mini-leagues, and then builds the report and strategies. The report appears when that first pass finishes. How long that takes depends mostly on how many people are in your leagues.

If the current gameweek has already finished, the scheduler still loads your own squad, but it does not fetch your rivals' squads. To load them, run this once the first pass is over:

```sh
docker compose exec backend python -m app ingest-leagues --force
```

### Running the steps by hand

To decide yourself when FPL is asked, set `DELTAXI_SCHEDULER_ENABLED=false` in `.env`, start the stack, and run these in order from a second terminal:

```sh
docker compose exec backend python -m app refresh-reference
docker compose exec backend python -m app refresh-entry
docker compose exec backend python -m app ingest-leagues
```

| Command | What it does | Options |
| --- | --- | --- |
| `refresh-reference` | Stores players, teams, gameweeks and fixtures | `--force` ignores the 12-hour cache |
| `refresh-entry` | Stores your squad | none |
| `ingest-leagues` | Stores the squads of everyone in your private leagues | `--league <id>`, `--gw <number>`, `--force` |

Each command also rebuilds the report and strategies from what is stored. `--gw` works for an earlier gameweek only if that league's standings for it were already stored.

The commands work with the scheduler on, too. If the same job is already running, the command says so and stops.

### Stopping

`docker compose down` stops the stack and keeps the database. `docker compose down -v` deletes the database as well.

After you change `.env`, run `docker compose up --build` again.

## With or without an Anthropic key

You do not need a key. Everything works except the written text. Where the report summary would be, the screen says:

> No summary: no Anthropic key is set. Add one to the backend settings to get written summaries. Everything else on this page works without it.

A strategy page says the same about its explanation.

To turn the text on, set `ANTHROPIC_API_KEY` in `.env` and run `docker compose up --build` again.

- The default model is `claude-opus-5-5`.
- Text is written on demand, when you open the report or a strategy. The page shows the facts while you wait.
- The facts that the text is written from are sent to Anthropic's API, and the calls are billed to your key.
- Text that does not match the facts gets one correction attempt. If it still does not match, it is thrown away.
- `DELTAXI_NARRATIVE_BUDGET_USD_PER_GW` limits spending per gameweek. The default is 5.00 US dollars. The app adds up the cost from its own price list and starts no new text once the limit is reached. Text already being written can take the total slightly over.

## How it treats the FPL API

DeltaXI uses a public API that is not its own, so it asks for as little as it can.

- All requests go through one client that identifies itself as `DeltaXI/dev personal-fpl-helper`. It keeps no cookies.
- It sends one request at a time, with a random pause of 150 to 250 milliseconds between them.
- After a server error, timeout or connection error it retries after 1, 2 and 4 seconds.
- After a "too many requests" answer it waits as long as FPL asks, or 2, 4, 8 and 16 seconds. It gives up if FPL asks for more than 60 seconds at once or 120 seconds in total.
- Player and team data is cached for 12 hours.
- A rival's squad that is already stored for a gameweek is not fetched again.
- Opening a page sends nothing to FPL. Pages read the local database.

The scheduler checks once a minute what is due, and most checks send nothing:

- Player, team and fixture data is refreshed every 12 hours.
- After a deadline, it asks for your squad every 60 seconds until FPL shows it. After two hours it asks every 10 minutes. Then it fetches the new gameweek.
- A failed step is retried after 5 minutes, a limited number of times.

Only private classic leagues are analysed, up to `DELTAXI_LEAGUE_SIZE_CAP` entries (default 100). Public leagues and larger leagues are skipped, and the leagues screen shows the reason.

The cost in requests of one full refresh:

- 2 for players, teams, gameweeks and fixtures
- 4 for your own squad, the first time in a gameweek, or 5 after a Free Hit if the squad FPL gives back is not stored yet
- for each league, one per page of standings and one per other member whose squad is not stored yet, plus one or two for a member who played Free Hit if the squad FPL gives back to them is not stored yet

For example, a league of 80 takes 81 requests: 2 pages of standings and 79 squads. While the scheduler waits for FPL to show the squads after a deadline, each check is one more request.

## Things worth knowing

- Squads are as of the last deadline. Transfers made since then are not visible in the public API.
- After a gameweek in which you played Free Hit, the report and the strategies use the squad FPL gives back: the one from your last gameweek without a Free Hit, with the bank and team value of that deadline. The report and strategy pages say so. In the league parts of the strategies, a rival who played Free Hit is counted the same way; if their earlier squad is not stored, their Free Hit squad is counted and the page says so. The league screens still show the squads that were fielded in that gameweek, Free Hit squads included.
- Rival squads are read after the deadline. Once a gameweek has finished, or FPL has made its automatic substitutions, they are refused unless you use `--force`. It rebuilds each deadline lineup from FPL's list of substitutions.
- The sale price is computed by DeltaXI from FPL's sell-on rule. It is not a figure FPL publishes.
- If you joined after gameweek 1, the purchase and sale price of players you have held since you joined are unknown, and are left empty.
- The app has no login. Compose publishes every port on `127.0.0.1` only. Do not expose it to a network.

## Settings

Set these in `.env`. All are optional, but nothing is fetched without `DELTAXI_ENTRY_ID`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DELTAXI_ENTRY_ID` | none | Your FPL entry ID |
| `DELTAXI_LEAGUE_SIZE_CAP` | `100` | Leagues with more entries are skipped |
| `DELTAXI_SCHEDULER_ENABLED` | `true` | Refresh data automatically |
| `DELTAXI_TEMPLATE_OWNERSHIP_PCT` | `25.0` | Ownership from which a player is a template player |
| `DELTAXI_DIFFERENTIAL_OWNERSHIP_PCT` | `5.0` | Ownership up to which a player is a differential |
| `DELTAXI_TOUGH_RUN_FDR` | `3.67` | Average fixture difficulty (1 to 5) over the next 3 gameweeks that counts as a tough run |
| `DELTAXI_FIXTURE_SWING_FDR` | `1.0` | Change in average difficulty, last 5 to next 5 gameweeks, that counts as a swing |
| `DELTAXI_MINILEAGUE_CHASE_PTS_PER_GW` | `2.0` | Points needed per gameweek to catch a leader before chasing means taking risks |
| `DELTAXI_CORS_ORIGIN` | `http://localhost:3000` | Address the frontend is opened at |
| `DELTAXI_DATABASE_URL` | set by Compose | PostgreSQL address |
| `DELTAXI_REDIS_URL` | set by Compose | Redis address |
| `DELTAXI_NARRATIVE_MODEL` | `claude-opus-5-5` | Model that writes the text; it needs an entry in the price list |
| `DELTAXI_NARRATIVE_EFFORT` | `medium` | `low`, `medium`, `high`, `xhigh` or `max` |
| `DELTAXI_NARRATIVE_MAX_TOKENS` | `16000` | Output limit for one request, thinking included |
| `DELTAXI_NARRATIVE_TIMEOUT_S` | `120` | Timeout for one request, in seconds |
| `DELTAXI_NARRATIVE_MAX_RETRIES` | `2` | Retries of a failed request |
| `DELTAXI_NARRATIVE_FALLBACKS` | `true` | Let the API answer with another model if this one declines |
| `DELTAXI_NARRATIVE_MAX_CONCURRENT` | `2` | Texts written at the same time |
| `DELTAXI_NARRATIVE_API_ERROR_COOLDOWN_S` | `600` | Seconds to wait after an API error before trying again |
| `DELTAXI_NARRATIVE_BUDGET_USD_PER_GW` | `5.00` | Spending limit per gameweek, in US dollars |
| `DELTAXI_NARRATIVE_PRICES` | built in | Price list per model, as JSON, in US dollars per million tokens |

`ANTHROPIC_API_KEY` has no `DELTAXI_` prefix and no default.

These are read by Compose only:

| Variable | Default | Meaning |
| --- | --- | --- |
| `DELTAXI_FRONTEND_PORT` | `3000` | Port of the frontend on your machine |
| `DELTAXI_BACKEND_PORT` | `8000` | Port of the backend on your machine |
| `DELTAXI_POSTGRES_PORT` | `5432` | Port of PostgreSQL on your machine |
| `DELTAXI_REDIS_PORT` | `6379` | Port of Redis on your machine |
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8000` (follows the backend port) | Address the browser uses for the backend; built into the frontend |

## Development

### Layout

- `backend/`: Python API (under `/api/v1`), ingestion, metrics, strategies and the scheduler
- `frontend/`: Next.js web app
- `scripts/gate.sh`: every check, run by the pre-push hook and by CI
- `docker-compose.yml`: the local stack

`http://localhost:8000/api/v1/health` shows whether the database and Redis are up and when data was last refreshed.

### Stack

Python 3.14.8, FastAPI, Pydantic, SQLModel, HTTPX, the Anthropic SDK 1.13.0, PostgreSQL 18.6, Redis 8.10.2, Node 24.21.0, Next.js 16.4.5, React 19.3.1, TypeScript 6.0.3, Tailwind CSS 4.3.5.

### Tests and checks

The backend tests start their own PostgreSQL and Redis containers, so Docker must be running. You also need [uv](https://docs.astral.sh/uv/) and Node.

```sh
(cd backend && uv sync && uv run pytest)
(cd frontend && npm ci && npm test && npm run lint)
```

The gate runs linting, type checks, tests, the frontend build, secret scans, a dependency vulnerability scan and a duplication check. It also needs [gitleaks](https://github.com/gitleaks/gitleaks) and [osv-scanner](https://google.github.io/osv-scanner/). Install the dependencies as above, then run:

```sh
bash scripts/gate.sh
```

To run the gate before every push, enable the hooks once in your clone. The hook also refuses direct pushes to `main`.

```sh
bash install-hooks.sh
```

## Disclaimer

DeltaXI is not affiliated with, or endorsed by, the Premier League or Fantasy Premier League. It uses the public FPL API. The data belongs to its owners.
