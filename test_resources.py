import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import requests

import main as scraper
from main import (
    CollectionError,
    build_query,
    check_links,
    collect_resources,
    deduplicate_resources,
    format_stars,
    get_with_retry,
    is_allowed_license,
    is_mostly_latin,
    load_config,
    matches_any_term,
    normalize_url,
    passes_quality_filters,
    render_json,
    render_markdown,
    search_github,
    stars_floor,
    strip_json_timestamp,
    strip_timestamp,
)


# ---------------------------------------------------------------------------
# Dublês
# ---------------------------------------------------------------------------

class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None, text=""):
        self.status_code = status_code
        self.text = text
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

    def close(self):
        pass


class FakeSession:
    """Devolve respostas (ou levanta exceções) na ordem informada."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class LinkSession:
    def __init__(self, head=None, get=None):
        self.head_map = head or {}
        self.get_map = get or {}

    def _answer(self, mapping, url):
        item = mapping[url]
        if isinstance(item, Exception):
            raise item
        return FakeResponse(item)

    def head(self, url, **kwargs):
        return self._answer(self.head_map, url)

    def get(self, url, **kwargs):
        return self._answer(self.get_map, url)


def recent_date(days_ago=10):
    moment = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def make_repo(name="user/good-tutorial", stars=500, **overrides):
    repo = {
        "full_name": name,
        "html_url": f"https://github.com/{name}",
        "description": "Um tutorial didático.",
        "stargazers_count": stars,
        "license": {"spdx_id": "MIT"},
        "archived": False,
        "fork": False,
        "topics": ["tutorial"],
        "pushed_at": recent_date(),
    }
    repo.update(overrides)
    return repo


def base_config(**overrides):
    config = {
        "request_delay_seconds": 0,
        "max_retries": 0,
        "min_stars": 50,
        "max_days_since_push": 730,
        "min_github_resources": 0,
        "exclude_terms": ["awesome", "interview"],
        "allowed_spdx_licenses": ["MIT", "Apache-2.0"],
        "curated_resources": [{
            "title": "Curado",
            "url": "https://curado.example/",
            "category": "Python",
        }],
        "github_searches": [
            {"query": "python tutorial", "category": "Python"},
            {"query": "javascript tutorial", "category": "JavaScript"},
        ],
    }
    config.update(overrides)
    return config


def no_sleep(_seconds):
    pass


# ---------------------------------------------------------------------------
# Testes originais (mantidos)
# ---------------------------------------------------------------------------

class ResourceTests(unittest.TestCase):
    def test_license_allowlist(self):
        allowed = {"MIT", "Apache-2.0"}
        self.assertTrue(is_allowed_license({"spdx_id": "MIT"}, allowed))
        self.assertFalse(is_allowed_license({"spdx_id": "NOASSERTION"}, allowed))
        self.assertFalse(is_allowed_license(None, allowed))

    def test_deduplicate_urls(self):
        resources = [
            {"title": "One", "url": "https://example.com/"},
            {"title": "Duplicate", "url": "https://example.com"},
            {"title": "Two", "url": "https://another.example/resource"},
        ]
        result = deduplicate_resources(resources)
        self.assertEqual(len(result), 2)

    def test_markdown_output(self):
        resources = [{
            "title": "Python Tutorial",
            "url": "https://example.com/python",
            "category": "Python",
            "description": "Learn Python.",
            "source": "Example",
            "access": "Gratuito",
            "license": "MIT",
            "kind": "Tutorial",
        }]
        output = render_markdown(resources, generated_at="2026-12-11 12:00 UTC")
        self.assertIn("# Recursos Gratuitos para Aprender Programação", output)
        self.assertIn("## Python", output)
        self.assertIn("Python Tutorial", output)
        self.assertIn("MIT", output)


# ---------------------------------------------------------------------------
# URLs
# ---------------------------------------------------------------------------

class UrlTests(unittest.TestCase):
    def test_normalize_ignores_scheme_www_slash_fragment_and_utm(self):
        base = normalize_url("https://example.com/a")
        self.assertEqual(normalize_url("http://www.Example.com/a/"), base)
        self.assertEqual(normalize_url("https://example.com/a#secao"), base)
        self.assertEqual(normalize_url("https://example.com/a?utm_source=x"), base)

    def test_normalize_keeps_path_case_and_real_query(self):
        self.assertNotEqual(
            normalize_url("https://example.com/A"), normalize_url("https://example.com/a")
        )
        self.assertEqual(
            normalize_url("https://e.com/x?id=1&utm_medium=a"),
            normalize_url("https://e.com/x?id=1"),
        )
        self.assertNotEqual(
            normalize_url("https://e.com/x?id=1"), normalize_url("https://e.com/x?id=2")
        )

    def test_github_paths_are_case_insensitive(self):
        self.assertEqual(
            normalize_url("https://github.com/User/Repo"),
            normalize_url("https://github.com/user/repo"),
        )

    def test_unsafe_urls_are_dropped(self):
        resources = [
            {"title": "Mau", "url": "javascript:alert(1)", "category": "X"},
            {"title": "Bom", "url": "https://ok.example/", "category": "X"},
        ]
        result = deduplicate_resources(resources)
        self.assertEqual([r["title"] for r in result], ["Bom"])

    def test_parentheses_in_url_do_not_break_link(self):
        resources = [{
            "title": "Wiki",
            "url": "https://en.wikipedia.org/wiki/Python_(programming_language)",
            "category": "Python",
        }]
        output = render_markdown(resources, generated_at="x")
        self.assertIn("Python_%28programming_language%29", output)


# ---------------------------------------------------------------------------
# Ordenação, escape e timestamp
# ---------------------------------------------------------------------------

class RenderingTests(unittest.TestCase):
    def test_sort_curated_first_then_github_by_stars(self):
        resources = [
            {"title": "aaa/low", "url": "https://github.com/aaa/low", "category": "Python",
             "origin": "github", "stars": 10},
            {"title": "zzz/high", "url": "https://github.com/zzz/high", "category": "Python",
             "origin": "github", "stars": 900},
            {"title": "Curado", "url": "https://curado.example/", "category": "Python",
             "origin": "curated"},
        ]
        result = deduplicate_resources(resources)
        self.assertEqual([r["title"] for r in result], ["Curado", "zzz/high", "aaa/low"])

    def test_markdown_escapes_dangerous_content(self):
        resources = [{
            "title": "Foo [bar] | baz",
            "url": "https://example.com/x",
            "category": "Python",
            "description": "<script>alert(1)</script> [clique](http://evil.example)",
        }]
        output = render_markdown(resources, generated_at="x")
        self.assertNotIn("<script>", output)
        self.assertIn(r"\[bar\]", output)
        self.assertIn(r"\|", output)
        self.assertNotIn("[clique](http://evil.example)", output)

    def test_order_is_stable_within_the_same_star_range(self):
        def titles(a, b):
            resources = [
                {"title": t, "url": f"https://github.com/u/{t}", "category": "P",
                 "origin": "github", "stars": n}
                for t, n in (("a", a), ("b", b))
            ]
            return [r["title"] for r in deduplicate_resources(resources)]

        self.assertEqual(titles(350, 349), titles(350, 351))
        self.assertEqual(titles(350, 410), ["b", "a"])

    def test_portuguese_category_wins_among_github_duplicates(self):
        def repo(category, origin="github"):
            return {"title": "u/curso", "url": "https://github.com/u/curso",
                    "category": category, "origin": origin}

        en, pt = repo("Python"), repo("Em português")
        for order in ([en, pt], [pt, en]):
            self.assertEqual(deduplicate_resources(order), [pt])
        curated = repo("Python", origin="curated")
        self.assertEqual(deduplicate_resources([curated, pt]), [curated])

    def test_format_stars_uses_ranges(self):
        self.assertEqual(format_stars(1500), "1k+")
        self.assertEqual(format_stars(340), "300+")
        self.assertEqual(format_stars(75), "70+")

    def test_strip_timestamp_makes_content_comparable(self):
        resources = [{"title": "A", "url": "https://a.example/", "category": "X"}]
        first = render_markdown(resources, generated_at="2026-01-01 00:00 UTC")
        second = render_markdown(resources, generated_at="2026-06-01 12:00 UTC")
        self.assertNotEqual(first, second)
        self.assertEqual(strip_timestamp(first), strip_timestamp(second))


# ---------------------------------------------------------------------------
# Filtros de qualidade e query
# ---------------------------------------------------------------------------

class JsonOutputTests(unittest.TestCase):
    def sample(self):
        return [
            {"title": "Curado  A", "url": "https://curado.example/", "category": "Python",
             "description": "Descrição\ncom quebra.", "kind": "Tutorial", "access": "Gratuito",
             "license": "MIT", "source": "Exemplo", "origin": "curated"},
            {"title": "user/repo", "url": "https://github.com/user/repo", "category": "Python",
             "description": "Repo.", "kind": "Repositório", "access": "Gratuito",
             "license": "MIT", "source": "GitHub", "origin": "github", "stars": 1537},
            {"title": "Mau", "url": "javascript:alert(1)", "category": "Python"},
        ]

    def test_json_is_valid_and_complete(self):
        data = json.loads(render_json(self.sample(), generated_at="2026-12-15 00:00 UTC"))
        self.assertEqual(data["generated_at"], "2026-12-15 00:00 UTC")
        self.assertEqual(data["total"], 2)
        self.assertEqual(len(data["resources"]), 2)
        expected_keys = {"title", "url", "category", "description", "kind", "access",
                         "license", "source", "origin", "stars_min"}
        for item in data["resources"]:
            self.assertEqual(set(item), expected_keys)

    def test_json_normalizes_text_and_uses_star_floor(self):
        data = json.loads(render_json(self.sample()))
        curated, github = data["resources"]
        self.assertEqual(curated["title"], "Curado A")
        self.assertEqual(curated["description"], "Descrição com quebra.")
        self.assertIsNone(curated["stars_min"])
        self.assertEqual(github["stars_min"], 1000)

    def test_json_drops_unsafe_urls(self):
        text = render_json(self.sample())
        self.assertNotIn("javascript:", text)

    def test_json_keeps_accents_unescaped(self):
        self.assertIn("Descrição", render_json(self.sample()))

    def test_strip_json_timestamp_makes_content_comparable(self):
        first = render_json(self.sample(), generated_at="2026-01-01 00:00 UTC")
        second = render_json(self.sample(), generated_at="2026-06-01 12:00 UTC")
        self.assertNotEqual(first, second)
        self.assertEqual(strip_json_timestamp(first), strip_json_timestamp(second))

    def test_strip_json_timestamp_tolerates_invalid_text(self):
        self.assertEqual(strip_json_timestamp("não é json"), "não é json")

    def test_stars_floor(self):
        self.assertEqual(stars_floor(1537), 1000)
        self.assertEqual(stars_floor(340), 300)
        self.assertEqual(stars_floor(75), 70)


class QualityFilterTests(unittest.TestCase):
    def setUp(self):
        self.config = base_config()

    def test_accepts_good_repo(self):
        self.assertTrue(passes_quality_filters(make_repo(), self.config))

    def test_rejects_bad_repos(self):
        bad = {
            "arquivado": make_repo(archived=True),
            "fork": make_repo(fork=True),
            "poucas estrelas": make_repo(stars=10),
            "sem descrição": make_repo(description=""),
            "termo excluído no nome": make_repo(name="user/awesome-python"),
            "termo excluído no tópico": make_repo(topics=["interview"]),
            "antigo": make_repo(pushed_at=recent_date(days_ago=900)),
            "sem pushed_at": make_repo(pushed_at=None),
        }
        for label, repo in bad.items():
            with self.subTest(label):
                self.assertFalse(passes_quality_filters(repo, self.config))

    def test_required_topics_filter(self):
        config = base_config(required_topics=["Tutorial", "curso"])
        self.assertTrue(passes_quality_filters(make_repo(topics=["python", "TUTORIAL"]), config))
        self.assertTrue(passes_quality_filters(make_repo(topics=["curso"]), config))
        self.assertFalse(passes_quality_filters(make_repo(topics=["framework", "web"]), config))
        self.assertFalse(passes_quality_filters(make_repo(topics=[]), config))

    def test_required_topics_absent_means_no_requirement(self):
        self.assertTrue(passes_quality_filters(make_repo(topics=[]), base_config()))

    def test_new_exclude_terms(self):
        config = base_config(exclude_terms=["free-programming-books", "-zh", "agent", "claude"])
        for name in ("user/free-programming-books-zh_CN", "user/python-zh", "user/ai-agents",
                     "user/claude-howto"):
            with self.subTest(name):
                self.assertFalse(passes_quality_filters(make_repo(name), config))

    def test_exclude_terms_with_real_config(self):
        config = load_config()
        for topic in ("linked-list", "todo-list", "user-agent", "user-agents", "reagent"):
            with self.subTest(aceita=topic):
                self.assertTrue(passes_quality_filters(
                    make_repo(topics=["tutorial", topic]), config))
        for topic in ("awesome-list", "ai-agents", "coding-interview", "reading-list",
                      "interviews", "zh_cn", "claude"):
            with self.subTest(rejeita=topic):
                self.assertFalse(passes_quality_filters(
                    make_repo(topics=["tutorial", topic]), config))

    def test_exception_does_not_hide_another_excluded_term(self):
        repo = make_repo("user/user-agent-for-ai-agents")
        self.assertFalse(passes_quality_filters(repo, load_config()))

    def test_rejects_non_latin_descriptions(self):
        repo = make_repo(description="免费的计算机编程类中文书籍，欢迎投稿")
        self.assertFalse(passes_quality_filters(repo, self.config))
        self.assertTrue(passes_quality_filters(
            make_repo(description="Guia de programação 🚀 para iniciantes"), self.config))

    def test_rejects_chinese_mixed_description(self):
        repo = make_repo(description="Git-Tutorials GIT基本使用教學 :memo:")
        self.assertFalse(passes_quality_filters(repo, self.config))

    def test_exclude_text_terms_match_whole_words_in_name_description_topics(self):
        config = base_config(exclude_text_terms=["crypto", "keylogger", "desde cero"])
        rejected = {
            "no nome": make_repo("user/eth-crypto"),
            "na descrição": make_repo(description="Python Tutorial - Advanced Keylogger"),
            "marcador de espanhol": make_repo(description="Curso para aprender desde cero"),
            "no tópico": make_repo(topics=["tutorial", "crypto"]),
        }
        for label, repo in rejected.items():
            with self.subTest(label):
                self.assertFalse(passes_quality_filters(repo, config))
        self.assertTrue(passes_quality_filters(
            make_repo(description="Introduction to cryptography for beginners"), config))

    def test_matches_any_term_uses_word_boundaries(self):
        self.assertTrue(matches_any_term("An Ethereum tutorial", ["ethereum"]))
        self.assertTrue(matches_any_term("user/eth-crypto", ["crypto"]))
        self.assertFalse(matches_any_term("applied cryptography", ["crypto"]))
        self.assertFalse(matches_any_term("", ["crypto"]))

    def test_is_mostly_latin(self):
        self.assertTrue(is_mostly_latin("Curso de Programação em Python"))
        self.assertTrue(is_mostly_latin("🚀🔥"))
        self.assertTrue(is_mostly_latin(""))
        self.assertFalse(is_mostly_latin("Привет мир, это учебник"))

    def test_build_query_adds_filters_and_no_license(self):
        query = build_query("python tutorial", self.config)
        self.assertIn("python tutorial", query)
        self.assertIn("archived:false", query)
        self.assertIn("stars:>=50", query)
        self.assertRegex(query, r"pushed:>=\d{4}-\d{2}-\d{2}")
        self.assertNotIn("license:", query)


# ---------------------------------------------------------------------------
# HTTP: retry/backoff
# ---------------------------------------------------------------------------

class RetryTests(unittest.TestCase):
    def test_retries_on_503_then_succeeds(self):
        session = FakeSession([FakeResponse(503), FakeResponse(200)])
        sleeps = []
        response = get_with_retry(session, "u", backoff=1, sleep=sleeps.append)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(sleeps, [1])

    def test_gives_up_after_max_retries(self):
        session = FakeSession([FakeResponse(503)] * 4)
        with self.assertRaises(requests.HTTPError):
            get_with_retry(session, "u", retries=3, sleep=no_sleep)
        self.assertEqual(len(session.calls), 4)

    def test_plain_403_is_not_retried(self):
        session = FakeSession([FakeResponse(403)])
        with self.assertRaises(requests.HTTPError):
            get_with_retry(session, "u", sleep=no_sleep)
        self.assertEqual(len(session.calls), 1)

    def test_honors_retry_after(self):
        session = FakeSession([FakeResponse(403, headers={"Retry-After": "5"}), FakeResponse(200)])
        sleeps = []
        get_with_retry(session, "u", sleep=sleeps.append)
        self.assertEqual(sleeps, [5])

    def test_wait_above_cap_fails_fast(self):
        session = FakeSession([FakeResponse(429, headers={"Retry-After": "120"})])
        sleeps = []
        with self.assertRaises(requests.HTTPError):
            get_with_retry(session, "u", max_wait=30, sleep=sleeps.append)
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(sleeps, [])

    def test_secondary_rate_limit_without_headers_is_retried(self):
        body = '{"message": "You have exceeded a secondary rate limit."}'
        session = FakeSession([FakeResponse(403, text=body), FakeResponse(200)])
        sleeps = []
        get_with_retry(session, "u", max_wait=120, sleep=sleeps.append)
        self.assertEqual(sleeps, [60])

    def test_retries_connection_errors(self):
        session = FakeSession([requests.ConnectionError("boom"), FakeResponse(200)])
        response = get_with_retry(session, "u", sleep=no_sleep)
        self.assertEqual(response.status_code, 200)


# ---------------------------------------------------------------------------
# Coleta
# ---------------------------------------------------------------------------

class CollectionTests(unittest.TestCase):
    def test_search_github_filters_results(self):
        items = [
            make_repo("user/good"),
            make_repo("user/archived", archived=True),
            make_repo("user/forked", fork=True),
            make_repo("user/awesome-python"),
            make_repo("user/nolicense", license=None),
            make_repo("user/gpl", license={"spdx_id": "NOASSERTION"}),
        ]
        session = FakeSession([FakeResponse(200, {"items": items})])
        result = search_github("python tutorial", "Python", base_config(), session=session)

        self.assertEqual([r["title"] for r in result], ["user/good"])
        self.assertEqual(result[0]["origin"], "github")
        params = session.calls[0][1]["params"]
        self.assertIn("archived:false", params["q"])
        self.assertNotIn("license:", params["q"])

    def test_search_limit_keeps_top_results_in_api_order(self):
        items = [make_repo(f"user/r{i}", stars=1000 - i) for i in range(5)]
        session = FakeSession([FakeResponse(200, {"items": items})])
        result = search_github("x", "Python", base_config(), session=session, limit=2)
        self.assertEqual([r["title"] for r in result], ["user/r0", "user/r1"])

    def test_collect_applies_global_and_per_search_limits(self):
        config = base_config(
            github_max_per_search=2,
            github_searches=[
                {"query": "a", "category": "Python"},
                {"query": "b", "category": "Em português", "max_results": 1},
            ],
        )
        session = FakeSession([
            FakeResponse(200, {"items": [make_repo(f"user/a{i}") for i in range(4)]}),
            FakeResponse(200, {"items": [make_repo(f"user/b{i}") for i in range(4)]}),
        ])
        result = collect_resources(config, session=session, sleep=no_sleep)
        by_category = {}
        for item in result:
            if item["origin"] == "github":
                by_category.setdefault(item["category"], []).append(item["title"])
        self.assertEqual(len(by_category["Python"]), 2)
        self.assertEqual(len(by_category["Em português"]), 1)

    def test_collect_success_merges_curated_and_github(self):
        session = FakeSession([
            FakeResponse(200, {"items": [make_repo("user/py")]}),
            FakeResponse(200, {"items": [make_repo("user/js")]}),
        ])
        result = collect_resources(base_config(), session=session, sleep=no_sleep)
        self.assertEqual(
            sorted(r["title"] for r in result), ["Curado", "user/js", "user/py"]
        )

    def test_collect_raises_when_any_search_fails(self):
        session = FakeSession([
            FakeResponse(200, {"items": [make_repo("user/py")]}),
            FakeResponse(500),
        ])
        with self.assertRaises(CollectionError):
            collect_resources(base_config(), session=session, sleep=no_sleep)

    def test_incomplete_results_are_retried(self):
        session = FakeSession([
            FakeResponse(200, {"incomplete_results": True, "items": [make_repo("user/parcial")]}),
            FakeResponse(200, {"incomplete_results": False, "items": [make_repo("user/completo")]}),
        ])
        result = search_github("x", "Python", base_config(max_retries=1),
                               session=session, sleep=no_sleep)
        self.assertEqual([r["title"] for r in result], ["user/completo"])

    def test_persistent_incomplete_results_abort_collection(self):
        partial = FakeResponse(200, {"incomplete_results": True, "items": [make_repo()]})
        session = FakeSession([partial] * 3)
        with self.assertRaisesRegex(CollectionError, "incomplete_results"):
            collect_resources(base_config(max_retries=2), session=session, sleep=no_sleep)
        self.assertEqual(len(session.calls), 3)

    def test_collection_stops_at_first_failed_search(self):
        session = FakeSession([FakeResponse(500), FakeResponse(200, {"items": []})])
        with self.assertRaises(CollectionError):
            collect_resources(base_config(), session=session, sleep=no_sleep)
        self.assertEqual(len(session.calls), 1)

    def test_minimum_counts_unique_repositories(self):
        items = [make_repo(f"user/r{i}") for i in range(5)]
        session = FakeSession([FakeResponse(200, {"items": items}) for _ in range(2)])
        with self.assertRaises(CollectionError):
            collect_resources(base_config(min_github_resources=10),
                              session=session, sleep=no_sleep)

    def test_collect_raises_when_github_yield_is_suspiciously_low(self):
        session = FakeSession([
            FakeResponse(200, {"items": [make_repo("user/py")]}),
            FakeResponse(200, {"items": []}),
        ])
        config = base_config(min_github_resources=5)
        with self.assertRaises(CollectionError):
            collect_resources(config, session=session, sleep=no_sleep)


class LinkCheckTests(unittest.TestCase):
    def test_reports_only_broken_curated_links(self):
        resources = [
            {"url": "https://ok.example/", "origin": "curated"},
            {"url": "https://gone.example/", "origin": "curated"},
            {"url": "https://down.example/", "origin": "curated"},
            {"url": "https://blocks-head.example/", "origin": "curated"},
            {"url": "https://bot-blocked.example/", "origin": "curated"},
            {"url": "https://github.com/u/r", "origin": "github"},
        ]
        session = LinkSession(
            head={
                "https://ok.example/": 200,
                "https://gone.example/": 404,
                "https://down.example/": requests.ConnectionError("sem rota"),
                "https://blocks-head.example/": 405,
                "https://bot-blocked.example/": 403,
            },
            get={
                "https://blocks-head.example/": 200,
                "https://bot-blocked.example/": 403,
            },
        )
        broken = check_links(resources, session)
        self.assertEqual(
            sorted(url for url, _ in broken),
            ["https://down.example/", "https://gone.example/"],
        )


# ---------------------------------------------------------------------------
# main(): não sobrescrever o catálogo em caso de falha, não regravar sem mudança
# ---------------------------------------------------------------------------

class MainTests(unittest.TestCase):
    RESOURCES = [{"title": "A", "url": "https://a.example/", "category": "X"}]

    def run_main(self, base, **patches):
        md, js = base / "data" / "resources.md", base / "data" / "resources.json"
        with mock.patch.object(scraper, "OUTPUT_PATH", md), \
             mock.patch.object(scraper, "OUTPUT_JSON_PATH", js), \
             mock.patch.object(scraper, "load_config", return_value={}), \
             mock.patch.object(scraper, "collect_resources", **patches):
            return scraper.main(), md, js

    def seed(self, base, resources, generated_at="2020-01-01 00:00 UTC"):
        md, js = base / "data" / "resources.md", base / "data" / "resources.json"
        md.parent.mkdir(parents=True, exist_ok=True)
        md.write_text(render_markdown(resources, generated_at), encoding="utf-8")
        js.write_text(render_json(resources, generated_at), encoding="utf-8")
        return md.read_text(encoding="utf-8"), js.read_text(encoding="utf-8")

    def test_failure_keeps_existing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "data").mkdir()
            (base / "data" / "resources.md").write_text("md antigo", encoding="utf-8")
            (base / "data" / "resources.json").write_text("{}", encoding="utf-8")

            code, md, js = self.run_main(base, side_effect=CollectionError("falhou"))

            self.assertEqual(code, 1)
            self.assertEqual(md.read_text(encoding="utf-8"), "md antigo")
            self.assertEqual(js.read_text(encoding="utf-8"), "{}")

    def test_first_run_creates_both_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, md, js = self.run_main(Path(tmp), return_value=self.RESOURCES)

            self.assertEqual(code, 0)
            self.assertIn("**1 recursos catalogados.**", md.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(js.read_text(encoding="utf-8"))["total"], 1)

    def test_unchanged_content_does_not_rewrite_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            old_md, old_js = self.seed(base, self.RESOURCES)

            code, md, js = self.run_main(base, return_value=self.RESOURCES)

            self.assertEqual(code, 0)
            self.assertEqual(md.read_text(encoding="utf-8"), old_md)
            self.assertEqual(js.read_text(encoding="utf-8"), old_js)

    def test_changed_content_updates_both_files(self):
        new_resources = self.RESOURCES + [
            {"title": "B", "url": "https://b.example/", "category": "X"}
        ]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.seed(base, self.RESOURCES)

            code, md, js = self.run_main(base, return_value=new_resources)

            self.assertEqual(code, 0)
            self.assertIn("**2 recursos catalogados.**", md.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(js.read_text(encoding="utf-8"))["total"], 2)


# ---------------------------------------------------------------------------
# config.json real
# ---------------------------------------------------------------------------

class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.config = load_config()

    def test_curated_entries_are_valid_and_unique(self):
        seen = set()
        for item in self.config["curated_resources"]:
            for field in ("title", "url", "category"):
                self.assertTrue(item.get(field), f"{field} ausente em {item}")
            self.assertTrue(scraper.is_safe_url(item["url"]), item["url"])
            key = normalize_url(item["url"])
            self.assertNotIn(key, seen, f"URL duplicada: {item['url']}")
            seen.add(key)

    def test_searches_are_valid_and_do_not_hardcode_license(self):
        for search in self.config["github_searches"]:
            self.assertTrue(search.get("query"))
            self.assertTrue(search.get("category"))
            self.assertNotIn("license:", search["query"])

    def test_searches_do_not_match_readme(self):
        for search in self.config["github_searches"]:
            self.assertNotIn("readme", search["query"])

    def test_search_limits_are_positive_integers(self):
        limit = self.config.get("github_max_per_search")
        self.assertTrue(isinstance(limit, int) and limit > 0)
        for search in self.config["github_searches"]:
            if "max_results" in search:
                self.assertTrue(isinstance(search["max_results"], int) and search["max_results"] > 0)

    def test_searches_use_topic_qualifiers_or_name_description_scope(self):
        for search in self.config["github_searches"]:
            query = search["query"]
            self.assertTrue("topic:" in query or "in:name,description" in query, query)

    def test_exclude_text_terms_are_configured_and_lowercase(self):
        terms = self.config.get("exclude_text_terms", [])
        self.assertTrue(terms)
        self.assertEqual(terms, [t.lower() for t in terms])

    def test_required_topics_are_configured(self):
        topics = self.config.get("required_topics", [])
        self.assertTrue(topics)
        self.assertEqual(topics, [t.lower() for t in topics])

    def test_license_allowlist_is_not_empty(self):
        self.assertTrue(self.config["allowed_spdx_licenses"])


if __name__ == "__main__":
    unittest.main()