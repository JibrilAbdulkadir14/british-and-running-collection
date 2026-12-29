CREATORS = [
    "alexandrabrown__",
    "jwarnockk",
    "hannahtrenches",
    "marymccarths",
    "leahballlifts",
]

COLLECTION_NAME = "British"
# Exact destination guard (SHA-256 of the collection ID from the supplied URL).
EXPECTED_COLLECTION_SHA256 = "d10399a469ca34f1b083a54cbe79d6f71f3557e65770ad1739060065b6f54d17"

# SHA-256 of the expected lowercase Instagram account username (verified via IG_USERNAME secret).
EXPECTED_ACCOUNT_SHA256 = "09a698217de1810c27578064347eedc884254520c479e0866c3944769e083de9"

# Maximum posts/reels added to the collection per run (oldest missing first).
# Scheduled runs use 60 (120/day across 2 runs, with mid-batch breathers) to
# stay below Instagram's datacenter action-block threshold.
MAX_SAVES_PER_RUN = 60
DEFAULT_SCHEDULED_LIMIT = 60

# Optional proactive page-request cap per run (0 = scan completely in one run,
# relying on endpoint-aware pacing and breathers to avoid HTTP 429).
DEFAULT_MAX_SCAN_PAGES = 0

# Consecutive already-cataloged items required (after the top 3 pinned-eligible
# grid slots) to stop incremental page-1 creator scans safely.
INCREMENTAL_KNOWN_STREAK = 5

# Automatic cooldown window written to cache if Instagram returns HTTP 429.
RATE_LIMIT_COOLDOWN_HOURS = 6

# Only posts and reels (media_type 1 = photo, 2 = video/reel, 8 = carousel).
MEDIA_TYPES = {1, 2, 8}
