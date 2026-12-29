# British and Running Collection

Independent Instagram auto-saver adapted from YouTubers Auto-Saver. The British collection is the only destination configured; a separate Running collection can be added once its link and creator list are supplied.

## Creators

- [@alexandrabrown__](https://www.instagram.com/alexandrabrown__/)
- [@jwarnockk](https://www.instagram.com/jwarnockk/)
- [@hannahtrenches](https://www.instagram.com/hannahtrenches/)
- [@marymccarths](https://www.instagram.com/marymccarths/)
- [@leahballlifts](https://www.instagram.com/leahballlifts/)

## Behavior

- Scan all accessible historical feed posts, carousels and Reels for the five creators. Cache progress, then incrementally scan new posts.
- Deduplicate globally across creators and the target collection; save oldest missing posts first, using original publication timestamps (not grouped by creator). Instagram puts newly saved items at the top, so the normal collection display is newest-to-oldest. Existing items are not removed or forcibly reordered.
- At most 60 additions per run, with existing pacing, resumable scanning, and automatic six-hour cooldown on rate limits.
- Verify both the configured Instagram account and the exact British collection ID before saving. A same-named collection with a different ID is rejected.
- No old YouTubers collection data, historical saved IDs, deletion workflows, or credentials are copied.

## Setup

1. Add repository Actions secrets `IG_USERNAME` and `IG_SESSION` (existing approved session); `IG_PASSWORD` is optional fallback. Never commit credentials.
2. Run **Test British login** manually to verify the account and exact destination. Run **Auto-save British posts** with `apply=false` to preview, then choose `apply=true` for an intentional live run.
3. After verification, set repository Actions variable `BRITISH_SYNC_ENABLED=true` to enable scheduled live syncs at **12:11 AM and 12:11 PM Calgary time**. This staggers the jobs from YouTubers and WTJ; other repositories' jobs may still overlap if delayed. The schedule is disabled by default pending setup.
4. The optional `IG_COOLDOWN_UNTIL` repository variable can defer the job during a known account cooldown. Do not bypass rate limits. Separate repository caches do not automatically share cooldown state.

Pushes to main run offline tests only. Manual previews do not save posts. Initial backfill can take multiple runs and inaccessible/deleted posts cannot be saved. Existing saved items remain in their existing positions; no destructive reorder is attempted.

## Offline tests

```sh
python -m unittest discover -s tests -v
```
