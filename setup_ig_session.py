#!/usr/bin/env python3
"""Upload browser 'sessionid' (and optional account secrets) directly to all
three GitHub repositories as encrypted Actions secrets via `gh secret set`.

Does NOT make local requests to upstream endpoints (avoids VPN/SSL blocks);
GitHub Actions verifies the session directly in the cloud.
"""
import os
import shutil
import subprocess
import sys
import urllib.parse

REPOS = [
    "JibrilAbdulkadir14/youtubers-auto-saver",
    "JibrilAbdulkadir14/wtj-collections",
    "JibrilAbdulkadir14/british-and-running-collection",
]


def find_gh() -> str:
    gh_path = shutil.which("gh")
    if gh_path:
        return gh_path
    fallback = r"C:\Program Files\GitHub CLI\gh.exe"
    if os.path.exists(fallback):
        return fallback
    sys.exit("Error: GitHub CLI (gh.exe) was not found.")


def clean_sessionid(raw: str) -> str:
    val = raw.strip().strip('"').strip("'")
    if val.lower().startswith("sessionid="):
        val = val.split("=", 1)[1].strip()
    if val.startswith("{"):
        return val
    return urllib.parse.unquote(val)


def read_clipboard() -> str:
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    return (res.stdout or "").strip()


def looks_valid(val: str) -> bool:
    cleaned = clean_sessionid(val)
    if cleaned.startswith("{") and cleaned.endswith("}"):
        return True
    return len(cleaned) > 30 and cleaned[0].isdigit() and not any(c.isspace() for c in cleaned)


def get_session_value() -> str:
    clip = read_clipboard()
    if looks_valid(clip):
        ans = input("\nFound a valid sessionid on your clipboard! Upload it to all 3 repos now? [Y/n]: ").strip().lower()
        if ans in ("", "y", "yes"):
            return clean_sessionid(clip)

    print("\nCopy your 'sessionid' cookie from your logged-in browser session (F12 -> Application -> Cookies),")
    raw = input("then paste it here and press Enter: ")
    cleaned = clean_sessionid(raw)
    if not looks_valid(cleaned):
        sys.exit(
            "Error: That value doesn't look like a valid sessionid "
            "(it should start with digits and be >30 characters long, or be a settings JSON object)."
        )
    return cleaned


def upload_to_github(session_val: str) -> None:
    gh = find_gh()
    ig_user = os.environ.get("IG_USERNAME", "").strip()
    ig_pw = os.environ.get("IG_PASSWORD", "")

    for repo in REPOS:
        print(f"Uploading IG_SESSION secret to {repo}...")
        subprocess.run(
            [gh, "secret", "set", "IG_SESSION", "-R", repo],
            input=session_val,
            text=True,
            check=True,
        )
        if ig_user:
            subprocess.run(
                [gh, "secret", "set", "IG_USERNAME", "-R", repo],
                input=ig_user,
                text=True,
                check=True,
            )
        if ig_pw:
            subprocess.run(
                [gh, "secret", "set", "IG_PASSWORD", "-R", repo],
                input=ig_pw,
                text=True,
                check=True,
            )
        subprocess.run(
            [gh, "variable", "set", "COLLECTION_SYNC_ENABLED", "--body", "true", "-R", repo],
            check=True,
        )

    print("Triggering lightweight sign-in verification...")
    subprocess.run([gh, "workflow", "run", "login-test.yml", "-R", "JibrilAbdulkadir14/british-and-running-collection"], check=True)
    print(
        "\nSUCCESS! IG_SESSION and COLLECTION_SYNC_ENABLED=true are now configured across all three repositories.\n"
        "(All three schedules are staggered 4 hours apart and share automatic 12h HTTP 429 cooldown protection.)"
    )


if __name__ == "__main__":
    upload_to_github(get_session_value())
