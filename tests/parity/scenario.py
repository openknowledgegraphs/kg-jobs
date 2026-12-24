"""What happens on each made-up night, and what each night must show.

Night 1 starts from nothing. Night 2 changes, retires and adds jobs, and some
sites fail. Night 3 runs before most sources are due again. Night 4 loses some
saved state and breaks the last request to almost every site. Night 5 refreshes
one source after every per-source snapshot is lost. On night 6 no site lists a
job.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from responses import AGGREGATORS, FIRST_PARTY, Posting, page
from transport import Reply, Routes, reply
from workspace import NO_PAGE

PLACES = (
    ("Springfield", "Oregon", "United States"), ("Riverton", "Utah", "United States"),
    ("Lakeside", "Ohio", "United States"), ("Fairview", "Texas", "United States"),
)
PREFIX = "first-party-"


# --- Jobs on offer -------------------------------------------------------

def first_postings(index: int, company: str = "Example Graph Works") -> list[Posting]:
    n = 1000 * (index + 1)
    place = [PLACES[(index + step) % len(PLACES)] for step in range(3)]
    return [
        Posting(n + 1, "Knowledge Graph Engineer", (
            "You will build and maintain a knowledge graph for a made-up employer & its partners.",
            "Write SPARQL queries and SHACL shapes for the graph.",
            "Experience with Neo4j or Apache Jena is useful."),
            *place[0], posted=f"2026-11-{10 + index % 15}", company=company,
            closes="2026-12-02" if index % 2 else "2027-01-31",
            workplace=("remote", "hybrid", "onsite")[index % 3]),
        Posting(n + 2, "Senior Ontology Editor (Café Archive)", (
            "You will edit an ontology in OWL and keep its RDF release notes up to date.",
            "Work with the café archive team on Protégé models."),
            *place[1], posted="2026-11-25", employment="Part-time", company=company,
            workplace="onsite"),
        Posting(n + 3, "Payroll Assistant", (
            "You will prepare monthly payroll files and answer questions from colleagues.",
            "Keep tidy spreadsheets and check totals twice each month."),
            *place[2], posted="2026-10-30", company=company),
    ]


def later_postings(index: int, company: str = "Example Graph Works") -> list[Posting]:
    """The next day: one job edited or renamed, sometimes one gone, one new."""

    first, second, third = first_postings(index, company)
    if index % 3 == 0:
        first = replace(first, text=(*first.text, "The team also publishes linked open data."))
    elif index % 3 == 1:
        first = replace(first, title="Lead Knowledge Graph Engineer")
    new = Posting(first.number + 3, "Linked Data Librarian", (
        "You will publish library records as linked data and look after an RDF vocabulary.",
        "Review mappings to SKOS with the metadata team."),
        *PLACES[(index + 3) % len(PLACES)], posted="2026-12-01", company=company,
        employment="Temporary")
    kept = [first] if index % 2 == 0 else [first, second]
    return [*kept, third, new]


def _wrapped(posting: Posting, before: str = "", after: str = "") -> Posting:
    text = ((before,) if before else ()) + posting.text + ((after,) if after else ())
    return replace(posting, text=text)


# Company text that mentions graph terms, around a job that does not need them.
# Only the source's strip markers keep these jobs out of the qualified ones.
BOILERPLATE = {
    "first-party-neo4j": ("We are the home of the knowledge graph and Cypher. About the Role:",
                          "Why Join Neo4j? Work on knowledge graph and SPARQL products."),
    "first-party-stardog": ("Our knowledge graph platform speaks SPARQL. We are looking for", ""),
    "first-party-databricks": ("", "Our Commitment to Diversity and Inclusion covers the "
                                   "knowledge graph and ontology teams."),
}


def _site_postings(key: str, index: int, day: int) -> list[Posting]:
    rows = (first_postings if day == 1 else later_postings)(index)
    if key in BOILERPLATE:
        rows = [_wrapped(row, *BOILERPLATE[key]) for row in rows]
    n = 1000 * (index + 1)
    if key == "first-party-sap":
        # One pay range is clear; the other has no upper bound and must be refused.
        pay = ("Compensation Range Transparency: the targeted annual combined range "
               "for this position is ")
        rows[0] = _wrapped(rows[0], after=pay + "$91,000 - $142,500 (USD). Benefits follow.")
        rows[1] = _wrapped(rows[1], after=pay + "80,000 USD and up. Benefits follow.")
    if key == "first-party-stardog":
        rows[0] = replace(rows[0], workplace="remote")
    if key == "first-party-weaviate":
        twin = replace(rows[0], number=n + 11, title="Vector Graph Developer",
                       workplace="remote", posted="2026-11-20", employment="Full-time")
        rows = [rows[0], twin, replace(twin, number=n + 12),
                replace(twin, number=n + 13, title="Semantic Search Engineer"),
                replace(twin, number=n + 14, title="Graph Data Steward"),
                replace(rows[1], number=n + 15, listed=False)]
    if key == "first-party-wikimedia":
        place = PLACES[2]
        rows += [
            Posting(n + 41, "Data Platform Engineer", (
                "You will run a graph database for a made-up reading service with many users.",
                "You will improve entity resolution between article records."), *place),
            Posting(n + 42, "Office Coordinator", (
                "You will book rooms and greet visitors in a building with a graph database team.",
                "Keep the front desk tidy and answer the telephone."), *place),
            Posting(n + 43, "Finance Partner", (
                "You will plan budgets for the graph database and entity resolution teams.",
                "Prepare quarterly forecasts and explain them clearly."), *place),
            Posting(n + 44, "General Application", (
                "Tell us how you would like to work on our knowledge graph and ontology.",
                "We read every message and reply within two weeks."), *place),
        ]
    if key == "first-party-tigergraph":
        # One requisition advertised twice in one place, and once somewhere else.
        same = replace(rows[0], number=n + 21, requisition="R-SHARED", posted="2026-11-18")
        rows += [same, replace(same, number=n + 22, posted="2026-11-19"),
                 replace(same, number=n + 23, city="Elsewhere")]
    if key == "first-party-metaphacts":
        rows += _requisitions(rows[1], n, day)
    if key == "first-party-w3c":
        rows += [_nationwide(n + 81, "2027-01-19"), _nationwide(n + 82, "2027-01-20")]
    if key == "first-party-relationalai":
        # The same requisition comes back on day 2 under a new number and link.
        rows.append(replace(rows[0], number=n + 30 + day, requisition="R-RETURNING",
                            title="Relational Knowledge Graph Developer", city="Hillcrest"))
    return rows


def _requisitions(like: Posting, n: int, day: int) -> list[Posting]:
    """Two requisitions whose adverts change from day 1 to day 2, and one that stays."""

    closing = replace(like, requisition="R-CLOSING", title="Ontology Release Manager")
    moved = replace(like, requisition="R-MOVED", title="Vocabulary Curator", closes=None)
    hours = replace(like, requisition="R-HOURS", title="Metadata Shift Editor", closes=None)
    dates = ("2027-01-10", "2027-01-20") if day == 1 else (None, None)
    return [
        # Different closing dates keep two adverts apart. Without dates they become
        # one job, with the lower id and the earlier of the two old dates.
        replace(closing, number=n + 52, title="Ontology Release Lead", closes=dates[1]),
        replace(closing, number=n + 51, closes=dates[0]),
        # The advert that gave this job its id goes, and one with a lower number than
        # the other comes. The job keeps its id and shows the advert seen first.
        replace(moved, number=n + 59, title="Vocabulary Curator (Evenings)"),
        replace(moved, number=n + (55 if day == 1 else 57)),
        # Only the employment type differs, which keeps two adverts apart.
        replace(hours, number=n + 61, employment="Full-time"),
        replace(hours, number=n + 62, employment="Part-time"),
    ]


def _nationwide(number: int, closes: str) -> Posting:
    """A remote job that a Himalayas advert can match, apart from its closing date."""

    return Posting(number, f"Remote Thesaurus Editor {number % 10}", (
        "You will edit a thesaurus and an ontology for a made-up standards group.",
        "Publish each release as RDF."), "", "", posted="2026-11-20", closes=closes,
        employment="FULL_TIME", workplace="remote", company="W3C")


def _colliding(n: int) -> list[list[Posting]]:
    """Search results whose ids and links disagree about which job they are."""

    link = f"https://jobicy.com/jobs/{n}-Rights-Metadata-Editor"
    first = Posting(n + 91, "Rights Metadata Editor", (
        "You will describe rights in an ontology for a made-up picture library.",
        "Write SPARQL checks."), *PLACES[0], url=link)
    second = replace(first, number=n + 92, title="Picture Metadata Editor", url=None)
    return [[first, second], [replace(second, url=link.lower())],
            [replace(first, number=n + 93)]]


def _aggregator_postings(key: str, index: int, day: int, queries: int, sites: dict) -> list:
    if key == "arbeitnow":
        return _arbeitnow_pages(index, day, sites)
    rows = (first_postings if day == 1 else later_postings)(index)
    rows = [replace(row, title=f"{row.title} {key.title()}") for row in rows]
    vague = Posting(rows[0].number + 50, f"Data Steward {key.title()}", (
        "You will look after a graph database for a made-up employer and its customers.",
        "You will also improve entity resolution between two record sets."), *PLACES[1])
    booz = [Posting(rows[0].number + 60 + step, "Ontology Analyst", (
        "You will maintain an ontology and RDF data for a made-up client programme.",
        f"Job Number: R0{index:02d}0001"), *PLACES[2], company="Booz Allen Hamilton",
        posted=f"2026-11-{21 + step}") for step in range(2)]
    # The second query repeats a job from the first, as overlapping searches do, but
    # with more text. The first one found is kept.
    again = replace(rows[0], text=(*rows[0].text, "Found again by another search."))
    filled = [rows, [again, vague], booz]
    if key == "jobicy":
        filled += _colliding(rows[0].number)
    if key == "himalayas":
        # Himalayas closes both 60 days after posting; the employer closes one a day later.
        booz += [_nationwide(1000 * (sites["first-party-w3c"] + 1) + 81, ""),
                 _nationwide(1000 * (sites["first-party-w3c"] + 1) + 82, "")]
    return (filled + [[]] * queries)[:queries]


def _arbeitnow_pages(index: int, day: int, sites: dict) -> list[list[Posting]]:
    rows = (first_postings if day == 1 else later_postings)(index)
    n = 1000 * (index + 1)
    stardog = _site_postings("first-party-stardog", sites["first-party-stardog"], day)[0]
    weaviate = _site_postings("first-party-weaviate", sites["first-party-weaviate"], day)
    editor = first_postings(sites["first-party-metaphacts"])[1]

    def advert(offset: int, like: Posting, company: str, **changes) -> Posting:
        return replace(like, number=n + offset, company=company, **changes)

    # Ashby writes the same employment type and place differently.
    weaviate = [replace(row, employment="FullTime", region="", country="") for row in weaviate]

    merges = [
        # Same link as the employer's own page, different words: merged.
        advert(71, stardog, "Stardog", url=f"https://jobs.lever.co/stardog/{stardog.uuid}/apply",
               text=("A shortened advert for a knowledge graph engineer, reposted elsewhere.",)),
        # Same title, place and text, one day apart: merged.
        advert(72, weaviate[3], "Weaviate", posted="2026-11-21"),
        # Two days apart: kept separate.
        advert(73, weaviate[4], "Weaviate", posted="2026-11-22"),
        # Two of the employer's jobs fit equally well: merged with neither.
        advert(74, weaviate[1], "Weaviate"),
        # Otherwise the same as 72, but on site rather than remote: kept separate.
        advert(75, weaviate[3], "Weaviate", workplace="onsite"),
        # Otherwise the same as 72, but part-time: kept separate.
        advert(76, weaviate[3], "Weaviate", employment="PartTime"),
        # Says too little to be published alone. See lose_some_state for its use.
        advert(77, editor, "metaphacts", title="Evening Colleague",
               text=("A shortened advert for a job with a small and friendly team.",)),
    ]
    return [rows, merges]


# --- Nights --------------------------------------------------------------

@dataclass
class Night:
    name: str
    at: str
    routes: Callable[[str], Routes]
    statuses: dict[str, str] = field(default_factory=dict)
    source: str = "all"
    prepare: Callable[[Path], None] = lambda runtime: None
    default: str = "refreshed"
    state_lost: bool = False  # in this night or, not yet restored, in an earlier one


FAILURES = (
    (reply("made-up outage", status=500, content_type="text/plain",
           Retry_After="120"),),
    (Reply(error="ConnectionError"),) * 3,
    (reply("<<not what was asked for", status=200),),
    (reply({"message": "gone"}, status=404),),
    (Reply(error="ReadTimeout"),) * 3,
    (reply("", status=200),),
    (reply("far too long", Content_Length="999999999999"),),
)


def nights(sources) -> list[Night]:
    index = {key: number for number, key in enumerate(sources)}

    def board(key: str, day: int, rows=None, **options) -> Routes:
        source, routes = sources[key], Routes()
        if key in AGGREGATORS:
            queries = len(getattr(source, "source_queries", ()))
            rows = _aggregator_postings(key, index[key], day, queries, index) \
                if rows is None else [[]] * queries
            AGGREGATORS[key](source, rows, routes)
        else:
            if rows is None:
                rows = _site_postings(key, index[key], day)[:source.max_records_per_run]
            FIRST_PARTY[source.adapter.removeprefix("firstparty-")](
                source, rows, routes, **options)
        return routes

    def broken(key: str, day: int, *replies: Reply, first: bool = False) -> Routes:
        routes = board(key, day)
        target = list(routes.replies)[0 if first else -1]
        routes.replies[target] = list(replies)
        routes.partial = True
        return routes

    def first_day(key: str) -> Routes:
        if key == "first-party-sage-publishing":
            return broken(key, 1, reply("made-up outage", status=503), first=True)
        return board(key, 1)

    def second_day(key: str) -> Routes:
        source = sources[key]
        if key == "first-party-accenture":
            return board(key, 2, first_postings(index[key])[:1], unavailable=("R3002",))
        if key == "first-party-crowdstrike":
            # Nine listing pages, seventeen jobs and one retry use the whole budget.
            return board(key, 2, repeated(key, 17),
                         listing_errors=[Reply(error="ConnectionError")])
        if key == "first-party-embl-ebi":
            return broken(key, 2, *[Reply(error="ConnectionError")] * 3, first=True)
        if key == "first-party-linux-foundation":
            return broken(key, 2, reply("made-up outage", status=503), first=True)
        if key == "first-party-artsy":
            return broken(key, 2, reply("<html>not JSON</html>"))
        if key == "first-party-regenstrief-institute":
            return broken(key, 2, reply({"unexpected": []}), first=True)
        if key == "jooble":
            return broken(key, 2, reply({"message": "slow down"}, status=429))
        if key == "adzuna":
            return broken(key, 2, reply({"results": "none"}))
        if key == "first-party-triply":
            return crowded(key, 11)
        if key in CAPPED:
            return crowded(key, source.max_records_per_run + 1)
        return board(key, 2)

    def crowded(key: str, size: int) -> Routes:
        """More jobs than the source's request or record cap allows."""
        routes = board(key, 2, repeated(key, size))
        routes.partial = True
        return routes

    def repeated(key: str, size: int) -> list[Posting]:
        first = first_postings(index[key])[0]
        return [replace(first, number=first.number + 100 + step,
                        title=f"Knowledge Graph Engineer {step}") for step in range(size)]

    def third_day(key: str) -> Routes:
        if key == "arbeitnow":
            # The last page disagrees with the first about how many jobs exist.
            routes = board(key, 2)
            last = list(routes.replies)[-1]
            body = json.loads(routes.replies[last][0].body)
            body["meta"]["total"] += 1
            routes.replies[last] = [reply(body)]
            return routes
        if key in UNBROKEN:
            return board(key, 2)
        if key in UNFORESEEN:
            return broken(key, 2, Reply(error="OSError"), first=True)
        if key == "first-party-w3c":
            return broken(key, 2, reply("moved", status=301, Location="/other-careers"))
        if key == "first-party-crowdstrike":
            # The same jobs with a second retry need one request too many.
            routes = board(key, 2, repeated(key, 17), listing_errors=[
                Reply(error="ConnectionError"), Reply(error="ReadTimeout")])
            routes.partial = True
            return routes
        first = sources[key].adapter in WORKDAY
        return broken(key, 2, *FAILURES[index[key] % len(FAILURES)], first=first)

    def each(status: str, *keys: str) -> dict[str, str]:
        return {key if key in AGGREGATORS else PREFIX + key: status for key in keys}

    kept, waiting, failed = "retained-last-good", "refresh-interval-retained", "isolated-failure"
    not_due = each(waiting, *RETRIED)
    return [
        Night("1 first run", "2026-12-01T03:00:00Z", first_day,
              each(failed, "sage-publishing")),
        Night("2 changes and failures", "2026-12-02T03:00:00Z", second_day,
              each(kept, *RETRIED, "adzuna", "jooble")),
        Night("3 most sources not due", "2026-12-02T09:00:00Z",
              lambda key: board(key, 2), default=waiting, statuses=each(
                  "refreshed", *RETRIED, "adzuna", "arbeitnow", "jobicy", "jooble")),
        Night("4 lost state and broken sites", "2026-12-03T03:00:00Z", third_day,
              default=kept, prepare=lose_some_state, state_lost=True,
              statuses={**dict.fromkeys(UNBROKEN, "refreshed"), **not_due,
                        **each(failed, "tigergraph")}),
        Night("5 one source, snapshots lost", "2026-12-03T05:00:00Z",
              lambda key: board(key, 2), source="first-party-stardog",
              prepare=lose_snapshots, state_lost=True),
        Night("6 nothing listed", "2026-12-04T03:00:00Z",
              lambda key: board(key, 2, rows=[]),
              {**each(waiting, "stardog"), **each(
                  kept, "eccenca", "linux-foundation", "sage-publishing", "topquadrant",
                  "triply", "wikimedia-deutschland")}, state_lost=True),
    ]


# A copy of the state after night 2 goes through the production command at this time.
ENTRY_AT = "2026-12-02T09:00:00Z"
ENTRY_FAILURES = {"jooble": "HTTP 500", "first-party-triply": "invalid source worker result"}


def entry_routes(sources) -> dict[str, Routes]:
    """Night 3 again, but one source fails and one worker process crashes."""

    night = next(night for night in nights(sources) if night.at == ENTRY_AT)
    routes = {key: night.routes(key) for key in sources
              if night.statuses.get(key, night.default) == "refreshed"}
    for key, answer in (("jooble", reply("made-up outage", status=500)),
                        ("first-party-triply", Reply(error="RuntimeError"))):
        routes[key].replies[list(routes[key].replies)[0]] = [answer]
    return routes


# These fail on night 2, are tried again on night 3 and are not due on night 4.
RETRIED = ("artsy", "eccenca", "embl-ebi", "linux-foundation", "regenstrief-institute",
           "topquadrant", "triply")
WORKDAY = ("firstparty-workday", "firstparty-workday-keyword")
CAPPED = ("first-party-topquadrant", "first-party-eccenca")
# On night 4 these fail in a way the collector does not name.
UNFORESEEN = ("first-party-databricks", "jobicy")
UNBROKEN = ("first-party-neo4j", "first-party-weaviate", "himalayas", "adzuna")


def _saved_rows(saved) -> list[dict]:
    return saved["jobs"] if isinstance(saved, dict) else saved


def lose_some_state(runtime: Path) -> None:
    (runtime / "identity-history.json").unlink()
    (runtime / "sources" / "first-party-neo4j.json").unlink()
    (runtime / "sources" / "first-party-tigergraph.json").unlink()
    # Older Jooble rows gave the update date as the posting date.
    path = runtime / "sources" / "jooble.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    for row in _saved_rows(saved):
        row["datePosted"] = row.pop("sourceUpdatedDate")
    path.write_text(json.dumps(saved), encoding="utf-8")
    # No aggregator gives an employer's requisition today. With one in its saved row,
    # advert 77 joins the job that metaphacts itself advertises as R-MOVED.
    path = runtime / "sources" / "arbeitnow.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    advert, = (row for row in _saved_rows(saved) if row["title"] == "Evening Colleague")
    advert["requisitionId"] = "R-MOVED"
    path.write_text(json.dumps(saved), encoding="utf-8")


def lose_snapshots(runtime: Path) -> None:
    shutil.rmtree(runtime / "sources")


def careers_page(request) -> Reply:
    """Most pages answer; some are missing, unreachable or link to a known provider."""

    if request.url.endswith("/moved-careers"):
        return reply(page("<h1>Open positions</h1><p>Nothing today.</p>"))
    kind = sum(request.url.encode()) % 7
    if kind == 4:
        return reply("moved", status=301, Location="/moved-careers")
    if kind == 0:
        return reply("gone", status=404)
    if kind == 1:
        return Reply(error="ReadTimeout")
    if kind == 2:
        return Reply(status=304)
    if kind == 3:
        return reply(page("<h1>Open positions</h1>"
                          "<a href='https://boards.greenhouse.io/made-up'>View jobs</a>"
                          "<a href='https://jobs.lever.co/made-up'>More</a>"))
    return reply(page("<h1>About us</h1><a href='/people'>People</a>"))


def entry_gaps(entry: dict) -> list[str]:
    """Where the production command did not do what ``entry_routes`` prepares."""

    rows = entry["state"]["nightly-run.json"]["sourceResults"]
    failed = {row["sourceKey"]: row["error"] for row in rows
              if row["status"] == "retained-last-good"}
    refreshed = [row for row in rows if row["status"] == "refreshed"]
    return [message for wanted, message in (
        (failed.keys() == ENTRY_FAILURES.keys()
         and all(text in failed[key] for key, text in ENTRY_FAILURES.items()), f"the command should meet two kinds of failure: {failed}"),
        (len(refreshed) == 9, f"the command should refresh nine sources, not {len(refreshed)}"),
        ("careers monitor" in entry["fetches"], "the command should visit careers pages"),
    ) if not wanted]


def gaps(sources, produced: list[dict]) -> list[str]:
    """Where the nights did not exercise what this file says they do."""

    found: list[str] = []

    def expect(condition, message: str) -> None:
        if not condition:
            found.append(message)

    for night, result in zip(nights(sources), produced, strict=True):
        for row in result["state"]["nightly-run.json"]["sourceResults"]:
            wanted = night.statuses.get(row["sourceKey"], night.default)
            expect(row["status"] == wanted, f"{night.name}: {row['sourceKey']} is "
                   f"{row['status']}, not {wanted}: {row['error']}")

    states = [result["state"] for result in produced]
    jobs = [state["jobs.json"]["rows"] for state in states]
    merges = [state["run.json"]["reconciliation"] for state in states]
    published = set().union(*jobs[:3])
    for key, source in sources.items():
        prefix = f"{key}-" if key in AGGREGATORS else f"firstparty:{key}:"
        expect(any(name.startswith(prefix) for name in published),
               f"{key} ({source.adapter}) never published a job")
    adapters = {source.adapter.removeprefix("firstparty-") for key, source in sources.items()
                if key not in AGGREGATORS}
    expect(adapters == set(FIRST_PARTY), f"adapters without a reply builder or a source: "
           f"{sorted(adapters ^ set(FIRST_PARTY))}")

    expect(merges[0]["mergedAggregatorOccurrences"] == 3, "three adverts should merge")
    expect(len(merges[0]["ambiguous"]) == 1, "one advert should have two candidates")
    expect(merges[0]["recurringIdentity"]["mergedRows"] == 5,
           "five rows should merge on their employer requisition")
    for number in (2073, 2075, 2076):
        expect(any(name.endswith(f"-{number}") for name in jobs[0]),
               f"near miss {number} should stay a separate job")

    first, second = jobs[:2]
    expect(first.keys() - second.keys(), "night 2 should retire jobs")
    expect(second.keys() - first.keys(), "night 2 should add jobs")
    returning = second.get("firstparty:first-party-relationalai:25031", {})
    expect(returning.get("canonicalUrl", "").endswith("/25032"),
           "a requisition with a new number should keep its first id")
    seen = second.get("firstparty:first-party-accenture:R3001", {})
    expect(seen.get("firstSeenAt") == produced[0]["at"]
           and seen.get("lastSeenAt") == produced[1]["at"],
           "a job seen twice should keep its first date and move its last")
    unavailable = second.get("firstparty:first-party-accenture:R3002", {})
    expect(unavailable.get("lastSeenAt") == produced[0]["at"],
           "a listed job without its detail page should be retained")
    expect(any(row["classification"] == "review" for row in first.values()),
           "one job should need review")

    curators = "firstparty:first-party-metaphacts:180"
    expect({f"{curators}51", f"{curators}52", f"{curators}55"} <= first.keys(),
           "adverts with different closing dates should stay apart")
    closing, moved = second.get(f"{curators}51", {}), second.get(f"{curators}55", {})
    expect(f"{curators}52" not in second and closing.get("validThrough", "")[:10] == "2027-01-10",
           "adverts that no longer disagree should become one job with the earlier date")
    expect(moved.get("title") == "Vocabulary Curator (Evenings)",
           "a job without its first advert should show the one seen first")
    expect({f"{curators}61", f"{curators}62"} <= first.keys() & second.keys(),
           "adverts with different employment types should stay apart")
    mixed = jobs[3].get(f"{curators}55", {})
    expect(mixed.get("title") == "Vocabulary Curator (Evenings)" and any(
        link["sourceRecordId"] == "evening-colleague-2077"
        for link in mixed["sourceOccurrences"]),
           "an employer's own advert should lead an aggregator's with the same requisition")
    apart = [row["title"] for row in first.values()
             if row["title"].startswith("Remote Thesaurus Editor")]
    expect(sorted(apart) == [f"Remote Thesaurus Editor {end}" for end in (1, 2, 2)],
           f"only the advert with another closing date should stay apart: {apart}")
    dated = [row for row in jobs[3].values() if row["id"].startswith("jooble-")]
    expect(dated and all("sourceUpdatedDate" in row and "datePosted" not in row
                         for row in dated), "old Jooble dates should become update dates")

    linked = {mention["title"] for rows in jobs for row in rows.values()
              for mention in row["catalogMentions"]}
    expect("Apache Jena" in linked and NO_PAGE not in linked,
           f"jobs should link to Apache Jena, and not to {NO_PAGE}, which has no page")

    expect(any(row.get("combinedCompensation") for row in
               states[0]["sources/first-party-sap.json"]["rows"].values()),
           "one job should have a combined pay range")

    budget = produced[1]["fetches"]["first-party-crowdstrike"]
    expect(budget["count"] == budget["cap"], "one source should use its whole budget")
    failures = {row["sourceKey"]: row["error"] for row
                in states[3]["nightly-run.json"]["sourceResults"]}
    expect("request cap" in (failures["first-party-crowdstrike"] or ""),
           "one source should need more than its budget")
    expect(all("unexpected failure" in (failures[key] or "") for key in UNFORESEEN),
           "two failures should be of an unforeseen kind")
    expect(jobs[4].keys() == jobs[3].keys(), "lost snapshots should not lose jobs")
    expect(0 < len(jobs[5]) < 20, "only retained jobs should be left at the end")
    return found
