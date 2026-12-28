# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Decimal version numbers `X.Y.Z` (Y and Z go from 0 to 9), not SemVer.

## [0.5.1] - 2026-12-28
### Security
- A confidential research is now read by you and by the agent that started it only. The other agents no longer see it in the lists, the watches, the projects, nor through the answers drawn from it; a project tells them how many researches are left out.

### Changed
- When the money left does not pay for a report, the research ends with an error, no longer with a report written without AI. Nothing read is lost: raise the cap, and resuming goes on from there.
- What a provider bills beyond the worst case expected no longer changes the money set aside for its next calls. A cap reached is raised by the person.

## [0.5.0] - 2026-12-28
### Added
- Whole projects. MCP: `get_project` (state, cost and quality of each research, totals), `ask_project` (one answer from all the finished researches, each source with its research, contradictions told), `get_records` with `project` (all the data, filtered by words, profile and date). A page read by several researches counts as one source.
- Page of a project in the interface: totals, researches, questions.
- Why a research stopped: all the passes made, elements judged sufficient, nothing new, no new query, cap, maximum duration or stop asked. In `get_research`, the reports and the page of the research.
- A cap too low to end with a report is refused before any spending, with the least it takes.
- The real address of the pages is kept, no longer the one of the search engine (Google, Bing, DuckDuckGo, Yahoo). When it cannot be found, the source says so.

### Changed
- A small cap sets aside a brief report instead of a long one: more researches fit.
- What a provider bills beyond the worst case expected is taken into account for its next calls.
- The choice of the pages has more room for models that think, and is made again by halves when the model refuses or fails.

### Fixed
- A research that reached its cap could end without any report. The program now writes one from the facts of the sources, without AI, and says so.
- The warnings about the choice of the pages and about search engines give their exact reason, in clear words in the reports.
- Results of Google through SearXNG were lost since Google changed its addresses in December 2026.

## [0.4.2] - 2026-12-28
### Changed
- Engines: « Ready » is shown only once the service has answered with its present settings, by a test or in a research. Before: « To test ». After an error: « Failing », with the reason. It informs only: a failing service is still tried.

### Fixed
- The test of Browserless said « service unreachable » for every failure. It now tells the true reason, as for the search engines: connection refused, address not found, no answer in time, certificate or token refused, or another service at this address.
- The test of the web archive said that it worked when nothing came back.

## [0.4.1] - 2026-12-27
### Added
- Brief report for agents: answer, key findings, groups, gaps, limits and the sources cited, without the data table.
- A certificate that Scout does not know is named, for AI providers and search engines, with what to do (`ca.crt`). It used to be « does not answer ». A backup model still takes over.
- Warning when only a part of the key findings could be compared with their sources.

### Changed
- MCP server: `get_report` gives the brief report by default. The whole one: `format="markdown"`. The REST API keeps the whole one by default.

### Fixed
- A model that refuses to answer was taken for a wrong answer, and asked the same again. It is now said, and the other pages of the same call are read without the one refused.
- Small differences in an answer (a number in quotes, a capital, an explanation left out) no longer make a whole step fail. In reading, grouping and check, one item that does not fit no longer loses the others.
- A model asked to correct its answer now sees it. An answer cut twice by its limit gets a last, longer try.
- The warnings about reading, grouping and check say why they failed.
- « {done} » was shown as is in the warning about a partial grouping.

## [0.4.0] - 2026-12-27
### Added
- Each call keeps its dollars, the rate of that moment and its euros. They never change afterwards, whatever the rate becomes.
- Rate of the dollar read every day from the European Central Bank, on by default: it replaces the rate typed before. Turn it off in Administration to type your own; a button reads it at once.
- Without an answer of the bank, the last known rate stays, the next try comes an hour later and Administration says so. No research waits.
- Dollars next to the euros in a research and in Spending, in the API and in the MCP server (`cost_usd`). Calls made before this version have no dollars: shown as unknown, never guessed.

## [0.3.0] - 2026-12-27
### Added
- A model for each type of call: reflection, sorting, reading, writing, check. A type without its own keeps the fast or the strong model: nothing changes until you set one.
- A backup model for each type. It takes over when the provider does not answer, has no credit left or refuses the key; the first model is tried again after 5 minutes. The journal of the research says so.
- Exceptions in a profile: another model for some types of call, for this profile only.
- Confidential researches, in the interface, the watches and the MCP server (`confidential`): only the AI providers marked as trusted are used, at every step, backups included. Without one for each type of call, the research is refused. The keywords still go to the search engines.
- Spending by type of AI call, with the errors and the average time; `tests/bench.py` compares them too.
- Warning when the report would be checked by the model that wrote it.

### Changed
- A query on one site that finds nothing in the period asked is made again without the period, before the site is dropped. What is too old is still marked.
- With a backup, a provider that does not answer is tried fewer times.

## [0.2.0] - 2026-12-27
### Added
- First look: a few broad queries before the plan, which now starts from the real words of the subject.
- Links: a page read can lead to the primary source it cites.
- Citations: from the best papers found, Scout goes to those they cite and those that cite them. Retracted papers are marked.
- Check of the report: the answer and each key finding are compared with the passages of the sources they cite. What is not confirmed is marked, with the reason, and its confidence is lowered.
- Facts kept with their exact words, looked up again in the page.
- Pages that carry the same text are recognised and count as one source.
- Method, in the research and in the exported report: queries, pages read, left out or unreadable, nature of the sources, independent sources for each sub-question.
- Profile « Check a claim », and engine for the French company register (age, staff, published accounts).
- A lead of the report becomes a new research in one click.
- « Strategy » part of a profile: first look, neighbouring fields, links, citations, check of the report.
- `tests/bench.py`: real questions to compare two versions or two pairs of models.

### Changed
- Pages are chosen among the results of every query in turn, knowing what is still missing; those turned down come last.
- A preferred site takes at most half of the pages of a pass, any site a third.
- The review between two passes sees what each query brought, and can add a sub-question found on the way. A sub-question without any source gets one more pass; a pass that brings almost nothing new is the last.
- A query without any result is made again once, with fewer words.
- A page that refuses to be read is replaced by the lines of the search engine, with a low trust. A site that refused three times in a row is left alone for 30 days.
- Confidence of a finding: limited by the number, the nature and the independence of its sources.
- Stack Exchange: the whole network and not only Stack Overflow. App Store: four times more reviews, low marks first. Wikipedia and Stack Exchange are read through their API.
- Pages are read by smaller groups, to lose less of each one.
- Texts of the profiles: contrary query, points of view, short synonyms, language of the subject.

### Fixed
- Sources that did not fit in the report could still be cited, and their number was not told.
- The same Reddit thread, translated or not, was read twice.
- A page forgotten by the model in a group was lost: it is read again alone.
- Papers known only by their title no longer take the place of those that can be read.
- Acronyms (VAT, API...) were ignored when choosing the passages of a long page.

## [0.1.0] - 2026-12-26
### Added
- Research in several passes: plan, search, reading of the pages, review of what is missing, sourced report. Every statement carries its sources; a statement without a source is removed.
- Eleven research profiles, all editable: general, exploration, academic, best price, customer reviews, pain points, market, technology, news, app reviews, rules. Each has its method, keywords, engines, sites and data table. New ones can be created.
- Seventeen search engines: SearXNG, Google (web, News, Shopping, Scholar) through Serper, Perplexity, Reddit, Hacker News, Stack Exchange, GitHub, App Store, Wikipedia, OpenAlex, Semantic Scholar, Europe PMC, Crossref, arXiv.
- Reading of difficult pages: site API, direct access, Browserless, Wayback Machine, PDF.
- Data tables (offers, reviews, studies...) checked against the page, sortable, exportable as CSV.
- Spending caps per research, month, token and project, or unlimited; page of the real costs.
- Watches: a research done again every day, week or month, with what changed since the last one; a failed run is tried again and told.
- Alerts to a web address: watch done or failed, question waiting, monthly cap at 80% and 100%.
- Daily copy of the database, safe to back up.
- Options of a research: project, period, country, languages, sites, pages to read, cap.
- Questions about a finished report, answered from its sources and its data.
- MCP server on its own address, with tokens created, changed, renewed and revoked in the interface.
- Interface in French and English, light and dark, phone and computer.
