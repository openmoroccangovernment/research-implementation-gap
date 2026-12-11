# Implementation Gap Observatory

Which Moroccan laws still wait for the implementing texts (decrees, orders) that make them applicable, for how long, and whether the situation is improving.

## Run

- Data source: `https://api.journal.openmoroccangovernment.site` (read-only)
- As of: 2026-12-11 (the latest date observed in the corpus, not wall-clock)
- Resolved citation edges: 269 loaded (api total 269); 3,305 unresolved edges excluded
- Laws cited (resolved targets): 3, 3 dated; 3 with an implementing citation; 0 still waiting candidates
- Corpus registry: 246,354 documents (176,817 works, 202,956 expressions)

## Headline

Among the 3 laws with a dated implementing citation, the median delay between the law's date and its first implementing citation is 7.0 y (p90 9.7 y). 0 laws have no implementing citation and are at least 3 years old: candidates, not confirmed gaps.

## Delay by decade of the law

| Decade | Laws | Implemented | Waiting | Median delay | p90 delay | Median waiting age | Within 3y / eligible | Share within 3y |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1990s | 2 | 2 | 0 | 7.0 y | 9.7 y | n/a | 0 / 2 | 0.0% |
| 2000s | 1 | 1 | 0 | 7.0 y | 7.0 y | n/a | 0 / 1 | 0.0% |

The within-3y share is a cohort measure: it only counts laws already at least three years old at the as-of date, so it is not biased by laws that are simply too young to have been cited. The median delay is not cohort-corrected and is subject to survivorship: a law only enters it once some act cites it.

## Delay by type of the first implementing act

| First act type | Laws | Median delay | p90 delay | Distinct acts |
| --- | --- | --- | --- | --- |
| dahir | 3 | 7.0 y | 9.7 y | 4 |

## Oldest waiting laws

None in this run. That is not evidence that no Moroccan law waits: it only means no law in the resolved citation graph is both uncited by an implementing act and older than 3 years.

## Is it improving?

Not answerable in this run: too few dated laws per decade to compare cohorts. The corpus' citation graph is still sparse, so no direction is claimed.

## Data availability

- Every requested corpus endpoint answered.

Entries were joined per act id (not by paginating all 200k+ index entries); issue dates were fetched only as a fallback when an entry had no date.

## Limits

- A citation is not proof of implementation, and the absence of a citation is not proof of absence. An act may implement a law without citing it, and an act may cite a law without implementing it.
- Only resolved edges are studied. Edges naming a work the corpus has not resolved are excluded (their api total is in summary.csv). A law that no act cites at all never appears in the graph, so the waiting list can only contain laws that are cited by something -- and the true number of waiting laws is therefore at least as large as the list, not equal to it.
- The corpus pipeline is still running: data may be partial now and grow between runs. Never read meta.total as final.
- Law identity is grouped by cited docType and normalized number, as the naming convention spells it; one law republished in several acts is one row, and two different works sharing a number would merge.
- The law's own date is the earliest date seen among its resolved target acts (index entry date, href date, issue date fallback). An inaccurate index date propagates into every delay.
- Implementing acts are identified by the citing index entry's French type (décret, arrêté, dahir, décision). A dahir can promulgate rather than implement, and an arrêté can be routine; the type alone cannot tell.
- Arabic and French editions are separate stored acts, so the same implementing text can be counted twice; act ids are kept as the unit of citation and no cross-language deduplication is attempted.
- Delays measure the first citation, not entry into force, and p90 on a handful of laws is unstable.
- The as-of date is derived from the latest date observed in the corpus, not from today's clock; a stale corpus makes waiting laws look younger.
