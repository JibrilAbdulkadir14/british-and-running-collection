import os

# Select one collection per invocation; creator catalogs stay separate per group.
COLLECTIONS = {
    "british": {
        "id": "18085881679870029",
        "name": "British",
        "id_sha256": "d10399a469ca34f1b083a54cbe79d6f71f3557e65770ad1739060065b6f54d17",
        "creators": [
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
    },
    "running": {
        "id": "1564346332202008",
        "name": "Running Influencers",
        "id_sha256": "68884b3bc68ed04d517a9b4ec746fe8b7fcd140b8cd89d86f3416bf8227afd6d",
        "creators": [
            "happywithmeg",
            "savannahsachdev",
            "lizzie.ramey",
            "chelseatrevor",
            "anyaculling",
            "miglesiasx",
            "hollyjobrooks",
            "leahballlifts",
            "dailydoseof.rose",
            "amira_rajab",
            "eatlizabeth",
            "megsquats",
            "worth.fit",
            "sophiegraceholmes",
            "zoerae",
            "nicosheri",
            "caitiejune_",
            "conagh_kat",
            "emilyannwillcox",
            "holland.scattergood",
            "mattchoi_6",
            "lifewith.leila",
            "ashleycuello_",
            "hannahjanedearden",
            "fmhxm",
            "raahavy_",
            "owenpedz",
            "celinastephens0n",
            "christina.hardway",
            "sophiewaatt",
            "magdalenellison",
            "mashasthenics",
        ],
    },
}
COLLECTION_GROUP = os.environ.get("IG_COLLECTION_GROUP", "british")
if COLLECTION_GROUP not in COLLECTIONS:
    raise ValueError("Unknown IG_COLLECTION_GROUP; refusing to run.")
selected = COLLECTIONS[COLLECTION_GROUP]
CREATORS = selected["creators"]
COLLECTION_ID = selected["id"]
COLLECTION_NAME = selected["name"]
EXPECTED_COLLECTION_SHA256 = selected["id_sha256"]

# SHA-256 of the expected lowercase account username (verified via IG_USERNAME secret).
EXPECTED_ACCOUNT_SHA256 = "09a698217de1810c27578064347eedc884254520c479e0866c3944769e083de9"

# Maximum posts/reels added to the collection per run (oldest missing first).
MAX_SAVES_PER_RUN = 60
DEFAULT_SCHEDULED_LIMIT = 30

# Proactive page-request cap per run so initial backfills checkpoint cleanly
# instead of triggering HTTP 429 rate limits (0 = unlimited when explicitly passed).
DEFAULT_MAX_SCAN_PAGES = 80

# Hours an already-completed creator catalog stays fresh under bounded scan budgets
# before requiring another 1-page feed + Reels incremental check.
INCREMENTAL_SKIP_HOURS = 36

# Consecutive already-cataloged items required (after the top 3 pinned-eligible
# grid slots) to stop incremental page-1 creator scans safely.
INCREMENTAL_KNOWN_STREAK = 5

# Shared automatic cooldown window (in hours) across all three repositories on HTTP 429.
RATE_LIMIT_COOLDOWN_HOURS = 12

# Quiet window (in minutes) between scheduled runs across sibling repositories.
CROSS_REPO_QUIET_MINUTES = 45

# Sibling repositories sharing the same account and HTTP 429 cooldown state.
SIBLING_REPOS = (
    "JibrilAbdulkadir14/youtubers-auto-saver",
    "JibrilAbdulkadir14/wtj-collections",
    "JibrilAbdulkadir14/british-and-running-collection",
)
COOLDOWN_MARKER_STEP = "Record HTTP 429 cooldown marker"

# Only posts and reels (media_type 1 = photo, 2 = video/reel, 8 = carousel).
MEDIA_TYPES = {1, 2, 8}
