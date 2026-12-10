import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from intel_ingest import config, curator_cli, dedup, delivery, http_client, radar_cli
from intel_ingest.adapters import github_agent, tikhub

TODAY = dt.date(2026, 12, 10)


class MigrationTests(unittest.TestCase):
    def test_configuration_preserves_process_values(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"RADAR_VALUE": "process"}, clear=True):
            path = Path(temp) / ".env"
            path.write_text('export RADAR_VALUE=local\nOTHER_VALUE="${RADAR_VALUE}/path"\n')
            config.load_env(path)
            self.assertEqual(config.expand("${OTHER_VALUE}"), "process/path")
            with self.assertRaises(ValueError):
                config.expand("${UNSET_VALUE}")

    def test_seen_state_expires_and_keeps_strongest_duplicate(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "seen_items.json"
            dedup.write_json(path, {"old": "2025-01-01", "new": "2026-12-09"})
            seen = dedup.load_seen(path, TODAY)
            self.assertEqual(seen, {"new": "2026-12-09"})
            items = [{"id": "new", "score": score, "published_at": ""} for score in (2, 9)]
            new, recent = dedup.partition(items, seen)
            self.assertFalse(new)
            self.assertEqual(recent[0]["score"], 9)

    def test_tikhub_relevance_precedes_engagement(self):
        filters = {"require_regex_any": ["fde"], "ai_context_terms": ["ai"],
                   "recruit_terms": ["hiring"], "client_override_terms": ["pilot"],
                   "boost_terms": ["pilot"], "hype_penalty_terms": ["free course"],
                   "spam_patterns": ["免费自取"], "blocked_subreddits": ["r/jobs"]}
        self.assertIsNone(tikhub.signal_score(10000, "AI FDE hiring", "", filters))
        self.assertIsNone(tikhub.signal_score(10000, "AI FDE 免费自取", "", filters))
        self.assertIsNone(tikhub.signal_score(10000, "AI FDE pilot", "jobs", filters))
        self.assertGreater(tikhub.signal_score(50, "AI FDE hiring pilot", "", filters),
                           tikhub.signal_score(50, "AI FDE free course", "", filters))

    def test_tikhub_public_fetch_normalizes_all_platforms(self):
        search_data = {
            "wechat": {"items": [{"docID": "wx1", "title": "Wechat"}]},
            "xiaohongshu": {"items": [{"id": "note1", "title": "Note"}]},
            "douyin": {"nested": {"aweme_id": "video1", "desc": "Short video"}},
            "bilibili": {"data": {"result": [{"bvid": "BV1", "title": "Bili"}]}},
            "weibo": {"statuses": [{"mid": "post1", "text": "Post"}]},
            "twitter": {"entry": {"tweet_results": {"result": {
                "rest_id": "tweet1", "legacy": {"full_text": "Tweet"},
            }}}},
            "reddit": {"nested": {"id": "reddit1", "subredditName": "opensource",
                                  "title": "A Reddit discussion", "permalink": "/r/opensource/a"}},
            "youtube": {"nested": {"videoId": "youtube1", "title": "Clip", "views": "1.2K views"}},
            "tiktok": {"search_item_list": [{"aweme_info": {
                "aweme_id": "tiktok1", "desc": "Short clip", "author": {"unique_id": "demo"},
            }}]},
        }
        endpoint_data = {tikhub.SEARCH[platform][0]: data for platform, data in search_data.items()}

        def http(url, **kwargs):
            agent = kwargs["headers"].get("User-Agent", "")
            self.assertTrue(agent.startswith("intel-ingest-skills/"))
            self.assertNotIn("Python-urllib", agent)
            endpoint = url.split("/api/v1/", 1)[1]
            if endpoint.endswith("get_user_info"):
                return {"user_data": {"balance": 4, "free_credit": 1}}
            return {"code": 200, "data": endpoint_data[endpoint]}

        cfg = {"token_env": "TEST_TIKHUB_TOKEN", "check_credit": True,
               "queries": [{"platform": name, "label": name, "keyword": "sample"}
                           for name in search_data]}
        with patch.dict(os.environ, {"TEST_TIKHUB_TOKEN": "fixture"}):
            rows, success, failed, credit = tikhub.fetch(
                cfg, dt.datetime.combine(TODAY, dt.time.min, dt.timezone.utc), http)
        self.assertEqual(len(success), 9)
        self.assertFalse(failed)
        self.assertEqual({row["channel_label"] for row in rows}, set(search_data))
        self.assertEqual(next(row for row in rows if row["platform"] == "YouTube")["metrics"]["view"], 1200)
        self.assertIn("4 USD", credit)
        self.assertTrue(all({"id", "url", "published_at", "summary", "score"} <= row.keys() for row in rows))

    def test_tikhub_http_errors_omit_upstream_body_and_credentials(self):
        cfg = {"token_env": "TEST_TIKHUB_TOKEN", "check_credit": True,
               "queries": [{"platform": "douyin", "label": "Douyin", "keyword": "sample"}]}

        def open_request(request, *, timeout):
            agent = request.get_header("User-agent", "")
            self.assertTrue(agent.startswith("intel-ingest-skills/"))
            self.assertEqual(request.get_header("Authorization"), "Bearer fixture-token")
            is_credit = request.full_url.endswith("get_user_info")
            self.assertEqual(request.get_method(), "GET" if is_credit else "POST")
            code = 503 if is_credit else 403
            raise HTTPError(request.full_url, code, "fixture-token",
                            {}, io.BytesIO(b"upstream body containing fixture-token"))

        opener = Mock()
        opener.open.side_effect = open_request
        with patch.dict(os.environ, {"TEST_TIKHUB_TOKEN": "fixture-token"}), \
                patch.object(http_client.urllib.request, "build_opener", return_value=opener):
            items, success, failed, credit = tikhub.fetch(cfg, dt.datetime.now(dt.timezone.utc))

        self.assertEqual((items, success, credit), ([], [], "未知"))
        self.assertEqual(failed, ["Douyin: HTTP 403", "TikHub credit: HTTP 503"])

    def test_github_redirect_preserves_auth_only_on_exact_https_origin(self):
        source = Request("https://api.github.com/repos/example/old", headers={"Authorization": "Bearer fixture"})
        redirect = http_client.SameOriginRedirect(True)
        relocated = redirect.redirect_request(source, None, 301, "", {}, "https://api.github.com/repositories/123")
        self.assertEqual(relocated.get_header("Authorization"), "Bearer fixture")
        for url in ("https://example.org/repositories/123", "http://api.github.com/repositories/123"):
            self.assertIsNone(redirect.redirect_request(source, None, 301, "", {}, url))

    def test_github_blacklist_and_watchlist(self):
        def github(url, **kwargs):
            if url.endswith("/search/repositories"):
                return {"items": [
                    {"full_name": name, "description": "AI agent for tasks", "topics": ["ai-agent"],
                     "pushed_at": "2026-12-09T00:00:00Z", "stargazers_count": 20,
                     "html_url": f"https://github.com/{name}"}
                    for name in ("example/agent", "Example/Blocked")
                ]}
            if url.endswith("/readme"):
                return {"encoding": "base64", "content": "VXNlZnVsIHdvcmtmbG93"}
            if url.endswith("/commits"):
                return [{"sha": "abcdef0123", "commit": {"message": "fix\nbody"}}]
            if url.endswith("/pulls"):
                return [{"number": 4, "title": "Improve checks"}]
            if url.endswith("/issues"):
                return [{"number": 4, "pull_request": {}}, {"number": 5, "title": "Issue"}]
            return {"stargazers_count": 20, "html_url": "https://github.com/example/agent"}

        cfg = {"days": 30, "limit": 5, "topic_terms": ["ai-agent"], "keywords": ["ai agent"],
               "blacklist": ["example/blocked"], "watchlist": {"tracking": [{"repo": "example/agent"}]}}
        items, watch, ok, failures = github_agent.fetch(cfg, TODAY, Mock(side_effect=github))
        self.assertFalse(failures)
        self.assertEqual([item["title"] for item in items], ["example/agent"])
        self.assertIn("Useful workflow", items[0]["summary"])
        self.assertEqual(watch[0]["category"], "tracking")
        self.assertEqual(watch[0]["commits"][0]["message"], "fix")
        self.assertEqual(watch[0]["open_prs"][0]["number"], 4)
        self.assertEqual([issue["number"] for issue in watch[0]["open_issues"]], [5])

    def test_dingtalk_checks_payload_and_keeps_ai_tag(self):
        cfg = {"open_dingtalk_id_env": "DWS_TEST_ID", "title_template": "{date} report"}
        with patch.dict(os.environ, {"DWS_TEST_ID": "test-id", "HTTPS_PROXY": "proxy", "all_proxy": "proxy"}):
            for response, expected in [({}, False), ({"success": True, "failedCount": 1}, False),
                                       ({"success": True, "failedCount": 0}, True)]:
                run = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(response), ""))
                self.assertIs(delivery.send_dingtalk(cfg, "$10", TODAY, "fde", run=run)[0], expected)
                args, kwargs = run.call_args
                self.assertIn("--ai-tag=true", args[0])
                self.assertEqual(kwargs["input"], "USD10")
                self.assertNotIn("HTTPS_PROXY", kwargs["env"])
                self.assertNotIn("all_proxy", kwargs["env"])

    def test_dingtalk_wait_delivery_receipts(self):
        markdown = {
            "conversationId": "conversation-fixture", "deliveryStatus": "delivered",
            "idempotencyKey": "key-fixture", "openMessageId": "message-fixture",
        }
        attachment = {
            "ok": True, "result": {"success": True, "result": {"openTaskId": "task-fixture"}},
            "sendReceipt": {"openTaskId": "task-fixture"},
        }
        self.assertTrue(delivery.dingtalk_receipt(attachment))
        self.assertTrue(delivery.dingtalk_receipt({"succeededCount": 1, "requestedCount": 1}))
        self.assertFalse(delivery.dingtalk_receipt({**markdown, "data": {"deliveryStatus": "pending"}}))
        for wrapper in (None, "data", "deliveryResult"):
            scenarios = [
                (markdown, True),
                ({**markdown, "failedCount": 1}, False),
                ({**markdown, "error": "delivery failed"}, False),
                *[({**markdown, "deliveryStatus": status}, False)
                  for status in ("failed", "timeout", "pending", "unknown")],
            ]
            for row, expected in scenarios:
                with self.subTest(wrapper=wrapper, row=row):
                    receipt = {wrapper: row} if wrapper else dict(row)
                    if not expected:
                        receipt["ok"] = True
                    self.assertIs(delivery.dingtalk_receipt(receipt), expected)

    def test_feishu_actions_stop_before_next_heading(self):
        md = ("## 四、行动\n1. **验证试点报价方案**：[案例](https://example.org)\n"
              "- Short\n## 五、附录\n- This should be excluded\n")
        self.assertEqual(delivery.extract_action_items(md, "## 四、行动", 2), ["验证试点报价方案：案例"])

    def test_feishu_requires_api_success_and_deduplicates_task_title(self):
        cfg = {"app_id_env": "TEST_FEISHU_APP", "app_secret_env": "TEST_FEISHU_KEY",
               "open_id_env": "TEST_FEISHU_RECIPIENT", "title_template": "{date} report",
               "todos": {"enabled": True, "section_heading": "## Actions",
                         "owner_open_id_env": "TEST_FEISHU_RECIPIENT"}}
        markdown = "## Actions\n1. Validate the pilot price: record feedback"
        token = {"code": 0, "tenant_access_token": "fixture"}
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "TEST_FEISHU_APP": "app-fixture", "TEST_FEISHU_KEY": "key-fixture",
            "TEST_FEISHU_RECIPIENT": "user-fixture",
        }):
            args = (cfg, markdown, TODAY, "fde", "Asia/Shanghai", Path(temp))
            bad = Mock(side_effect=[token, {"code": 123}])
            self.assertFalse(delivery.send_feishu(*args, http=bad)[0])
            self.assertFalse((Path(temp) / "feishu_todos.json").exists())
            task = {"code": 0, "data": {"task": {"guid": "task-fixture"}}}
            http = Mock(side_effect=[token, {"code": 0}, task, token, {"code": 0}])
            ok, detail, receipt = delivery.send_feishu(*args, http=http)
            self.assertTrue(ok)
            self.assertEqual(receipt["created"], 1)
            self.assertEqual(detail, {"code": 0})
            task_body = http.call_args.kwargs["body"]
            expected = dt.datetime(2026, 12, 13, 13, tzinfo=dt.timezone.utc)
            self.assertEqual(task_body["due"]["timestamp"], str(int(expected.timestamp() * 1000)))
            self.assertIn("receive_id_type=open_id", http.call_args_list[1].args[0])
            receipt = delivery.send_feishu(*args, http=http)[2]
            self.assertEqual((receipt["created"], receipt["skipped_duplicate"]), (0, 1))

    def test_radar_marks_seen_only_after_all_delivery_steps(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            report = root / "report.md"
            report.write_text("Report")
            cfg = {"name": "fde", "state_dir": str(root / "state"), "raw_dir": str(root / "raw"),
                   "delivery": {"dingtalk": {"enabled": True}}}
            payload = {"meta": {"profile": "fde", "today": str(TODAY)}, "top_new_items": [{"id": "public:1"}]}
            dedup.write_json(radar_cli.candidates_path(cfg, TODAY), payload)
            self.assertNotEqual(radar_cli.candidates_path(cfg, TODAY, True), radar_cli.candidates_path(cfg, TODAY))
            state = root / "state" / "seen_items.json"
            result = radar_cli.deliver_report(cfg, report, TODAY, True)
            self.assertTrue(result["dingtalk_detail"]["simulated"])
            self.assertFalse(state.parent.exists())
            with patch.object(delivery, "deliver", return_value={"ok": False, "delivered": False}):
                self.assertEqual(radar_cli.deliver_report(cfg, report, TODAY)["seen_updated"], 0)
            self.assertFalse(state.exists())
            with patch.object(delivery, "deliver", return_value={"ok": True, "delivered": True}):
                self.assertEqual(radar_cli.deliver_report(cfg, report, TODAY)["seen_updated"], 1)
                self.assertEqual(radar_cli.deliver_report(cfg, report, TODAY)["seen_updated"], 0)
            self.assertEqual(dedup.read_state(state), {"public:1": str(TODAY)})

    def test_curator_rejects_symlink_target_before_backup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / "other.md"
            original.write_text("untouched")
            (root / "topic.md").symlink_to(original)
            cfg = {"kb_root": str(root), "target_files": ["topic.md"]}
            with self.assertRaisesRegex(ValueError, "unsafe document path"):
                curator_cli.target_paths(cfg)
            self.assertEqual(original.read_text(), "untouched")

    def test_curator_whitelist_precedes_backup_and_writes_are_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            daily = root / "daily"
            daily.mkdir()
            (daily / "2026-12-09_digest.md").write_text("reference")
            topic = root / "topic.md"
            original = "# Topic\n\n## 周度增量沉淀\n\n## 保留内容\n\nOriginal\n"
            topic.write_text(original)
            plan = root / "plan.json"
            cfg = {"kb_root": str(root), "daily_dir": str(daily), "state_dir": str(root / "state"),
                   "backup_dir": str(root / "backup"), "target_files": ["topic.md"]}
            update = {"file": "topic.md", "bullets": ["A sourced fact"]}
            plan.write_text(json.dumps({"weekly_summary": "Summary", "updates": [
                update, {"file": "../outside.md", "bullets": ["invalid"]}]}))
            with self.assertRaises(ValueError):
                curator_cli.apply_plan(cfg, plan, TODAY)
            self.assertEqual(topic.read_text(), original)
            self.assertFalse((root / "backup").exists())
            plan.write_text(json.dumps({"weekly_summary": "Summary", "updates": [update]}))
            result = curator_cli.apply_plan(cfg, plan, TODAY)
            self.assertEqual(result["merged_reports"], 1)
            self.assertEqual((Path(result["backup_dir"]) / "topic.md").read_text(), original)
            self.assertEqual(curator_cli.apply_plan(cfg, plan, TODAY)["merged_reports"], 0)
            (daily / "2026-12-10_second_digest.md").write_text("second reference")
            another = {"file": "topic.md", "bullets": ["Another sourced fact"]}
            plan.write_text(json.dumps({"weekly_summary": "Summary", "updates": [another]}))
            curator_cli.apply_plan(cfg, plan, TODAY)
            updated = topic.read_text()
            self.assertEqual(updated.count("周度整理"), 1)
            self.assertLess(updated.index("A sourced fact"), updated.index("保留内容"))
            self.assertIn("外部参考", updated)
            self.assertIn("Another sourced fact", updated)

    def test_inbox_scan_does_not_modify_or_read_document_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            inbox = Path(temp)
            for name in ("2026-11-01_同一主题_整理稿.md", "2026-12-09_同一主题_调研稿.md"):
                (inbox / name).write_text("untouched")
            with patch.object(Path, "read_text", side_effect=AssertionError):
                result = curator_cli.scan_inbox(inbox, TODAY, 14)
            self.assertEqual(len(result["stale_files"]), 1)
            self.assertEqual(len(result["duplicate_topics"]), 1)
            self.assertEqual(len(list(inbox.iterdir())), 2)


if __name__ == "__main__":
    unittest.main()
