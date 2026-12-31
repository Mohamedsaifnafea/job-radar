import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "radar"))
import collect as c

NOW = dt.datetime(2026, 12, 29, 15, 0, tzinfo=dt.timezone.utc)
CUT = NOW - dt.timedelta(hours=48)


def job(**kw):
    base = dict(title="Mechanical Engineering Intern", company="Acme Egypt", location="Cairo, Egypt",
                url="https://acme.example/jobs/1?utm_source=x", source="Web", deadline=None, description="",
                posted_at="2026-12-29T08:00:00Z", origin="employer")
    base.update(kw)
    return base


class Tests(unittest.TestCase):
    def test_relevance(self):
        self.assertTrue(c.classify("Maintenance Engineering Intern"))
        self.assertTrue(c.classify("Graduate Engineer Program 2027", "Open to graduates of 2027"))
        for bad in ("Senior Mechanical Engineer", "HR Intern", "Software Engineering Intern", "Mechanical Engineer"):
            self.assertIsNone(c.classify(bad), bad)
        self.assertIsNone(c.classify("Engineer Trainee", "You graduated in 2025 or 2026 (strictly)."))
        self.assertIsNone(c.classify("Engineer Trainee", "5 years of experience required."))
        self.assertTrue(c.classify("Production Intern", "For final-year engineering students.")["final_year"])

    def test_eligibility_warnings(self):
        r = c.classify("Operations Engineer Internship",
                       "For fresh engineering graduates. Bachelor's degree in Mechatronics Engineering or Electrical Engineering.")
        self.assertIn("may not include Mechanical", r["eligibility"])
        self.assertIn("asks for graduates", r["eligibility"])
        self.assertNotIn("Mechanical / Power", r["specializations"])
        ok = c.classify("Maintenance Intern", "Mechanical or Electrical Engineering students.")
        self.assertNotIn("WARNING", ok["eligibility"])

    def test_backup_schedules_skip(self):
        self.assertTrue(c.done_today("2026-12-29T12:30:00+00:00", NOW))     # 14:30 Cairo today
        self.assertFalse(c.done_today("2026-12-28T23:28:00+00:00", NOW))    # 01:28 Cairo today
        self.assertFalse(c.done_today("2026-12-28T14:00:00+00:00", NOW))    # yesterday
        self.assertFalse(c.done_today(None, NOW))

    def test_rejected_are_listed_with_reason(self):
        state, rejected = {"jobs": []}, []
        c.merge(state, [job(title="HR Intern"), job(url="https://acme.example/2", title="Maintenance Intern",
                posted_at="2026-12-01T00:00:00Z")], NOW, CUT, rejected=rejected)
        self.assertEqual([r["reason"] for r in rejected],
                         ["Another discipline (by job title)", "Older than 48 hours"])
        self.assertEqual(state["jobs"], [])

    def test_date_window(self):
        self.assertIsNotNone(c.verify(job(), NOW, CUT))
        for old in ("2026-12-26T08:00:00Z", None, "3 days ago", "2027-01-05T00:00:00Z"):
            self.assertIsNone(c.verify(job(posted_at=old), NOW, CUT), old)
        self.assertIsNone(c.verify(job(deadline="2026-12-28"), NOW, CUT))

    def test_aggregator_rules(self):
        fresh = job(origin="aggregator")
        with mock.patch.object(c, "check_page", return_value=("unchecked", None)):
            self.assertFalse(c.verify(dict(fresh), NOW, CUT)["verified"])
        with mock.patch.object(c, "check_page", return_value=("closed", None)):
            self.assertIsNone(c.verify(dict(fresh), NOW, CUT))
        with mock.patch.object(c, "check_page", return_value=("open", {"datePosted": "2026-11-01"})):
            self.assertIsNone(c.verify(dict(fresh), NOW, CUT))      # old vacancy, "refreshed" date
        with mock.patch.object(c, "check_page", return_value=("open", {"datePosted": "2026-12-28T12:00:00Z"})):
            self.assertTrue(c.verify(dict(fresh), NOW, CUT)["verified"])

    def test_never_repeats(self):
        state = {"jobs": []}
        twin = job(url="https://other.example/abc", company="Acme")
        self.assertEqual(len(c.merge(state, [job(), twin], NOW, CUT)), 1)
        self.assertEqual(c.merge(state, [job(url="https://www.acme.example/jobs/1/"), twin], NOW, CUT), [])

    def test_never_fetches_restricted_sites(self):
        for url in ("https://eg.linkedin.com/jobs/view/1", "https://wuzzuf.net/jobs/p/x", "file:///etc/passwd"):
            self.assertFalse(c.may_fetch(url), url)

    def test_key_type_and_refusal(self):
        import io, urllib.error
        self.assertIn("openwebninja", c.jsearch_endpoint("ak_123")[0])
        self.assertIn("rapidapi", c.jsearch_endpoint("abc123msh")[0])
        refused = urllib.error.HTTPError("u", 403, "Forbidden", {}, io.BytesIO(b'{"message":"not subscribed SECRET"}'))
        config = {"jsearch": {"core_queries": ["a", "b"], "rotating_queries": [], "rotating_per_run": 0}}
        with mock.patch.object(c, "fetch_json", side_effect=refused) as call:
            with self.assertRaises(RuntimeError) as ctx:
                c.jsearch(config, "SECRET", NOW.date())
        self.assertEqual(call.call_count, 1)
        self.assertIn("not subscribed", str(ctx.exception))
        self.assertNotIn("SECRET", str(ctx.exception))

    def test_reads_job_posting_markup(self):
        page = '<script type="application/ld+json">{"@graph":[{"@type":"JobPosting","datePosted":"2026-12-28"}]}</script>'
        self.assertEqual(c.job_posting_ld(page)["datePosted"], "2026-12-28")


if __name__ == "__main__":
    unittest.main()
