# Brief — Implementation Gap Observatory

## Question

Which Moroccan laws still wait for the implementing texts (décrets, arrêtés) that make them applicable, for how long, and is the situation improving?

## Method

A citation-based proxy, not a direct reading of implementation:

1. Build the resolved citation graph from `/refs?filter[resolved]=true`, paginated fully. Each edge is a citing act → cited act.
2. Identify **laws** among cited works: the docType read from the href (`loi`, `loi-organique`, `dahir`, `code`, `constitution`, `ordonnance`) or the cited index entry's type. Group by docType + normalized number, so one law republished in several acts is one row.
3. Identify **implementing acts** among citing acts: the citing index entry's French type folded to `décret`, `arrêté`, `dahir` or `décision`.
4. For each law: number of implementing citations (distinct acts, and edges), date of the first one, and delay in days/years from the law's own date (the earliest date seen among its resolved target acts: index entry date, href date, issue date fallback).
5. Flag as **still waiting (candidate)** every law with no implementing citation and an age of at least 3 years at the as-of date.
6. Report median and p90 delay by decade of the law and by the type of the first implementing act, the oldest waiting laws, and a cohort measure (share implemented within 3 years) to ask whether the situation is improving without survivorship bias.

A citation is not proof of implementation, and the absence of a citation is not proof of absence.

## Data used

- Live production corpus API: `https://api.journal.openmoroccangovernment.site` (read-only, GET only).
- `/refs` resolved edges, plus one unresolved probe for the excluded total.
- `/entries/{language}/{number}/{position}` for the metadata of each act appearing in an edge (type, number, date, title, issuer).
- `/issues/{language}/{number}` only as a date fallback.
- `/registry/counts` for corpus scale context.
- JSON:API 1.1, page size 100, `links.next` followed until null. `meta.total` is never treated as final: the corpus pipeline is still running, so data may be empty, partial, or grow between runs.

## Outputs

Written by `sync.py`, deterministic (sorted rows and keys, fixed decimals, no wall-clock timestamps; the as-of date is derived from the data):

- `data/laws.csv` — one row per cited law: identity, title, date, decade, target acts, citations, implementing acts/edges, first implementing date and type, delay, waiting flag, age.
- `data/edges.csv` — every resolved citation edge with its law key, citing act and type, cited act and href.
- `data/implementing_acts.csv` — the citing acts that cited at least one law.
- `data/delays_by_decade.csv` — delay distribution, waiting count and 3-year cohort share per decade.
- `data/delays_by_act_type.csv` — delay distribution by the type of the first implementing act.
- `data/oldest_waiting.csv` — the oldest waiting candidates.
- `data/summary.csv` — run-level counts and metrics.
- `report.md` — the human-readable study.

If the API is unavailable, `sync.py` still exits 0 and writes valid empty outputs; `report.md` says so explicitly. Partial responses are kept and noted, never silently dropped.

## Partners

University constitutional-law departments (Rabat, Casablanca, Marrakech) and parliamentary monitoring NGOs.

## Limits

- **Citation is not implementation.** An act may implement a law without citing it; an act may cite a law without implementing it.
- **Resolved graph only.** Edges naming a work the corpus has not resolved are excluded. A law that no act cites at all never enters the graph, so the waiting list is a lower bound, not a census.
- **The corpus is still being built.** Coverage and resolution change between runs; counts are a snapshot, never final.
- **Identity by docType + number.** Two different works sharing a number would merge; one work with inconsistent numbering would split.
- **Dates come from the index.** An inaccurate entry date propagates into every delay; the as-of date is the latest date observed in the corpus, not today's clock.
- **Types are coarse.** A `dahir` can promulgate rather than implement; an `arrêté` can be routine. The type alone cannot tell.
- **Language editions are separate acts**, so one implementing text can be counted twice across Arabic and French editions; no cross-language deduplication is attempted.
- **First citation, not entry into force.** Delays measure when a law was first cited by an implementing-type act, not when it became applicable; p90 on few laws is unstable.
