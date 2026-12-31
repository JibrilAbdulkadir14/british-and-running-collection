from datetime import datetime, timedelta, timezone
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import COOLDOWN_MARKER_STEP, COLLECTION_NAME, CREATORS, MAX_SAVES_PER_RUN, RATE_LIMIT_COOLDOWN_HOURS
from ig_client import (
    CollectionSync,
    Post,
    RateLimitStop,
    SafetyStop,
    ScanBudgetReached,
    SyncCache,
    account_sha256,
    check_cross_repo_cooldown,
    login,
    safe_exception,
    stable_device_uuids,
)
from main import apply_batch, plan_missing_posts, run


T0 = datetime(2024, 1, 1, tzinfo=timezone.utc)
TEST_ACCOUNT = "test_owner"


def dt(days: int) -> datetime:
    return T0 + timedelta(days=days)


class FakeClientLib:
    instances = []
    account = TEST_ACCOUNT

    def __init__(self):
        self.calls = []
        self.settings = {}
        self.retry_statuses = None
        self.two_factor_code_handler = None
        FakeClientLib.instances.append(self)

    def set_settings(self, settings):
        self.calls.append(("settings", settings))

    def set_retry_config(self, session_retry_statuses=None, **_kwargs):
        self.retry_statuses = list(session_retry_statuses or [])

    def login_by_sessionid(self, sessionid):
        self.calls.append(("sessionid", sessionid, dict(self.settings.get("uuids") or {})))

    def login(self, username, password):
        self.calls.append(("login", username, password))

    def login_legacy(self, username, password):
        self.calls.append(("login_legacy", username, password))

    def account_info(self):
        return types.SimpleNamespace(username=self.account)


class BritishSyncTests(unittest.TestCase):
    def test_exact_creators_and_collection_name(self):
        self.assertEqual(COLLECTION_NAME, "British")
        self.assertEqual(
            CREATORS,
            [
                "alexandrabrown__",
                "jwarnockk",
                "hannahtrenches",
                "marymccarths",
                "leahballlifts",
                "lucyge0rgia",
                "zoerae",
                "conagh_kat",
                "ekinsuofficial",
                "emilyannwillcox",
                "lialiagla",
                "becstewart__",
            ],
        )

    def test_collection_id_guard_rejects_wrong_same_name(self):
        import hashlib
        sync = CollectionSync(object())
        wrong = {"collection_name": "British", "collection_id": "111"}
        correct = {"collection_name": "british", "collection_id": "222"}
        expected = hashlib.sha256(b"222").hexdigest()
        with patch("ig_client.EXPECTED_COLLECTION_SHA256", expected):
            with patch.object(sync, "pages", return_value=[([wrong, correct], None)]):
                self.assertEqual(sync.find_collection_meta("British"), correct)
            emoji_titled = {"collection_name": "British 🇬🇧", "collection_id": "222"}
            with patch.object(sync, "pages", return_value=[([wrong, emoji_titled], None)]):
                self.assertEqual(sync.find_collection_meta("British"), emoji_titled)
            with patch.object(sync, "pages", return_value=[([wrong], None)]):
                with self.assertRaises(SafetyStop):
                    sync.find_collection_meta("British")

    def test_collection_meta_falls_back_to_direct_collection_feed_when_unlisted(self):
        import hashlib

        class DirectCollectionAPI:
            def private_request(self, endpoint, params=None, data=None):
                if endpoint == "collections/list/":
                    return {"status": "ok", "items": [], "more_available": False}
                if endpoint == "feed/collection/18085881679870029/":
                    return {
                        "status": "ok",
                        "collection_id": "18085881679870029",
                        "collection_name": "British",
                        "items": [],
                        "more_available": False,
                    }
                raise AssertionError(f"Unexpected endpoint {endpoint}")

        sync = CollectionSync(DirectCollectionAPI(), sleep_fn=lambda _s: None)
        expected_hash = hashlib.sha256(b"18085881679870029").hexdigest()
        meta = sync.find_collection_meta(
            "British",
            expected_sha256=expected_hash,
            expected_id="18085881679870029",
        )
        self.assertEqual(meta["collection_id"], "18085881679870029")
        self.assertEqual(meta["collection_media_count"], 0)

    def test_plans_oldest_missing_first_and_deduplicates_collection_and_collabs(self):
        creator_posts = {u: [] for u in CREATORS}
        creator_posts["alexandrabrown__"] = [
            Post("400", dt(40), "alexandrabrown__"),
            Post("200", dt(20), "alexandrabrown__"),
            Post("300", dt(30), "alexandrabrown__"),
        ]
        creator_posts["jwarnockk"] = [
            Post("200", dt(20), "jwarnockk"),
            Post("100", dt(10), "jwarnockk"),
        ]
        existing = [
            Post("999", dt(5), "someone_else"),
            Post("300", dt(30), "alexandrabrown__"),
        ]

        planned = plan_missing_posts(creator_posts, existing)
        self.assertEqual([p.pk for p in planned], ["100", "200", "400"])

    def test_batches_resume_until_newest_is_saved_last_on_top(self):
        creator_posts = {u: [] for u in CREATORS}
        creator_posts["hannahtrenches"] = [
            Post("50", dt(50), "hannahtrenches"),
            Post("10", dt(10), "hannahtrenches"),
            Post("30", dt(30), "hannahtrenches"),
            Post("20", dt(20), "hannahtrenches"),
            Post("40", dt(40), "hannahtrenches"),
        ]
        collection_top_to_bottom: list[Post] = []

        def save_to_top(post: Post) -> bool:
            collection_top_to_bottom.insert(0, post)
            return True

        plan1 = plan_missing_posts(creator_posts, collection_top_to_bottom)
        self.assertEqual(apply_batch(plan1, collection_top_to_bottom, save_to_top, limit=2), 2)
        plan2 = plan_missing_posts(creator_posts, collection_top_to_bottom)
        self.assertEqual(apply_batch(plan2, collection_top_to_bottom, save_to_top, limit=2), 2)
        plan3 = plan_missing_posts(creator_posts, collection_top_to_bottom)
        self.assertEqual(apply_batch(plan3, collection_top_to_bottom, save_to_top, limit=2), 1)

        self.assertEqual([p.pk for p in collection_top_to_bottom], ["50", "40", "30", "20", "10"])
        self.assertEqual(plan_missing_posts(creator_posts, collection_top_to_bottom), [])

    def test_paginates_all_feed_and_reels_pages_and_deduplicates_reel_on_grid(self):
        routes = {
            ("users/alexandrabrown__/usernameinfo/", None): {"status": "ok", "user": {"pk": "77"}},
            ("feed/user/77/", ""): {
                "status": "ok",
                "items": [{"pk": "101", "media_type": 1, "taken_at": int(dt(1).timestamp())}],
                "next_max_id": "p2",
                "more_available": True,
            },
            ("feed/user/77/", "p2"): {
                "status": "ok",
                "items": [{"pk": "102", "media_type": 2, "taken_at": int(dt(2).timestamp())}],
                "next_max_id": None,
                "more_available": False,
            },
            ("clips/user/", ""): {
                "status": "ok",
                "items": [
                    {"media": {"pk": "102", "media_type": 2, "taken_at": int(dt(2).timestamp())}},
                    {"media": {"pk": "103", "media_type": 2, "taken_at": int(dt(3).timestamp())}},
                ],
                "paging_info": {"max_id": None, "more_available": False},
            },
        }

        class DummyAPI:
            rank_token = None

            def private_request(self, endpoint, params=None, data=None):
                cursor = (params or {}).get("max_id", "") if params is not None else (data or {}).get("max_id", "")
                key = (endpoint, None if endpoint.startswith("users/") else cursor)
                return routes[key]

        sync = CollectionSync(DummyAPI(), sleep_fn=lambda _s: None)
        posts = sync.user_posts_and_reels("alexandrabrown__")
        self.assertEqual(sorted(p.pk for p in posts), ["101", "102", "103"])

    def test_incomplete_pagination_stops_before_planning(self):
        class BrokenAPI:
            rank_token = None

            def private_request(self, endpoint, params=None, data=None):
                if endpoint.startswith("users/"):
                    return {"status": "ok", "user": {"pk": "77"}}
                return {
                    "status": "ok",
                    "items": [{"pk": "1", "media_type": 1, "taken_at": 1700000000}],
                    "next_max_id": None,
                    "more_available": True,
                }

        sync = CollectionSync(BrokenAPI(), sleep_fn=lambda _s: None)
        with self.assertRaises(SafetyStop):
            sync.user_posts_and_reels("alexandrabrown__")

    def test_session_json_and_urlencoded_sessionid_pin_uuids_and_disable_429_retries(self):
        FakeClientLib.instances = []
        FakeClientLib.account = TEST_ACCOUNT
        pkg = types.ModuleType("instagrapi")
        pkg.Client = FakeClientLib
        with patch("ig_client.EXPECTED_ACCOUNT_SHA256", account_sha256(TEST_ACCOUNT)), patch.dict(
            sys.modules, {"instagrapi": pkg}
        ):
            with patch.dict(os.environ, {"IG_USERNAME": TEST_ACCOUNT, "IG_SESSION": json.dumps({"uuids": {}})}, clear=True):
                cl1 = login()
            self.assertEqual(FakeClientLib.instances[-1].calls, [("settings", {"uuids": {}, "tls_verify": True})])
            self.assertEqual(cl1.retry_statuses, [500, 502, 503, 504])

            encoded = "123456789%3A" + "a" * 35
            with patch.dict(os.environ, {"IG_USERNAME": TEST_ACCOUNT, "IG_SESSION": encoded}, clear=True):
                cl2 = login()
            expected_uuids = stable_device_uuids(TEST_ACCOUNT)
            self.assertEqual(
                FakeClientLib.instances[-1].calls,
                [("sessionid", "123456789:" + "a" * 35, expected_uuids)],
            )
            self.assertEqual(cl2.delay_range, [])
            self.assertEqual(cl2.retry_statuses, [500, 502, 503, 504])

    def test_legacy_plaintext_account_cache_loads_seamlessly(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            legacy_payload = {
                "version": 1,
                "account": TEST_ACCOUNT,
                "creators": {"alexandrabrown__": {"posts": {"10": dt(1).isoformat()}, "feed_complete": True, "reels_complete": True}},
            }
            cache_path.write_text(json.dumps(legacy_payload), encoding="utf-8")
            with patch("ig_client.EXPECTED_ACCOUNT_SHA256", account_sha256(TEST_ACCOUNT)):
                loaded = SyncCache(cache_path)
                self.assertIn("10", loaded.creator_entry("alexandrabrown__")["posts"])
                loaded.save()
            saved_raw = json.loads(cache_path.read_text(encoding="utf-8"))
            self.assertNotIn("account", saved_raw)
            self.assertEqual(saved_raw["account_sha256"], account_sha256(TEST_ACCOUNT))

    def test_resumable_backfill_and_one_page_incremental_scan(self):
        p1_items = [
            {"pk": str(200 - i), "media_type": 1, "taken_at": int(dt(200 - i).timestamp())}
            for i in range(10)
        ]
        p2_items = [
            {"pk": str(100 - i), "media_type": 1, "taken_at": int(dt(100 - i).timestamp())}
            for i in range(5)
        ]
        calls = []

        class PagedAPI:
            rank_token = None

            def __init__(self):
                self.include_new_post = False

            def private_request(self, endpoint, params=None, data=None):
                cursor = (params or {}).get("max_id", "") if params is not None else (data or {}).get("max_id", "")
                calls.append((endpoint, cursor))
                if endpoint.startswith("users/"):
                    return {"status": "ok", "user": {"pk": "77"}}
                if endpoint == "feed/user/77/":
                    if cursor == "":
                        head = list(p1_items)
                        if self.include_new_post:
                            head = [
                                p1_items[5],
                                {"pk": "999", "media_type": 1, "taken_at": int(dt(250).timestamp())},
                            ] + p1_items[:8]
                        return {"status": "ok", "items": head, "next_max_id": "p2", "more_available": True}
                    if cursor == "p2":
                        return {"status": "ok", "items": p2_items, "next_max_id": None, "more_available": False}
                if endpoint == "clips/user/":
                    return {
                        "status": "ok",
                        "items": [{"media": {"pk": "50", "media_type": 2, "taken_at": int(dt(50).timestamp())}}],
                        "paging_info": {"max_id": None, "more_available": False},
                    }
                raise AssertionError(f"Unexpected call {(endpoint, cursor)}")

        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            api = PagedAPI()

            cache1 = SyncCache(cache_path)
            sync1 = CollectionSync(api, sleep_fn=lambda _s: None, cache=cache1, max_scan_pages=1)
            with self.assertRaises(ScanBudgetReached):
                sync1.user_posts_and_reels("alexandrabrown__")
            self.assertEqual(cache1.creator_entry("alexandrabrown__")["feed_cursor"], "p2")
            self.assertFalse(cache1.creator_entry("alexandrabrown__")["feed_complete"])

            calls.clear()
            cache2 = SyncCache(cache_path)
            sync2 = CollectionSync(api, sleep_fn=lambda _s: None, cache=cache2, max_scan_pages=10)
            posts = sync2.user_posts_and_reels("alexandrabrown__")
            self.assertEqual(calls, [("feed/user/77/", "p2"), ("clips/user/", "")])
            self.assertEqual(len(posts), 16)
            self.assertTrue(cache2.creator_entry("alexandrabrown__")["feed_complete"])
            self.assertTrue(cache2.creator_entry("alexandrabrown__")["reels_complete"])

            api.include_new_post = True
            calls.clear()
            cache3 = SyncCache(cache_path)
            sync3 = CollectionSync(api, sleep_fn=lambda _s: None, cache=cache3)
            posts3 = sync3.user_posts_and_reels("alexandrabrown__")
            self.assertEqual(calls, [("feed/user/77/", ""), ("clips/user/", "")])
            self.assertIn("999", {p.pk for p in posts3})
            self.assertEqual(len(posts3), 17)

    def test_incremental_collection_check_and_unsave_fallback(self):
        calls = []

        class ColAPI:
            rank_token = None
            mode = "initial"

            def private_request(self, endpoint, params=None, data=None):
                cursor = (params or {}).get("max_id", "")
                calls.append((endpoint, cursor))
                if self.mode == "initial":
                    if cursor == "":
                        return {
                            "status": "ok",
                            "items": [{"pk": "30", "taken_at": int(dt(30).timestamp())}],
                            "next_max_id": "c2",
                            "more_available": True,
                        }
                    return {
                        "status": "ok",
                        "items": [
                            {"pk": "20", "taken_at": int(dt(20).timestamp())},
                            {"pk": "10", "taken_at": int(dt(10).timestamp())},
                        ],
                        "next_max_id": None,
                        "more_available": False,
                    }
                if self.mode == "head_added":
                    return {
                        "status": "ok",
                        "items": [
                            {"pk": "40", "taken_at": int(dt(40).timestamp())},
                            {"pk": "30", "taken_at": int(dt(30).timestamp())},
                        ],
                        "next_max_id": "c2",
                        "more_available": True,
                    }
                if self.mode == "unsaved_deep":
                    if cursor == "":
                        return {
                            "status": "ok",
                            "items": [
                                {"pk": "40", "taken_at": int(dt(40).timestamp())},
                                {"pk": "30", "taken_at": int(dt(30).timestamp())},
                            ],
                            "next_max_id": "c2",
                            "more_available": True,
                        }
                    return {
                        "status": "ok",
                        "items": [{"pk": "20", "taken_at": int(dt(20).timestamp())}],
                        "next_max_id": None,
                        "more_available": False,
                    }
                raise AssertionError(self.mode)

        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            api = ColAPI()
            cache = SyncCache(cache_path)
            sync = CollectionSync(api, sleep_fn=lambda _s: None, cache=cache)

            initial = sync.collection_posts("555", "British", reported_count=3)
            self.assertEqual([p.pk for p in initial], ["30", "20", "10"])
            self.assertEqual(len(calls), 2)

            calls.clear()
            api.mode = "head_added"
            updated = sync.collection_posts("555", "British", reported_count=4)
            self.assertEqual([p.pk for p in updated], ["40", "30", "20", "10"])
            self.assertEqual(calls, [("feed/collection/555/", "")])

            calls.clear()
            api.mode = "unsaved_deep"
            reconciled = sync.collection_posts("555", "British", reported_count=3)
            self.assertEqual([p.pk for p in reconciled], ["40", "30", "20"])

    def test_cooldown_skips_login_and_429_sets_shared_12h_cooldown(self):
        self.assertEqual(RATE_LIMIT_COOLDOWN_HOURS, 12)
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = str(Path(tmp) / "cache.json")
            other_path = str(Path(tmp) / "other.json")
            future = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
            with patch.dict(os.environ, {"IG_COOLDOWN_UNTIL": future}, clear=False):
                with patch("main.login", side_effect=AssertionError("Should not sign in during cooldown")):
                    run(["--dry-run", "--cache-file", cache_path])

            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("IG_COOLDOWN_UNTIL", None)
                with patch("main.login", side_effect=RateLimitStop("HTTP 429")):
                    with self.assertRaises(RateLimitStop):
                        run(["--dry-run", "--cache-file", cache_path, "--other-cache-file", other_path, "--ignore-cooldown"])

            now = datetime.now(timezone.utc)
            saved_cache = SyncCache(cache_path)
            active = saved_cache.active_cooldown(now=now)
            self.assertIsNotNone(active)
            remaining_hours = (active - now).total_seconds() / 3600.0
            self.assertGreater(remaining_hours, 11.9)
            self.assertLessEqual(remaining_hours, 12.01)

            # Both group caches + marker file receive the exact same cooldown
            other_active = SyncCache(other_path).active_cooldown(now=now)
            self.assertIsNotNone(other_active)
            self.assertTrue((Path(tmp) / "rate_limit_cooldown.txt").exists())

            saved_cache.data["cooldown_until"] = (now + timedelta(hours=24)).isoformat()
            saved_cache.save()
            capped = SyncCache(cache_path).active_cooldown(now=now)
            self.assertAlmostEqual((capped - now).total_seconds(), 12 * 3600, delta=2.0)

    def test_cross_repo_cooldown_detects_sibling_429_and_active_runs(self):
        now = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
        hit_at = "2026-12-29T10:50:30Z"

        def fake_fetch(url, _token=""):
            if "youtubers-auto-saver/actions/runs?" in url:
                return {
                    "workflow_runs": [
                        {
                            "id": 101,
                            "name": "Auto-save YouTubers posts",
                            "event": "schedule",
                            "status": "completed",
                            "updated_at": hit_at,
                            "run_started_at": "2026-12-29T10:40:00Z",
                        }
                    ]
                }
            if "youtubers-auto-saver/actions/runs/101/jobs" in url:
                return {
                    "jobs": [
                        {
                            "completed_at": hit_at,
                            "steps": [
                                {"name": COOLDOWN_MARKER_STEP, "conclusion": "success", "completed_at": hit_at}
                            ],
                        }
                    ]
                }
            return {"workflow_runs": []}

        until, reason = check_cross_repo_cooldown(
            current_repo="JibrilAbdulkadir14/british-and-running-collection",
            now=now,
            fetch_json=fake_fetch,
        )
        self.assertEqual(until, datetime(2026, 12, 29, 22, 50, 30, tzinfo=timezone.utc))
        self.assertIn("youtubers-auto-saver", reason)

    def test_incomplete_creators_are_scanned_before_completed_creators(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = str(Path(tmp) / "cache.json")
            c = SyncCache(cache_path)
            done_entry = c.creator_entry("alexandrabrown__")
            done_entry["feed_complete"] = True
            done_entry["reels_complete"] = True
            c.save()

            scanned_order = []

            class FakeSync:
                def __init__(self, *_a, **_kw):
                    pass

                def find_collection_meta(self, _name):
                    return {"collection_id": "555", "collection_media_count": 0}

                def user_posts_and_reels(self, username):
                    scanned_order.append(username)
                    return [Post("1", dt(1), username)] if username == "alexandrabrown__" else []

                def collection_posts(self, *_a, **_kw):
                    return [Post("1", dt(1), "alexandrabrown__")]

            with patch("main.login", return_value=object()), patch("main.CollectionSync", FakeSync):
                run(["--dry-run", "--cache-file", cache_path, "--ignore-cooldown"])

            self.assertEqual(scanned_order[-1], "alexandrabrown__")
            self.assertEqual(scanned_order[:-1], [u for u in CREATORS if u != "alexandrabrown__"])

    def test_compound_id_fallback_and_skipping_confirmed_invalid_media(self):
        class InvalidMediaId(Exception):
            code = 400

        class UnknownError(Exception):
            pass

        class LegacyAPI:
            def __init__(self):
                self.saved_endpoints = []

            def with_action_data(self, data):
                return dict(data)

            def media_save(self, media_id, collection_pk=None):
                if media_id in {"125002310", "999999999"}:
                    raise UnknownError("Cannot save media")
                self.saved_endpoints.append(f"media/{media_id}/save/")
                return True

            def private_request(self, endpoint, data=None, params=None):
                if endpoint == "media/125002310_77/save/":
                    raise UnknownError("Invalid media")
                if endpoint in {"media/125002310_77/info/", "media/125002310/info/"}:
                    raise InvalidMediaId("Invalid media_id")
                if endpoint == "media/999999999_77/save/":
                    self.saved_endpoints.append(endpoint)
                    return {"status": "ok"}
                raise AssertionError(f"Unexpected endpoint {endpoint}")

        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            cache = SyncCache(cache_path)
            cache.creator_entry("alexandrabrown__")["user_id"] = "77"
            cache.save()

            api = LegacyAPI()
            sync = CollectionSync(api, sleep_fn=lambda _s: None, cache=cache)
            pending = [
                Post("125002310", dt(1), "alexandrabrown__"),
                Post("999999999", dt(2), "alexandrabrown__"),
                Post("3000000000000000000", dt(3), "alexandrabrown__"),
            ]
            added = apply_batch(pending, [], lambda p: sync.save_to_collection("555", p), limit=2)
            self.assertEqual(added, 2)
            self.assertEqual(api.saved_endpoints, ["media/999999999_77/save/", "media/3000000000000000000/save/"])
            self.assertEqual(SyncCache(cache_path).unsaveable_ids(), {"125002310"})

    def test_rescan_collection_and_legacy_collection_schema_preserve_creator_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            c = SyncCache(cache_path)
            entry = c.creator_entry("alexandrabrown__")
            entry["user_id"] = "77"
            entry["posts"] = {"101": dt(1).isoformat()}
            entry["feed_complete"] = True
            entry["reels_complete"] = True
            c.mark_unsaveable("999")
            c.data["collection"] = {
                "schema_version": 2,
                "collection_id": "555",
                "complete": True,
                "cursor": "",
                "items": [{"pk": "101", "taken_at": dt(1).isoformat(), "username": "alexandrabrown__"}],
            }
            c.save()

            raw = json.loads(cache_path.read_text(encoding="utf-8"))
            del raw["collection"]["schema_version"]
            cache_path.write_text(json.dumps(raw), encoding="utf-8")

            reloaded = SyncCache(cache_path)
            self.assertTrue(reloaded.creator_entry("alexandrabrown__")["feed_complete"])
            self.assertEqual(reloaded.unsaveable_ids(), {"999"})
            self.assertFalse(reloaded.data["collection"]["complete"])
            self.assertEqual(reloaded.data["collection"]["items"], [])

            reloaded.data["collection"].update(
                {
                    "schema_version": 2,
                    "collection_id": "555",
                    "complete": True,
                    "items": [{"pk": "101", "taken_at": dt(1).isoformat(), "username": "alexandrabrown__"}],
                }
            )
            reloaded.save()

            class FakeSync:
                def __init__(self, _cl, cache=None, **_kw):
                    self.cache = cache

                def find_collection_meta(self, _name):
                    return {"collection_id": "555", "collection_media_count": 0}

                def user_posts_and_reels(self, username):
                    return [Post("101", dt(1), username)] if username == "alexandrabrown__" else []

                def collection_posts(self, *_a, **_kw):
                    assert not self.cache.data["collection"]["complete"]
                    assert self.cache.creator_entry("alexandrabrown__")["feed_complete"]
                    return []

            with patch("main.login", return_value=object()), patch("main.CollectionSync", FakeSync):
                run(["--dry-run", "--cache-file", str(cache_path), "--rescan-collection", "--ignore-cooldown"])

            after = SyncCache(cache_path)
            self.assertTrue(after.creator_entry("alexandrabrown__")["feed_complete"])
            self.assertEqual(after.unsaveable_ids(), {"999"})

    def test_offline_cache_report_never_logs_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            c = SyncCache(cache_path)
            c.creator_entry("alexandrabrown__")["posts"] = {"2": dt(20).isoformat()}
            c.creator_entry("marymccarths")["posts"] = {"1": dt(5).isoformat()}
            c.save()
            with patch("main.login", side_effect=AssertionError("Must not connect")):
                run(["--cache-file", str(cache_path), "--cache-report"])

    def test_safe_exception_redacts_secrets(self):
        self.assertEqual(safe_exception(RuntimeError("sessionid=secret123")), "RuntimeError")
        self.assertEqual(MAX_SAVES_PER_RUN, 60)

    def test_large_32_creator_group_rotates_within_45_page_budget_and_saves(self):
        from config import COLLECTIONS

        running_creators = COLLECTIONS["running"]["creators"]
        self.assertEqual(len(running_creators), 32)
        calls = []

        class LargeGroupAPI:
            rank_token = None

            def media_save(self, _pk, collection_pk=None):
                return True

            def private_request(self, endpoint, params=None, data=None):
                calls.append(endpoint)
                if endpoint == "collections/list/":
                    return {
                        "status": "ok",
                        "items": [{"collection_id": "1564346332202008", "collection_name": "Running Influencers", "collection_media_count": 0}],
                        "more_available": False,
                    }
                if endpoint.startswith("feed/collection/"):
                    return {"status": "ok", "items": [], "more_available": False}
                if endpoint.startswith("users/"):
                    uname = endpoint.split("/")[1]
                    uid = str(1000 + running_creators.index(uname))
                    return {"status": "ok", "user": {"pk": uid}}
                if endpoint.startswith("feed/user/"):
                    uid = int(endpoint.split("/")[2])
                    idx = uid - 1000
                    return {
                        "status": "ok",
                        "items": [{"pk": str(5000 + idx), "media_type": 1, "taken_at": int(dt(idx + 1).timestamp())}],
                        "next_max_id": None,
                        "more_available": False,
                    }
                if endpoint == "clips/user/":
                    idx = int(data["target_user_id"]) - 1000
                    return {
                        "status": "ok",
                        "items": [{"media": {"pk": str(6000 + idx), "media_type": 2, "taken_at": int(dt(idx + 1).timestamp())}}],
                        "paging_info": {"max_id": None, "more_available": False},
                    }
                raise AssertionError(f"Unexpected endpoint {endpoint}")

        with tempfile.TemporaryDirectory() as tmp:
            cache_path = str(Path(tmp) / "running.json")
            c = SyncCache(cache_path)
            stale_iso = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
            for idx, uname in enumerate(running_creators):
                entry = c.creator_entry(uname)
                entry["user_id"] = str(1000 + idx)
                entry["posts"] = {str(5000 + idx): dt(idx + 1).isoformat()}
                entry["feed_complete"] = True
                entry["reels_complete"] = True
                entry["last_checked_at"] = stale_iso
            c.save()

            api = LargeGroupAPI()
            with (
                patch("main.CREATORS", running_creators),
                patch("main.COLLECTION_NAME", "Running Influencers"),
                patch("ig_client.COLLECTION_NAME", "Running Influencers"),
                patch("ig_client.EXPECTED_COLLECTION_SHA256", COLLECTIONS["running"]["id_sha256"]),
                patch("main.login", return_value=api),
                patch("ig_client.time.sleep", lambda _s: None),
            ):
                # Run 1 refreshes 19 stale creators within the 45-page scheduled budget and checkpoints
                run(["--apply", "--limit", "5", "--cache-file", cache_path, "--max-scan-pages", "45", "--ignore-cooldown"])
                calls.clear()
                # Run 2 skips those 19 fresh creators, refreshes the remaining 13, and saves 5 posts
                run(["--apply", "--limit", "5", "--cache-file", cache_path, "--max-scan-pages", "45", "--ignore-cooldown"])

            saved = SyncCache(cache_path)
            self.assertEqual(len(saved.data["collection"]["items"]), 5)
            self.assertFalse(saved.is_caught_up())
            self.assertLessEqual(sum(1 for e in calls if e.startswith("feed/user/")), 13)

    def test_auto_phased_schedule_and_british_handoff_to_running(self):
        from schedule_plan import CALGARY_TZ, evaluate_british_running_slot

        jan = datetime(2027, 1, 15, 12, 0, tzinfo=CALGARY_TZ).astimezone(timezone.utc)
        self.assertFalse(evaluate_british_running_slot("11 7 * * *", now_utc=jan)["active"])
        self.assertFalse(evaluate_british_running_slot("11 15 * * *", now_utc=jan)["active"])
        res_jan = evaluate_british_running_slot("11 23 * * *", now_utc=jan)
        self.assertTrue(res_jan["active"])
        self.assertEqual(res_jan["groups"], ["british", "running"])
        self.assertEqual(res_jan["batch"], 30)

        mar10 = datetime(2027, 3, 10, 12, 0, tzinfo=CALGARY_TZ).astimezone(timezone.utc)
        self.assertEqual(evaluate_british_running_slot("11 7 * * *", now_utc=mar10)["groups"], ["british"])
        self.assertEqual(evaluate_british_running_slot("11 15 * * *", now_utc=mar10)["groups"], ["running"])
        self.assertEqual(evaluate_british_running_slot("11 23 * * *", now_utc=mar10)["batch"], 25)

        # Once British catches up (~Mar 21), all 3 slots focus on Running (40, then 45 on Jun 21)
        apr1 = datetime(2027, 4, 1, 12, 0, tzinfo=CALGARY_TZ).astimezone(timezone.utc)
        self.assertEqual(
            evaluate_british_running_slot("11 23 * * *", now_utc=apr1, british_caught_up=True)["groups"],
            ["running"],
        )
        self.assertEqual(
            evaluate_british_running_slot("11 23 * * *", now_utc=apr1, british_caught_up=True)["batch"],
            40,
        )
        jun25 = datetime(2027, 6, 25, 12, 0, tzinfo=CALGARY_TZ).astimezone(timezone.utc)
        self.assertEqual(
            evaluate_british_running_slot("11 15 * * *", now_utc=jun25, british_caught_up=True)["batch"],
            45,
        )

        # Once both catch up, only 07:11 on odd ordinal days runs
        maint_runs = 0
        for offset in range(4):
            d_utc = datetime(2027, 7, 1 + offset, 7, 15, tzinfo=CALGARY_TZ).astimezone(timezone.utc)
            self.assertFalse(
                evaluate_british_running_slot(
                    "11 15 * * *", now_utc=d_utc, british_caught_up=True, running_caught_up=True
                )["active"]
            )
            if evaluate_british_running_slot(
                "11 7 * * *", now_utc=d_utc, british_caught_up=True, running_caught_up=True
            )["active"]:
                maint_runs += 1
        self.assertEqual(maint_runs, 2)


if __name__ == "__main__":
    unittest.main()
