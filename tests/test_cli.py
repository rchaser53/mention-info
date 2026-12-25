import io
import json
import os
import socket
import ssl
import urllib.error
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

from mention_info import cli
from mention_info.history import history_path, save_history


def finding(severity):
    return {"title": f"事案{severity}", "severity": severity,
            "url": f"https://example.com/{severity}", "summary": f"要約{severity}"}


class NotificationPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.history = Path(self.temp.name) / "posted-articles.json"
        env = patch.dict(os.environ, {"MENTION_INFO_HISTORY_PATH": str(self.history)})
        env.start()
        self.addCleanup(env.stop)

    def run_cli(self, payload, webhook=False, delivery_error=None):
        output, errors = io.StringIO(), io.StringIO()
        env = {"MENTION_INFO_HISTORY_PATH": str(self.history)}
        if webhook:
            env["SLACK_WEBHOOK_URL"] = "https://example.invalid/test"
        with patch.dict(os.environ, env, clear=True), \
                patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                patch.object(cli, "post_to_slack", side_effect=delivery_error) as post, \
                patch.object(cli, "create_voicevox_audio", return_value=Path("test.wav")) as audio, \
                redirect_stdout(output), redirect_stderr(errors):
            code = cli.main()
        return code, output.getvalue(), errors.getvalue(), post, audio

    def test_non_notifiable_reports_do_not_require_webhook_or_call_services(self):
        for levels in ([], ["LOW"], ["MEDIUM"], ["LOW", "MEDIUM"]):
            with self.subTest(levels=levels):
                code, out, err, post, audio = self.run_cli(
                    {"findings": [finding(s) for s in levels], "audio": True})
                self.assertEqual(code, 0)
                self.assertIn("送信しませんでした", out)
                self.assertEqual(err, "")
                post.assert_not_called()
                audio.assert_not_called()

    def test_high_and_critical_send_with_here(self):
        for level in ("HIGH", "CRITICAL"):
            with self.subTest(level=level):
                code, out, err, post, audio = self.run_cli(
                    {"findings": [finding(level)]}, webhook=True)
                self.assertEqual(code, 0)
                self.assertIn("Slackに1件", out)
                self.assertEqual(err, "")
                self.assertEqual(post.call_args.args[1].count("<!here>"), 1)
                self.assertIn(f"事案{level}", post.call_args.args[1])
                audio.assert_not_called()

    def test_format_message_mentions_only_notifiable_reports(self):
        cases = (
            ([], False),
            (["LOW"], False),
            (["MEDIUM"], False),
            (["LOW", "MEDIUM"], False),
            (["HIGH"], True),
            (["CRITICAL"], True),
            (["LOW", "MEDIUM", "HIGH"], True),
            (["HIGH", "CRITICAL"], True),
            (list(cli.SEVERITIES), True),
        )
        for levels, should_notify in cases:
            with self.subTest(levels=levels):
                report = cli.validate_report({"findings": [finding(s) for s in levels]})
                message = cli.format_message(report)
                if not should_notify:
                    self.assertEqual(message, "")
                    continue
                self.assertEqual(message.count("<!here>"), 1)
                for level in cli.SEVERITIES:
                    if level in levels and level in ("HIGH", "CRITICAL"):
                        self.assertIn(f"事案{level}", message)
                    else:
                        self.assertNotIn(f"事案{level}", message)

    def test_mixed_report_excludes_lower_severities_from_text_audio_and_count(self):
        code, out, err, post, audio = self.run_cli({
            "window_start": "2026-01-01T00:00:00Z",
            "window_end": "2026-01-02T00:00:00Z",
            "findings": [finding(s) for s in cli.SEVERITIES], "audio": True,
            "notify": False, "mention": "none", "message": "事案MEDIUM",
            "audio_text": "事案LOW",
        }, webhook=True)
        self.assertEqual(code, 0)
        self.assertIn("Slackに2件", out)
        self.assertEqual(err, "")
        message = post.call_args.args[1]
        spoken = audio.call_args.args[0]
        self.assertIn("2026-01-01T00:00:00Z", message)
        self.assertEqual(message.count("<!here>"), 1)
        for level in cli.SEVERITIES:
            for content in (message, spoken):
                if level in ("HIGH", "CRITICAL"):
                    self.assertIn(f"事案{level}", content)
                else:
                    self.assertNotIn(f"事案{level}", content)

    def test_all_findings_are_validated_even_when_not_notifiable(self):
        for bad in ({**finding("MEDIUM"), "summary": ""}, finding("UNKNOWN")):
            with self.subTest(bad=bad):
                code, out, err, post, audio = self.run_cli(
                    {"findings": [finding("HIGH"), bad]}, webhook=True)
                self.assertEqual(code, 2)
                post.assert_not_called()
                audio.assert_not_called()

    def test_high_requires_webhook(self):
        code, out, err, post, audio = self.run_cli({"findings": [finding("HIGH")]})
        self.assertEqual(code, 2)
        self.assertIn("SLACK_WEBHOOK_URL", err)
        post.assert_not_called()

    def test_audio_failure_prevents_slack_delivery(self):
        with patch.object(cli, "create_voicevox_audio", side_effect=RuntimeError("音声合成失敗")), \
                patch.object(cli, "post_to_slack") as post, \
                patch.dict(os.environ, {"SLACK_WEBHOOK_URL": "https://example.invalid/test"}), \
                patch("sys.stdin", io.StringIO(json.dumps({"findings": [finding("HIGH")], "audio": True}))), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(), 2)
            post.assert_not_called()

    def test_repeated_article_is_not_sent_even_if_title_or_severity_changes(self):
        article = finding("HIGH")
        self.assertEqual(self.run_cli({"findings": [article]}, webhook=True)[0], 0)
        stored = json.loads(self.history.read_text())["articles"][article["url"]]
        self.assertEqual(stored["title"], article["title"])
        self.assertEqual(stored["severity"], "HIGH")
        self.assertTrue(stored["posted_at"])
        changed = {**article, "title": "更新記事", "severity": "CRITICAL"}
        code, out, err, post, audio = self.run_cli({"findings": [changed], "audio": True})
        self.assertEqual(code, 0)  # 投稿済みならWebhookも不要
        self.assertIn("すべて投稿済み", out)
        post.assert_not_called()
        audio.assert_not_called()

    def test_only_new_articles_appear_in_text_count_audio_and_history(self):
        self.run_cli({"findings": [finding("HIGH")]}, webhook=True)
        code, out, err, post, audio = self.run_cli({
            "findings": [finding(s) for s in cli.SEVERITIES], "audio": True,
        }, webhook=True)
        self.assertEqual(code, 0)
        self.assertIn("Slackに1件", out)
        self.assertIn("<!here>", post.call_args.args[1])
        for content in (post.call_args.args[1], audio.call_args.args[0]):
            self.assertIn("事案CRITICAL", content)
            for level in ("LOW", "MEDIUM", "HIGH"):
                self.assertNotIn(f"事案{level}", content)
        self.assertEqual(set(json.loads(self.history.read_text())["articles"]), {
            finding("HIGH")["url"], finding("CRITICAL")["url"],
        })

    def test_new_high_has_here_after_posted_critical_is_excluded(self):
        self.assertEqual(self.run_cli({"findings": [finding("CRITICAL")]}, webhook=True)[0], 0)
        code, out, err, post, _ = self.run_cli({
            "findings": [finding("CRITICAL"), finding("HIGH")],
        }, webhook=True)
        self.assertEqual(code, 0)
        self.assertIn("Slackに1件", out)
        self.assertEqual(err, "")
        message = post.call_args.args[1]
        self.assertIn("事案HIGH", message)
        self.assertNotIn("事案CRITICAL", message)
        self.assertEqual(message.count("<!here>"), 1)

    def test_duplicate_urls_and_fragments_in_one_report_are_sent_once(self):
        article = finding("HIGH")
        code, out, err, post, audio = self.run_cli({"findings": [
            article, {**article, "url": article["url"] + "#details"}, article,
        ]}, webhook=True)
        self.assertEqual(code, 0)
        self.assertIn("Slackに1件", out)
        self.assertEqual(post.call_args.args[1].count("事案HIGH"), 1)
        self.assertEqual(len(json.loads(self.history.read_text())["articles"]), 1)

    def test_queries_are_preserved_as_distinct_articles(self):
        article = finding("HIGH")
        code, out, err, post, audio = self.run_cli({"findings": [
            {**article, "url": "https://example.com/article?id=1"},
            {**article, "url": "https://example.com/article?id=2"},
        ]}, webhook=True)
        self.assertEqual(code, 0)
        self.assertIn("Slackに2件", out)

    def test_low_medium_do_not_create_history_or_suppress_later_high(self):
        article = finding("MEDIUM")
        self.run_cli({"findings": [article]})
        self.assertFalse(self.history.exists())
        code, out, err, post, audio = self.run_cli({
            "findings": [{**article, "severity": "HIGH"}],
        }, webhook=True)
        self.assertEqual(code, 0)
        post.assert_called_once()

    def test_delivery_failure_does_not_mark_articles_as_posted(self):
        with patch.object(cli, "post_to_slack", side_effect=cli.SlackDeliveryError("送信失敗", uncertain=False)), \
                patch.dict(os.environ, {"SLACK_WEBHOOK_URL": "https://example.invalid/test"}), \
                patch("sys.stdin", io.StringIO(json.dumps({"findings": [finding("HIGH")]}))), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(), 2)
        self.assertEqual(json.loads(self.history.read_text())["articles"], {})
        self.assertEqual(self.run_cli({"findings": [finding("HIGH")]}, webhook=True)[0], 0)
        self.assertEqual(len(json.loads(self.history.read_text())["articles"]), 1)

    def test_corrupt_or_invalid_history_stops_before_delivery(self):
        for text in ('{', '[]', '{"schema_version": 9}',
                     '{"schema_version": 1, "articles": []}',
                     '{"schema_version": 1, "articles": {"x": {}}}'):
            with self.subTest(text=text):
                self.history.write_text(text)
                code, out, err, post, audio = self.run_cli(
                    {"findings": [finding("HIGH")]}, webhook=True)
                self.assertEqual(code, 2)
                post.assert_not_called()
                audio.assert_not_called()
                self.assertEqual(self.history.read_text(), text)

    def test_unwritable_history_stops_before_delivery(self):
        with patch.object(cli, "save_history", side_effect=OSError("書き込み不可")):
            code, out, err, post, audio = self.run_cli(
                {"findings": [finding("HIGH")], "audio": True}, webhook=True)
        self.assertEqual(code, 2)
        post.assert_not_called()
        audio.assert_not_called()

    def test_post_delivery_save_failure_is_reported_without_retry(self):
        original = save_history
        calls = 0
        def save(path, history):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("保存失敗")
            original(path, history)
        with patch.object(cli, "save_history", side_effect=save):
            code, out, err, post, audio = self.run_cli(
                {"findings": [finding("HIGH")]}, webhook=True)
        self.assertEqual(code, 2)
        self.assertIn("Slack送信は成功", err)
        self.assertIn("再送せず", err)
        post.assert_called_once()

    def test_uncertain_delivery_is_not_automatically_retried(self):
        payload = {"findings": [finding("HIGH")]}
        code, out, err, post, audio = self.run_cli(
            payload, webhook=True, delivery_error=TimeoutError("応答待ちタイムアウト"))
        self.assertEqual(code, 2)
        code, out, err, post, audio = self.run_cli(payload, webhook=True)
        self.assertEqual(code, 2)
        post.assert_not_called()
        self.assertIn("送信結果が未確定", err)

    def test_success_followed_by_save_failure_is_not_automatically_retried(self):
        original = save_history
        calls = 0
        def save(path, history):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("保存失敗")
            original(path, history)
        payload = {"findings": [finding("HIGH")]}
        with patch.object(cli, "save_history", side_effect=save):
            self.assertEqual(self.run_cli(payload, webhook=True)[0], 2)
        code, out, err, post, audio = self.run_cli(payload, webhook=True)
        self.assertEqual(code, 2)
        post.assert_not_called()

    def test_actual_webhook_errors_classify_confirmed_and_uncertain_failures(self):
        cases = [
            (urllib.error.URLError(socket.gaierror(-2, "DNS失敗")), False),
            (urllib.error.URLError(ConnectionRefusedError("接続拒否")), False),
            (urllib.error.URLError(ssl.SSLCertVerificationError("証明書検証失敗")), False),
            (urllib.error.HTTPError("https://example.invalid/secret", 400, "拒否", {}, None), False),
            (urllib.error.HTTPError("https://example.invalid/secret", 503, "障害", {}, None), True),
            (urllib.error.URLError(TimeoutError("応答なし")), True),
            (TimeoutError("応答なし"), True),
        ]
        for failure, uncertain in cases:
            with self.subTest(failure=type(failure).__name__, uncertain=uncertain):
                with patch.object(cli.urllib.request, "urlopen", side_effect=failure):
                    with self.assertRaises(cli.SlackDeliveryError) as caught:
                        cli.post_to_slack("https://example.invalid/secret", "架空通知")
                self.assertEqual(caught.exception.uncertain, uncertain)
                self.assertNotIn("secret", str(caught.exception))

    def test_old_history_without_pending_still_suppresses_articles(self):
        item = finding("HIGH")
        self.history.write_text(json.dumps({"schema_version": 1, "articles": {
            item["url"]: {**item, "posted_at": "2026-12-01T00:00:00Z"},
        }}))
        code, out, err, post, audio = self.run_cli({"findings": [item]})
        self.assertEqual(code, 0)
        post.assert_not_called()

    def test_abrupt_process_exit_leaves_pending_and_prevents_next_delivery(self):
        script = """
import os
from mention_info import cli
cli.post_to_slack = lambda *args: os._exit(42)
raise SystemExit(cli.main())
"""
        env = {**os.environ, "PYTHONPATH": str(Path(cli.__file__).resolve().parents[1]),
               "SLACK_WEBHOOK_URL": "https://example.invalid/test"}
        payload = {"findings": [finding("HIGH")]}
        result = subprocess.run([sys.executable, "-c", script],
                                input=json.dumps(payload), capture_output=True,
                                text=True, env=env, timeout=10)
        self.assertEqual(result.returncode, 42)
        history = json.loads(self.history.read_text())
        self.assertEqual(history["articles"], {})
        self.assertEqual(set(history["pending"]), {finding("HIGH")["url"]})
        code, out, err, post, audio = self.run_cli(payload, webhook=True)
        self.assertEqual(code, 2)
        post.assert_not_called()
        audio.assert_not_called()

    def test_invalid_webhook_configuration_does_not_leave_pending_or_leak_value(self):
        payload = {"findings": [finding("HIGH")], "audio": True}
        for value in ("secret-token", "ftp://example.invalid/secret-token",
                      "https:///secret-token", "https://example.invalid:bad/secret-token",
                      "https://example.invalid/secret-token\ninvalid"):
            with self.subTest(value=value):
                output, errors = io.StringIO(), io.StringIO()
                with patch.dict(os.environ, {"SLACK_WEBHOOK_URL": value}), \
                        patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                        patch.object(cli, "post_to_slack") as post, \
                        patch.object(cli, "create_voicevox_audio") as audio, \
                        redirect_stdout(output), redirect_stderr(errors):
                    code = cli.main()
                self.assertEqual(code, 2)
                post.assert_not_called()
                audio.assert_not_called()
                self.assertNotIn("secret-token", errors.getvalue())
                if self.history.exists():
                    self.assertEqual(json.loads(self.history.read_text())["pending"], {})
        self.assertEqual(self.run_cli(payload, webhook=True)[0], 0)

    def test_malformed_webhook_request_is_rejected_without_disclosing_url(self):
        for value in ("secret-token", "https://example.invalid:bad/secret-token"):
            with self.subTest(value=value), patch.object(cli.urllib.request, "urlopen") as request:
                with self.assertRaises(ValueError) as error:
                    cli.post_to_slack(value, "架空通知")
                self.assertNotIn("secret-token", str(error.exception))
                request.assert_not_called()

    def test_history_lock_is_held_during_slack_delivery(self):
        probe = """
import fcntl, sys
with open(sys.argv[1], 'a') as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(0)
    sys.exit(1)
"""
        def check_lock(*args):
            result = subprocess.run([sys.executable, "-c", probe,
                                     str(self.history) + ".lock"], timeout=10)
            self.assertEqual(result.returncode, 0)
        with patch.object(cli, "post_to_slack", side_effect=check_lock), \
                patch.dict(os.environ, {"SLACK_WEBHOOK_URL": "https://example.invalid/test"}), \
                patch("sys.stdin", io.StringIO(json.dumps({"findings": [finding("HIGH")]}))), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(), 0)

    def test_independent_processes_share_history_and_suppress_concurrent_duplicates(self):
        script = """
import socket, sys, time
from pathlib import Path
from mention_info import cli

def deny(*args, **kwargs):
    raise AssertionError('外部通信禁止')
socket.socket = deny

def post(url, message):
    with Path(sys.argv[1]).open('a') as log:
        log.write('posted\\n')
    time.sleep(0.15)  # 別プロセスが送信・保存の区間に重なるようにする
cli.post_to_slack = post
raise SystemExit(cli.main())
"""
        log = Path(self.temp.name) / "deliveries.txt"
        env = {**os.environ, "PYTHONPATH": str(Path(cli.__file__).resolve().parents[1]),
               "SLACK_WEBHOOK_URL": "https://example.invalid/test"}
        payload = json.dumps({"findings": [finding("HIGH")]})
        processes = []
        try:
            for _ in range(2):
                process = subprocess.Popen([sys.executable, "-c", script, str(log)],
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True, env=env,
                                           cwd=self.temp.name)
                processes.append(process)
                process.stdin.write(payload)
                process.stdin.close()
                process.stdin = None
            outputs = []
            for process in processes:
                out, err = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0, err)
                outputs.append(out)
            self.assertEqual(log.read_text().splitlines(), ["posted"])
            self.assertEqual(sum("Slackに1件" in out for out in outputs), 1)
            self.assertEqual(sum("すべて投稿済み" in out for out in outputs), 1)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                process.communicate()

    def test_history_default_is_independent_of_cwd_and_source_checkout(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(Path, "home", return_value=Path(self.temp.name)):
            self.assertEqual(history_path(), (Path(self.temp.name) / ".local/state/mention-info/posted-articles.json").resolve())
        with patch.dict(os.environ, {"XDG_STATE_HOME": self.temp.name}, clear=True):
            self.assertEqual(history_path(), (Path(self.temp.name) / "mention-info/posted-articles.json").resolve())
        with patch.dict(os.environ, {"XDG_STATE_HOME": "relative"}, clear=True), \
                patch.object(Path, "home", return_value=Path(self.temp.name)):
            self.assertEqual(history_path(), (Path(self.temp.name) / ".local/state/mention-info/posted-articles.json").resolve())

    def test_generic_notification_remains_compatible(self):
        code, out, err, post, audio = self.run_cli(
            {"notify": True, "message": "他タスク", "mention": "none", "audio_text": "読み上げ"}, webhook=True)
        self.assertEqual(code, 0)
        self.assertEqual(post.call_args.args[1], "他タスク")
        audio.assert_called_once_with("読み上げ")
        code, out, err, post, audio = self.run_cli({"notify": False})
        self.assertEqual(code, 0)
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
