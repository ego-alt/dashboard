"""Every fixed limit, timeout and address in one place. What the environment can
change is in config.py; words and patterns only one module needs stay there."""

DAY = 86400

# Apps
PUBLIC_PREFIX = {
    "calendar": "/calendar", "tapes": "/music", "library": "/library",
    "situation": "/situation", "dashboard": "", "web": "/searxng",
}
APP_TIMEOUT = 30.0
APP_CONNECT_TIMEOUT = 5.0

# Server and sign-in
MCP_PATH = "/mcp"
API_TOKEN_CLIENT = "api-token"
DASHBOARD_TIMEOUT = 10.0
ACCESS_TTL = 3600
REFRESH_TTL = 30 * DAY
CODE_TTL = 300
PENDING_TTL = 900
PENDING_KEEP = 3600
API_TOKEN_TTL = 60
BAD_TOKEN_TTL = 5
TOKENS_CACHED = 1000

# Activity log
AUDIT_KEEP = 90 * DAY
CLIENT_KEEP = 7 * DAY
AUDIT_SHOWN = 100
AUDIT_TEXT = 200
AUDIT_ITEMS = 50
AUDIT_LINE = 300

# Fetching from the web
USER_AGENT = "Mozilla/5.0 (compatible; homehub)"
DNS_URL = "https://1.1.1.1/dns-query"
DNS_TIMEOUT = 10.0
FETCH_TIMEOUT = 60.0
FETCH_CONNECT_TIMEOUT = 10.0
MAX_REDIRECTS = 6
MAX_PAGE_BYTES = 5_000_000
MAX_FILE_BYTES = 200_000_000
MAX_COVER_BYTES = 20_000_000
MAX_FILE_HOPS = 4
READ_PAGE_TIMEOUT = 25
OPEN_PAGE_TIMEOUT = 45
FETCH_FILE_TIMEOUT = 55

# Headless browser
BROWSER = "~/.local/share/homehub/chrome-headless-shell/chrome-headless-shell"
BROWSER_DEADLINE = 25.0
BROWSER_LAST_CALL = 5.0
BROWSER_QUIET = 2.0
BROWSER_POLL = 0.25
MAX_DOM_BYTES = 10_000_000

# How much a tool shows
PAGE_CHARS = 12_000
ELEMENTS_SHOWN = 40
LABEL_CHARS = 60
LINK_TEXT_CHARS = 100
EXTRACT_CHARS = 400
FILE_NAME_CHARS = 150
CALENDAR_DAYS = 366
CALENDAR_ENTRIES = 60
CALENDAR_NOTE_CHARS = 400
CALENDAR_DAY_NOTE_CHARS = 300
BOOKS_PER_PAGE = 30
BOOKS_PER_UPDATE = 200
BOOKS_SUGGESTED = 15
NUMBERS_SHOWN = 30
TAPES_SHOWN = 80
TAPES_SUGGESTED = 10
YOUTUBE_SEARCHES_AT_ONCE = 3
ABSTRACT_CHARS = 600
