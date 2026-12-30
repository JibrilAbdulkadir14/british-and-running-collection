#!/usr/bin/env python3
"""Sign-in check: proves the configured auth (IG_SESSION preferred,
else IG_USERNAME + IG_PASSWORD) can sign in and read both target
collections without modifying anything. Supports OFFLINE_ONLY=true
to verify secret presence, format, and session fingerprint without
making any network requests during a cooldown.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
import urllib.parse

from config import COLLECTIONS, EXPECTED_ACCOUNT_SHA256
from ig_client import CollectionSync, account_sha256, check_cross_repo_cooldown, login, parse_utc_timestamp


def verify_secrets_offline() -> None:
    user = (os.environ.get("IG_USERNAME") or "").strip().lower()
    pw = os.environ.get("IG_PASSWORD") or ""
    raw_sess = (os.environ.get("IG_SESSION") or "").strip()
    if not user or account_sha256(user) != EXPECTED_ACCOUNT_SHA256:
        raise SystemExit("FAIL: IG_USERNAME missing or does not match expected account.")
    if not raw_sess:
        raise SystemExit("FAIL: IG_SESSION is empty.")
    if raw_sess.startswith("{"):
        parsed = json.loads(raw_sess)
        if not isinstance(parsed, dict):
            raise SystemExit("FAIL: IG_SESSION JSON is not an object.")
        cookies = parsed.get("cookies") if isinstance(parsed.get("cookies"), dict) else {}
        auth_data = parsed.get("authorization_data") if isinstance(parsed.get("authorization_data"), dict) else {}
        sid = cookies.get("sessionid") or auth_data.get("sessionid") or raw_sess
        cleaned = urllib.parse.unquote(str(sid).strip().strip('"').strip("'"))
        fmt = "settings-json"
    else:
        cleaned = urllib.parse.unquote(raw_sess.strip().strip('"').strip("'"))
        if cleaned.lower().startswith("sessionid="):
            cleaned = urllib.parse.unquote(cleaned.split("=", 1)[1].strip().strip('"').strip("'"))
        if len(cleaned) <= 30 or not cleaned[0].isdigit() or any(c.isspace() for c in cleaned):
            raise SystemExit("FAIL: IG_SESSION is not a valid session ID or JSON object.")
        fmt = "sessionid"
    fp = hashlib.sha256(b"ig-session-fp-v1:" + cleaned.encode("utf-8")).hexdigest()[:12]
    print(
        f"Offline secret check OK: IG_USERNAME=verified, "
        f"IG_PASSWORD={'set' if pw else 'unset'}, "
        f"IG_SESSION_FORMAT={fmt}, SESSION_FINGERPRINT={fp}"
    )


if os.environ.get("OFFLINE_ONLY", "").lower() == "true":
    verify_secrets_offline()
    raise SystemExit(0)

if os.environ.get("IGNORE_COOLDOWN", "").lower() != "true":
    now = datetime.now(timezone.utc)
    active = parse_utc_timestamp(os.environ.get("IG_COOLDOWN_UNTIL"))
    if os.environ.get("GITHUB_ACTIONS") == "true":
        shared_cd, _ = check_cross_repo_cooldown(current_repo=os.environ.get("GITHUB_REPOSITORY"), now=now)
        if shared_cd is not None and (active is None or shared_cd > active):
            active = shared_cd
    if active is not None and active > now:
        print(f"Cooldown active until {active.isoformat()}; skipping live sign-in check to let rate limits recover.")
        raise SystemExit(0)

cl = login()
sync = CollectionSync(cl)
for group_key, spec in COLLECTIONS.items():
    meta = sync.find_collection_meta(
        spec["name"],
        expected_sha256=spec["id_sha256"],
        expected_id=spec.get("id"),
    )
    count = meta.get("collection_media_count")
    count_info = f", {count} item(s)" if isinstance(count, int) else ""
    print(f"Verified '{spec['name']}' collection ({group_key}{count_info}).")
print("Auth and both target collections verified.")
