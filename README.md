# British and Running Collection

Two independent Instagram saved-collection mappings, adapted from YouTubers Auto-Saver and WTJ collections. Both use the same account and secret names.

## British (11 creators)

- [@alexandrabrown__](https://www.instagram.com/alexandrabrown__/)
- [@jwarnockk](https://www.instagram.com/jwarnockk/)
- [@hannahtrenches](https://www.instagram.com/hannahtrenches/)
- [@marymccarths](https://www.instagram.com/marymccarths/)
- [@leahballlifts](https://www.instagram.com/leahballlifts/)
- [@lucyge0rgia](https://www.instagram.com/lucyge0rgia/)
- [@zoerae](https://www.instagram.com/zoerae/)
- [@conagh_kat](https://www.instagram.com/conagh_kat/)
- [@ekinsuofficial](https://www.instagram.com/ekinsuofficial/)
- [@emilyannwillcox](https://www.instagram.com/emilyannwillcox/)
- [@lialiagla](https://www.instagram.com/lialiagla/)

## Running Influencers (18 creators)

- [@happywithmeg](https://www.instagram.com/happywithmeg/)
- [@savannahsachdev](https://www.instagram.com/savannahsachdev/)
- [@lizzie.ramey](https://www.instagram.com/lizzie.ramey/)
- [@chelseatrevor](https://www.instagram.com/chelseatrevor/)
- [@anyaculling](https://www.instagram.com/anyaculling/)
- [@miglesiasx](https://www.instagram.com/miglesiasx/)
- [@hollyjobrooks](https://www.instagram.com/hollyjobrooks/)
- [@leahballlifts](https://www.instagram.com/leahballlifts/)
- [@dailydoseof.rose](https://www.instagram.com/dailydoseof.rose/)
- [@amira_rajab](https://www.instagram.com/amira_rajab/)
- [@eatlizabeth](https://www.instagram.com/eatlizabeth/)
- [@megsquats](https://www.instagram.com/megsquats/)
- [@worth.fit](https://www.instagram.com/worth.fit/)
- [@sophiegraceholmes](https://www.instagram.com/sophiegraceholmes/)
- [@zoerae](https://www.instagram.com/zoerae/)
- [@nicosheri](https://www.instagram.com/nicosheri/)
- [@conagh_kat](https://www.instagram.com/conagh_kat/)
- [@emilyannwillcox](https://www.instagram.com/emilyannwillcox/)

@leahballlifts, @zoerae, @conagh_kat, and @emilyannwillcox are intentionally in both collections.

## How it works

- Scan all accessible historical feed posts, carousels and Reels for each selected group. Cache progress independently; then scan incrementally for new posts.
- Deduplicate within each destination, including collaborative posts, and save oldest missing posts first across all creators (by publication time). Instagram places newly saved items at the top, so the normal display is newest-to-oldest.
- Verify the logged-in account and exact destination ID before saving. No original collection media IDs or deletion scripts are copied.
- Up to 60 additions per run, with resumable pacing and automatic six-hour cooldowns. Both collection jobs share a workflow concurrency lock and inspect the other group's cached cooldown. Existing YouTubers and WTJ repositories are not altered; their independent cooldowns are not automatically shared.
- Existing saved items are not removed or forcibly reordered; inaccessible/deleted posts cannot be saved.

## Setup and manual runs

No live run or push-triggered workflow is enabled on setup. Add the same approved account credentials as encrypted Actions secrets: `IG_USERNAME`, `IG_SESSION`, and optional `IG_PASSWORD`. GitHub does not expose old secret values, so enter the existing session locally or in GitHub Secrets; never commit it.

In **Actions → British and Running collection sync → Run workflow**, choose `british` or `running`. Keep `apply=false` for a read-only preview, or set `apply=true` for a live sync. Select the batch limit and optionally rescan the collection. A manual run preflights the tests before accessing Instagram.

Scheduled live jobs stay disabled until the repository Actions variable `COLLECTION_SYNC_ENABLED` is explicitly set to `true`. Proposed Calgary time schedules: British at 12:11 AM / 12:11 PM; Running at 6:11 AM / 6:11 PM. This staggers the four runs with YouTubers and WTJ, though delays in other repositories could still overlap. The optional variable `IG_COOLDOWN_UNTIL` defers both collections.

## Offline tests

```sh
python -m unittest discover -s tests -v
python -m unittest test_collection_groups -v
```
