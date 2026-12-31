# British and Running Collection

Two independent saved-collection mappings, aligned with YouTubers Auto-Saver and WTJ Collections. All three repositories share identical sign-in requirements, staggered schedules, and a unified 12-hour HTTP 429 cooldown.

## British (12 creators)

- @alexandrabrown__
- @jwarnockk
- @hannahtrenches
- @marymccarths
- @leahballlifts
- @lucyge0rgia
- @zoerae
- @conagh_kat
- @ekinsuofficial
- @emilyannwillcox
- @lialiagla
- @becstewart__

## Running Influencers (32 creators)

- @happywithmeg
- @savannahsachdev
- @lizzie.ramey
- @chelseatrevor
- @anyaculling
- @miglesiasx
- @hollyjobrooks
- @leahballlifts
- @dailydoseof.rose
- @amira_rajab
- @eatlizabeth
- @megsquats
- @worth.fit
- @sophiegraceholmes
- @zoerae
- @nicosheri
- @caitiejune_
- @conagh_kat
- @emilyannwillcox
- @holland.scattergood
- @mattchoi_6
- @lifewith.leila
- @ashleycuello_
- @hannahjanedearden
- @fmhxm
- @raahavy_
- @owenpedz
- @celinastephens0n
- @christina.hardway
- @sophiewaatt
- @magdalenellison
- @mashasthenics

@leahballlifts, @zoerae, @conagh_kat, and @emilyannwillcox are intentionally in both collections.

## How it works

- Scans accessible historical feed posts, carousels, and Reels for each selected group with a persistent per-page cache, then switches to 1-page incremental checks for new posts.
- Deduplicates within each destination (including collaborative posts) and saves the oldest missing posts first across all creators by publication time. Newly saved items appear at the top of a collection, producing newest-to-oldest display order.
- Verifies the signed-in account and exact target collection ID hash before saving. Existing saved items are never removed or forcibly reordered.
- Uses conservative jittered request pacing, periodic breathers, rolling 36-hour creator freshness windows, and proactive per-run page budgets (`45` pages per group on schedule; `80` on manual runs) so large groups (32 creators) never deadlock and stay well below HTTP 429 thresholds.
- Shares a unified **12-hour HTTP 429 cooldown** and active-run guard across `youtubers-auto-saver`, `wtj-collections`, and `british-and-running-collection`: if any of the three repositories hits HTTP 429, all three pause automatically until the cooldown expires.

## Sign-in setup and manual runs

In **Settings → Secrets and variables → Actions**, configure the same repository secrets used by YouTubers Auto-Saver and WTJ Collections:

- `IG_USERNAME` — your account username
- `IG_SESSION` — exported session JSON or browser `sessionid` (strongly preferred; avoids password sign-in from cloud IPs)
- `IG_PASSWORD` — optional fallback password (used only when `IG_SESSION` is not set)

You can upload `IG_SESSION` across all three repositories at once from your local machine with:

```sh
python setup_ig_session.py
```

To verify sign-in without modifying anything, run **Actions → Test collection sign-in → Run workflow** (`login-test.yml`).

In **Actions → British and Running collection sync → Run workflow**, choose `british` or `running`. Keep `apply=false` for a read-only preview, or set `apply=true` for a live sync.

Scheduled runs are controlled by the repository Actions variable `COLLECTION_SYNC_ENABLED` (`true` = active) and automatically phase up in Calgary time (`America/Edmonton`) without colliding with `youtubers-auto-saver` or `wtj-collections`:

- **Through Feb 28, 2027:** `11:11 PM` daily (`British` + `Running` at `limit = 30`).
- **From Mar 1, 2027:** `7:11 AM` (`British` 40), `3:11 PM` (`Running` 40), and `11:11 PM` (`British` 25 + `Running` 25).
- **From Mar 21 / once `British` catches up:** all 3 daily slots focus on `Running Influencers` (`limit = 40`, stepping to `45` on **Jun 21, 2027** if needed) with odd-day `7:11 AM` maintenance for `British`.
- **Once both collections catch up:** automatically switches to lightweight maintenance mode (`7:11 AM` every 2 days). The repository variable `IG_COOLDOWN_UNTIL` pauses runs until the given UTC timestamp.

## Offline tests

```sh
python -m unittest discover -s tests -v
python -m unittest test_collection_groups -v
```
