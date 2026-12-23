"""Made-up site responses, one builder per adapter.

Each builder turns the same plain ``Posting`` values into the shape that kind
of site returns. No text, name or identifier here comes from a real posting.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from html import escape
from math import ceil
from urllib.parse import parse_qsl, urlencode, urlparse

from transport import Routes, reply


@dataclass(frozen=True)
class Posting:
    number: int
    title: str
    text: tuple[str, ...]
    city: str = "Springfield"
    region: str = "Oregon"
    country: str = "United States"
    posted: str = "2026-11-20"
    closes: str | None = None
    employment: str = "Full-time"
    workplace: str = "hybrid"
    requisition: str | None = None
    listed: bool = True
    company: str = "Example Graph Works"
    url: str | None = None

    @property
    def slug(self) -> str:
        return "-".join("".join(c if c.isascii() and c.isalnum() else " "
                                for c in self.title.lower()).split())

    @property
    def html(self) -> str:
        first, *rest = self.text
        items = "".join(f"<li>{escape(line)}</li>" for line in rest)
        return f"<p>{escape(first)}</p>\n<ul class=\"duties\">{items}</ul>"

    @property
    def plain(self) -> str:
        return "\n\n".join(self.text)

    @property
    def location(self) -> str:
        return ", ".join(part for part in (self.city, self.region, self.country) if part)

    @property
    def other(self) -> bool:
        """Each site's second job uses the fields the collector falls back on."""
        return self.number % 100 == 2

    @property
    def req(self) -> str:
        return self.requisition or f"R{self.number}"

    @property
    def uuid(self) -> str:
        return f"{self.number:08x}-0000-4000-8000-00000000abcd"

    def on(self, pattern: str, value: str | None = None) -> str:
        return date.fromisoformat(value or self.posted).strftime(pattern)

    def until(self, pattern: str = "%Y-%m-%d") -> str | None:
        return self.on(pattern, self.closes) if self.closes else None

    @property
    def unix(self) -> int:
        return int(datetime.fromisoformat(self.posted).replace(
            hour=9, tzinfo=timezone.utc).timestamp())


def page(body: str, head: str = "") -> str:
    return (f"<!doctype html><html><head><title>Made-up page</title>{head}</head>"
            f"<body><nav><a href=\"/about\">About</a></nav>{body}</body></html>")


def job_posting(p: Posting, url: str) -> dict:
    return {
        "@context": "https://schema.org", "@type": "JobPosting", "url": url,
        "identifier": {"@type": "PropertyValue", "name": "Example", "value": p.req},
        "title": p.title, "description": p.html, "datePosted": p.posted,
        **({"validThrough": p.closes} if p.closes else {}),
        "employmentType": p.employment.upper().replace("-", "_"),
        **({"jobLocationType": "TELECOMMUTE"} if p.workplace == "remote" else {}),
        "jobLocation": {"@type": "Place", "address": {
            "@type": "PostalAddress", "addressLocality": p.city,
            "addressRegion": p.region, "addressCountry": p.country}},
    }


def listed_types(p: Posting, url: str) -> dict:
    row = job_posting(p, url)
    return {**row, "employmentType": [row["employmentType"], "CONTRACTOR"],
            "jobLocationType": "TELECOMMUTE"} if p.other else row


def linked_posting(p: Posting, url: str) -> dict:
    """The same job inside a @graph, with an @id and a name but no identifier or title."""
    row = job_posting(p, url)
    if not p.other:
        return row
    del row["identifier"]
    row["name"] = row.pop("title")
    return {"@context": row.pop("@context"), "@graph": [{**row, "@id": f"posting-{p.number}"}]}


def ld_json(value) -> str:
    return f'<script type="application/ld+json">{json.dumps(value)}</script>'


# --- Applicant-tracking systems with a JSON API ---------------------------

def greenhouse(source, postings, r: Routes) -> None:
    board = urlparse(source.endpoint).path.split("/")[3]
    host = "job-boards.eu.greenhouse.io" if board == "plos" else "job-boards.greenhouse.io"
    r.get(source.endpoint + "?content=true", reply({"jobs": [{
        "id": p.number, "title": p.title, "content": escape(p.html),
        "absolute_url": (
            f"https://databricks.com/company/careers/open-positions/job?gh_jid={p.number}"
            if board == "databricks" else f"https://{host}/{board}/jobs/{p.number}"),
        "location": {"name": p.location}, "requisition_id": p.req,
        "first_published": f"{p.posted}T09:00:00-05:00",
        "updated_at": "2026-11-29T12:30:00-05:00",
    } for p in postings], "meta": {"total": len(postings)}}))


def lever(source, postings, r: Routes) -> None:
    r.get(source.endpoint + "?mode=json", reply([{
        "id": p.uuid, "text": p.title,
        "hostedUrl": f"https://jobs.lever.co/stardog/{p.uuid}",
        **({} if p.other else {"applyUrl": f"https://jobs.lever.co/stardog/{p.uuid}/apply"}),
        "categories": {"location": p.location, "commitment": p.employment, "team": "Data"},
        "descriptionPlain": p.text[0], "additionalPlain": "\n".join(p.text[1:]),
        "createdAt": p.unix * 1000, "workplaceType": p.workplace,
    } for p in postings]))


def ashby(source, postings, r: Routes) -> None:
    board = urlparse(source.endpoint).path.rsplit("/", 1)[-1]
    r.get(source.endpoint, reply({"apiVersion": "1", "jobs": [{
        "id": p.uuid, "title": p.title,
        "jobUrl": f"https://jobs.ashbyhq.com/{board}/{p.uuid}",
        "applyUrl": f"https://jobs.ashbyhq.com/{board}/{p.uuid}/application",
        **({"descriptionHtml": p.html, "location": None} if p.other
           else {"descriptionPlain": p.plain, "location": p.city}),
        "address": {"postalAddress": {
            "addressLocality": p.city, "addressRegion": p.region,
            "addressCountry": p.country}},
        "isRemote": p.other or p.workplace == "remote", "isListed": p.listed,
        "publishedAt": f"{p.posted}T09:00:00.000+00:00",
        "employmentType": p.employment.replace("-", "").title().replace("time", "Time"),
        "workplaceType": None if p.other else p.workplace.title(),
    } for p in postings]}))


def pinpoint(source, postings, r: Routes) -> None:
    r.get(source.endpoint, reply({"data": [{
        "id": str(p.number), "title": p.title,
        "url": f"https://digitalscience.pinpointhq.com/en/postings/{p.uuid}",
        "description": f"<p>{escape(p.text[0])}</p>",
        "key_responsibilities": "".join(f"<p>{escape(line)}</p>" for line in p.text[1:]),
        "skills_knowledge_expertise": "<ul><li>Careful written notes</li></ul>",
        "benefits": "<p>Made-up benefits</p>",
        "location": {"id": "1", "name": p.location, "city": p.city},
        "deadline_at": f"{p.closes}T23:59:00Z" if p.closes else None,
        "workplace_type": p.workplace, "employment_type_text": p.employment,
        "job": {"requisition_id": p.req, "structure_custom_group_one": (
            {"id": "3706", "name": "Metaphacts"} if p.listed
            else {"id": "9", "name": "Another team"})},
    } for p in postings]}))


def rippling(source, postings, r: Routes) -> None:
    prefix = "https://ats.rippling.com/api/v2/board/topquadrant/jobs/"
    r.get(source.endpoint, reply({
        "items": [{"id": p.uuid, "name": p.title,
                   "url": f"https://ats.rippling.com/topquadrant/jobs/{p.uuid}"}
                  for p in postings],
        "page": 0, "pageSize": 2, "totalItems": len(postings), "totalPages": 1}))
    for p in postings:
        r.get(prefix + p.uuid, reply({
            "uuid": p.uuid, "name": p.title,
            "url": f"https://ats.rippling.com/topquadrant/jobs/{p.uuid}",
            "description": {"company": "<p>A made-up company blurb.</p>", "role": p.html},
            "workLocations": [p.location],
            "employmentType": {"id": None if p.other else "SALARIED_FT",
                               "label": p.employment},
            "createdOn": f"{p.posted}T09:00:00Z", "unlistedFromSearch": False}))


def amazon(source, postings, r: Routes, page_size: int = 2) -> None:
    size = min(100, source.max_records_per_run)
    for offset in range(0, max(len(postings), 1), page_size):
        r.get(source.endpoint, reply({"error": None, "hits": len(postings), "jobs": [
            _amazon_row(p) for p in postings[offset:offset + page_size]]}),
            params={"offset": offset, "result_limit": size})


def _amazon_row(p: Posting) -> dict:
    return {
        "id": p.uuid, "id_icims": str(p.number), "title": p.title,
        "job_path": f"/en/jobs/{p.number}/{p.slug}",
        "description": f"<p>{escape(p.text[0])}</p>",
        "basic_qualifications": "<br/>".join(f"- {escape(line)}" for line in p.text[1:]),
        "preferred_qualifications": "- Patience with made-up data",
        "location": f"US, OR, {p.city}", "normalized_location": p.location,
        "posted_date": p.on("%b ") + str(int(p.on("%d"))) + p.on(", %Y"),
        "job_schedule_type": p.employment.lower(),
    }


def oracle(source, postings, r: Routes, page_size: int = 2) -> None:
    listing = source.endpoint.split("?")[0]
    details = listing.replace("Requisitions", "RequisitionDetails")
    size = min(100, source.max_records_per_run)
    for offset in range(0, max(len(postings), 1), page_size):
        r.get(listing, reply({"items": [{
            "SiteNumber": source.tenant, "Keyword": "knowledge graph",
            "TotalJobsCount": len(postings), "Offset": offset, "Limit": size,
            "requisitionList": [{"Id": str(p.number), "Title": p.title}
                                for p in postings[offset:offset + page_size]],
        }], "count": 1}), params={
            "onlyData": "true", "expand": "requisitionList",
            "finder": f"findReqs;siteNumber={source.tenant},limit={size},offset={offset},"
                      "keyword=knowledge graph,useExactKeywordFlag=false"})
    for p in postings:
        r.get(details, reply({"items": [{
            "Id": str(p.number), "Title": None if p.other else p.title,
            "ExternalDescriptionStr": p.html,
            "PrimaryLocation": p.location,
            "ExternalPostedStartDate": f"{p.posted}T09:00:00+00:00",
            "ExternalPostedEndDate": f"{p.closes}T23:59:00+00:00" if p.closes else None,
            "WorkplaceType": p.workplace.title(), "JobSchedule": p.employment,
        }], "count": 1}), params={
            "onlyData": "true", "expand": "all",
            "finder": f'ById;Id="{p.number}",siteNumber={source.tenant}'})


def workday(source, postings, r: Routes, unavailable=(), listing_errors=(),
            detail_errors=None, page_size: int = 2) -> None:
    parsed = urlparse(source.endpoint)
    target = parsed._replace(query="").geturl()
    query = dict(parse_qsl(parsed.query))
    search = query.pop("searchText", "")
    site = target.rsplit("/", 2)[1]
    size = min(20, source.max_records_per_run)
    paths = {p.number: f"/job/{p.city.replace(' ', '-')}/{p.slug}_{p.req}" for p in postings}
    rows = [{"title": p.title, "externalPath": paths[p.number],
             "locationsText": p.location if p.other else "2 Locations",
             "postedOn": "Posted Today", "bulletFields": [p.req]} for p in postings]
    rows += [{"bulletFields": [req, "Location Negotiable"]} for req in unavailable]
    for offset in range(0, max(len(rows), 1), page_size):
        r.post(target, *(listing_errors if offset == 0 else ()), reply({
            "total": len(rows) if offset == 0 or not search else 0,
            "jobPostings": rows[offset:offset + page_size], "facets": [],
        }), json={"appliedFacets": {key: [value] for key, value in query.items()},
                  "limit": size, "offset": offset, "searchText": search})
    for p in postings:
        r.get(target.removesuffix("/jobs") + paths[p.number],
              *(detail_errors or {}).get(p.number, ()),
              reply({"jobPostingInfo": {
                  "id": p.uuid.replace("-", ""), "jobReqId": p.req,
                  "title": None if p.other else p.title,
                  "externalUrl": f"https://{source.allowed_host}/{site}{paths[p.number]}",
                  "jobDescription": p.html,
                  "location": None if p.other else p.location,
                  "additionalLocations": [], "startDate": p.posted, "endDate": p.closes,
                  "timeType": p.employment.replace("-", " "), "postedOn": "Posted Today",
                  "remoteType": p.workplace.title(),
              }}))


def microsoft(source, postings, r: Routes, page_size: int = 2) -> None:
    pages = max(1, ceil(len(postings) / page_size))
    for number in range(1, pages + 1):
        rows = postings[(number - 1) * page_size:number * page_size]
        r.get(source.endpoint.replace("&page=1&", f"&page={number}&"), reply({
            "posts": [{"data": {
                "ID": p.number, "post_name": p.slug,
                "permalink": (
                    f"https://apply.careers.microsoft.com/careers/job/{p.number}" if p.other
                    else f"https://www.microsoft.com/en-us/research/opportunity/{p.slug}/"),
                "post_content": p.html, "post_title": p.title, "post_status": "publish",
                "post_type": "msr-job-opportunity",
                "post_date_gmt": f"{p.posted if p.other else '2026-11-29'} 09:00:00",
                "meta": {"msr_opportunity_hta": [{"value": (
                    f"https://apply.careers.microsoft.com/careers/job/{p.number}"
                    if p.listed and not p.other else "")}],
                    "msr_opportunity_pubdate": [] if p.other else [{"value": p.posted}]},
                "terms": {"msr-city": [{"name": p.location}],
                          "msr-job-opportunity-type": [{"name": "Researcher"}]},
            }} for p in rows],
            "found_posts": len(postings), "max_num_pages": pages, "page": number}))


def open_university(source, postings, r: Routes, page_size: int = 2) -> None:
    for number in range(max(1, ceil(len(postings) / page_size))):
        rows = postings[number * page_size:(number + 1) * page_size]
        r.post(source.endpoint, reply({"totalJobs": len(postings), "jobSearchResult": [
            {"response": {
                "id": str(p.number), "urlTitle": p.slug, "unifiedStandardTitle": p.title,
                "unifiedStandardStart": p.on("%d/%m/%Y"),
                "unifiedStandardEnd": p.until("%d/%m/%Y"),
                "mfield1": [p.location], "custContractTypeJR": [p.employment],
            }} for p in rows]}), json={
                "keywords": "", "locale": "en_GB", "location": "",
                "pageNumber": number, "sortBy": "date"})
    for p in postings:
        r.get(f"https://{source.allowed_host}/job/{p.slug}/{p.number}-en_GB/", reply(page(
            '<div itemscope itemtype="http://schema.org/JobPosting">'
            f'<h1><span itemprop="title">{escape(p.title)}</span></h1>'
            f'<span itemprop="description">{p.html}</span></div>')))


def ukg(source, postings, r: Routes) -> None:
    board = source.endpoint.split("/JobBoardView/")[0]
    where = [[{"Address": {"City": p.city, "State": {"Name": p.region},
                           "Country": {"Name": p.country}}}] for p in postings]
    size = source.max_records_per_run
    r.post(source.endpoint, reply({"totalCount": len(postings), "opportunities": [
        {"Id": p.uuid, "Title": p.title, "PostedDate": f"{p.posted if p.other else '2026-11-29'}T09:00:00Z",
         "RequisitionNumber": p.req, "Locations": place}
        for p, place in zip(postings, where)]}), json={
            "opportunitySearch": {
                "Top": size, "Skip": 0, "QueryString": "", "Filters": [], "OrderBy": [{
                    "Value": "postedDateDesc", "PropertyName": "PostedDate",
                    "Ascending": False}]}})
    for p, place in zip(postings, where):
        detail = json.dumps({
            "Id": p.uuid, "Title": p.title,
            **({"BriefDescription": p.html} if p.other else {
                "Description": p.html, "Locations": place,
                "PostedDate": f"{p.posted}T09:00:00Z"}),
            "FullTime": p.employment == "Full-time", "RequisitionNumber": p.req})
        r.get(f"{board}/OpportunityDetail?opportunityId={p.uuid}", reply(page(
            "<script>var opportunity = new US.Opportunity."
            f"CandidateOpportunityDetail({detail});</script>")))


def webcruiter(source, postings, r: Routes) -> None:
    r.get(source.endpoint, reply(page(
        '<form><input name="__RequestVerificationToken" type="hidden" '
        'value="made-up-token" /></form>'), Set_Cookie="parity=made-up; Path=/"))
    size = source.max_records_per_run
    urls = {p.number: f"https://{source.tenant}.webcruiter.no/Main/Recruit/Public/"
                      f"{p.number}?language=nb&link_source_id=0" for p in postings}
    r.post(f"https://{source.allowed_host}/api/odvert/companysearch/{source.tenant}", reply({
        "LastFilterQuery": f"(companyIds/any(b: b eq '{source.tenant}'))",
        "Total": len(postings), "Data": [{
            "Id": p.number, "TenantId": source.tenant, "Heading": p.title,
            "Presentation": p.text[0], "OpenAdvertUrl": urls[p.number],
            "Workplace": p.city, "PublishedDate": p.on("%d.%m.%Y"),
            "ApplicationDeadline": "2027-02-01" if p.other else p.until("%d.%m.%Y"), "JobType": "Fast",
        } for p in postings]}), data={
            "page": 1, "pageSize": size, "skip": 0, "take": size,
            "sort[0][field]": "1", "sort[0][dir]": "desc"})
    for p in postings:
        r.get(urls[p.number], reply(page(
            f'<div class="we-editable disabled we-bullets">{p.html}</div>')))


def graphwise(source, postings, r: Routes) -> None:
    urls = {p.number: f"https://graphwise.ai/jobs/{p.slug}/" for p in postings}
    r.get(source.endpoint, reply(page("".join(
        f'<a href="{url}">Read more</a>' for url in urls.values()))))
    r.get("https://graphwise.ai/wp-json/wp/v2/job", reply([{
        "id": p.number, "slug": p.slug, "link": urls[p.number],
        "date": f"{p.posted}T09:00:00", "title": {"rendered": escape(p.title)},
        "content": {"rendered": p.html},
        "toolset-meta": {
            "job-form": {"bamboo-url": {
                "raw": f"https://graphwise.bamboohr.com/careers/{p.number}"}},
            "skills": {"location": {"raw": p.location},
                       "contract-type": {"raw": p.employment}}},
    } for p in postings]), params={
        "per_page": "100", "_fields": "id,slug,link,date,title,content,toolset-meta"})


# --- Career sites read as HTML, XML or embedded data ----------------------

def schema(source, postings, r: Routes) -> None:
    r.get(source.endpoint, reply(page(
        "<h1>Careers</h1>" + ("" if postings else "<p>There are no open positions.</p>"),
        "".join(ld_json(linked_posting(
            p, f"https://{source.allowed_host}/careers/{p.slug}/")) for p in postings))))


def eccenca(source, postings, r: Routes) -> None:
    links = {p.number: f"/about-us/jobs/{p.slug}" for p in postings}
    r.get(source.endpoint, reply(page("".join(
        f'<a href="{path}">Job</a>' for path in links.values()))))
    for p in postings:
        r.get("https://eccenca.com" + links[p.number], reply(page(
            f'<main id="inhalt"><h1>{escape(p.title)}</h1>{p.html}</main>')))


def teamtailor(source, postings, r: Routes, page_size: int = 2) -> None:
    base = f"https://{source.allowed_host}"
    links = {p.number: f"/jobs/{p.number}-{p.slug}" for p in postings}
    pages = max(1, ceil(len(postings) / page_size))
    for number in range(1, pages + 1):
        rows = postings[(number - 1) * page_size:number * page_size]
        body = "".join(f'<a href="{links[p.number]}">{escape(p.title)}</a>' for p in rows)
        if number < pages:
            body += f'<a href="/jobs/show_more?page={number + 1}">Show more</a>'
        r.get(source.endpoint if number == 1 else f"{base}/jobs/show_more?page={number}",
              reply(page(body)))
    for p in postings:
        r.get(base + links[p.number], reply(page(
            f'<main><h1>{escape(p.title)}</h1>'
            f'<div class="max-w-750 prose font-company-body">{p.html}</div></main>')))


def triply(source, postings, r: Routes) -> None:
    links = {p.number: f"/en-US/vacancies/{p.slug}" for p in postings}
    r.get(source.endpoint, reply(page("".join(
        f'<a href="{path}">Vacancy</a>' for path in links.values()))))
    for p in postings:
        r.get("https://triply.cc" + links[p.number], reply(page(
            f'<main><h1>{escape(p.title)}</h1><div id="content" '
            f'class="Vacancies_vacancyContent__x">{p.html}</div></main>')))


def sap(source, postings, r: Routes, page_size: int = 2) -> None:
    links = {p.number: f"/job/{p.city}-{p.slug}/{p.number}/" for p in postings}
    for offset in range(0, max(len(postings), 1), page_size):
        rows = postings[offset:offset + page_size]
        r.get(source.endpoint + (f"&startrow={offset}" if offset else ""), reply(page(
            f"<span>Results {offset + 1} – {offset + len(rows)} of {len(postings)}</span>"
            + "".join(f'<a class="jobTitle-link" href="{links[p.number]}">'
                      f"{escape(p.title)}</a>" for p in rows))))
    for p in postings:
        r.get("https://careers.sap.com" + links[p.number], reply(page(
            '<div itemscope itemtype="http://schema.org/JobPosting">'
            f'<h1><span itemprop="title">{escape(p.title)}</span></h1>'
            f'<meta itemprop="streetAddress" content="{escape(p.location)}">'
            f'<meta itemprop="datePosted" content="{p.on("%a %b %d 00:00:00 UTC %Y")}">'
            f'<span itemprop="description">{p.html}<p>Requisition ID: {p.number} | '
            f'Work Area: Data | Employment Type: {p.employment.replace("-", " ")} | '
            f'#LI-{p.workplace.title()}</p></span>'
            '<div class="compensation-range-transparency">The targeted annual combined '
            'range for this position is 100,000 - 200,000 USD.</div></div>')))


def softgarden(source, postings, r: Routes) -> None:
    base = f"https://{source.allowed_host}"
    links = {p.number: f"/job/{p.number}/{p.slug}?jobDbPVId={p.number}9&l=en"
             for p in postings}
    r.get(source.endpoint, reply(page("".join(
        f'<a href="{escape(path)}">Job</a>' for path in links.values()))))
    for p in postings:
        url = base + links[p.number]
        r.get(url, reply(page("<h1>Vacancy</h1>", ld_json(listed_types(p, url)))))


def refline(source, postings, r: Routes) -> None:
    links = {p.number: f"/499599/{p.number % 10000:04d}/pub/1/index.html" for p in postings}
    r.post("https://apply.refline.ch/499599/search.html?target=search", reply(page(
        "".join(f'<a href="{path}">Job</a>' for path in links.values())
        or "<p>There are no opportunities</p>")), data={"department": "sib", "workplace": "all"})
    for p in postings:
        url = "https://apply.refline.ch" + links[p.number]
        r.get(url, reply(page("<h1>Vacancy</h1>", ld_json(listed_types(p, url)))))


def emply(source, postings, r: Routes) -> None:
    rows = [{"shortId": f"x{p.number}", "titleAsUrl": p.slug, "title": p.title,
             "location": f"Remote, {p.location}" if p.other else p.location,
             "published": f"{p.posted}T09:00:00",
             "deadline": f"{p.closes}T23:59:00" if p.closes else None,
             "number": p.number, "talentPool": False} for p in postings]
    rows += [{"shortId": "xpool", "titleAsUrl": "talent-pool", "title": "Talent pool",
              "talentPool": True}] if rows else []
    r.get(source.endpoint, reply(page(
        "<script>proceedBatch({ vacancies : JSON.parse('" + json.dumps(rows)
        + f"'), count : {len(rows)}}});</script>")))
    for p in postings:
        r.get(f"https://{source.allowed_host}/ad/{p.slug}/x{p.number}", reply(page(
            f'<h1 class="css_headline">{escape(p.title)}</h1>'
            f'<div class="csa_jobadText">{p.html}</div>')))


def peopleadmin(source, postings, r: Routes, page_size: int = 2) -> None:
    base = f"https://{source.allowed_host}"
    pages = max(1, ceil(len(postings) / page_size))
    for number in range(1, pages + 1):
        rows = postings[(number - 1) * page_size:number * page_size]
        url = source.endpoint + (f"&page={number}" if number > 1 else "")
        r.get(url, reply(page(
            f'<h2 id="search-results">View Results ({len(postings)})</h2>'
            + "".join(f'<a href="/postings/{p.number}">{escape(p.title)}</a>' for p in rows)
            + "".join(f'<a href="{escape(source.endpoint.removeprefix(base))}'
                      f'&amp;page={other}">{other}</a>'
                      for other in range(2, pages + 1) if other != number))))
    for p in postings:
        cells = [("Position Title", p.title), ("Vacancy ID", p.req),
                 ("Position Location" if p.other else "Work Location",
                  f"Remote, {p.location}" if p.number % 100 == 3 else p.location),
                 ("Position Type" if p.other else "Full-time/Part-time", p.employment),
                 ("Posting Open Date", p.on("%m/%d/%Y"))]
        if p.closes:
            cells.append(("Application Deadline", p.until("%m/%d/%Y")))
        r.get(f"{base}/postings/{p.number}", reply(page(
            f"<h2>{escape(p.title)}</h2><table>"
            + "".join(f"<tr><th>{name}</th><td>{escape(str(value))}</td></tr>"
                      for name, value in cells)
            + f"<tr><th>Position Summary</th><td>{p.html}</td></tr></table>")))


def selectminds(source, postings, r: Routes) -> None:
    base = f"https://{source.allowed_host}"
    place = "School of Medicine, Stanford, California, United States"
    links = {p.number: f"/jobs/{p.slug}-{p.number}" for p in postings}
    r.get(source.endpoint, reply("", status=307, Location="/jobs/search/7001"))
    r.get(f"{base}/jobs/search/7001", reply(page(
        '<input type="hidden" id="tsstoken" value="made-up-token">'
        '<div data-jsid="7001"></div>'
        '<a data-href="/ajax/jobs/7001/add/location/79">School of Medicine</a>')))
    r.post(f"{base}/ajax/jobs/7001/add/location/79?uid=1", reply(
        {"Status": "OK", "Result": "7002", "UserMessage": str(len(postings))}))
    split = max(1, ceil(len(postings) / 2))
    chunks = [postings[:split], postings[split:]] if len(postings) > 1 else [postings]
    for number, rows in enumerate(chunks, 1):
        query = {"JobSearch.id": "7002", "site-name": "default1696",
                 "include_site": "true", "uid": str(number + 1)}
        if number > 1:
            query["page_index"] = str(number)
        r.post(f"{base}/ajax/content/job_results?{urlencode(query)}", reply({
            "Status": "OK", "Result": (
                '<div class="results_content jResultsContent" data-jsid="7002" '
                'data-location-ids="79">'
                + "".join(f'<div class="job_list_row"><a class="job_link" '
                          f'href="{base}{links[p.number]}">{escape(p.title)}</a>'
                          f'<span class="location">{place}</span></div>' for p in rows)
                + f'<span id="jPaginateNumPages">{len(chunks)}.0</span>'
                  f'<span id="jPaginateCurrPage">{number}</span></div>')}))
    for p in postings:
        r.get(base + links[p.number], reply(page(
            f'<input name="Job.id" value="{p.number}">'
            f'<input name="Job.taleo_job_number" value="{p.number}">'
            f'<h1 class="title">{escape(p.title)}</h1>'
            f'<h4 class="primary_location">{place}</h4>'
            f'<div class="job_description">{p.html}</div>'
            f'<script>var job = {{ location: {{ name: "{place}", id: "79" }} }};</script>')))


def drupal(source, postings, r: Routes) -> None:
    urls = {p.number: f"https://careers.umich.edu/job_detail/{p.number}/{p.slug}"
            for p in postings}
    items = "".join(
        f"<item><title>{escape(p.title)} ({p.number})</title><link>{urls[p.number]}</link>"
        f"<guid>{urls[p.number]}</guid>"
        f"<pubDate>{p.on('%a, %d %b %Y')} 09:00:00 -0500</pubDate>"
        f"<description>{escape(p.text[0])}</description></item>" for p in postings)
    r.get(source.endpoint, reply(
        '<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>'
        "<title>New Career Opportunities at U-M</title>"
        f"<link>https://careers.umich.edu/</link>{items}</channel></rss>",
        content_type="application/rss+xml; charset=utf-8"))
    for p in postings:
        r.get(urls[p.number], reply(page(
            f'<h1>{escape(p.title)}</h1><div class="details-listing '
            f'field_job_description">{p.html}</div>')))


def cnrs(source, postings, r: Routes) -> None:
    links = {p.number: f"/Offres/CDD/UAR76-MADEUP-{p.number}/Default.aspx" for p in postings}
    r.get(source.endpoint, reply(page(
        "<h1>Les offres d'emploi de UAR76 (INIST)</h1>"
        + "".join(f'<a href="{path}">Offre</a>' for path in links.values()))))
    for p in postings:
        r.get("https://emploi.cnrs.fr" + links[p.number], reply(page(
            f'<h1>{escape(p.title)}</h1><div id="CphMain_FullOfferDisplay_Description">'
            f"{p.html}</div>")))


FIRST_PARTY = {
    "amazon-jobs": amazon, "ashby": ashby, "cnrs-unit-detail": cnrs,
    "drupal-rss-detail": drupal, "eccenca": eccenca, "emply": emply,
    "graphwise": graphwise, "greenhouse": greenhouse, "lever": lever,
    "microsoft-research": microsoft, "oracle-recruiting": oracle,
    "peopleadmin": peopleadmin, "pinpoint": pinpoint, "refline": refline,
    "rippling": rippling, "same-site-detail": triply, "schema": schema,
    "selectminds": selectminds, "softgarden": softgarden,
    "successfactors": open_university, "successfactors-rmk-html": sap,
    "teamtailor": teamtailor, "ukg": ukg, "webcruiter": webcruiter,
    "workday": workday, "workday-keyword": workday,
}


# --- Aggregators: ``postings`` holds one list per search query ------------

def arbeitnow(source, postings, r: Routes) -> None:
    pages = postings or [[]]
    total = sum(len(rows) for rows in pages)
    for number, rows in enumerate(pages, 1):
        r.get(f"{source.endpoint}?page={number}", reply({
            "data": [{
                "slug": f"{p.slug}-{p.number}", "title": p.title, "description": p.html,
                "url": p.url or f"https://www.arbeitnow.com/jobs/companies/example/"
                                f"{p.slug}-{p.number}",
                "company_name": p.company, "remote": p.workplace == "remote",
                "location": p.location, "created_at": p.unix, "job_types": [p.employment],
                "tags": ["Data"],
            } for p in rows],
            "links": {"next": f"{source.endpoint}?page={number + 1}"
                      if number < len(pages) else None},
            "meta": {"current_page": number, "last_page": len(pages), "total": total}}))


def himalayas(source, postings, r: Routes) -> None:
    for query, rows in zip(source.source_queries, postings):
        r.get(source.endpoint, reply({"jobs": [{
            "title": p.title, "description": p.html, "companyName": p.company,
            "guid": f"https://himalayas.app/companies/example/jobs/{p.slug}-{p.number}",
            "applicationLink":
                f"https://himalayas.app/companies/example/jobs/{p.slug}-{p.number}",
            "locationRestrictions": [p.country], "pubDate": p.unix,
            "expiryDate": p.unix + 60 * 86400, "employmentType": p.employment,
            "categories": ["Data"], "seniority": ["Senior"], "minSalary": 90000,
            "maxSalary": 120000, "currency": "USD", "salaryPeriod": "annual",
        } for p in rows], "limit": 20, "offset": 0, "totalCount": len(rows)}),
            params={"q": query, "limit": 20, "offset": 0})


def jobicy(source, postings, r: Routes) -> None:
    for query, rows in zip(source.source_queries, postings):
        r.get(source.endpoint, reply({"jobs": [{
            "id": p.number, "url": p.url or f"https://jobicy.com/jobs/{p.number}-{p.slug}",
            "jobTitle": p.title, "jobDescription": p.html, "companyName": p.company,
            "jobGeo": p.country, "pubDate": f"{p.posted} 09:00:00",
            "jobType": [p.employment], "jobIndustry": ["Data Science"],
            "jobExcerpt": p.text[0],
        } for p in rows], "jobCount": len(rows)}), params={"tag": query, "count": 20})


def jooble(source, postings, r: Routes) -> None:
    for query, rows in zip(source.source_queries, postings):
        r.post(f"https://{source.allowed_host}/api/parity-key", reply({"jobs": [{
            "id": p.number, "title": p.title, "snippet": p.html, "company": p.company,
            "link": p.url or f"https://jooble.org/desc/{p.number}?jobAge=5&ckey=made-up",
            "location": p.location, "updated": f"{p.posted}T09:00:00.0000000",
            "type": p.employment, "salary": "$90k - $120k", "source": "example.com",
        } for p in rows], "totalCount": len(rows)}), json={"keywords": query})


def adzuna(source, postings, r: Routes) -> None:
    for query, rows in zip(source.source_queries, postings):
        r.get(source.endpoint, reply({"count": len(rows), "results": [{
            "id": str(p.number), "title": p.title, "description": p.html,
            "company": {"display_name": p.company},
            "redirect_url": f"https://www.adzuna.com/land/ad/{p.number}?se=made-up",
            "location": {"display_name": p.location, "area": ["US", p.region, p.city]},
            "created": f"{p.posted}T09:00:00Z", "contract_type": "permanent",
            "contract_time": p.employment.lower().replace("-", "_"),
            "category": {"label": "IT Jobs", "tag": "it-jobs"}, "salary_min": 90000,
            "salary_max": 120000, "salary_is_predicted": "0",
        } for p in rows]}), params={
            "app_id": "parity-id", "app_key": "parity-key", "what": query,
            "results_per_page": 50, "content-type": "application/json"})


AGGREGATORS = {"adzuna": adzuna, "arbeitnow": arbeitnow, "himalayas": himalayas,
               "jobicy": jobicy, "jooble": jooble}
