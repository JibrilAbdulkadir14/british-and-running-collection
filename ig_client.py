"""Shared sign-in, safe error formatting, cross-repo cooldown coordination,
and resumable/incremental collection sync (instagrapi 3.x).

Auth order:
1. IG_SESSION (saved settings JSON or browser sessionid) -- strongly preferred.
   Reusing a session created on a trusted device avoids hitting password login
   endpoints from cloud runner IPs.
2. IG_USERNAME + IG_PASSWORD -- fallback only when IG_SESSION is not set.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import re
import time
from typing import Optional
import urllib.error
import urllib.parse
import urllib.request
import uuid

from config import (
    COLLECTION_ID,
    COLLECTION_NAME,
    COLLECTIONS,
    COOLDOWN_MARKER_STEP,
    CROSS_REPO_QUIET_MINUTES,
    EXPECTED_ACCOUNT_SHA256,
    EXPECTED_COLLECTION_SHA256,
    INCREMENTAL_KNOWN_STREAK,
    INCREMENTAL_SKIP_HOURS,
    MEDIA_TYPES,
    RATE_LIMIT_COOLDOWN_HOURS,
    SIBLING_REPOS,
)

MAX_PAGES = 1000
COLLECTION_CACHE_SCHEMA_VERSION = 2


class SafetyStop(RuntimeError):
    """Raised when a scan, sign-in, or save cannot be safely verified."""


class RateLimitStop(SafetyStop):
    """Raised when upstream throttles requests (HTTP 429 / feedback_required)."""


class ScanBudgetReached(Exception):
    """Raised when a run reaches its proactive page/time budget and checkpoints cleanly."""


@dataclass(frozen=True)
class Post:
    pk: str
    taken_at: datetime
    username: str = ""

    def __post_init__(self):
        if not self.pk or not str(self.pk).isdigit():
            raise SafetyStop("A post has an invalid identifier.")
        if self.taken_at.tzinfo is None or self.taken_at.utcoffset() is None:
            raise SafetyStop("A post does not have a timezone-aware timestamp.")
        object.__setattr__(self, "pk", str(self.pk))
        object.__setattr__(self, "taken_at", self.taken_at.astimezone(timezone.utc))


def _sanitize_api_message(raw: str) -> str:
    lowered = raw.lower()
    if any(secret_word in lowered for secret_word in ("session", "cookie", "password", "token", "bearer", "authorization", "=")):
        return ""
    cleaned = re.sub(r"[^A-Za-z0-9 .,:'/_()-]+", " ", raw).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:120]


def safe_exception(exc: Exception) -> str:
    """Describe failure type/HTTP status without leaking cookies or session payloads."""
    name = type(exc).__name__
    parts = [name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,80}", name) else "Error"]
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if not isinstance(status, int):
        status = getattr(exc, "code", None)
    if isinstance(status, int) and 100 <= status <= 599:
        parts.append(f"HTTP {status}")
    error_type = getattr(exc, "error_type", None)
    if isinstance(error_type, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", error_type):
        parts.append(error_type)
    elif "out of date" in str(exc).lower() and "version" in str(exc).lower():
        parts.append("app_out_of_date")
    if name in {"UnknownError", "ClientError", "ClientBadRequestError"}:
        safe_msg = _sanitize_api_message(str(exc))
        if safe_msg and safe_msg not in parts:
            parts.append(safe_msg)
    return ", ".join(parts)


def is_rate_limit_exception(exc: Exception) -> bool:
    """Detect HTTP 429 / ClientThrottledError / feedback_required rate limits."""
    name = type(exc).__name__
    if name in {"ClientThrottledError", "PleaseWaitFewMinutes", "FeedbackRequired"}:
        return True
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if not isinstance(status, int):
        status = getattr(exc, "code", None)
    if status == 429:
        return True
    error_type = getattr(exc, "error_type", None)
    if error_type in {"rate_limit_error", "feedback_required"}:
        return True
    msg = str(exc).lower()
    return "feedback_required" in msg or "please wait a few minutes" in msg


def parse_utc_timestamp(raw: Optional[str]) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def account_sha256(username: str) -> str:
    return hashlib.sha256(username.strip().lower().encode("utf-8")).hexdigest()


def _gh_get_json(url: str, token: str = "") -> Optional[dict]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "collection-sync-coordinator",
    }
    attempts = [True, False] if token else [False]
    for use_token in attempts:
        req_headers = dict(headers)
        if use_token:
            req_headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data if isinstance(data, dict) else None
        except urllib.error.HTTPError as err:
            if use_token and err.code in (401, 403):
                continue
            return None
        except Exception:
            return None
    return None


def check_cross_repo_cooldown(
    current_repo: Optional[str] = None,
    now: Optional[datetime] = None,
    check_quiet_buffer: bool = False,
    fetch_json=_gh_get_json,
) -> tuple[Optional[datetime], str]:
    """Inspect sibling GitHub Actions runs so all three repositories share the same
    HTTP 429 cooldown window and never run concurrently on the same account.
    """
    current = now or datetime.now(timezone.utc)
    token = (os.environ.get("GH_COOLDOWN_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    current_norm = (current_repo or "").strip().lower()
    lookback_cutoff = current - timedelta(hours=RATE_LIMIT_COOLDOWN_HOURS)
    best_until: Optional[datetime] = None
    best_reason = ""

    def _record(candidate: datetime, reason: str) -> None:
        nonlocal best_until, best_reason
        if candidate > current and (best_until is None or candidate > best_until):
            best_until = candidate
            best_reason = reason

    for repo in SIBLING_REPOS:
        is_sibling = repo.lower() != current_norm
        runs_payload = fetch_json(f"https://api.github.com/repos/{repo}/actions/runs?per_page=6", token)
        if not isinstance(runs_payload, dict):
            continue
        runs = runs_payload.get("workflow_runs")
        if not isinstance(runs, list):
            continue

        for run in runs:
            if not isinstance(run, dict):
                continue
            event = str(run.get("event") or "")
            wf_name = str(run.get("name") or "").lower()
            if event not in ("schedule", "workflow_dispatch") or "login" in wf_name:
                continue

            status = str(run.get("status") or "")
            if is_sibling and status in ("in_progress", "queued", "waiting", "pending"):
                _record(
                    current + timedelta(minutes=CROSS_REPO_QUIET_MINUTES),
                    f"sibling repo {repo} has an active sync in progress",
                )
                continue

            updated_at = parse_utc_timestamp(run.get("updated_at"))
            started_at = parse_utc_timestamp(run.get("run_started_at") or run.get("created_at"))
            if is_sibling and check_quiet_buffer and updated_at is not None and started_at is not None:
                duration_s = (updated_at - started_at).total_seconds()
                if duration_s >= 60:
                    quiet_until = updated_at + timedelta(minutes=CROSS_REPO_QUIET_MINUTES)
                    if quiet_until > current:
                        _record(quiet_until, f"sibling repo {repo} finished a sync recently")

            run_id = run.get("id")
            if status == "completed" and run_id and updated_at is not None and updated_at > lookback_cutoff:
                jobs_payload = fetch_json(
                    f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs?per_page=10",
                    token,
                )
                jobs = jobs_payload.get("jobs") if isinstance(jobs_payload, dict) else None
                if not isinstance(jobs, list):
                    continue
                for job in jobs:
                    steps = job.get("steps") if isinstance(job, dict) else None
                    if not isinstance(steps, list):
                        continue
                    for step in steps:
                        if (
                            isinstance(step, dict)
                            and step.get("name") == COOLDOWN_MARKER_STEP
                            and step.get("conclusion") == "success"
                        ):
                            ts = (
                                parse_utc_timestamp(step.get("completed_at"))
                                or parse_utc_timestamp(job.get("completed_at"))
                                or updated_at
                            )
                            _record(
                                ts + timedelta(hours=RATE_LIMIT_COOLDOWN_HOURS),
                                f"shared HTTP 429 cooldown from {repo}",
                            )

    return best_until, best_reason


def write_cooldown_marker(cache_file: str | Path, until: datetime) -> None:
    base_dir = Path(cache_file).parent if cache_file else Path(".cache")
    base_dir.mkdir(parents=True, exist_ok=True)
    (base_dir / "rate_limit_cooldown.txt").write_text(until.isoformat(), encoding="utf-8")


class SyncCache:
    """Persistent per-page checkpoint for creator catalogs, collection snapshot,
    and automatic HTTP 429 cooldown state.
    """

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.data: dict = {
            "version": 1,
            "account_sha256": EXPECTED_ACCOUNT_SHA256,
            "cooldown_until": None,
            "caught_up": False,
            "unsaveable": [],
            "creators": {},
            "collection": {
                "schema_version": COLLECTION_CACHE_SCHEMA_VERSION,
                "collection_id": None,
                "complete": False,
                "cursor": "",
                "items": [],
            },
        }
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(loaded, dict) or loaded.get("version") != 1:
            return
        loaded_hash = str(loaded.get("account_sha256") or "")
        legacy_acct = str(loaded.get("account") or "")
        if loaded_hash != EXPECTED_ACCOUNT_SHA256 and (
            not legacy_acct or account_sha256(legacy_acct) != EXPECTED_ACCOUNT_SHA256
        ):
            return
        if isinstance(loaded.get("creators"), dict):
            self.data["creators"] = loaded["creators"]
        if isinstance(loaded.get("collection"), dict):
            loaded_col = loaded["collection"]
            if loaded_col.get("schema_version") == COLLECTION_CACHE_SCHEMA_VERSION:
                self.data["collection"].update(loaded_col)
        if isinstance(loaded.get("cooldown_until"), str):
            self.data["cooldown_until"] = loaded["cooldown_until"]
        if isinstance(loaded.get("caught_up"), bool):
            self.data["caught_up"] = loaded["caught_up"]
        if isinstance(loaded.get("unsaveable"), list):
            self.data["unsaveable"] = [str(x) for x in loaded["unsaveable"] if str(x).isdigit()]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, separators=(",", ":"), sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)

    def creator_entry(self, username: str) -> dict:
        creators = self.data.setdefault("creators", {})
        entry = creators.get(username)
        if not isinstance(entry, dict):
            entry = {
                "user_id": None,
                "posts": {},
                "feed_complete": False,
                "feed_cursor": "",
                "reels_complete": False,
                "reels_cursor": "",
                "last_checked_at": None,
            }
            creators[username] = entry
        entry.setdefault("user_id", None)
        if not isinstance(entry.get("posts"), dict):
            entry["posts"] = {}
        entry.setdefault("feed_complete", False)
        entry.setdefault("feed_cursor", "")
        entry.setdefault("reels_complete", False)
        entry.setdefault("reels_cursor", "")
        entry.setdefault("last_checked_at", None)
        return entry

    def creator_is_fresh(
        self,
        username: str,
        max_age_hours: float = INCREMENTAL_SKIP_HOURS,
        now: Optional[datetime] = None,
    ) -> bool:
        entry = self.data.get("creators", {}).get(username)
        if not isinstance(entry, dict):
            return False
        if not (entry.get("feed_complete") and entry.get("reels_complete")):
            return False
        if not entry.get("posts"):
            return False
        checked_at = parse_utc_timestamp(entry.get("last_checked_at"))
        if checked_at is None:
            return False
        current = now or datetime.now(timezone.utc)
        return (current - checked_at) < timedelta(hours=max_age_hours)

    def is_caught_up(self) -> bool:
        return bool(self.data.get("caught_up"))

    def set_caught_up(self, value: bool) -> None:
        flag = bool(value)
        if self.data.get("caught_up") != flag:
            self.data["caught_up"] = flag
            self.save()

    def reset_collection(self) -> None:
        self.data["caught_up"] = False
        self.data["collection"] = {
            "schema_version": COLLECTION_CACHE_SCHEMA_VERSION,
            "collection_id": None,
            "complete": False,
            "cursor": "",
            "items": [],
        }
        self.save()

    def reset_for_full_rescan(self) -> None:
        self.data["creators"] = {}
        self.data["unsaveable"] = []
        self.reset_collection()

    def completed_creator_count(self, creators) -> int:
        count = 0
        for u in creators:
            entry = self.data.get("creators", {}).get(u)
            if isinstance(entry, dict) and entry.get("feed_complete") and entry.get("reels_complete"):
                count += 1
        return count

    def active_cooldown(self, env_cooldown: Optional[str] = None, now: Optional[datetime] = None) -> Optional[datetime]:
        current = now or datetime.now(timezone.utc)
        candidates = []
        env_dt = parse_utc_timestamp(env_cooldown)
        if env_dt is not None and env_dt > current:
            candidates.append(env_dt)
        cached_dt = parse_utc_timestamp(self.data.get("cooldown_until"))
        if cached_dt is not None and cached_dt > current:
            max_cached = current + timedelta(hours=RATE_LIMIT_COOLDOWN_HOURS)
            candidates.append(min(cached_dt, max_cached))
        return max(candidates) if candidates else None

    def set_cooldown(self, hours: float, now: Optional[datetime] = None) -> datetime:
        current = now or datetime.now(timezone.utc)
        until = (current + timedelta(hours=hours)).astimezone(timezone.utc)
        existing = parse_utc_timestamp(self.data.get("cooldown_until"))
        if existing is None or until > existing:
            self.data["cooldown_until"] = until.isoformat()
        self.save()
        return parse_utc_timestamp(self.data["cooldown_until"]) or until

    def set_cooldown_until(self, until: datetime) -> datetime:
        target = until.astimezone(timezone.utc)
        existing = parse_utc_timestamp(self.data.get("cooldown_until"))
        if existing is None or target > existing:
            self.data["cooldown_until"] = target.isoformat()
            self.save()
        return parse_utc_timestamp(self.data["cooldown_until"]) or target

    def unsaveable_ids(self) -> set[str]:
        raw = self.data.get("unsaveable")
        if not isinstance(raw, list):
            return set()
        return {str(x) for x in raw if str(x).isdigit()}

    def mark_unsaveable(self, pk: str) -> None:
        items = self.data.setdefault("unsaveable", [])
        pk_str = str(pk)
        if pk_str not in items:
            items.append(pk_str)
            self.save()

    def prepend_collection_post(self, collection_id: str, post: Post) -> None:
        col = self.data.setdefault("collection", {})
        if col.get("collection_id") != collection_id or not col.get("complete"):
            return
        items = col.setdefault("items", [])
        if any(isinstance(it, dict) and str(it.get("pk")) == post.pk for it in items):
            return
        items.insert(
            0,
            {
                "pk": post.pk,
                "taken_at": post.taken_at.isoformat(),
                "username": post.username,
            },
        )
        if isinstance(col.get("reported_count"), int):
            col["reported_count"] += 1
        self.save()


def stable_device_uuids(seed: str) -> dict[str, str]:
    ns = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")
    return {
        "phone_id": str(uuid.uuid5(ns, f"ig-phone:{seed}")),
        "uuid": str(uuid.uuid5(ns, f"ig-uuid:{seed}")),
        "advertising_id": str(uuid.uuid5(ns, f"ig-adid:{seed}")),
        "android_device_id": "android-" + hashlib.sha256(f"ig-android:{seed}".encode()).hexdigest()[:16],
    }


def _pin_device_uuids(cl, seed: str) -> None:
    """Populate cl.settings['uuids'] BEFORE login_by_sessionid() so cl.init()
    hydrates persistent hardware/install UUIDs instead of randomizing them every run.
    """
    stable = stable_device_uuids(seed)
    settings = getattr(cl, "settings", None)
    if isinstance(settings, dict):
        existing = settings.get("uuids")
        merged = dict(existing) if isinstance(existing, dict) else {}
        merged.update(stable)
        settings["uuids"] = merged
    uuids_attr = getattr(cl, "uuids", None)
    if isinstance(uuids_attr, dict):
        uuids_attr.update(stable)
    for key, val in stable.items():
        if hasattr(cl, key):
            setattr(cl, key, val)


def login():
    from instagrapi import Client

    print("Signing in...", flush=True)
    cl = Client()
    cl.delay_range = [1, 3]

    def _no_prompt(*_args, **_kwargs):
        raise SafetyStop(
            "Interactive verification is required; refresh IG_SESSION from your trusted computer."
        )

    cl.challenge_code_handler = _no_prompt
    if hasattr(cl, "two_factor_code_handler"):
        try:
            cl.two_factor_code_handler = _no_prompt
        except Exception:
            pass

    expected = (os.environ.get("IG_USERNAME") or "").strip().lower()
    if not expected or account_sha256(expected) != EXPECTED_ACCOUNT_SHA256:
        raise SafetyStop("IG_USERNAME must match the configured account.")

    session = (os.environ.get("IG_SESSION") or "").strip()
    if session:
        if session.startswith(("{", "[")):
            try:
                settings = json.loads(session)
                if not isinstance(settings, dict):
                    raise ValueError("Invalid session JSON")
            except (TypeError, ValueError) as exc:
                raise SafetyStop("IG_SESSION is not a valid settings JSON object.") from exc
            settings["tls_verify"] = True
            cl.set_settings(settings)
            try:
                info = cl.account_info()
            except Exception as exc:
                cls = RateLimitStop if is_rate_limit_exception(exc) else SafetyStop
                raise cls(
                    f"Saved session could not be verified ({safe_exception(exc)}). "
                    "No password sign-in or automatic retry was attempted."
                ) from None
        else:
            cleaned = urllib.parse.unquote(session.strip().strip('"').strip("'"))
            if cleaned.lower().startswith("sessionid="):
                cleaned = urllib.parse.unquote(cleaned.split("=", 1)[1].strip().strip('"').strip("'"))
            if len(cleaned) <= 30 or not cleaned[0].isdigit() or any(c.isspace() for c in cleaned):
                raise SafetyStop("IG_SESSION must be a settings JSON object or a valid session ID.")
            _pin_device_uuids(cl, expected)
            try:
                cl.login_by_sessionid(cleaned)
                info = cl.account_info()
            except Exception as exc:
                cls = RateLimitStop if is_rate_limit_exception(exc) else SafetyStop
                raise cls(
                    f"Saved session could not be verified ({safe_exception(exc)}). "
                    "No password sign-in or automatic retry was attempted."
                ) from None
    else:
        pw = os.environ.get("IG_PASSWORD") or ""
        if not pw:
            raise SafetyStop("Configure IG_SESSION (preferred) or IG_PASSWORD in GitHub Secrets.")
        method = os.environ.get("IG_LOGIN_METHOD", "caa").lower()
        try:
            if method == "legacy":
                print("Trying legacy sign-in...", flush=True)
                cl.login_legacy(expected, pw)
            else:
                print("Trying default (CAA) sign-in...", flush=True)
                cl.login(expected, pw)
            info = cl.account_info()
        except SafetyStop:
            raise
        except Exception as exc:
            cls = RateLimitStop if is_rate_limit_exception(exc) else SafetyStop
            raise cls(f"Password sign-in failed ({safe_exception(exc)}).") from None

    if account_sha256(str(getattr(info, "username", ""))) != EXPECTED_ACCOUNT_SHA256:
        raise SafetyStop("The active session belongs to a different account.")
    # Prevent urllib3 inside instagrapi from firing rapid retries on HTTP 429.
    if hasattr(cl, "set_retry_config"):
        cl.set_retry_config(session_retry_statuses=[500, 502, 503, 504])
    # Clear per-request delay_range after sign-in so pagination only sleeps once
    # in CollectionSync.request() instead of double-sleeping.
    cl.delay_range = []
    print("Sign-in OK.", flush=True)
    return cl


def find_collection_pk(
    cl,
    name: str,
    expected_sha256: Optional[str] = None,
    expected_id: Optional[str] = None,
) -> int:
    reader = CollectionSync(cl)
    meta = reader.find_collection_meta(name, expected_sha256=expected_sha256, expected_id=expected_id)
    return int(meta["collection_id"])


class CollectionSync:
    """Paginates creator posts/Reels and target collection items safely,
    supporting resumable per-page checkpoints and 1-page incremental scans.
    """

    def __init__(
        self,
        client,
        sleep_fn=None,
        cache: Optional[SyncCache] = None,
        max_scan_pages: Optional[int] = None,
        max_scan_seconds: Optional[float] = None,
    ):
        self.client = client
        self.sleep = time.sleep if sleep_fn is None else sleep_fn
        self.cache = cache
        self.max_scan_pages = max_scan_pages
        self.max_scan_seconds = max_scan_seconds
        self.started_monotonic = time.monotonic()
        self.scan_pages_used = 0
        self.requests_made = 0
        self.clips_requests_made = 0
        self.saves_performed = 0
        self._user_id_cache: dict[str, str] = {}

    def _consume_scan_page(self) -> None:
        self.scan_pages_used += 1

    def _check_scan_budget(self) -> None:
        if self.max_scan_pages is not None and self.scan_pages_used >= self.max_scan_pages:
            raise ScanBudgetReached(
                f"Reached proactive scan budget of {self.max_scan_pages} page requests."
            )
        if self.max_scan_seconds is not None and (time.monotonic() - self.started_monotonic) >= self.max_scan_seconds:
            raise ScanBudgetReached(
                f"Reached proactive scan time budget of {int(self.max_scan_seconds // 60)} minutes."
            )

    def request(self, endpoint: str, **kwargs) -> dict:
        if endpoint == "clips/user/":
            if self.clips_requests_made > 0 and self.clips_requests_made % 10 == 0:
                self.sleep(random.uniform(60.0, 95.0))
            self.sleep(random.uniform(11.0, 17.0))
        elif endpoint.startswith("users/"):
            self.sleep(random.uniform(6.5, 10.5))
        else:
            if self.requests_made > 0 and self.requests_made % 15 == 0:
                self.sleep(random.uniform(50.0, 80.0))
            self.sleep(random.uniform(7.5, 12.5))
        try:
            result = self.client.private_request(endpoint, **kwargs)
        except Exception as exc:
            cls = RateLimitStop if is_rate_limit_exception(exc) else SafetyStop
            raise cls(f"Upstream request {endpoint} failed ({safe_exception(exc)}).") from None
        self.requests_made += 1
        if endpoint == "clips/user/":
            self.clips_requests_made += 1
        if not isinstance(result, dict) or result.get("status", "ok") != "ok":
            raise SafetyStop(f"Upstream did not return a successful response for {endpoint}.")
        return result

    def pages(self, read_page, start_cursor: str = ""):
        cursor = start_cursor
        seen = {start_cursor} if start_cursor else set()
        for _ in range(MAX_PAGES):
            self._check_scan_budget()
            data, next_cursor, more = read_page(cursor)
            self._consume_scan_page()
            if not isinstance(data, list):
                raise SafetyStop("Upstream returned an incomplete page.")
            if not next_cursor and more:
                raise SafetyStop("Upstream reported another page without a cursor; scan is incomplete.")
            if next_cursor and (not data or str(next_cursor) in seen):
                raise SafetyStop("Pagination did not make progress.")
            yield data, (str(next_cursor) if next_cursor else "")
            if not next_cursor:
                return
            seen.add(str(next_cursor))
            cursor = str(next_cursor)
        raise SafetyStop("The page limit was reached before the scan completed.")

    def parse_post(self, raw, username: str = "", filter_media_types: bool = False):
        if not isinstance(raw, dict):
            raise SafetyStop("Upstream returned a malformed media entry.")
        media = raw.get("media") if isinstance(raw.get("media"), dict) else raw
        media_type = media.get("media_type")
        if filter_media_types and media_type is not None and int(media_type) not in MEDIA_TYPES:
            return None
        pk = media.get("pk") or media.get("id")
        if isinstance(pk, str) and "_" in pk:
            pk = pk.split("_", 1)[0]
        taken_at_raw = media.get("taken_at")
        if pk is None or taken_at_raw is None:
            raise SafetyStop("Upstream returned a post without a usable ID or timestamp.")
        if isinstance(taken_at_raw, datetime):
            dt = taken_at_raw if taken_at_raw.tzinfo else taken_at_raw.replace(tzinfo=timezone.utc)
        else:
            dt = datetime.fromtimestamp(int(taken_at_raw), tz=timezone.utc)
        owner_user = username
        if not owner_user and isinstance(media.get("user"), dict):
            owner_user = str(media["user"].get("username") or "")
        return Post(str(pk), dt, owner_user)

    def find_collection_meta(
        self,
        name: str,
        expected_sha256: Optional[str] = None,
        expected_id: Optional[str] = None,
    ) -> dict:
        guard_hash = expected_sha256
        if guard_hash is None and name.casefold() == COLLECTION_NAME.casefold():
            guard_hash = EXPECTED_COLLECTION_SHA256

        candidate_id = str(expected_id or "").strip()
        if not candidate_id and guard_hash:
            if guard_hash == EXPECTED_COLLECTION_SHA256 and COLLECTION_ID:
                candidate_id = str(COLLECTION_ID).strip()
            else:
                for spec in COLLECTIONS.values():
                    if spec.get("id_sha256") == guard_hash and spec.get("id"):
                        candidate_id = str(spec["id"]).strip()
                        break
        if candidate_id and guard_hash:
            if hashlib.sha256(candidate_id.encode("utf-8")).hexdigest() != guard_hash:
                candidate_id = ""

        def _matches(item: object) -> bool:
            if not isinstance(item, dict):
                return False
            raw_id = str(item.get("collection_id", "")).strip()
            if not raw_id:
                return False
            if guard_hash:
                return hashlib.sha256(raw_id.encode("utf-8")).hexdigest() == guard_hash
            return str(item.get("collection_name", "")).strip().casefold() == name.strip().casefold()

        def get_page(cursor):
            params = {
                "collection_types": '["ALL_MEDIA_AUTO_COLLECTION","PRODUCT_AUTO_COLLECTION","MEDIA","PUBLIC"]',
            }
            if cursor:
                params["max_id"] = cursor
            data = self.request("collections/list/", params=params)
            return (
                data.get("items"),
                data.get("next_max_id") or data.get("max_id"),
                data.get("more_available"),
            )

        for page, _ in self.pages(get_page):
            for item in page:
                if _matches(item):
                    return item

        if candidate_id and hasattr(self.client, "private_request"):
            try:
                data = self.request(
                    f"feed/collection/{candidate_id}/",
                    params={"include_igtv_preview": "false"},
                )
            except RateLimitStop:
                raise
            except SafetyStop:
                data = None
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                returned_id = str(data.get("collection_id") or candidate_id).strip()
                if returned_id == candidate_id:
                    meta: dict = {
                        "collection_id": candidate_id,
                        "collection_name": str(data.get("collection_name") or name),
                    }
                    if isinstance(data.get("collection_media_count"), int):
                        meta["collection_media_count"] = data["collection_media_count"]
                    elif not data.get("more_available") and not (
                        data.get("next_max_id") or data.get("max_id")
                    ):
                        meta["collection_media_count"] = len(data["items"])
                    return meta

        def get_unfiltered_page(cursor):
            params = {"max_id": cursor} if cursor else {}
            data = self.request("collections/list/", params=params)
            return (
                data.get("items"),
                data.get("next_max_id") or data.get("max_id"),
                data.get("more_available"),
            )

        for page, _ in self.pages(get_unfiltered_page):
            for item in page:
                if _matches(item):
                    return item

        raise SafetyStop(f"Expected collection {name!r} could not be found on the configured account.")

    @staticmethod
    def _serialize_post(post: Post) -> dict:
        return {
            "pk": post.pk,
            "taken_at": post.taken_at.isoformat(),
            "username": post.username,
        }

    @staticmethod
    def _deserialize_post(raw: dict) -> Post:
        dt = parse_utc_timestamp(raw.get("taken_at"))
        if dt is None:
            raise SafetyStop("Cached post has an invalid timestamp.")
        return Post(str(raw.get("pk") or ""), dt, str(raw.get("username") or ""))

    def collection_posts(
        self,
        collection_id: str,
        name: str,
        reported_count: Optional[int] = None,
    ) -> list[Post]:
        def get_page(cursor):
            params = {"include_igtv_preview": "false"}
            if cursor:
                params["max_id"] = cursor
            data = self.request(f"feed/collection/{collection_id}/", params=params)
            return (
                data.get("items"),
                data.get("next_max_id") or data.get("max_id"),
                data.get("more_available"),
            )

        if self.cache is None:
            posts: list[Post] = []
            for page, _ in self.pages(get_page):
                for item in page:
                    parsed = self.parse_post(item, filter_media_types=False)
                    if parsed is not None:
                        posts.append(parsed)
            print(f"Scanned collection '{name}': {len(posts)} existing item(s).", flush=True)
            return posts

        col = self.cache.data.setdefault("collection", {})
        if col.get("collection_id") != collection_id:
            col.clear()
            col.update(
                {
                    "schema_version": COLLECTION_CACHE_SCHEMA_VERSION,
                    "collection_id": collection_id,
                    "complete": False,
                    "cursor": "",
                    "items": [],
                }
            )
            self.cache.save()

        def run_resumable_full_scan() -> list[Post]:
            existing_items = [
                self._deserialize_post(it)
                for it in col.get("items", [])
                if isinstance(it, dict)
            ]
            seen_ids = {p.pk for p in existing_items}
            start_cursor = str(col.get("cursor") or "")
            for page, next_cursor in self.pages(get_page, start_cursor=start_cursor):
                for item in page:
                    parsed = self.parse_post(item, filter_media_types=False)
                    if parsed is not None and parsed.pk not in seen_ids:
                        existing_items.append(parsed)
                        seen_ids.add(parsed.pk)
                col["schema_version"] = COLLECTION_CACHE_SCHEMA_VERSION
                col["items"] = [self._serialize_post(p) for p in existing_items]
                col["cursor"] = next_cursor
                col["complete"] = not bool(next_cursor)
                if col["complete"] and isinstance(reported_count, int):
                    col["reported_count"] = reported_count
                self.cache.save()
            print(
                f"Scanned collection '{name}': {len(existing_items)} existing item(s) (full catalog).",
                flush=True,
            )
            return existing_items

        if not col.get("complete"):
            return run_resumable_full_scan()

        cached_posts = [
            self._deserialize_post(it)
            for it in col.get("items", [])
            if isinstance(it, dict)
        ]
        cached_index = {p.pk: idx for idx, p in enumerate(cached_posts)}
        prefix: list[Post] = []
        prefix_ids: set[str] = set()

        for page, next_cursor in self.pages(get_page):
            page_posts = [
                p
                for item in page
                if (p := self.parse_post(item, filter_media_types=False)) is not None
            ]
            anchor_pos = None
            for idx_in_page, p in enumerate(page_posts):
                if p.pk in cached_index:
                    anchor_pos = idx_in_page
                    break
                if p.pk not in prefix_ids:
                    prefix.append(p)
                    prefix_ids.add(p.pk)

            if anchor_pos is not None:
                c_idx = cached_index[page_posts[anchor_pos].pk]
                overlap = page_posts[anchor_pos:]
                expected_slice = cached_posts[c_idx : c_idx + len(overlap)]
                if [p.pk for p in overlap] == [p.pk for p in expected_slice]:
                    tail = [p for p in cached_posts[c_idx:] if p.pk not in prefix_ids]
                    merged = prefix + tail
                    prev_reported = col.get("reported_count")
                    count_ok = True
                    if isinstance(reported_count, int):
                        if isinstance(prev_reported, int):
                            count_ok = (reported_count - prev_reported) == (len(merged) - len(cached_posts))
                        else:
                            count_ok = len(merged) == reported_count
                    if count_ok:
                        col["items"] = [self._serialize_post(p) for p in merged]
                        if isinstance(reported_count, int):
                            col["reported_count"] = reported_count
                        self.cache.save()
                        print(
                            f"Scanned collection '{name}': {len(merged)} existing item(s) "
                            f"(incremental check, {len(prefix)} new at head).",
                            flush=True,
                        )
                        return merged
                col.clear()
                col.update(
                    {
                        "schema_version": COLLECTION_CACHE_SCHEMA_VERSION,
                        "collection_id": collection_id,
                        "complete": False,
                        "cursor": "",
                        "items": [],
                    }
                )
                self.cache.save()
                return run_resumable_full_scan()

            if not next_cursor:
                if isinstance(reported_count, int) and cached_posts and len(prefix) != reported_count:
                    col.clear()
                    col.update(
                        {
                            "schema_version": COLLECTION_CACHE_SCHEMA_VERSION,
                            "collection_id": collection_id,
                            "complete": False,
                            "cursor": "",
                            "items": [],
                        }
                    )
                    self.cache.save()
                    return run_resumable_full_scan()
                col["schema_version"] = COLLECTION_CACHE_SCHEMA_VERSION
                col["items"] = [self._serialize_post(p) for p in prefix]
                col["complete"] = True
                col["cursor"] = ""
                if isinstance(reported_count, int):
                    col["reported_count"] = reported_count
                self.cache.save()
                print(
                    f"Scanned collection '{name}': {len(prefix)} existing item(s).",
                    flush=True,
                )
                return prefix

        return cached_posts

    def resolve_user_id(self, username: str) -> str:
        if username in self._user_id_cache:
            return self._user_id_cache[username]
        if self.cache is not None:
            cached_uid = self.cache.creator_entry(username).get("user_id")
            if cached_uid:
                self._user_id_cache[username] = str(cached_uid)
                return str(cached_uid)
        data = self.request(f"users/{username}/usernameinfo/")
        user = data.get("user")
        user_id = user.get("pk") if isinstance(user, dict) else None
        if not user_id:
            raise SafetyStop(f"Watched creator @{username} could not be verified.")
        uid_str = str(user_id)
        self._user_id_cache[username] = uid_str
        if self.cache is not None:
            self.cache.creator_entry(username)["user_id"] = uid_str
            self.cache.save()
        return uid_str

    @staticmethod
    def _merge_post_into_map(posts_map: dict[str, str], post: Post, username: str) -> None:
        iso = post.taken_at.isoformat()
        prev_iso = posts_map.get(post.pk)
        if prev_iso is not None:
            prev_dt = parse_utc_timestamp(prev_iso)
            if prev_dt is not None and prev_dt != post.taken_at:
                raise SafetyStop(f"Creator @{username} returned conflicting timestamps for post {post.pk}.")
        posts_map[post.pk] = iso

    def user_posts_and_reels(self, username: str) -> list[Post]:
        if (
            self.cache is not None
            and (self.max_scan_pages is not None or self.max_scan_seconds is not None)
            and self.cache.creator_is_fresh(username)
        ):
            entry = self.cache.creator_entry(username)
            cached_result = []
            for pk, iso in entry["posts"].items():
                dt = parse_utc_timestamp(iso)
                if dt is None:
                    raise SafetyStop(f"Cached timestamp for @{username} post {pk} is invalid.")
                cached_result.append(Post(pk, dt, username))
            if cached_result:
                print(
                    f"Cached @{username} (checked within {INCREMENTAL_SKIP_HOURS}h): "
                    f"{len(cached_result)} total cataloged.",
                    flush=True,
                )
                return cached_result

        user_id = self.resolve_user_id(username)

        def feed(cursor):
            params = {"count": 33, "ranked_content": "true"}
            if getattr(self.client, "rank_token", None):
                params["rank_token"] = self.client.rank_token
            if cursor:
                params["max_id"] = cursor
            data = self.request(f"feed/user/{user_id}/", params=params)
            return data.get("items"), data.get("next_max_id"), data.get("more_available")

        def reels(cursor):
            payload = {
                "target_user_id": int(user_id),
                "page_size": 50,
                "include_feed_video": "true",
            }
            if cursor:
                payload["max_id"] = cursor
            data = self.request("clips/user/", data=payload)
            paging = data.get("paging_info") or {}
            if not isinstance(paging, dict):
                raise SafetyStop("Upstream did not provide Reels pagination information.")
            return data.get("items"), paging.get("max_id"), paging.get("more_available")

        if self.cache is None:
            feed_posts = [
                p
                for page, _ in self.pages(feed)
                for raw in page
                if (p := self.parse_post(raw, username=username, filter_media_types=True)) is not None
            ]
            reel_posts = [
                p
                for page, _ in self.pages(reels)
                for raw in page
                if (p := self.parse_post(raw, username=username, filter_media_types=True)) is not None
            ]
            if not feed_posts and not reel_posts:
                raise SafetyStop(f"Creator @{username} returned no posts or Reels; scan is unverified.")

            deduped: dict[str, Post] = {}
            for post in feed_posts + reel_posts:
                prev = deduped.get(post.pk)
                if prev is not None and prev.taken_at != post.taken_at:
                    raise SafetyStop(f"Creator @{username} returned conflicting timestamps for post {post.pk}.")
                deduped[post.pk] = post

            print(
                f"Scanned @{username}: {len(feed_posts)} feed items and {len(reel_posts)} Reels "
                f"({len(deduped)} unique).",
                flush=True,
            )
            return list(deduped.values())

        entry = self.cache.creator_entry(username)
        posts_map: dict[str, str] = entry["posts"]
        known_before_run = set(posts_map.keys())
        feed_pages_read = 0
        reels_pages_read = 0
        mode_labels = []

        if not entry.get("feed_complete"):
            mode_labels.append("feed:backfill")
            start_cursor = str(entry.get("feed_cursor") or "")
            for page, next_cursor in self.pages(feed, start_cursor=start_cursor):
                feed_pages_read += 1
                for raw in page:
                    p = self.parse_post(raw, username=username, filter_media_types=True)
                    if p is not None:
                        self._merge_post_into_map(posts_map, p, username)
                entry["feed_cursor"] = next_cursor
                entry["feed_complete"] = not bool(next_cursor)
                self.cache.save()
        else:
            mode_labels.append("feed:incremental")
            for page_idx, (page, next_cursor) in enumerate(self.pages(feed, start_cursor="")):
                feed_pages_read += 1
                page_posts = [
                    p
                    for raw in page
                    if (p := self.parse_post(raw, username=username, filter_media_types=True)) is not None
                ]
                for p in page_posts:
                    self._merge_post_into_map(posts_map, p, username)
                self.cache.save()
                unpinned_tail = page_posts[3:] if page_idx == 0 else page_posts
                if not next_cursor or (
                    len(unpinned_tail) >= INCREMENTAL_KNOWN_STREAK
                    and all(p.pk in known_before_run for p in unpinned_tail[-INCREMENTAL_KNOWN_STREAK:])
                ):
                    break

        if not entry.get("reels_complete"):
            mode_labels.append("reels:backfill")
            start_cursor = str(entry.get("reels_cursor") or "")
            for page, next_cursor in self.pages(reels, start_cursor=start_cursor):
                reels_pages_read += 1
                for raw in page:
                    p = self.parse_post(raw, username=username, filter_media_types=True)
                    if p is not None:
                        self._merge_post_into_map(posts_map, p, username)
                entry["reels_cursor"] = next_cursor
                entry["reels_complete"] = not bool(next_cursor)
                self.cache.save()
        else:
            mode_labels.append("reels:incremental")
            for page_idx, (page, next_cursor) in enumerate(self.pages(reels, start_cursor="")):
                reels_pages_read += 1
                page_posts = [
                    p
                    for raw in page
                    if (p := self.parse_post(raw, username=username, filter_media_types=True)) is not None
                ]
                for p in page_posts:
                    self._merge_post_into_map(posts_map, p, username)
                self.cache.save()
                unpinned_tail = page_posts[3:] if page_idx == 0 else page_posts
                if not next_cursor or (
                    len(unpinned_tail) >= INCREMENTAL_KNOWN_STREAK
                    and all(p.pk in known_before_run for p in unpinned_tail[-INCREMENTAL_KNOWN_STREAK:])
                ):
                    break

        if entry.get("feed_complete") and entry.get("reels_complete"):
            entry["last_checked_at"] = datetime.now(timezone.utc).isoformat()
            self.cache.save()

        result = []
        for pk, iso in posts_map.items():
            dt = parse_utc_timestamp(iso)
            if dt is None:
                raise SafetyStop(f"Cached timestamp for @{username} post {pk} is invalid.")
            result.append(Post(pk, dt, username))

        if not result:
            raise SafetyStop(f"Creator @{username} returned no posts or Reels; scan is unverified.")

        print(
            f"Scanned @{username} ({', '.join(mode_labels)}): "
            f"{feed_pages_read} feed page(s), {reels_pages_read} Reels page(s), "
            f"{len(result)} total cataloged.",
            flush=True,
        )
        return result

    def _owner_user_id(self, username: str) -> Optional[str]:
        if not username:
            return None
        if username in self._user_id_cache:
            return self._user_id_cache[username]
        if self.cache is not None:
            cached_uid = self.cache.creator_entry(username).get("user_id")
            if cached_uid:
                return str(cached_uid)
        return None

    def _try_compound_save(self, collection_id: str, post: Post, owner_uid: str) -> bool:
        self.sleep(random.uniform(4.5, 7.5))
        compound_id = f"{post.pk}_{owner_uid}"
        payload = self.client.with_action_data(
            {
                "module_name": "feed_timeline",
                "radio_type": "wifi-none",
                "added_collection_ids": f"[{int(collection_id)}]",
            }
        )
        res = self.client.private_request(f"media/{compound_id}/save/", payload)
        return isinstance(res, dict) and res.get("status") == "ok"

    def _confirm_media_unsaveable(self, post: Post, owner_uid: Optional[str]) -> Optional[str]:
        probe_ids = [f"{post.pk}_{owner_uid}", post.pk] if owner_uid else [post.pk]
        last_reason: Optional[str] = None
        for probe_id in probe_ids:
            self.sleep(random.uniform(4.5, 7.5))
            try:
                info = self.client.private_request(f"media/{probe_id}/info/")
            except Exception as info_exc:
                if is_rate_limit_exception(info_exc):
                    raise RateLimitStop(
                        f"Upstream request media/info/ failed ({safe_exception(info_exc)})."
                    ) from None
                exc_name = type(info_exc).__name__
                status = getattr(getattr(info_exc, "response", None), "status_code", None) or getattr(info_exc, "code", None)
                if exc_name in {"InvalidMediaId", "MediaUnavailable", "MediaNotFound", "NotFoundError"} or status == 404:
                    last_reason = safe_exception(info_exc)
                    continue
                return None
            items = info.get("items") if isinstance(info, dict) else None
            if isinstance(items, list) and len(items) == 0:
                last_reason = "empty media/info items"
                continue
            first = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else {}
            if first.get("can_viewer_save") is False:
                return "can_viewer_save=False"
            return None
        return last_reason

    def save_to_collection(self, collection_id: str, post: Post):
        if self.saves_performed == 30:
            self.sleep(random.uniform(110.0, 160.0))
        elif self.saves_performed > 0 and self.saves_performed % 10 == 0:
            self.sleep(random.uniform(55.0, 85.0))
        self.sleep(random.uniform(22.0, 35.0))
        try:
            ok = self.client.media_save(post.pk, collection_pk=int(collection_id)) is True
        except Exception as exc:
            if is_rate_limit_exception(exc):
                raise RateLimitStop(
                    f"Save failed on post {post.pk} (@{post.username}, {post.taken_at.isoformat()}) "
                    f"({safe_exception(exc)}); stopped immediately."
                ) from None
            if getattr(exc, "error_type", None) in {"login_required", "challenge_required", "needs_upgrade"}:
                raise SafetyStop(
                    f"Save failed on post {post.pk} (@{post.username}, {post.taken_at.isoformat()}) "
                    f"({safe_exception(exc)}); stopped immediately."
                ) from None

            owner_uid = self._owner_user_id(post.username)
            if owner_uid and hasattr(self.client, "with_action_data") and hasattr(self.client, "private_request"):
                try:
                    if self._try_compound_save(collection_id, post, owner_uid):
                        self.saves_performed += 1
                        if self.cache is not None:
                            self.cache.prepend_collection_post(collection_id, post)
                        return True
                except Exception as exc2:
                    if is_rate_limit_exception(exc2):
                        raise RateLimitStop(
                            f"Save failed on post {post.pk} (@{post.username}, {post.taken_at.isoformat()}) "
                            f"({safe_exception(exc2)}); stopped immediately."
                        ) from None
                    exc = exc2

            if hasattr(self.client, "private_request"):
                unsaveable_reason = self._confirm_media_unsaveable(post, owner_uid)
                if unsaveable_reason:
                    if self.cache is not None:
                        self.cache.mark_unsaveable(post.pk)
                    print(
                        f"Skipping unavailable/invalid post {post.pk} (@{post.username}, "
                        f"{post.taken_at.isoformat()}): {unsaveable_reason}",
                        flush=True,
                    )
                    return "skipped"

            raise SafetyStop(
                f"Save failed on post {post.pk} (@{post.username}, {post.taken_at.isoformat()}) "
                f"({safe_exception(exc)}); stopped immediately."
            ) from None
        if ok:
            self.saves_performed += 1
            if self.cache is not None:
                self.cache.prepend_collection_post(collection_id, post)
        return ok
