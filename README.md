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
- Uses conservative jittered request pacing, periodic breathers, and proactive per-run page budgets (`35` pages per group on schedule; `65` on manual runs) so runs stay well below HTTP 429 thresholds.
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

Scheduled runs are controlled by the repository Actions variable `COLLECTION_SYNC_ENABLED` (`true` = active). Scheduled runs execute daily at **11:30 PM Calgary time** (`America/Edmonton`), staggered clear of `youtubers-auto-saver` (3:11 AM / 3:11 PM) and `wtj-collections` (7:11 AM / 7:11 PM). The repository variable `IG_COOLDOWN_UNTIL` pauses runs until the given UTC timestamp.

## Offline tests

```sh
python -m unittest discover -s tests -v
python -m unittest test_collection_groups -v
```
