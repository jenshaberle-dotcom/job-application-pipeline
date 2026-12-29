import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from src.search_intelligence.product_e2e_origin_url_bridge import (
    OriginUrlBridgeCandidate, build_origin_url_bridge_plan, research_social_vacancy,
)
from src.search_intelligence.social_research import Link, Page, Signal, choose_local

PORTAL = "https://verein.example/karriere"
URL = "https://ats.example/verein/detail?id=72"
TARGET = Signal("Verein", "Beratung", "Hannover", "S-72")
JOB = Page(URL, employer_bound=True, detail=TARGET, active=True)
HOME = Page(PORTAL, links=(Link(URL, "Beratung"),), employer_bound=True)
SOURCE = OriginUrlBridgeCandidate(1, "verein", "Verein", "discovery", PORTAL, None,
                                  "public_job_api_discovery")


class SocialResearchTests(unittest.TestCase):
    def lookup(self, source=SOURCE, ref="S-72", **kwargs):
        kwargs.setdefault("search", lambda q: [])
        kwargs.setdefault("observe", {URL: JOB, PORTAL: HOME}.__getitem__)
        return research_social_vacancy(source, title="Beratung", town="Hannover",
                                       employer_ref=ref, **kwargs)

    def test_company_bridge_stops_but_detail_continues(self):
        self.assertFalse(build_origin_url_bridge_plan(SOURCE).origin_discovery_allowed)
        result = self.lookup()
        self.assertEqual(result.detail_url, URL)
        self.assertEqual(result.trace, (("portal", PORTAL), ("exact_match", URL)))

    def test_census_with_public_vacancy(self):
        self.assertEqual(self.lookup(replace(SOURCE, discovery_source_class="census")).detail_url, URL)

    def test_missing_provenance_or_closed(self):
        for source in [replace(SOURCE, discovery_source_class=None), replace(SOURCE, status="closed")]:
            self.assertEqual(self.lookup(source, observe=self.fail).status, "blocked_provenance_or_state")

    def test_reformulation_and_top_five(self):
        search = Mock(side_effect=[[Link("https://board.example", "", True)] * 5
                                   + [Link(URL, "ignored")], [Link(PORTAL, "Karriere")]])
        result = self.lookup(replace(SOURCE, candidate_url=None), search=search)
        self.assertEqual(result.detail_url, URL)
        self.assertEqual(search.call_count, 2)
        self.assertIn("Karriere", search.call_args.args[0])

    def test_ambiguity_fails_closed(self):
        for page in [replace(JOB, active=False), replace(JOB, employer_bound=False),
                     replace(JOB, final_url="http://example.org"),
                     replace(JOB, detail=replace(TARGET, employer_ref="S-73")),
                     replace(JOB, detail=replace(TARGET, town="Berlin")),
                     replace(JOB, detail=replace(TARGET, employer="Anderer Verein")),
                     replace(JOB, detail=replace(TARGET, title="Leitung"))]:
            self.assertIsNone(self.lookup(observe=lambda _: page).detail_url)

    def test_ba_number_is_not_an_employer_identifier(self):
        self.assertIsNone(self.lookup(ref="").detail_url)

    def test_challenge_stops_host(self):
        observe = Mock(return_value=replace(HOME, challenged=True))
        self.lookup(observe=observe, search=lambda _: [Link(PORTAL + "/jobs", "")])
        self.assertEqual(observe.call_count, 1)

    def test_maximum_opens(self):
        def observe(url):
            return Page(url, (Link(url + "/x", ""),), True)
        result = self.lookup(observe=observe, search=lambda q: [Link(
            "https://verein.example/" + q.replace(" ", "-"), "")])
        self.assertEqual(sum(event == "portal" for event, _ in result.trace), 10)
        self.assertIsNone(result.detail_url)

    def test_broken_portal_and_model_fallback(self):
        observe = Mock(side_effect=[TimeoutError(), JOB])
        result = self.lookup(observe=observe, choose=lambda *_: "https://invented.example",
                             search=lambda _: [Link(URL, "Beratung"), Link(URL+"2", "Sonstiges")])
        self.assertEqual(result.detail_url, URL)
        self.assertIn(("fallback", "local_choice_unavailable"), result.trace)

    @patch("src.search_intelligence.social_research.HTTPConnection")
    def test_qwen_selects_observed_index(self, conn):
        response = conn.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"response":"{\\"index\\":1}"}'
        result = self.lookup(replace(SOURCE, candidate_url=None), choose=choose_local,
                             search=lambda _: [Link(URL+"2", "Beratung"), Link(URL, "Rolle")])
        self.assertEqual(result.detail_url, URL)
        conn.assert_called_once_with("127.0.0.1", 11434, timeout=12)

    def test_fifth_result_survives_four_unbound_pages(self):
        hits = [Link(PORTAL + str(i), "") for i in range(4)] + [Link(URL, "")]
        result = self.lookup(replace(SOURCE, candidate_url=None),
                             search=Mock(side_effect=[hits, [], []]),
                             observe=lambda url: JOB if url == URL else Page(url))
        self.assertEqual(result.detail_url, URL)
