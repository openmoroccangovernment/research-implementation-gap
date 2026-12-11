# Implementation Gap Observatory

Which Moroccan laws still wait for the implementing texts (décrets, arrêtés) that make them applicable, for how long, and whether the situation is improving.

This is a citation-based proxy over the open Moroccan legal corpus served by journal.omg.ma. It is not a legal opinion and it cannot prove that a law is unimplemented: it measures which laws are cited by implementing-type acts, and which are not.

See [BRIEF.md](BRIEF.md) for the question, method, partners and limits, and [report.md](report.md) for the latest study.

## Run

Python 3.12, standard library only, no dependencies:

```sh
python sync.py
```

The corpus API defaults to production; override it for another instance:

```sh
CORPUS_API=http://localhost:8000 python sync.py
```

Or read a pinned corpus dataset instead of paginating the API (the dataset's manifest names its version, which the run records as `dataset_version` in `data/summary.csv` and in the report):

```sh
DATASET_VERSION=v20261211T014500Z python sync.py   # through /dataset/{version}
DATASET_DIR=/tmp/datasets python sync.py            # a local publication (its latest.json)
```

The run is read-only against the API. It writes `data/*.csv` and `report.md` deterministically: re-running on unchanged data produces no diff. If the API is unavailable it still exits 0 with valid empty outputs and an explicit note in the report.

## Data source

`https://api.journal.openmoroccangovernment.site` — the JSON:API 1.1 corpus of the Moroccan Bulletin officiel (issues, index entries, texts, citation edges, registry). The study uses the resolved citation edges (`/refs`), joins `/entries` metadata for the acts they mention, falls back to `/issues` for dates, and reads `/registry/counts` for scale. The corpus pipeline is still running, so data may be partial and grows between runs.

## Layout

```
sync.py                       fetch, study, write outputs
BRIEF.md                      question, method, data, outputs, partners, limits
report.md                     generated study
data/                         generated CSVs
  laws.csv                    one row per cited law
  edges.csv                   resolved citation edges
  implementing_acts.csv       citing acts that cited a law
  delays_by_decade.csv        delay distribution per law decade
  delays_by_act_type.csv      delay distribution per first act type
  oldest_waiting.csv          oldest waiting candidates
  summary.csv                 run-level counts
.github/workflows/sync.yml     daily sync + commit of data/ and report.md
backoffice.json               payload for the journal.omg.ma research page entry
```
