#!/usr/bin/env python3
"""Sign-in check: proves the configured auth (IG_SESSION preferred,
else IG_USERNAME + IG_PASSWORD) can sign in and read both target
collections without modifying anything.
"""
from datetime import datetime, timezone
import os

from config import COLLECTIONS
from ig_client import CollectionSync, check_cross_repo_cooldown, login, parse_utc_timestamp

if os.environ.get("IGNORE_COOLDOWN", "").lower() != "true":
    now = datetime.now(timezone.utc)
    active = parse_utc_timestamp(os.environ.get("IG_COOLDOWN_UNTIL"))
    if os.environ.get("GITHUB_ACTIONS") == "true":
        shared_cd, _ = check_cross_repo_cooldown(current_repo=os.environ.get("GITHUB_REPOSITORY"), now=now)
        if shared_cd is not None and (active is None or shared_cd > active):
            active = shared_cd
    if active is not None and active > now:
        print(f"Cooldown active until {active.isoformat()}; skipping sign-in check to let rate limits recover.")
        raise SystemExit(0)

cl = login()
sync = CollectionSync(cl)
for group_key, spec in COLLECTIONS.items():
    meta = sync.find_collection_meta(spec["name"], expected_sha256=spec["id_sha256"])
    print(f"Verified '{spec['name']}' collection ({group_key}).")
print("Auth and both target collections verified.")
