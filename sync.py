#!/usr/bin/env python3
"""Implementation Gap Observatory.

Which Moroccan laws still wait for the implementing texts (decrees, orders)
that make them applicable, for how long, and whether the situation is
improving -- measured as a citation proxy over the journal.omg.ma corpus.

The corpus api is read-only; this script only issues GET requests.  Outputs
(data/*.csv and report.md) are deterministic: rows and keys are sorted, floats
are written with a fixed number of decimals, and no wall-clock timestamp is
ever written.  "As of" is derived from the dates observed in the data.

Standard library only.
"""

from __future__ import annotations

import csv
import gzip
import json
import os
import statistics
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
REPORT_PATH = ROOT / "report.md"

API = os.environ.get(
    "CORPUS_API", "https://api.journal.openmoroccangovernment.site"
).rstrip("/")
# A pinned corpus dataset (services/datasets of journal.omg.ma), read instead of paginating
# the api when either is set: a directory published with --storage=local (its latest.json),
# or a version served at /dataset/{version}.
DATASET_DIR = os.environ.get("DATASET_DIR")
DATASET_VERSION = os.environ.get("DATASET_VERSION")
PAGE_SIZE = 100
HTTP_TIMEOUT = 90
HTTP_RETRIES = 4
USER_AGENT = (
    "journal-omg-implementation-gap/1.0 "
    "(+https://github.com/openmoroccangovernment/research-implementation-gap)"
)

# A law is "still waiting (candidate)" when no implementing act cites it and it
# is at least this old.  A candidate, never a confirmed gap.
WAITING_YEARS = 3
WAITING_DAYS = 365 * WAITING_YEARS

# DocTypes (as the naming convention or the index entry reads them) that the
# study treats as laws.  The brief names loi and dahir; the rest are the other
# legislative/normative forms the corpus uses.
LAW_DOCTYPES = {
    "loi",
    "loi-organique",
    "dahir",
    "code",
    "constitution",
    "ordonnance",
}

# Citing acts that the study counts as implementing texts.  A dahir can
# promulgate as well as implement, and a decision can interpret; the proxy
# cannot tell these apart, which is a documented limit.
IMPLEMENTING_TYPES = {"decret", "arrete", "dahir", "decision"}

LAW_FIELDS = [
    "law_key",
    "law_doctype",
    "law_number",
    "law_title",
    "law_issuer",
    "law_date",
    "law_decade",
    "target_acts",
    "citations_total",
    "implementing_acts",
    "implementing_edges",
    "first_implementing_date",
    "first_implementing_type",
    "delay_days",
    "delay_years",
    "waiting_candidate",
    "age_days",
    "age_years",
]

EDGE_FIELDS = [
    "law_key",
    "is_law",
    "citing_act",
    "citing_type",
    "citing_date",
    "cited_act",
    "href",
    "target_doctype",
    "target_number",
    "target_date",
]

ACT_FIELDS = [
    "act",
    "act_type",
    "act_date",
    "issue",
    "title",
    "laws_cited",
    "edges",
]

DECADE_FIELDS = [
    "decade",
    "laws",
    "implemented",
    "waiting",
    "median_delay_days",
    "p90_delay_days",
    "median_age_waiting_days",
    "eligible_3y",
    "implemented_within_3y",
    "share_within_3y",
]

TYPE_FIELDS = [
    "act_type",
    "first_citations",
    "median_delay_days",
    "p90_delay_days",
    "total_implementing_acts",
]

WAITING_FIELDS = [
    "rank",
    "law_key",
    "law_title",
    "law_date",
    "age_years",
    "citations_total",
]

SUMMARY_FIELDS = ["metric", "value"]


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------


class FetchError(Exception):
    """A corpus api request that could not be completed."""


def get(
    url: str,
    accept: str = "application/vnd.api+json, application/json;q=0.9",
    retry_404: bool = False,
) -> bytes:
    """GET a document, retrying transient failures."""
    headers = {"Accept": accept, "User-Agent": USER_AGENT}
    retryable = {429, 500, 502, 503, 504}
    if retry_404:
        retryable.add(404)
    last = "no attempt"
    for attempt in range(HTTP_RETRIES):
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            last = "HTTP %s %s" % (exc.code, exc.reason)
            if exc.code not in retryable:
                raise FetchError("%s for %s" % (last, url)) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = "%s: %s" % (type(exc).__name__, exc)
        if attempt + 1 < HTTP_RETRIES:
            time.sleep(1.5 * (attempt + 1))
    raise FetchError("%s for %s" % (last, url))


def get_json(url: str, retry_404: bool = False) -> dict:
    """GET a JSON document, retrying transient failures."""
    try:
        return json.loads(get(url, retry_404=retry_404).decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise FetchError("invalid JSON for %s (%s)" % (url, exc)) from exc


def fetch_all(path: str, params: dict | None = None, notes: list | None = None):
    """Paginate a JSON:API collection following links.next.

    Returns (records, meta_total, ok, notes).  On a failed page it keeps what
    it already has, records the failure and stops -- partial data is usable,
    silently missing data is not.
    """
    notes = notes if notes is not None else []
    query = dict(params or {})
    query.setdefault("page[size]", PAGE_SIZE)
    url = API + path + "?" + urllib.parse.urlencode(query)
    records: list = []
    total = None
    ok = True
    seen = set()
    while url:
        if url in seen:
            notes.append("%s: pagination repeated a URL; stopped" % path)
            break
        seen.add(url)
        try:
            document = get_json(url)
        except FetchError as exc:
            notes.append(
                "%s: stopped after %d records (%s)" % (path, len(records), exc)
            )
            ok = False
            break
        data = document.get("data")
        if isinstance(data, list):
            records.extend(data)
        elif isinstance(data, dict):
            records.append(data)
        meta = document.get("meta") or {}
        if total is None and isinstance(meta.get("total"), int):
            total = meta["total"]
        next_link = (document.get("links") or {}).get("next")
        url = urllib.parse.urljoin(API + "/", next_link) if next_link else None
    return records, total, ok, notes


def fetch_total(path: str, params: dict | None = None, notes: list | None = None):
    """One request, only for a collection's meta.total."""
    notes = notes if notes is not None else []
    query = dict(params or {})
    query.setdefault("page[size]", 1)
    url = API + path + "?" + urllib.parse.urlencode(query)
    try:
        document = get_json(url, retry_404=True)
    except FetchError as exc:
        notes.append("%s: %s" % (path, exc))
        return None
    total = (document.get("meta") or {}).get("total")
    return total if isinstance(total, int) else None


def fetch_entry(act_id: str, notes: list) -> dict | None:
    """The index entry that announced an act, by id (`ar/7567/52`)."""
    segments = [urllib.parse.quote(part, safe="") for part in act_id.split("/")]
    url = API + "/entries/" + "/".join(segments)
    try:
        document = get_json(url, retry_404=True)
    except FetchError as exc:
        notes.append("entries/%s: %s" % (act_id, exc))
        return None
    data = document.get("data")
    if isinstance(data, dict):
        return data.get("attributes") or {}
    return None


def fetch_issue(issue_id: str, cache: dict, notes: list) -> dict | None:
    """An issue's attributes, cached; used as a date fallback."""
    if issue_id in cache:
        return cache[issue_id]
    segments = [urllib.parse.quote(part, safe="") for part in issue_id.split("/")]
    url = API + "/issues/" + "/".join(segments)
    try:
        document = get_json(url, retry_404=True)
    except FetchError as exc:
        notes.append("issues/%s: %s" % (issue_id, exc))
        cache[issue_id] = None
        return None
    data = document.get("data")
    attributes = (data or {}).get("attributes") if isinstance(data, dict) else None
    cache[issue_id] = attributes
    return attributes


# --------------------------------------------------------------------------
# Dataset
# --------------------------------------------------------------------------


class Dataset:
    """A pinned corpus dataset: its manifest, and the tables it carries.

    The rows are the corpus database's own (services/datasets/tables.ts of
    journal.omg.ma); the adapters below turn them back into the api shapes the
    study reads, so the analysis is the same whichever source fed it.
    """

    def __init__(self, manifest: dict, directory: str | None):
        self.manifest = manifest
        self.directory = directory
        self.version = manifest["version"]
        self.as_of = manifest.get("asOf")
        self._tables = {
            entry["name"]: entry for entry in (manifest.get("tables") or [])
        }
        self._rows: dict = {}
        self.missing: set = set()

    def has(self, name: str) -> bool:
        return name in self._tables

    def count(self, name: str) -> int | None:
        """The table's rows, or None when the manifest does not carry it (or a local mirror lacks its file)."""
        if not self.has(name):
            return None
        rows = self.rows(name)
        return None if name in self.missing else len(rows)

    def rows(self, name: str) -> list:
        if name in self._rows:
            return self._rows[name]
        entry = self._tables.get(name)
        if entry is None:
            self._rows[name] = []
            return []
        if self.directory:
            path = os.path.join(self.directory, self.version, entry["file"])
            if not os.path.exists(path):
                # A partial local mirror: the manifest lists the table, the disk does not have it.
                self.missing.add(name)
                self._rows[name] = []
                return []
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                rows = [json.loads(line) for line in handle if line.strip()]
        else:
            url = API + "/dataset/%s/%s" % (
                urllib.parse.quote(self.version, safe=""),
                urllib.parse.quote(entry["file"], safe=""),
            )
            body = get(url, accept="application/gzip")
            rows = [
                json.loads(line) for line in body.decode("utf-8").splitlines() if line.strip()
            ]
        self._rows[name] = rows
        return rows


def load_dataset(notes: list) -> Dataset | None:
    """The pinned dataset, when DATASET_DIR or DATASET_VERSION names one."""
    if DATASET_DIR:
        path = os.path.join(DATASET_DIR, "latest.json")
        try:
            with open(path, encoding="utf-8") as handle:
                manifest = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            notes.append("dataset: %s" % exc)
            return None
        return Dataset(manifest, DATASET_DIR)
    if DATASET_VERSION:
        try:
            manifest = get_json(
                API + "/dataset/" + urllib.parse.quote(DATASET_VERSION, safe="")
            )
        except FetchError as exc:
            notes.append("dataset: %s" % exc)
            return None
        return Dataset(manifest, None)
    return None


def act_id(row: dict) -> str:
    """An act's id, as the api spells it: language/number/position."""
    return "%s/%s/%s" % (row.get("language"), row.get("number"), row.get("position"))


def ref_resource(row: dict) -> dict:
    """A Ref row as the api's ref resource: the edge, its act, its target."""
    target = None
    if (
        row.get("resolvedLanguage") is not None
        and row.get("resolvedNumber") is not None
        and row.get("resolvedPosition") is not None
    ):
        target = "%s/%s/%s" % (
            row["resolvedLanguage"],
            row["resolvedNumber"],
            row["resolvedPosition"],
        )
    relationships = {"act": {"data": {"id": act_id(row)}}}
    if target:
        relationships["target"] = {"data": {"id": target}}
    return {
        "type": "refs",
        "id": row.get("id"),
        "attributes": {
            "language": row.get("language"),
            "issue": row.get("number"),
            "position": row.get("position"),
            "href": row.get("href"),
            "eId": row.get("eId"),
            "term": row.get("term"),
            "targetDoctype": row.get("targetDoctype"),
            "targetNumber": row.get("targetNumber"),
            "targetDate": row.get("targetDate"),
            "resolved": target is not None,
            "createdAt": row.get("createdAt"),
        },
        "relationships": relationships,
    }


def entry_attributes(row: dict) -> dict:
    attributes = dict(row)
    attributes["issue"] = row.get("number")
    return attributes


def load_dataset_corpus(dataset: Dataset, notes: list) -> dict:
    """The corpus the study reads, assembled from a pinned dataset."""
    refs = [ref_resource(row) for row in dataset.rows("refs")]
    resolved = [ref for ref in refs if (ref["attributes"] or {}).get("resolved")]
    unresolved = [ref for ref in refs if not (ref["attributes"] or {}).get("resolved")]
    entries = {act_id(row): entry_attributes(row) for row in dataset.rows("entries")}
    issues = {
        "%s/%s" % (row.get("language"), row.get("number")): dict(row)
        for row in dataset.rows("issues")
    }
    registry = {
        "meta": {
            "spine": {
                "works": dataset.count("akn-works"),
                "expressions": dataset.count("akn-expressions"),
            }
        },
        "rows": None,
    }
    notes.append(
        "dataset %s read from %s"
        % (dataset.version, "a directory" if dataset.directory else "the api")
    )
    return {
        "refs": refs,
        "refs_total": len(resolved),
        "refs_ok": True,
        "unresolved_total": len(unresolved),
        "registry": registry,
        "entries": entries,
        "issues": issues,
        "as_of": to_date(dataset.as_of),
        "corpus_version": dataset.version,
    }


# --------------------------------------------------------------------------
# Parsing helpers
# --------------------------------------------------------------------------


def to_date(value) -> date | None:
    """Parse an ISO date or date-time into a date, or None."""
    if value is None:
        return None
    text = str(value).strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_doctype(value) -> str:
    """`Loi organique` -> `loi-organique`."""
    text = strip_accents(str(value or "")).strip().lower()
    text = " ".join(text.split())
    return text.replace(" ", "-")


def normalize_act_type(value) -> str:
    """Fold the index's French type words onto a small vocabulary."""
    text = strip_accents(str(value or "")).strip().lower()
    text = " ".join(text.split())
    if not text:
        return ""
    if text.startswith("decret"):
        return "decret"
    if text.startswith("arrete"):
        return "arrete"
    if text.startswith("dahir"):
        return "dahir"
    if text.startswith("decision"):
        return "decision"
    if text.startswith("loi"):
        return "loi"
    if text.startswith("ordonnance"):
        return "ordonnance"
    if text.startswith("constitution"):
        return "constitution"
    if text.startswith("code"):
        return "code"
    return normalize_doctype(text)


def normalize_number(value) -> str:
    """`1.06.232` and `1-06-232` are the same number."""
    text = strip_accents(str(value or "")).strip().lower()
    text = text.replace("n°", "").replace("nº", "")
    for char in "./ ":
        text = text.replace(char, "-")
    while "--" in text:
        text = text.replace("--", "-")
    return text.strip("-")


def decade_of(day: date) -> str:
    return "%ds" % (day.year // 10 * 10)


def percentile(values: list, quantile: float) -> float | None:
    """Linear-interpolation percentile (the common n-1 definition)."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    position = quantile * (len(ordered) - 1)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    fraction = position - low
    return ordered[low] + (ordered[high] - ordered[low]) * fraction


def years(days: int | None) -> float | None:
    if days is None:
        return None
    return days / 365.25


# --------------------------------------------------------------------------
# Corpus loading
# --------------------------------------------------------------------------


def load_corpus(notes: list) -> dict:
    """Read the pinned dataset when one is named, else fetch the corpus api."""
    dataset = load_dataset(notes)
    if dataset is not None:
        return load_dataset_corpus(dataset, notes)

    refs, refs_total, refs_ok, _ = fetch_all(
        "/refs", {"filter[resolved]": "true"}, notes
    )

    unresolved_total = None
    registry = None
    if refs_ok or refs:
        unresolved_total = fetch_total(
            "/refs", {"filter[resolved]": "false"}, notes
        )
        try:
            counts = get_json(API + "/registry/counts", retry_404=True)
            registry = {
                "meta": counts.get("meta") or {},
                "rows": len(counts.get("data") or []),
            }
        except FetchError as exc:
            notes.append("registry/counts: %s" % exc)

    entries: dict = {}
    issues: dict = {}
    if refs:
        act_ids = set()
        for ref in refs:
            relationships = ref.get("relationships") or {}
            for side in ("act", "target"):
                data = (relationships.get(side) or {}).get("data")
                if isinstance(data, dict) and data.get("id"):
                    act_ids.add(data["id"])
        for act_id in sorted(act_ids):
            attributes = fetch_entry(act_id, notes)
            if attributes is not None:
                entries[act_id] = attributes
        # Issue dates are only needed when an entry carries no date.
        for act_id in sorted(act_ids):
            attributes = entries.get(act_id) or {}
            if to_date(attributes.get("date")):
                continue
            parts = act_id.split("/")
            if len(parts) >= 2:
                fetch_issue(parts[0] + "/" + parts[1], issues, notes)

    observed = []
    for attributes in entries.values():
        observed.append(to_date(attributes.get("date")))
    for attributes in issues.values():
        if attributes:
            observed.append(to_date(attributes.get("date")))
    for ref in refs:
        observed.append(to_date((ref.get("attributes") or {}).get("createdAt")))
    observed = [day for day in observed if day]
    as_of = max(observed) if observed else None

    return {
        "refs": refs,
        "refs_total": refs_total,
        "refs_ok": refs_ok,
        "unresolved_total": unresolved_total,
        "registry": registry,
        "entries": entries,
        "issues": issues,
        "as_of": as_of,
        "corpus_version": None,
    }


def act_date(act_id: str, entry: dict | None, issues: dict) -> date | None:
    """An act's own date, falling back to its issue's publication date."""
    if entry:
        day = to_date(entry.get("date"))
        if day:
            return day
    parts = act_id.split("/")
    if len(parts) >= 2:
        issue = issues.get(parts[0] + "/" + parts[1])
        if issue:
            return to_date(issue.get("date"))
    return None


# --------------------------------------------------------------------------
# Study
# --------------------------------------------------------------------------


def build_study(corpus: dict) -> dict:
    entries = corpus["entries"]
    issues = corpus["issues"]
    as_of = corpus["as_of"]

    edge_rows = []
    law_groups: dict = {}
    self_citations = 0
    undated_edges = 0

    for edge in corpus["refs"]:
        attributes = edge.get("attributes") or {}
        relationships = edge.get("relationships") or {}
        citing = ((relationships.get("act") or {}).get("data") or {}).get("id")
        target = ((relationships.get("target") or {}).get("data") or {}).get("id")
        if not citing or not target:
            continue

        citing_entry = entries.get(citing)
        target_entry = entries.get(target)
        target_doctype = normalize_doctype(attributes.get("targetDoctype"))
        target_number = normalize_number(attributes.get("targetNumber"))
        if not target_doctype:
            target_doctype = normalize_act_type((target_entry or {}).get("type"))
        if not target_number:
            target_number = normalize_number((target_entry or {}).get("textNumber"))

        if target_doctype and target_number:
            law_key = "%s/%s" % (target_doctype, target_number)
        else:
            law_key = "act/%s" % target
        is_law = target_doctype in LAW_DOCTYPES

        citing_type = normalize_act_type((citing_entry or {}).get("type"))
        citing_date = act_date(citing, citing_entry, issues)
        target_date = to_date(attributes.get("targetDate"))
        if not citing_date:
            undated_edges += 1

        edge_rows.append(
            {
                "law_key": law_key if is_law else "",
                "is_law": is_law,
                "citing_act": citing,
                "citing_type": citing_type,
                "citing_date": citing_date,
                "citing_title": (citing_entry or {}).get("title") or "",
                "cited_act": target,
                "href": attributes.get("href") or "",
                "target_doctype": target_doctype,
                "target_number": target_number,
                "target_date": target_date,
            }
        )

        if not is_law:
            continue

        group = law_groups.setdefault(
            law_key,
            {
                "key": law_key,
                "doctype": target_doctype,
                "number": target_number,
                "target_acts": set(),
                "dates": set(),
                "metadata": [],
                "citing_acts": set(),
                "implementing": {},
                "implementing_edges": 0,
            },
        )
        group["target_acts"].add(target)
        date_candidates = [
            day
            for day in (target_date, act_date(target, target_entry, issues))
            if day
        ]
        for day in date_candidates:
            group["dates"].add(day)
        group["metadata"].append(
            (
                min(date_candidates) if date_candidates else date.max,
                target,
                (target_entry or {}).get("title") or "",
                (target_entry or {}).get("issuer") or "",
            )
        )

        if citing == target:
            self_citations += 1
            continue
        group["citing_acts"].add(citing)
        if citing_type in IMPLEMENTING_TYPES:
            group["implementing"].setdefault(
                citing, {"type": citing_type, "date": citing_date}
            )
            group["implementing_edges"] += 1

    law_rows = []
    for key in sorted(law_groups):
        group = law_groups[key]
        law_date = min(group["dates"]) if group["dates"] else None
        metadata = sorted(group["metadata"], key=lambda item: (item[0], item[1]))
        title = next((item[2] for item in metadata if item[2]), "")
        issuer = next((item[3] for item in metadata if item[3]), "")
        implementing = sorted(
            group["implementing"].items(),
            key=lambda item: (item[1]["date"] or date.max, item[0]),
        )
        first = next(
            ((act_id, value) for act_id, value in implementing if value["date"]),
            None,
        )
        delay_days = None
        if first and law_date:
            delay_days = (first[1]["date"] - law_date).days
        age_days = (as_of - law_date).days if law_date and as_of else None
        waiting = (
            not group["implementing"]
            and age_days is not None
            and age_days >= WAITING_DAYS
        )
        law_rows.append(
            {
                "law_key": key,
                "law_doctype": group["doctype"],
                "law_number": group["number"],
                "law_title": title,
                "law_issuer": issuer,
                "law_date": law_date,
                "law_decade": decade_of(law_date) if law_date else "",
                "target_acts": len(group["target_acts"]),
                "citations_total": len(group["citing_acts"]),
                "implementing_acts": len(group["implementing"]),
                "implementing_edges": group["implementing_edges"],
                "first_implementing_date": first[1]["date"] if first else None,
                "first_implementing_type": first[1]["type"] if first else "",
                "delay_days": delay_days,
                "delay_years": years(delay_days),
                "waiting_candidate": waiting,
                "age_days": age_days,
                "age_years": years(age_days),
            }
        )

    law_rows.sort(
        key=lambda row: (row["law_date"] or date.max, row["law_key"])
    )
    edge_rows.sort(
        key=lambda row: (
            row["law_key"],
            row["citing_date"] or date.max,
            row["citing_act"],
            row["href"],
            row["cited_act"],
        )
    )

    act_rows = build_act_rows(edge_rows)
    by_decade = build_decade_table(law_rows, as_of)
    by_type = build_type_table(law_rows, edge_rows)
    waiting_rows = [
        row
        for row in law_rows
        if row["waiting_candidate"]
    ]
    waiting_rows.sort(key=lambda row: (row["law_date"] or date.max, row["law_key"]))
    oldest_waiting = waiting_rows[:25]

    summary = build_summary(corpus, law_rows, edge_rows, as_of)
    summary["self_citations"] = self_citations
    summary["undated_edges"] = undated_edges
    summary["date_conflict_laws"] = sum(
        1 for group in law_groups.values() if len(group["dates"]) > 1
    )

    return {
        "edges": edge_rows,
        "laws": law_rows,
        "acts": act_rows,
        "by_decade": by_decade,
        "by_type": by_type,
        "oldest_waiting": oldest_waiting,
        "waiting_count": len(waiting_rows),
        "summary": summary,
    }


def build_act_rows(edge_rows: list) -> list:
    acts: dict = {}
    for row in edge_rows:
        if not row["is_law"]:
            continue
        act = acts.setdefault(
            row["citing_act"],
            {
                "act": row["citing_act"],
                "act_type": row["citing_type"],
                "act_date": row["citing_date"],
                "issue": "/".join(row["citing_act"].split("/")[:2]),
                "title": row.get("citing_title") or "",
                "laws": set(),
                "edges": 0,
            },
        )
        act["laws"].add(row["law_key"])
        act["edges"] += 1
    rows = []
    for key in sorted(acts):
        act = acts[key]
        rows.append(
            {
                "act": act["act"],
                "act_type": act["act_type"],
                "act_date": act["act_date"],
                "issue": act["issue"],
                "title": act["title"],
                "laws_cited": len(act["laws"]),
                "edges": act["edges"],
            }
        )
    rows.sort(key=lambda row: (row["act_date"] or date.max, row["act"]))
    return rows


def build_decade_table(law_rows: list, as_of: date | None) -> list:
    decades: dict = {}
    for row in law_rows:
        if not row["law_date"]:
            continue
        bucket = decades.setdefault(
            row["law_decade"],
            {
                "laws": 0,
                "implemented": 0,
                "waiting": 0,
                "delays": [],
                "ages": [],
                "eligible": 0,
                "within3": 0,
            },
        )
        bucket["laws"] += 1
        if row["implementing_acts"]:
            bucket["implemented"] += 1
        if row["delay_days"] is not None and row["delay_days"] >= 0:
            bucket["delays"].append(row["delay_days"])
        if row["waiting_candidate"]:
            bucket["waiting"] += 1
            if row["age_days"] is not None:
                bucket["ages"].append(row["age_days"])
        if as_of and (as_of - row["law_date"]).days >= WAITING_DAYS:
            bucket["eligible"] += 1
            if (
                row["delay_days"] is not None
                and 0 <= row["delay_days"] <= WAITING_DAYS
            ):
                bucket["within3"] += 1
    rows = []
    for decade in sorted(decades):
        bucket = decades[decade]
        share = (
            100.0 * bucket["within3"] / bucket["eligible"]
            if bucket["eligible"]
            else None
        )
        rows.append(
            {
                "decade": decade,
                "laws": bucket["laws"],
                "implemented": bucket["implemented"],
                "waiting": bucket["waiting"],
                "median_delay_days": float(statistics.median(bucket["delays"]))
                if bucket["delays"]
                else None,
                "p90_delay_days": percentile(bucket["delays"], 0.9),
                "median_age_waiting_days": float(statistics.median(bucket["ages"]))
                if bucket["ages"]
                else None,
                "eligible_3y": bucket["eligible"],
                "implemented_within_3y": bucket["within3"],
                "share_within_3y": share,
            }
        )
    return rows


def build_type_table(law_rows: list, edge_rows: list) -> list:
    types: dict = {}
    for row in law_rows:
        act_type = row["first_implementing_type"]
        if not act_type:
            continue
        if row["delay_days"] is None or row["delay_days"] < 0:
            continue
        bucket = types.setdefault(act_type, {"laws": 0, "delays": []})
        bucket["laws"] += 1
        bucket["delays"].append(row["delay_days"])
    # Distinct implementing acts per type, across every law they cite.
    acts_by_type: dict = {}
    for row in edge_rows:
        if row["citing_type"] in IMPLEMENTING_TYPES and row["is_law"]:
            acts_by_type.setdefault(row["citing_type"], set()).add(row["citing_act"])
    rows = []
    for act_type in sorted(types):
        bucket = types[act_type]
        rows.append(
            {
                "act_type": act_type,
                "first_citations": bucket["laws"],
                "median_delay_days": float(statistics.median(bucket["delays"])),
                "p90_delay_days": percentile(bucket["delays"], 0.9),
                "total_implementing_acts": len(acts_by_type.get(act_type, set())),
            }
        )
    return rows


def build_summary(
    corpus: dict, law_rows: list, edge_rows: list, as_of: date | None
) -> dict:
    dated = [row for row in law_rows if row["law_date"]]
    delays = [
        row["delay_days"]
        for row in law_rows
        if row["delay_days"] is not None and row["delay_days"] >= 0
    ]
    waiting = [row for row in law_rows if row["waiting_candidate"]]
    registry_meta = (corpus.get("registry") or {}).get("meta") or {}
    summary = {
        "api": API,
        "api_reachable": bool(corpus["refs"] or corpus["refs_ok"]),
        "as_of": as_of,
        "dataset_version": corpus.get("corpus_version"),
        "refs_edges_loaded": len(edge_rows),
        "refs_edges_total_api": corpus["refs_total"],
        "refs_unresolved_total_api": corpus["unresolved_total"],
        "entries_joined": len(corpus["entries"]),
        "issues_joined": sum(1 for value in corpus["issues"].values() if value),
        "registry_total_api": registry_meta.get("total"),
        "registry_works_api": (registry_meta.get("spine") or {}).get("works"),
        "registry_expressions_api": (registry_meta.get("spine") or {}).get(
            "expressions"
        ),
        "laws_cited": len(law_rows),
        "laws_dated": len(dated),
        "laws_without_date": len(law_rows) - len(dated),
        "laws_implemented": sum(1 for row in law_rows if row["implementing_acts"]),
        "laws_waiting_candidate": len(waiting),
        "delay_observations": len(delays),
        "delay_negative": sum(
            1
            for row in law_rows
            if row["delay_days"] is not None and row["delay_days"] < 0
        ),
        "median_delay_days": float(statistics.median(delays)) if delays else None,
        "median_delay_years": years(statistics.median(delays)) if delays else None,
        "p90_delay_days": percentile(delays, 0.9),
        "p90_delay_years": years(percentile(delays, 0.9)),
        "oldest_waiting_law": (
            waiting[0]["law_key"] if waiting else None
        ),
        "date_conflict_laws": 0,
    }
    return summary


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------


def format_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return "%.2f" % value
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def write_csv(name: str, fieldnames: list, rows: list) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / name
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=fieldnames, lineterminator="\n", extrasaction="ignore"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({field: format_value(row.get(field)) for field in fieldnames})


def write_summary(summary: dict) -> None:
    rows = [
        {"metric": metric, "value": summary[metric]}
        for metric in sorted(summary)
    ]
    write_csv("summary.csv", SUMMARY_FIELDS, rows)


def markdown_cell(value) -> str:
    text = format_value(value) if not isinstance(value, str) else value
    return text.replace("|", "\\|").replace("\n", " ")


def markdown_table(headers: list, rows: list) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(markdown_cell(cell) for cell in row) + " |")
    return "\n".join(lines)


def fmt_int(value) -> str:
    if value is None:
        return "n/a"
    return "{:,}".format(value)


def fmt_years(days) -> str:
    value = years(days)
    if value is None:
        return "n/a"
    return "%.1f y" % value


def write_report(corpus: dict, study: dict, notes: list) -> None:
    summary = study["summary"]
    as_of = corpus["as_of"]
    lines = []
    lines.append("# Implementation Gap Observatory")
    lines.append("")
    lines.append(
        "Which Moroccan laws still wait for the implementing texts (decrees, orders) "
        "that make them applicable, for how long, and whether the situation is improving."
    )
    lines.append("")
    lines.append("## Run")
    lines.append("")
    if corpus.get("corpus_version"):
        lines.append(
            "- Data source: corpus dataset `%s` (pinned; files read %s)"
            % (
                corpus["corpus_version"],
                "from the api" if DATASET_VERSION else "from a directory",
            )
        )
        lines.append(
            "- As of: %s (the pinned snapshot's cut)"
            % (as_of.isoformat() if as_of else "unavailable")
        )
    else:
        lines.append("- Data source: `%s` (read-only)" % API)
        lines.append(
            "- As of: %s (the latest date observed in the corpus, not wall-clock)"
            % (as_of.isoformat() if as_of else "unavailable")
        )
    lines.append(
        "- Resolved citation edges: %s loaded (api total %s); %s unresolved edges excluded"
        % (
            fmt_int(summary["refs_edges_loaded"]),
            fmt_int(summary["refs_edges_total_api"]),
            fmt_int(summary["refs_unresolved_total_api"]),
        )
    )
    lines.append(
        "- Laws cited (resolved targets): %s, %s dated; %s with an implementing citation; "
        "%s still waiting candidates"
        % (
            fmt_int(summary["laws_cited"]),
            fmt_int(summary["laws_dated"]),
            fmt_int(summary["laws_implemented"]),
            fmt_int(summary["laws_waiting_candidate"]),
        )
    )
    if summary["registry_total_api"] is not None:
        lines.append(
            "- Corpus registry: %s documents (%s works, %s expressions)"
            % (
                fmt_int(summary["registry_total_api"]),
                fmt_int(summary["registry_works_api"]),
                fmt_int(summary["registry_expressions_api"]),
            )
        )
    if not summary["api_reachable"]:
        lines.append("")
        lines.append(
            "> **Data source unavailable.** The corpus api could not be reached; the "
            "tables below are empty and this run makes no claim about Moroccan law."
        )
    lines.append("")

    lines.append("## Headline")
    lines.append("")
    if summary["delay_observations"]:
        lines.append(
            "Among the %d laws with a dated implementing citation, the median delay "
            "between the law's date and its first implementing citation is %s "
            "(p90 %s). %d laws have no implementing citation and are at least %d years "
            "old: candidates, not confirmed gaps."
            % (
                summary["delay_observations"],
                fmt_years(summary["median_delay_days"]),
                fmt_years(summary["p90_delay_days"]),
                summary["laws_waiting_candidate"],
                WAITING_YEARS,
            )
        )
    elif summary["laws_waiting_candidate"]:
        lines.append(
            "No law in this run has a dated implementing citation, so no delay "
            "distribution can be reported. %d laws have no implementing citation and "
            "are at least %d years old: candidates, not confirmed gaps."
            % (summary["laws_waiting_candidate"], WAITING_YEARS)
        )
    else:
        lines.append(
            "No law in this run is both uncited by an implementing act and at least "
            "%d years old. That is not evidence that none waits: the resolved citation "
            "graph is thin, and a law that no act cites at all never enters it."
            % WAITING_YEARS
        )
    lines.append("")

    lines.append("## Delay by decade of the law")
    lines.append("")
    if study["by_decade"]:
        rows = [
            [
                row["decade"],
                row["laws"],
                row["implemented"],
                row["waiting"],
                fmt_years(row["median_delay_days"]),
                fmt_years(row["p90_delay_days"]),
                fmt_years(row["median_age_waiting_days"]),
                "%s / %s"
                % (
                    row["implemented_within_3y"],
                    row["eligible_3y"],
                )
                if row["eligible_3y"]
                else "n/a",
                "%.1f%%" % row["share_within_3y"]
                if row["share_within_3y"] is not None
                else "n/a",
            ]
            for row in study["by_decade"]
        ]
        lines.append(
            markdown_table(
                [
                    "Decade",
                    "Laws",
                    "Implemented",
                    "Waiting",
                    "Median delay",
                    "p90 delay",
                    "Median waiting age",
                    "Within 3y / eligible",
                    "Share within 3y",
                ],
                rows,
            )
        )
    else:
        lines.append("No dated law in this run.")
    lines.append("")
    lines.append(
        "The within-3y share is a cohort measure: it only counts laws already at least "
        "three years old at the as-of date, so it is not biased by laws that are simply "
        "too young to have been cited. The median delay is not cohort-corrected and is "
        "subject to survivorship: a law only enters it once some act cites it."
    )
    lines.append("")

    lines.append("## Delay by type of the first implementing act")
    lines.append("")
    if study["by_type"]:
        rows = [
            [
                row["act_type"],
                row["first_citations"],
                fmt_years(row["median_delay_days"]),
                fmt_years(row["p90_delay_days"]),
                row["total_implementing_acts"],
            ]
            for row in study["by_type"]
        ]
        lines.append(
            markdown_table(
                ["First act type", "Laws", "Median delay", "p90 delay", "Distinct acts"],
                rows,
            )
        )
    else:
        lines.append("No law has a dated implementing citation in this run.")
    lines.append("")

    lines.append("## Oldest waiting laws")
    lines.append("")
    if study["oldest_waiting"]:
        rows = [
            [
                index + 1,
                row["law_key"],
                row["law_title"],
                row["law_date"].isoformat() if row["law_date"] else "",
                fmt_years(row["age_days"]),
                row["citations_total"],
            ]
            for index, row in enumerate(study["oldest_waiting"])
        ]
        lines.append(
            markdown_table(
                ["#", "Law", "Title", "Date", "Age", "Citing acts"], rows
            )
        )
    else:
        lines.append(
            "None in this run. That is not evidence that no Moroccan law waits: it "
            "only means no law in the resolved citation graph is both uncited by an "
            "implementing act and older than %d years." % WAITING_YEARS
        )
    lines.append("")

    lines.append("## Is it improving?")
    lines.append("")
    improving = [
        row
        for row in study["by_decade"]
        if row["eligible_3y"] >= 5 and row["share_within_3y"] is not None
    ]
    if len(improving) >= 2:
        first, last = improving[0], improving[-1]
        direction = "higher" if last["share_within_3y"] > first["share_within_3y"] else "lower"
        lines.append(
            "Within this corpus and proxy, the share of laws implemented within three "
            "years is %s for the %s cohort and %s for the %s cohort (%s for the later "
            "decade). With %d and %d eligible laws these are descriptive numbers, not a "
            "trend: corpus coverage, act types and the citation proxy all change across "
            "decades."
            % (
                "%.1f%%" % first["share_within_3y"],
                first["decade"],
                "%.1f%%" % last["share_within_3y"],
                last["decade"],
                direction,
                first["eligible_3y"],
                last["eligible_3y"],
            )
        )
    else:
        lines.append(
            "Not answerable in this run: too few dated laws per decade to compare "
            "cohorts. The corpus' citation graph is still sparse, so no direction is "
            "claimed."
        )
    lines.append("")

    lines.append("## Data availability")
    lines.append("")
    if notes:
        for note in notes:
            lines.append("- %s" % note)
    else:
        lines.append("- Every requested corpus endpoint answered.")
    lines.append("")
    lines.append(
        "Entries were joined per act id (not by paginating all 200k+ index entries); "
        "issue dates were fetched only as a fallback when an entry had no date."
    )
    lines.append("")

    lines.append("## Limits")
    lines.append("")
    for item in [
        "A citation is not proof of implementation, and the absence of a citation is "
        "not proof of absence. An act may implement a law without citing it, and an act "
        "may cite a law without implementing it.",
        "Only resolved edges are studied. Edges naming a work the corpus has not "
        "resolved are excluded (their api total is in summary.csv). A law that no act "
        "cites at all never appears in the graph, so the waiting list can only contain "
        "laws that are cited by something -- and the true number of waiting laws is "
        "therefore at least as large as the list, not equal to it.",
        "The corpus pipeline is still running: data may be partial now and grow "
        "between runs. Never read meta.total as final.",
        "Law identity is grouped by cited docType and normalized number, as the naming "
        "convention spells it; one law republished in several acts is one row, and two "
        "different works sharing a number would merge.",
        "The law's own date is the earliest date seen among its resolved target acts "
        "(index entry date, href date, issue date fallback). An inaccurate index date "
        "propagates into every delay.",
        "Implementing acts are identified by the citing index entry's French type "
        "(décret, arrêté, dahir, décision). A dahir can promulgate rather than "
        "implement, and an arrêté can be routine; the type alone cannot tell.",
        "Arabic and French editions are separate stored acts, so the same "
        "implementing text can be counted twice; act ids are kept as the unit of "
        "citation and no cross-language deduplication is attempted.",
        "Delays measure the first citation, not entry into force, and p90 on a handful "
        "of laws is unstable.",
        "The as-of date is derived from the latest date observed in the corpus, not "
        "from today's clock; a stale corpus makes waiting laws look younger.",
    ]:
        lines.append("- %s" % item)
    lines.append("")

    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


def write_outputs(corpus: dict, study: dict, notes: list) -> None:
    write_csv("laws.csv", LAW_FIELDS, study["laws"])
    write_csv("edges.csv", EDGE_FIELDS, study["edges"])
    write_csv("implementing_acts.csv", ACT_FIELDS, study["acts"])
    write_csv("delays_by_decade.csv", DECADE_FIELDS, study["by_decade"])
    write_csv("delays_by_act_type.csv", TYPE_FIELDS, study["by_type"])
    write_csv("oldest_waiting.csv", WAITING_FIELDS, [
        {
            "rank": index + 1,
            "law_key": row["law_key"],
            "law_title": row["law_title"],
            "law_date": row["law_date"],
            "age_years": row["age_years"],
            "citations_total": row["citations_total"],
        }
        for index, row in enumerate(study["oldest_waiting"])
    ])
    write_summary(study["summary"])
    write_report(corpus, study, notes)


def main() -> int:
    notes: list = []
    corpus = load_corpus(notes)
    study = build_study(corpus)
    write_outputs(corpus, study, notes)
    summary = study["summary"]
    print(
        "implementation-gap: %s resolved edges, %s laws, %s waiting candidates, as of %s"
        % (
            summary["refs_edges_loaded"],
            summary["laws_cited"],
            summary["laws_waiting_candidate"],
            summary["as_of"] or "unavailable",
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
