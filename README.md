# Scout

Self-hosted research tool for AI agents: ask a question over MCP, get a sourced report. Each kind of research has its own profile, because finding the best price is not done like reviewing the scientific literature.

## Features
- **Research in several passes**: first look, plan, search, reading of the pages, review of what is missing, new pass, report, check.
- **More than keywords**: it also follows the links of a page back to the primary source, and the citations between papers, backwards and forwards.
- **Profiles**: method, keywords, engines, favourite sites, volume and data table. Twelve are ready (best price, customer reviews, pain points, academic, market, news, fact-checking...), all editable, and you can create yours.
- **Engines**: SearXNG, Google through Serper, Perplexity, Reddit, Hacker News, Stack Exchange, GitHub, App Store, French company register, Wikipedia, OpenAlex, Semantic Scholar, Europe PMC, Crossref, arXiv.
- **Checked results**: a statement without a source is removed; figures and quotes are looked up again in the page; each key finding is compared with the passages it cites, and marked when they do not confirm it.
- **Honest confidence**: pages that copy each other count once, a search excerpt is never worth a page read, and what only sellers say is told.
- **Method shown**: queries, pages read and left out, independent sources behind each sub-question.
- **Watches**: a research done again every day, week or month; each report says what changed. A run that fails is tried again.
- **Alerts**: a JSON POST to the address of your choice when a watch ends or fails, when a question waits, when the monthly cap is near.
- **Projects**: a label gathers the researches, data and costs of a project; one question can be answered from all of them.
- **Costs in euros and dollars**, converted at the European Central Bank rate of the day of each call, read every day; a past cost never changes.
- **Spending caps** per research, month, token and project, checked before each paid call, or unlimited. A cap too low to end is refused at once. A research that reaches its cap ends with a report from what was found; if the money left does not pay for it, it is an error, and it goes on from there once the cap is raised.
- **Access**: one token per agent, read or write, with an optional end date and cap; it can be changed, renewed or revoked.
- **AI models**: any OpenAI-compatible provider. Two are enough, a fast one and a strong one; each type of call (reflection, sorting, reading, writing, check) can have its own, with a backup if the provider is down, and a profile can have its exceptions.
- **Confidential researches**: only the AI providers you trust are used, at every step, or the research is refused, and no other agent can read it. The keywords still go to the search engines.
- Interface in French and English, phone and computer.

## Install
See [`install/docker-compose.yml`](install/docker-compose.yml): one container, two ports, one data folder owned by `1000:1000`.

| Port | Use |
|---|---|
| 4640 | Admin interface and REST API, e.g. `https://scout.example.test` |
| 4641 | MCP server, e.g. `https://scout-mcp.example.test` |

With a reverse proxy, allow requests of at least 120 seconds on both addresses. The interface shows the address of the MCP server by adding `-mcp` to its own name.

First launch: the one-time code to create the password is written in the container logs. Then follow the three steps of the home page: AI models, a web search engine, a token.

Update: `docker compose pull && docker compose up -d`. A research in progress goes on where it was.

| Variable | Use |
|---|---|
| `SCOUT_SECRET_KEY` | Encrypts the API keys stored in the database (`openssl rand -hex 32`). Keep it. |
| `SCOUT_SECURE_COOKIES` | `true` behind HTTPS (default), `false` for plain HTTP |
| `SCOUT_DATA_DIR` | Data folder (default `/data`) |

If your own services (SearXNG, AI gateway...) have a certificate signed by a private authority, put its certificate (PEM) in the data folder, named `ca.crt`. Forgotten password: `docker exec scout scout reset-password`, then restart.

## Back up
Save the data folder, and keep `SCOUT_SECRET_KEY` elsewhere. Every day Scout writes a whole copy of its database in `backup/scout.db`: it is never replaced by a new, empty database. To restore it, stop the container, put it in place of `scout.db`, delete `scout.db-wal` and `scout.db-shm`, start.

## Connect an agent
```sh
claude mcp add --transport http scout https://scout-mcp.example.test/ --header "Authorization: Bearer YOUR_TOKEN"
```
Main tools: `list_profiles`, `start_research`, `get_research`, `get_report`, `get_records`, `ask_research`, `get_project`, `ask_project`, `list_researches`, `list_watches`, `quick_search`, `read_page`.

`get_report` gives agents a brief version by default; `format="markdown"` gives the whole report, `get_records` the data.

## Limits
- Quality depends on the models chosen and on the engines connected: at least one web engine is needed.
- Browserless opens pages in a real browser: Scout makes it refuse private addresses, but keep it on a network that cannot reach your other services.
- A provider that bills more than its announced limits can make a call go slightly over a cap.
- When a provider gives no usage figures, or a call is cut, its cost is estimated on the high side.
- Sites that block robots need Browserless; pages behind a login or a paywall are not read: Scout then keeps the few lines given by the search engine, and says so.
- The check of the report is made by an AI model too: it finds many weak statements, not all of them.

## Development
Python 3.12 (FastAPI, SQLite), React, Vite, TypeScript, Tailwind CSS.

```sh
uv sync
cd web && pnpm install && pnpm build && cd ..
uv run python tests/fake_app.py --port 4648 --data data/fake --seed   # invented data, no network
SCOUT_SECURE_COOKIES=false uv run scout serve --port 4640 --mcp-port 4641
```

Front with hot reload on port 4642: `cd web && pnpm dev`.

## Checks
```sh
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
cd web && pnpm check && pnpm build && e2e/run.sh
```

To compare two versions or two pairs of models on real questions (it calls the real engines and models, and spends): `SCOUT_TOKEN=... uv run python tests/bench.py --url http://localhost:4640 --out new.json`.

## License
MIT
