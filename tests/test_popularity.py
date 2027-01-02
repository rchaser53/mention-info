import copy
import importlib.util
import io
import json
import socket
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from mention_info import cli, popularity


def fixture_catalog():
    names = {
        "npm": "@scope/client", "PyPI": "friendly-lib", "Maven": "org.example:client",
        "NuGet": "Example.Client", "Go": "github.com/Example/Client",
        "crates.io": "friendly-lib", "Packagist": "example/client", "RubyGems": "friendly-lib",
    }
    return {
        "schema_version": 1, "metric": popularity.METRIC,
        "snapshot_at": "2027-01-01T00:00:00Z",
        "ecosystems": {ecosystem: {
            "language": language, "registry": registry,
            "source_url": "https://example.invalid/ranking/" + registry,
            "packages": [{"name": names[ecosystem] if rank == 1 else f"fixture-{rank}",
                          "rank": rank, "value": 1001-rank} for rank in range(1, 101)],
        } for ecosystem, (language, registry) in popularity.ECOSYSTEMS.items()},
    }


def finding(severity="HIGH", packages=None):
    result = {"title": "架空の確認済み事案", "severity": severity,
              "url": "https://example.invalid/" + severity, "summary": "架空の要約"}
    if packages is not None:
        result["packages"] = packages
    return result


class PopularityTests(unittest.TestCase):
    def setUp(self):
        self.catalog = fixture_catalog()

    def assess(self, packages):
        return popularity.assess_packages(packages, catalog=self.catalog)[1]

    def test_bundled_snapshot_contains_eight_complete_rankings_with_provenance(self):
        catalog = popularity.validate_catalog(popularity.load_catalog())
        self.assertEqual(len(catalog["ecosystems"]), 8)
        self.assertEqual(sum(len(r["packages"]) for r in catalog["ecosystems"].values()), 800)
        self.assertEqual(catalog["license"], "CC-BY-SA-4.0")
        for ranking in catalog["ecosystems"].values():
            self.assertIn("dependent_repos_count", ranking["source_url"])
            self.assertIn("order=desc", ranking["source_url"])

    def test_each_ecosystem_reports_rank_metric_snapshot_and_source(self):
        for ecosystem, ranking in self.catalog["ecosystems"].items():
            with self.subTest(ecosystem=ecosystem):
                assessment = self.assess([{"ecosystem": ecosystem, "name": ranking["packages"][0]["name"]}])
                self.assertEqual(assessment["status"], "top100")
                result = assessment["results"][0]
                self.assertEqual((result["rank"], result["value"]), (1, 1000))
                self.assertEqual(result["metric"], "dependent_repos_count")
                self.assertEqual(result["snapshot_at"], self.catalog["snapshot_at"])
                self.assertEqual(result["source_url"], ranking["source_url"])

    def test_boundary_and_unlisted_package_do_not_invent_a_rank(self):
        assessment = self.assess([{"ecosystem": "PyPI", "name": "fixture-100"},
                                  {"ecosystem": "PyPI", "name": "fixture-101"}])
        first, second = assessment["results"]
        self.assertEqual(first["rank"], 100)
        self.assertEqual(second["status"], "outside_top100")
        self.assertIsNone(second["rank"])
        self.assertIsNone(second["value"])

    def test_registry_specific_name_normalization(self):
        cases = [("pypi", "FRIENDLY__LIB"), ("nuget", "example.client"),
                 ("cargo", "FRIENDLY_LIB"), ("composer", "EXAMPLE/CLIENT")]
        for ecosystem, name in cases:
            with self.subTest(ecosystem=ecosystem):
                self.assertEqual(self.assess([{"ecosystem": ecosystem, "name": name}])["status"], "top100")

    def test_no_substring_fuzzy_cross_ecosystem_or_path_case_matches(self):
        cases = [("npm", "client"), ("npm", "@other/client"), ("npm", "@scope/client-extra"),
                 ("npm", "friendly-lib"), ("Maven", "client"), ("Maven", "ORG.example:client"),
                 ("Go", "github.com/example/client"), ("RubyGems", "FRIENDLY-LIB")]
        for ecosystem, name in cases:
            with self.subTest(ecosystem=ecosystem, name=name):
                self.assertEqual(self.assess([{"ecosystem": ecosystem, "name": name}])["status"], "outside_top100")

    def test_unknown_and_multi_package_statuses_remain_distinct(self):
        outside = {"ecosystem": "PyPI", "name": "unlisted"}
        unknown = {"ecosystem": "Docker", "name": "example/image"}
        top = {"ecosystem": "npm", "name": "@scope/client"}
        self.assertEqual(self.assess([]), {"status": "unknown", "reason": "packages_missing", "results": []})
        self.assertEqual(self.assess([outside])["status"], "outside_top100")
        self.assertEqual(self.assess([outside, unknown])["status"], "unknown")
        mixed = self.assess([top, unknown, outside])
        self.assertEqual(mixed["status"], "top100")
        self.assertEqual([r["status"] for r in mixed["results"]], ["top100", "unknown", "outside_top100"])

    def test_duplicate_registry_names_collapse_without_mutating_input(self):
        packages = [{"ecosystem": "PyPI", "name": "Friendly_Lib"},
                    {"ecosystem": "pypi", "name": "friendly-lib"}]
        original = copy.deepcopy(packages)
        normalized, result = popularity.assess_packages(packages, catalog=self.catalog)
        self.assertEqual(len(normalized), 1)
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(packages, original)

    def test_invalid_packages_are_rejected(self):
        for value in (None, {}, ["requests"], [{}], [{"name": "requests"}],
                      [{"ecosystem": "PyPI", "name": " "}]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.assess(value)

    def test_broken_snapshot_is_rejected_instead_of_treated_as_empty(self):
        mutations = [
            lambda c: c.update(schema_version=2),
            lambda c: c.update(schema_version=True),
            lambda c: c.update(metric="downloads"),
            lambda c: c.update(snapshot_at="2027-01-01"),
            lambda c: c["ecosystems"].pop("Go"),
            lambda c: c["ecosystems"]["PyPI"]["packages"].pop(),
            lambda c: c["ecosystems"]["PyPI"]["packages"][1].update(name="FRIENDLY_LIB"),
            lambda c: c["ecosystems"]["PyPI"]["packages"][1].update(rank=1),
            lambda c: c["ecosystems"]["PyPI"]["packages"][1].update(value=2000),
            lambda c: c["ecosystems"]["PyPI"]["packages"][1].update(value=True),
            lambda c: c["ecosystems"]["PyPI"].update(source_url=""),
        ]
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                catalog = copy.deepcopy(self.catalog)
                mutation(catalog)
                with self.assertRaises(ValueError):
                    popularity.validate_catalog(catalog)

    def test_existing_reports_do_not_infer_package_from_title(self):
        report = cli.validate_report({"findings": [{**finding(), "title": "friendly-libの事案"}]})
        self.assertEqual(report["findings"][0]["library_popularity"]["status"], "unknown")

    def test_popularity_text_is_empty_without_top100_matches(self):
        cases = [None, self.assess([]),
                 self.assess([{"ecosystem": "PyPI", "name": "unlisted"}]),
                 self.assess([{"ecosystem": "Docker", "name": "example/image"}])]
        for assessment in cases:
            with self.subTest(assessment=assessment):
                self.assertEqual(popularity.format_popularity(assessment), "")

    def test_notification_omits_popularity_field_without_matches(self):
        outside = {"ecosystem": "PyPI", "name": "unlisted"}
        unknown = {"ecosystem": "Docker", "name": "example/image"}
        for packages in (None, [], [outside], [unknown], [outside, unknown]):
            with self.subTest(packages=packages), \
                    patch.object(popularity, "load_catalog", return_value=self.catalog):
                report = cli.validate_report({"findings": [finding(packages=packages)]})
                message = cli.format_message(report)
                self.assertIn("*HIGH*", message)
                self.assertIn("架空の要約", message)
                self.assertIn("<!here>", message)
                self.assertNotIn("上位100", message)
                self.assertNotIn("一覧外", message)
                self.assertNotIn("判定不能", message)

    def test_mixed_notification_shows_only_matches_and_keeps_full_assessment(self):
        packages = [{"ecosystem": "PyPI", "name": "friendly-lib"},
                    {"ecosystem": "PyPI", "name": "unlisted"},
                    {"ecosystem": "Docker", "name": "example/image"},
                    {"ecosystem": "npm", "name": "@scope/client"}]
        with patch.object(popularity, "load_catalog", return_value=self.catalog):
            report = cli.validate_report({"findings": [finding(packages=packages)]})
        original = copy.deepcopy(report)
        message = cli.format_message(report)
        self.assertEqual(message.count("上位100照合:"), 1)
        self.assertEqual(message.count("上位100内・1位"), 2)
        self.assertIn("PyPI / friendly-lib", message)
        self.assertIn("npm / @scope/client", message)
        self.assertIn("依存リポジトリ1,000件", message)
        self.assertIn(self.catalog["snapshot_at"], message)
        self.assertIn(self.catalog["ecosystems"]["PyPI"]["source_url"], message)
        for hidden in ("unlisted", "example/image", "一覧外", "判定不能"):
            self.assertNotIn(hidden, message)
        self.assertEqual(report, original)
        self.assertEqual([r["status"] for r in report["findings"][0]["library_popularity"]["results"]],
                         ["top100", "outside_top100", "unknown", "top100"])

    def test_cli_recomputes_supplied_assessment_and_preserves_notification_policy(self):
        payload = {"findings": [
            {**finding(level, [{"ecosystem": "PyPI", "name": "friendly-lib"}]),
             "library_popularity": {"status": "outside_top100", "results": []}}
            for level in cli.SEVERITIES
        ]}
        with patch.object(popularity, "load_catalog", return_value=self.catalog):
            report = cli.validate_report(payload)
        self.assertTrue(all(f["library_popularity"]["status"] == "top100" for f in report["findings"]))
        message = cli.format_message(report)
        self.assertEqual(message.count("上位100内・1位"), 2)
        self.assertEqual(message.count("<!here>"), 1)
        self.assertNotIn("*LOW*", message)
        self.assertNotIn("*MEDIUM*", message)
        self.assertEqual(cli.format_message({"findings": report["findings"][:2]}), "")

    def test_enrichment_is_offline_preserves_all_severities_and_extra_fields(self):
        payload = {"window_start": "開始", "custom": {"preserve": True}, "findings": [
            {**finding(level, [{"ecosystem": "PyPI", "name": "friendly-lib"}]),
             "evidence": ["一次情報"], "library_popularity": {"status": "forged"}}
            for level in cli.SEVERITIES
        ]}
        original = copy.deepcopy(payload)
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(popularity, "load_catalog", return_value=self.catalog), \
                patch.object(socket.socket, "connect", side_effect=AssertionError("外部通信禁止")), \
                patch.object(cli, "post_to_slack", side_effect=AssertionError("通知禁止")), \
                patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(popularity.enrich_main(), 0)
        enriched = json.loads(output.getvalue())
        self.assertEqual(errors.getvalue(), "")
        self.assertEqual(payload, original)
        self.assertEqual(enriched["custom"], payload["custom"])
        self.assertEqual(len(enriched["findings"]), 4)
        for item in enriched["findings"]:
            self.assertEqual(item["evidence"], ["一次情報"])
            self.assertEqual(item["library_popularity"]["status"], "top100")

    def test_enrichment_empty_and_invalid_reports_produce_no_notifications(self):
        for payload, expected in [({"findings": []}, 0), ({"findings": [finding(packages=None)]}, 0),
                                  ({"findings": [finding(packages={})]}, 2), ({"findings": "invalid"}, 2)]:
            output, errors = io.StringIO(), io.StringIO()
            with self.subTest(payload=payload), patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                    patch.object(cli, "post_to_slack") as post, \
                    redirect_stdout(output), redirect_stderr(errors):
                self.assertEqual(popularity.enrich_main(), expected)
                post.assert_not_called()
            if expected == 0:
                json.loads(output.getvalue())
            else:
                self.assertEqual(output.getvalue(), "")
                self.assertTrue(errors.getvalue())


class ManualUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "scripts/update_top_libraries.py"
        spec = importlib.util.spec_from_file_location("update_top_libraries", path)
        cls.updater = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.updater)

    def test_manual_update_requests_each_registry_in_metric_order(self):
        urls = []
        def fetch(url):
            urls.append(url)
            return [{"name": f"package-{rank}", "dependent_repos_count": 1001-rank} for rank in range(1, 101)]
        catalog = self.updater.build_catalog(fetch, snapshot_at="2027-01-01T00:00:00Z")
        self.assertEqual(len(urls), 8)
        self.assertTrue(all("sort=dependent_repos_count&order=desc&per_page=100" in url for url in urls))
        popularity.validate_catalog(catalog)

    def test_partial_or_bad_update_keeps_previous_file(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "ranking.json"
            output.write_text("previous snapshot")
            def fetch(url):
                if "pypi.org" in url:
                    raise OSError("取得失敗")
                return [{"name": f"package-{rank}", "dependent_repos_count": 1001-rank} for rank in range(1, 101)]
            with self.assertRaises(OSError):
                self.updater.write_catalog(output, self.updater.build_catalog(fetch))
            self.assertEqual(output.read_text(), "previous snapshot")
            invalid = fixture_catalog()
            invalid["ecosystems"]["PyPI"]["packages"].pop()
            with self.assertRaises(ValueError):
                self.updater.write_catalog(output, invalid)
            self.assertEqual(output.read_text(), "previous snapshot")
            self.updater.write_catalog(output, fixture_catalog())
            popularity.validate_catalog(json.loads(output.read_text()))
            self.assertEqual([p.name for p in output.parent.iterdir()], [output.name])


if __name__ == "__main__":
    unittest.main()
