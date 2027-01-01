"""The contract between an app repo and the home stack.

Any repo can join the stack, in any language or framework, if it has:

  Dockerfile         at the root; the image serves HTTP on `port`
  homestack.toml     this manifest
  .github/workflows/ci.yml
                     the Pi deploys a commit only after this workflow passes

A phone app (kind = "android") needs no Dockerfile: its CI publishes a signed
APK as a GitHub release, and the dashboard offers it under Services (see
src/routes/phone_apps.rs).

homestack.toml (everything but `title` is optional):

    title = "Situation"              # the Services tile and the Deploy tab
    kind = "web"                     # or "android": a phone app, installed from Services
    package = "com.scanner.app"      # android only: the app's package name
    description = "World news on a map"
    icon = "icon.svg"                # an SVG in the repo, drawn in one colour like
                                     # the other tiles (stroke or fill="currentColor")
    accent = "#ffb020"               # the icon's colour on its tile; must read on the dark tile
    port = 8000                      # the port the container listens on
    health = "/healthz"              # a path that answers 2xx when the app is up
    data = "/app/instance"           # a folder kept across deploys
                                     # (on the Pi: <stack>/<name>/instance)
    folders = ["books"]              # the device's shared folders it uses, each at /data/<folder>;
                                     # it runs only where they are (FOLDER_BOOKS in the device's .env)
    files = ["books"]                # of those, the ones nginx hands out on links the app signs:
                                     # /<path>/files/<folder>/<file>?v=…&s=…, straight from disk
    path = "music"                   # its address, when it isn't the repo's name
    memory = 768                     # MB the container may use, when it needs a ceiling

    [env]                            # extra environment; "${VAR}" reads the Pi's .env
    FETCH_EVERY_MINUTES = "15"

The app is served at /<path>/ (its repo's name unless it sets one) behind the dashboard's
sign-in. Every request carries X-Forwarded-User (who) and X-Forwarded-Prefix
(/<path>), and the container gets APPLICATION_ROOT=/<path> and
AUTH_PROXY_HEADER=X-Forwarded-User. Private settings go in a .env beside the clone on the Pi.

Standard library only: the Pi's deploy script uses this. The Deploy tab goes by the
same rules (src/manifest.rs); tests/manifests.json holds both to them.
"""
import re
import tomllib

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
# Routes the stack already uses, and containers it already runs.
RESERVED = {"dashboard", "mcp", "nginx", "home-nginx",
            "api", "auth", "login", "logout", "oauth", "static", "assets", "admin", "settings",
            "monitor", "users", "me", "backups", "deploy", "healthz", "ping", "authorize", "token",
            "register", "revoke"}
KINDS = ("web", "android")
_PACKAGE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z][a-zA-Z0-9_]*)+$")
ICON_MAX_BYTES = 64 * 1024
TILE_BG = "#141d28"                  # the dashboard's --color-bg-inset, behind every tile icon
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_FOLDER = re.compile(r"^[a-z]+$")
_ENV_KEY = re.compile(r"^[A-Z_][A-Z0-9_]*$")


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio of two #rrggbb colours."""
    def lum(h: str) -> float:
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class ManifestError(ValueError):
    """A manifest that can't be used; the message says what to fix."""


def name_problem(name: str) -> str | None:
    if not NAME_RE.match(name):
        return "The repo name must be lowercase letters, digits and dashes, starting with a letter."
    if name in RESERVED:
        return f"/{name}/ is already used by the stack; rename the repo."
    return None


def parse(text: str) -> dict:
    """homestack.toml → a complete manifest with defaults, or ManifestError."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ManifestError(f"homestack.toml isn't valid TOML: {e}") from None
    title = str(raw.get("title") or "").strip()
    if not title:
        raise ManifestError("homestack.toml needs a title.")
    kind = str(raw.get("kind", "web")).strip().lower()
    if kind not in KINDS:
        raise ManifestError('kind must be "web" (the default) or "android".')
    package = str(raw.get("package", "")).strip()
    if kind == "android" and not _PACKAGE.match(package):
        raise ManifestError('A phone app needs its package name, like package = "com.scanner.app".')
    port = raw.get("port", 8000)
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ManifestError("port must be a number between 1 and 65535.")
    health = str(raw.get("health", "/healthz"))
    if not health.startswith("/"):
        raise ManifestError("health must be a path starting with /.")
    data = raw.get("data")
    if data is not None and not (isinstance(data, str) and data.startswith("/")):
        raise ManifestError("data must be an absolute path inside the container, like /app/instance.")
    folders = raw.get("folders", [])
    if not isinstance(folders, list) or not all(isinstance(f, str) and _FOLDER.match(f) for f in folders):
        raise ManifestError('folders must be a list of names, like ["books"].')
    files = raw.get("files", [])
    if not isinstance(files, list) or not all(isinstance(f, str) and f in folders for f in files):
        raise ManifestError('files must be a list of the folders it uses, like ["books"].')
    path = raw.get("path", "")
    if not isinstance(path, str) or (path and name_problem(path)):
        raise ManifestError("path must be lowercase letters, digits and dashes, and not one the stack uses.")
    icon = str(raw.get("icon", "")).strip()
    if icon and not (icon.endswith(".svg") and not icon.startswith("/") and ".." not in icon.split("/")):
        raise ManifestError("icon must be the path of an .svg file in the repo, like icon.svg.")
    accent = str(raw.get("accent", "")).strip().lower()
    if accent and not _HEX.match(accent):
        raise ManifestError('accent must be a colour like "#ffb020".')
    if accent and contrast(accent, TILE_BG) < 3:
        raise ManifestError(f"accent {accent} is too dark to see on the tile; pick a lighter colour.")
    memory = raw.get("memory")
    if memory is not None and not (isinstance(memory, int) and not isinstance(memory, bool) and 64 <= memory <= 65536):
        raise ManifestError("memory must be a number of MB between 64 and 65536, like 768.")
    env = raw.get("env", {})
    if not isinstance(env, dict) or not all(_ENV_KEY.match(k) for k in env):
        raise ManifestError("env keys must be UPPER_CASE names.")
    return {
        "title": title,
        "kind": kind,
        "package": package if kind == "android" else "",
        "description": str(raw.get("description", "")).strip(),
        "icon": icon,
        "accent": accent,
        "port": port,
        "health": health,
        "data": data,
        "folders": folders,
        "files": files,
        "path": path,
        "memory": memory,
        "env": {k: str(v) for k, v in env.items()},
    }
