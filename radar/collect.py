"""Daily collector: fetch -> filter -> verify -> de-duplicate -> save.  Standard library only."""
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "data" / "jobs.json"
CAIRO = ZoneInfo("Africa/Cairo")
UA = "JobRadar/1.0 (personal job search)"
UTC = dt.timezone.utc

# Sites whose pages we never fetch automatically (their rules or bot protection).
NO_FETCH = ("linkedin.com", "wuzzuf.net", "indeed.com", "glassdoor.com", "facebook.com")

CITIES = {
    "10th of Ramadan": r"10th (of )?ramadan|tenth of ramadan|العاشر من رمضان",
    "6th of October": r"6th (of )?october|sixth of october|السادس من (أ|ا)كتوبر|6 (أ|ا)كتوبر",
    "Sadat City": r"sadat city|مدينة السادات",
    "Alexandria": r"alexandria|الإسكندرية|الاسكندرية",
    "Giza": r"\bgiza\b|الجيزة|smart village|sheikh zayed",
    "Cairo": r"\bcairo\b|القاهرة|heliopolis|nasr city|maadi",
}
SPECS = {
    "Mechanical / Power": r"mechanic|power plant|thermal|ميكانيك",
    "Maintenance": r"maintenance|reliability|صيانة",
    "Manufacturing / Production": r"manufactur|production|plant|factory|quality|إنتاج|انتاج",
    "HVAC / MEP": r"\bhvac\b|\bmep\b|air.?condition|تكييف",
    "Field Service": r"field (service|engineer)|commissioning",
    "Energy": r"energy|renewable|oil (and|&) gas|petroleum",
    "Automotive": r"automotive|vehicle|سيارات",
    "Industrial": r"industrial|lean|supply chain|process engineer",
}

INTERN = r"\bintern(ship)?s?\b|\bco-?op\b|تدريب"
TRAINING = r"\btrainee\b|(industrial|summer|winter) training|training program"
GRADUATE = r"graduate (engineer(ing)? )?(development )?(program|trainee|scheme)|graduates? program|early career program|management trainee"
ENGINEERING = r"engineer|mechanic|maintenance|manufactur|production|\bhvac\b|\bmep\b|technical|هندس|مهندس"
# Titles that are clearly another discipline, unless the title also says mechanical.
OTHER_FIELD = (r"software|developer|data (scien|analy|engineer)|\bai\b|devops|network|telecom|civil|architect|"
               r"interior|\bhr\b|human resources|recruit|sales|marketing|account|finance|legal|medical|pharma|"
               r"electrical(?!.*mechanic)|electronics|cyber|\bit\b|media|content")
SENIOR = r"\b(senior|sr\.?|manager|lead|head|director|principal|supervisor)\b"
CLOSED = (r"no longer accepting applications|this (job|position|vacancy) (is|has been) (closed|filled|expired|no longer)"
          r"|job (is )?expired|applications? (are |is )?(now )?closed|no longer available")


def now_utc():
    return dt.datetime.now(UTC)


def parse_date(value):
    """ISO date/datetime -> aware UTC datetime, or None. A bare date counts from 00:00 Cairo (strictest)."""
    if not value or not isinstance(value, str):
        return None
    value = value.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return dt.datetime.fromisoformat(value).replace(tzinfo=CAIRO).astimezone(UTC)
        d = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=UTC)).astimezone(UTC)
    except ValueError:
        return None


def strip_html(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def classify(title, description="", why=None):
    """Return {type, specializations, final_year, eligibility} or None (reason appended to `why`)."""
    def no(reason):
        if why is not None:
            why.append(reason)
    t, body = title.lower(), f"{title}. {description}".lower()
    if re.search(GRADUATE, t):
        kind = "Graduate Program"
    elif re.search(INTERN, t):
        kind = "Internship"
    elif re.search(TRAINING, t):
        kind = "Training / Trainee"
    else:
        return no("Not an internship, trainee or graduate program")
    if re.search(SENIOR, t) and kind != "Graduate Program" and not re.search(r"management trainee", t):
        return no("Senior or management role")
    if re.search(OTHER_FIELD, t) and not re.search(r"mechanic|ميكانيك", t):
        return no("Another discipline (by job title)")
    if not (re.search(ENGINEERING, t) or re.search(r"engineering (student|faculty|degree|graduate)|"
                                                    r"(b\.?sc|bachelor)[^.]{0,60}engineering|mechanical", body)):
        return no("No engineering or mechanical link found")
    if re.search(r"\b([3-9]|1\d)\+? ?(-\s?\d+ )?years?( of)? (\w+ ){0,2}experience", body):
        return no("Asks for 3+ years of experience")
    # Graduation years stated next to "graduat..." / "class of": reject if 2027 is not among them.
    years = set()
    for m in re.finditer(r"(graduat\w*|class of)[^.;]{0,70}", body):
        years.update(re.findall(r"20[2-3]\d", m.group(0)))
    if years and "2027" not in years:
        return no("Graduation year " + ", ".join(sorted(years)) + " only, not 2027")
    final = bool("2027" in years or re.search(
        r"final[- ]year|senior (year )?(engineering )?students?|senior[- ]year|last year (of )?(study|college|university)", body))
    mech_named = re.search(r"\bmechanical\b|ميكانيك", body)
    specs = [name for name, rx in SPECS.items() if re.search(rx, t) or (name == "Mechanical / Power" and mech_named)]
    sentences = re.split(r"(?<=[.!?])\s+|\s•\s", description)
    elig = [s.strip() for s in sentences if re.search(
        r"student|graduat|bachelor|b\.?sc|faculty|year of study|class of", s, re.I)][:2]
    eligibility = " ".join(elig)[:300] or "Not stated in the text we received. Check the posting."
    if re.search(r"(3rd|third)[- ]year", body) and not final:
        eligibility = "WARNING: mentions 3rd-year students. " + eligibility
    degree_listed = re.search(r"(mechatronic|electrical|electronic|civil|chemical|computer)s?[^.]{0,40}engineering"
                              r"|engineering[^.]{0,20}(mechatronic|electrical|civil|chemical|computer)", body)
    if degree_listed and not mech_named:
        eligibility = "WARNING: the listed degrees may not include Mechanical. " + eligibility
    if re.search(r"fresh(ly)? (engineering )?grad|recent (engineering )?grad", body) and not final \
            and not re.search(r"\bstudents?\b", body):
        eligibility = "WARNING: asks for graduates, not current students. " + eligibility
    return {"type": kind, "specializations": specs or ["General Engineering"],
            "final_year": final, "eligibility": eligibility}


def city_of(text):
    for name, rx in CITIES.items():
        if re.search(rx, text or "", re.I):
            return name
    return "Other / Egypt"


def fetch(url, headers=None, limit=2_000_000):
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("not a web link")
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(limit).decode("utf-8", "replace")


def fetch_json(url, headers=None):
    return json.loads(fetch(url, headers, limit=10_000_000))


# ---------- sources ----------

def jsearch_endpoint(key):
    """OpenWeb Ninja keys start with 'ak_'; anything else is treated as a RapidAPI key."""
    if key.startswith("ak_"):
        return "https://api.openwebninja.com/jsearch/search-v2", {"x-api-key": key}
    return ("https://jsearch.p.rapidapi.com/search-v2",
            {"x-rapidapi-key": key, "x-rapidapi-host": "jsearch.p.rapidapi.com"})


def explain(error, key):
    """HTTP status plus the server's own message, with the key removed."""
    if not isinstance(error, urllib.error.HTTPError):
        return str(error).replace(key, "***")
    try:
        body = strip_html(error.read(600).decode("utf-8", "replace"))
    except Exception:
        body = ""
    provider = "OpenWeb Ninja" if key.startswith("ak_") else "RapidAPI"
    return f"HTTP {error.code} from {provider}: {body[:200] or error.reason}".replace(key, "***")


def jsearch(config, key, today):
    cfg = config["jsearch"]
    rot, n = cfg["rotating_queries"], cfg["rotating_per_run"]
    start = (today.toordinal() * n) % len(rot) if rot else 0
    queries = cfg["core_queries"] + [rot[(start + i) % len(rot)] for i in range(min(n, len(rot)))]
    jobs, errors = [], []
    endpoint, headers = jsearch_endpoint(key)
    returned = 0
    for q in queries:
        params = urllib.parse.urlencode({"query": q, "country": "eg", "date_posted": "3days"})
        try:
            payload = fetch_json(f"{endpoint}?{params}", headers)
            data = payload.get("data")
            if isinstance(data, dict):          # search-v2 may nest results under data.jobs
                data = data.get("jobs")
            if not isinstance(data, list):
                raise ValueError("unexpected response shape")
        except Exception as e:
            errors.append(f"{q}: {explain(e, key)}")
            if isinstance(e, urllib.error.HTTPError) and e.code in (401, 403, 429):
                raise RuntimeError(errors[-1])      # the key is refused: do not spend more requests
            continue
        returned += len(data)
        for j in data:
            country = (j.get("job_country") or "").strip().upper()
            place = " ".join(str(j.get(k) or "") for k in ("job_city", "job_state", "job_location"))
            # Some listings carry no country code: accept them only if the place itself is in Egypt.
            if country not in ("EG", "EGYPT") and (country or not (
                    re.search(r"egypt|مصر", place, re.I) or city_of(place) != "Other / Egypt")):
                continue
            jobs.append({
                "title": j.get("job_title") or "", "company": j.get("employer_name") or "Unknown",
                "location": ", ".join(x for x in (j.get("job_city"), j.get("job_state"), "Egypt") if x),
                "url": j.get("job_apply_link") or "",
                "source": f"{j.get('job_publisher') or 'Web'} (via Google for Jobs)",
                "posted_at": j.get("job_posted_at_datetime_utc"),
                "deadline": j.get("job_offer_expiration_datetime_utc"),
                "description": strip_html(j.get("job_description")), "origin": "aggregator",
            })
    if errors and len(errors) == len(queries):
        raise RuntimeError(errors[0])
    return jobs, f"{len(queries) - len(errors)}/{len(queries)} searches ok, {returned} returned, {len(jobs)} located in Egypt"


def smartrecruiters(company, cutoff):
    base = f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(company)}/postings"
    postings, offset = [], 0
    while True:
        page = fetch_json(f"{base}?country=eg&limit=100&offset={offset}")
        postings += page.get("content", [])
        offset += 100
        if offset >= page.get("totalFound", 0):
            break
    jobs, skipped = [], []
    for p in postings:
        released = parse_date(p.get("releasedDate"))
        if not released or released < cutoff or not classify(p.get("name", ""), "engineering degree"):
            where = (p.get("location") or {}).get("city")
            skipped.append({"title": p.get("name", ""), "company": (p.get("company") or {}).get("name") or company,
                            "location": ", ".join(x for x in (where, "Egypt") if x),
                            "url": f"https://jobs.smartrecruiters.com/{company}/{p['id']}",
                            "source": "Company careers (SmartRecruiters)", "posted_at": p.get("releasedDate"),
                            "deadline": None, "description": "", "origin": "employer"})
            continue
        d = fetch_json(f"{base}/{p['id']}")
        sections = (d.get("jobAd") or {}).get("sections") or {}
        text = " ".join((sections.get(k) or {}).get("text", "") for k in ("jobDescription", "qualifications"))
        loc = p.get("location") or {}
        jobs.append({
            "title": p.get("name", ""), "company": (p.get("company") or {}).get("name") or company,
            "location": ", ".join(x for x in (loc.get("city"), "Egypt") if x),
            "url": d.get("postingUrl") or d.get("applyUrl") or f"https://jobs.smartrecruiters.com/{company}/{p['id']}",
            "source": "Company careers (SmartRecruiters)", "posted_at": p.get("releasedDate"),
            "deadline": None, "description": strip_html(text), "origin": "employer",
        })
    open_urls = {p["id"] for p in postings}
    message = f"{len(postings)} open Egypt postings, {len(jobs)} recent and relevant"
    return jobs + skipped, message, open_urls


# ---------- verification ----------

_robots = {}


def may_fetch(url):
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or any(host == h or host.endswith("." + h) for h in NO_FETCH):
        return False
    root = f"{parts.scheme}://{parts.netloc}"
    if root not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            rp.parse(fetch(root + "/robots.txt").splitlines())
        except urllib.error.HTTPError as e:
            rp.parse([] if e.code == 404 else ["User-agent: *", "Disallow: /"])
        except Exception:
            rp.parse(["User-agent: *", "Disallow: /"])
        _robots[root] = rp
    return _robots[root].can_fetch(UA, url)


def job_posting_ld(page):
    """Find the schema.org JobPosting block that employers publish for search engines."""
    for block in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            stack = [json.loads(block.strip())]
        except ValueError:
            continue
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack += node
            elif isinstance(node, dict):
                if "JobPosting" in str(node.get("@type")):
                    return node
                stack += list(node.values())
    return None


def check_page(url):
    """-> (state, ld) where state is 'closed', 'open' or 'unchecked'."""
    if not may_fetch(url):
        return "unchecked", None
    try:
        page = fetch(url)
    except urllib.error.HTTPError as e:
        return ("closed" if e.code in (404, 410) else "unchecked"), None
    except Exception:
        return "unchecked", None
    visible = strip_html(re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S | re.I))
    if re.search(CLOSED, visible, re.I):
        return "closed", None
    return "open", job_posting_ld(page)


def verify(job, now, cutoff):
    """Return the job with status fields, or None if it must be excluded (sets job["reason"])."""
    posted = parse_date(job.get("posted_at"))
    deadline = parse_date(job.get("deadline"))
    if job["origin"] == "employer":
        verified, note = True, "Verified: date and open status from the employer's own feed"
    else:
        state, ld = check_page(job["url"])
        if state == "closed":
            job["reason"] = "Applications are closed"
            return None
        original = parse_date((ld or {}).get("datePosted"))
        deadline = parse_date((ld or {}).get("validThrough")) or deadline
        if original:
            if original < cutoff:
                job.update(posted_at=original.isoformat(), reason="Older than 48 hours (date on the application page)")
                return None                     # old vacancy that an aggregator shows as fresh
            posted, verified, note = original, True, "Verified: date published on the application page; page is live"
        else:
            verified = False
            note = ("Not verified: aggregator date only, page not checked automatically" if state == "unchecked"
                    else "Not verified: page is live but shows no publication date")
    if not posted:
        job["reason"] = "No publication date"
        return None
    if not (cutoff <= posted <= now + dt.timedelta(hours=2)):
        job["reason"] = "Older than 48 hours"
        return None
    if deadline and deadline < now:
        job["reason"] = "Deadline has passed"
        return None
    job.update(posted_at=posted.isoformat(), deadline=deadline.isoformat() if deadline else None,
               verified=verified, verification=note)
    return job


# ---------- de-duplication ----------

def norm(text):
    return re.sub(r"[\W_]+", " ", (text or "").lower()).strip()


def keys(job):
    u = urllib.parse.urlsplit(job["url"])
    query = urllib.parse.urlencode(sorted(
        (k, v) for k, v in urllib.parse.parse_qsl(u.query)
        if not k.lower().startswith("utm_") and k.lower() not in ("ref", "refid", "trk", "trackingid", "source", "src")))
    company = re.sub(r"\b(egypt|group|company|co|ltd|llc|sae|s a e|inc)\b", "", norm(job["company"])).strip()
    return {f"url:{u.netloc.lower().removeprefix('www.')}{u.path.rstrip('/')}?{query}",
            f"job:{company}|{norm(job['title'])}|{city_of(job['location'])}"}


def merge(state, candidates, now, cutoff, stats=None, rejected=None):
    rejected = [] if rejected is None else rejected
    listed = set()
    stats = {} if stats is None else stats
    recent = now - dt.timedelta(days=120)
    seen = set()
    for old in state["jobs"]:
        k = keys(old)
        if parse_date(old["first_seen"]) < recent:
            k = {x for x in k if x.startswith("url:")}
        seen |= k
    added = []
    # Verified and employer versions win when the same job appears twice.
    def reject(job, reason):
        if not keys(job) & listed:
            listed.update(keys(job))
            rejected.append({"title": job["title"], "company": job["company"], "location": job["location"],
                             "city": city_of(job["location"]), "url": job["url"], "source": job["source"],
                             "posted_at": job.get("posted_at"), "reason": reason})

    for job in sorted(candidates, key=lambda j: j["origin"] != "employer"):
        why = []
        info = classify(job["title"], job.get("description", ""), why)
        if not info or not job["url"].startswith(("http://", "https://")):
            stats["not a suitable role"] = stats.get("not a suitable role", 0) + 1
            reject(job, why[0] if why else "No valid application link")
            continue
        if keys(job) & seen:
            stats["already shown"] = stats.get("already shown", 0) + 1
            continue
        attempt = dict(job)
        checked = verify(attempt, now, cutoff)
        if not checked:
            reject(attempt, attempt["reason"])
            stats["old, undated or closed"] = stats.get("old, undated or closed", 0) + 1
            continue
        seen |= keys(job)
        checked.pop("description", None)
        checked.update(info, city=city_of(checked["location"]), first_seen=now.isoformat(), closed=False,
                       batch=now.astimezone(CAIRO).date().isoformat())
        added.append(checked)
    state["jobs"] = added + state["jobs"]
    return added


def recheck(state, now, open_ids):
    for job in state["jobs"]:
        if job["closed"] or job["first_seen"] == now.isoformat():
            continue
        deadline = parse_date(job.get("deadline"))
        if deadline and deadline < now:
            job["closed"] = True
        elif "SmartRecruiters" in job["source"]:
            company = job.get("feed")
            if company in open_ids and not any(i in job["url"] for i in open_ids[company]):
                job["closed"] = True
        elif parse_date(job["first_seen"]) > now - dt.timedelta(days=30):
            job["closed"] = check_page(job["url"])[0] == "closed"


def done_today(last_run, now):
    """True if a search already ran today from 9 AM on (Cairo), so a backup schedule can skip."""
    last = parse_date(last_run)
    if not last:
        return False
    last, today = last.astimezone(CAIRO), now.astimezone(CAIRO).date()
    return last.date() == today and last.hour >= 9


def run(now=None):
    now = now or now_utc()
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    cutoff = now - dt.timedelta(hours=config["window_hours"])
    state = json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else {"jobs": []}
    if os.environ.get("TRIGGER") == "schedule" and done_today(state.get("last_run"), now):
        print("Already searched today; backup run skipped.")
        return 0
    candidates, sources, open_ids, ok = [], [], {}, 0

    key = os.environ.get("JSEARCH_API_KEY", "").strip()
    if key:
        try:
            jobs, msg = jsearch(config, key, now.astimezone(CAIRO).date())
            candidates += jobs
            ok += 1
            sources.append({"name": "Google for Jobs (JSearch)", "ok": True, "detail": msg})
        except Exception as e:
            sources.append({"name": "Google for Jobs (JSearch)", "ok": False, "detail": str(e)[:300]})
    else:
        sources.append({"name": "Google for Jobs (JSearch)", "ok": False,
                        "detail": "No API key set. This is the main source: add the JSEARCH_API_KEY secret."})

    for company in config.get("smartrecruiters_companies", []):
        try:
            jobs, msg, ids = smartrecruiters(company, cutoff)
            for j in jobs:
                j["feed"] = company
            candidates += jobs
            open_ids[company] = ids
            ok += 1
            sources.append({"name": f"{company} careers", "ok": True, "detail": msg})
        except Exception as e:
            sources.append({"name": f"{company} careers", "ok": False, "detail": str(e)[:200]})

    stats, rejected = {}, []
    added = merge(state, candidates, now, cutoff, stats, rejected)
    state["filtered"] = rejected            # latest run only
    sources.append({"name": "Filtering", "ok": True, "detail": ", ".join(
        [f"{len(added)} added"] + [f"{n} {why}" for why, n in stats.items()])})
    recheck(state, now, open_ids)
    state.update(last_run=now.isoformat(), last_batch=now.astimezone(CAIRO).date().isoformat(), sources=sources)
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Added {len(added)} new ({sum(j['verified'] for j in added)} verified).")
    if os.environ.get("GITHUB_OUTPUT"):     # tells the workflow to send the notification
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write(f"added={len(added)}\nverified={sum(j['verified'] for j in added)}\n")
    for s in sources:
        print(("OK  " if s["ok"] else "FAIL"), s["name"], "-", s["detail"])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(run())
