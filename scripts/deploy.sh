#!/usr/bin/env bash
# Pull-based deploy for the home stack. Run every few minutes by the
# home-stack-deploy systemd timer (install with scripts/install-deploy-timer.sh).
#
# For each repo (the dashboard, and every app enabled in its Deploy tab),
# sitting side by side in one folder:
#   1. fetch its deploy branch; stop if nothing new
#   2. only continue if the new commit's CI workflow passed on GitHub; while it
#      runs, look again every 20 seconds, for up to 10 minutes
#   3. fast-forward, then restart that one service on the image CI built and
#      published for that commit (ghcr.io/<owner>/<repo>:<sha>); only a repo
#      with no such image is built here, as before
#   4. wait for its health check; if it fails, roll back to the previous
#      commit and rebuild that, and don't retry the bad commit
#
# Each step's outcome is recorded per repo as an explicit state (see record),
# which the Deploy tab shows as it is.
#
# It never touches a repo with local changes or a diverged branch. Its only
# inputs are public CI results and, from the Deploy tab (admins only), which
# apps are enabled ($STATE_DIR/apps/*.json) and "deploy now" requests
# ($STATE_DIR/requests/<name>; a systemd path unit starts a run when one
# appears; "sign-apks" there only asks for a run). Enabled apps are cloned, given a compose service and an nginx
# route (scripts/stack_render.py), and deployed like the rest.
#
# Logs go to stdout (journald under systemd) and, per repo, to
# $STATE_DIR/logs/<name>.log; phone apps' new versions are signed on the way
# (scripts/sign-apks.sh); the latest outcome per repo is written to
# $STATE_DIR/status.json.
#
# Env:
#   DEPLOY_STATE_DIR    state + status file   (default /var/lib/home-stack-deploy)
#   DEPLOY_HEALTH_WAIT  seconds to wait for a healthy container (default 180)
#   DEPLOY_REQUIRE_CI   set to 0 to skip the CI check (testing only)
#   DEPLOY_CI_LOOK      seconds between looks at a commit whose CI is running (default 20)
#   DEPLOY_GITHUB_TOKEN optional read-only token; raises GitHub's API limit from
#                       60 to 5,000 requests/hour (not needed for public repos
#                       at this polling rate). Without it, the token git already
#                       uses for github.com (if any) checks private repos' CI.

set -euo pipefail

STACK_DIR=$(cd "$(dirname "$0")/../.." && pwd)   # folder holding all the repos
COMPOSE_DIR="$STACK_DIR/dashboard"
STATE_DIR=${DEPLOY_STATE_DIR:-/var/lib/home-stack-deploy}
HEALTH_WAIT=${DEPLOY_HEALTH_WAIT:-180}
REQUIRE_CI=${DEPLOY_REQUIRE_CI:-1}
CI_LOOK=${DEPLOY_CI_LOOK:-20}
CI_PATIENCE=600

# repo folder : deploy branch : compose service : container name
REPOS=(
  "dashboard:master:dashboard:dashboard"
)

mkdir -p "$STATE_DIR"/{apps,requests,logs,generated/nginx}
LOG_DIR="$STATE_DIR/logs"
RENDER=(python3 "$COMPOSE_DIR/scripts/stack_render.py")
export DEPLOY_STATE_DIR="$STATE_DIR"
[[ -f $STATE_DIR/generated/compose.apps.yml ]] || "${RENDER[@]}" render >/dev/null

# One run at a time (a slow build can outlast the timer interval).
if command -v flock >/dev/null 2>&1; then
  exec 9>"$STATE_DIR/lock"
  if ! flock -n 9; then
    echo "another deploy is running; skipping this tick"
    exit 0
  fi
fi

log() { echo "$(date '+%F %T') [$1] ${*:2}"; }

# status.json from before the explicit states (see record) held a "result";
# give those entries their state once.
python3 - "$STATE_DIR/status.json" <<'EOF' 2>/dev/null || true
import json, sys
from datetime import datetime
path = sys.argv[1]
data = json.load(open(path))
changed = False
for name, entry in data.items():
    if name != "_heads" and isinstance(entry, dict) and "result" in entry and "state" not in entry:
        result = entry.pop("result")
        entry["state"] = "live" if result == "deployed" else result
        entry["at"] = datetime.strptime(entry["at"], "%Y-%m-%dT%H:%M:%S%z").isoformat()
        changed = True
if changed:
    json.dump(data, open(path, "w"), indent=2)
EOF

compose() { (cd "$COMPOSE_DIR" && docker compose "$@"); }

# owner/name from the origin URL (https or ssh form).
github_slug() {
  git -C "$1" remote get-url origin | sed -E 's#(\.git)?$##; s#^.*github\.com[:/]##'
}

# The token git has saved for github.com, which already clones and fetches
# private repos; empty when there's none.
git_token() {
  printf 'protocol=https\nhost=github.com\n\n' \
    | GIT_TERMINAL_PROMPT=0 git -c credential.interactive=never credential fill 2>/dev/null \
    | sed -n 's/^password=//p'
}

# Prints the CI workflow's result for a commit: passed | failed | running | none,
# or unknown when GitHub can't be asked
ci_result() {
  local slug=$1 sha=$2 json code header="" token=${DEPLOY_GITHUB_TOKEN:-}
  [[ -z $token ]] && token=$(git_token || true)
  [[ -n $token ]] && header="Authorization: Bearer $token"
  # The header comes in on stdin, so the token never shows up in ps.
  json=$(curl -sS --max-time 20 -w '\n%{http_code}' -H @- <<<"$header" \
    "https://api.github.com/repos/$slug/actions/workflows/ci.yml/runs?head_sha=$sha&per_page=5" \
    2>/dev/null) || { echo unknown; return; }   # API unreachable: try next tick
  code=${json##*$'\n'}
  json=${json%$'\n'*}
  case $code in
    200) ;;
    404) echo none; return ;;      # no ci.yml workflow in this repo
    *)   echo unknown; return ;;   # rate limited (403/429) or a GitHub hiccup
  esac
  # The same rule the Deploy tab uses.
  python3 -I "$COMPOSE_DIR/scripts/ci.py" <<<"$json" || echo unknown
}

# Wait for the container's healthcheck. Containers without one count as
# healthy once running; apps from the Deploy tab must also answer their
# manifest's health path over HTTP (probed from the nginx container, so it
# works whatever the app is written in).
wait_healthy() {
  local container=$1 waited=0 health probe=""
  if is_app "$container"; then
    probe=$("${RENDER[@]}" health "$container" 2>/dev/null) || probe=""
  fi
  while (( waited < HEALTH_WAIT )); do
    health=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' \
      "$container" 2>/dev/null || echo missing)
    case $health in
      healthy|running)
        [[ -z $probe ]] && return 0
        docker exec home-nginx wget -q -O /dev/null -T 5 "http://$container:${probe% *}${probe#* }" 2>/dev/null \
          && return 0 ;;
      unhealthy|exited|dead) return 1 ;;
    esac
    sleep 5
    waited=$((waited + 5))
  done
  return 1
}

# Reload nginx's config, once it's up. Recreating the services it depends on
# can restart it; a reload sent mid-restart fails, and a fresh start has
# already read the new config. If it's down, start it.
reload_nginx() {
  local waited=0
  until [[ $(docker inspect -f '{{.State.Running}}' home-nginx 2>/dev/null) == true ]]; do
    if (( waited >= 30 )); then
      log nginx "not running; starting it"
      compose up -d nginx >/dev/null 2>&1 || return 1
      sleep 3
      break
    fi
    sleep 2
    waited=$((waited + 2))
  done
  docker exec home-nginx nginx -t >/dev/null 2>&1 || { log nginx "config doesn't pass nginx -t"; return 1; }
  docker exec home-nginx nginx -s reload >/dev/null 2>&1 || sleep 3   # just started: nothing to reload
  [[ $(docker inspect -f '{{.State.Running}}' home-nginx 2>/dev/null) == true ]]
}

# Regenerate the apps' compose services and nginx routes from their checked-out
# homestack.toml, and reload nginx if the routes changed.
render_apps() {
  [[ $("${RENDER[@]}" render) == changed ]] || return 0
  if reload_nginx; then
    log nginx "routes updated for the Deploy tab's apps"
  else
    log nginx "the generated routes don't pass nginx -t; keeping the old ones"
  fi
}

# The image CI built and published for the commit checked out in a repo,
# pulled and tagged as the service's local image (<service>:dev, as the
# compose files name them), so compose runs it without building. Returns 1
# when there's none (a repo without CI's image step, or one not published).
# The tag is the commit, and only commits whose CI passed get this far.
pull_image() {  # repo-folder service [suffix: "-mcp" for the dashboard's mcp]
  local dir=$1 service=$2 suffix=${3:-} sha slug ref
  sha=$(git -C "$dir" rev-parse HEAD)
  slug=$(github_slug "$dir" | tr '[:upper:]' '[:lower:]')
  ref="ghcr.io/$slug$suffix:$sha"
  docker pull -q "$ref" >/dev/null 2>&1 || return 1
  docker tag "$ref" "$service:dev"
  # Keep this and the one before (for a rollback); older pulls go, and so do images
  # nothing names any more (a local build replaced, a :dev tag moved on).
  docker images --format '{{.Repository}}:{{.Tag}}' "ghcr.io/$slug$suffix" | tail -n +3 \
    | xargs -r docker rmi >/dev/null 2>&1 || true
  docker image prune -f >/dev/null 2>&1 || true
}

# The service's image for what's checked out: CI's if it published one,
# else built here (the old way, which the Pi can barely afford).
get_image() {  # name repo-folder service [suffix]
  local name=$1 dir=$2 service=$3 suffix=${4:-}
  if pull_image "$dir" "$service" "$suffix"; then
    log "$name" "running the image CI built for $(git -C "$dir" rev-parse --short HEAD)"
  else
    log "$name" "no image from CI for this commit; building it here"
    compose build "$service"
  fi
}

restart_service() {
  local name=$1 service=$2
  # An app's manifest (port, env, tile) may have changed in the commit just checked out.
  if is_app "$name"; then render_apps; fi
  get_image "$name" "$STACK_DIR/$name" "$service" && compose up -d --no-build "$service" || return 1
  if [[ $name == dashboard ]]; then
    # The dashboard repo also carries docker-compose.yml and the nginx config:
    # apply compose changes to the other services and reload nginx. mcp is
    # left out here and handled by restart_mcp.
    # Apps from the Deploy tab deploy on their own, after their own CI.
    local others
    others=$(compose config --services | grep -vxF -f <(printf '%s\n' mcp ${APP_NAMES[@]+"${APP_NAMES[@]}"}) | tr '\n' ' ')
    # shellcheck disable=SC2086
    compose up -d $others && reload_nginx || return 1
    restart_mcp
  fi
}

# The MCP server lives in the dashboard repo but is its own container. Best
# effort: a broken mcp build is logged and recorded, never a reason to roll
# the dashboard back (nginx resolves mcp per request, so nothing else needs it).
# "Deploy now" on the dashboard's row in the Deploy tab retries it too.
restart_mcp() {
  local sha
  sha=$(git -C "$STACK_DIR/dashboard" rev-parse HEAD)
  record mcp "$sha" deploying
  if get_image mcp "$STACK_DIR/dashboard" mcp -mcp && compose up -d --no-build mcp && wait_healthy mcp; then
    record mcp "$sha" live
  else
    log mcp "${sha:0:7}: mcp didn't build or start healthy; the rest of the stack is unaffected"
    record mcp "$sha" failed
  fi
}

# Each repo's place in the deploy, in status.json as {state, sha, at}: sha is
# the commit the state is about. The Deploy tab shows these as they are.
#   waiting-for-ci   the newest commit's CI is still running
#   no-ci            the newest commit has no CI run, so it won't deploy
#   ci-failed        the newest commit failed CI, so it won't deploy
#   deploying        starting the newest commit
#   live             running the newest commit
#   failed           a first deploy that didn't start healthy
#   rolled-back      sha didn't start healthy; the commit before it runs again
#   rollback-failed  and the commit before it didn't start either
# A commit that ended ci-failed, failed, rolled-back or rollback-failed isn't
# tried again (its <name>.bad file) until a newer one lands or "Deploy now" asks.
record() {  # name sha state
  python3 - "$STATE_DIR/status.json" "$1" "$2" "$3" <<'EOF'
import json, sys
from datetime import datetime, timezone
path, name, sha, state = sys.argv[1:]
try:
    data = json.load(open(path))
except (OSError, ValueError):
    data = {}
data[name] = {"state": state, "sha": sha, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
json.dump(data, open(path, "w"), indent=2)
EOF
}

# "<state> <seconds since>" of a repo's last record, or nothing.
recorded() {  # name
  python3 - "$STATE_DIR/status.json" "$1" <<'EOF' 2>/dev/null || true
import json, sys
from datetime import datetime, timezone
entry = json.load(open(sys.argv[1])).get(sys.argv[2]) or {}
if entry.get("state"):
    print(entry["state"], int((datetime.now(timezone.utc) - datetime.fromisoformat(entry["at"])).total_seconds()))
EOF
}

is_app() {
  local n
  for n in ${APP_NAMES[@]+"${APP_NAMES[@]}"}; do [[ $n == "$1" ]] && return 0; done
  return 1
}

# Whether a container runs the image CI built for the commit checked out. A
# repo reset by hand to match GitHub looks up to date while the container
# still runs what it ran before; comparing image ids catches that, and two
# commits with the same contents (a reworded history) share one image. Without
# a CI image for the commit there's nothing to compare, so it counts as a match.
runs_checked_out() {  # repo-folder container [suffix]
  local dir=$1 container=$2 suffix=${3:-} ref want
  ref="ghcr.io/$(github_slug "$dir" | tr '[:upper:]' '[:lower:]')$suffix:$(git -C "$dir" rev-parse HEAD)"
  want=$(docker image inspect -f '{{.Id}}' "$ref" 2>/dev/null) \
    || { docker pull -q "$ref" >/dev/null 2>&1 && want=$(docker image inspect -f '{{.Id}}' "$ref" 2>/dev/null); } \
    || return 0
  [[ $(docker inspect -f '{{.Image}}' "$container" 2>/dev/null) == "$want" ]]
}

# A rollback that didn't come up healthy is tried again, at most every 30
# minutes, until the commit before the bad one runs.
ROLLBACK_RETRY=1800

deploy_repo() {
  local name=$1 branch=$2 service=$3 container=$4 force=${5:-0}
  local dir="$STACK_DIR/$name" current target ci last age
  local bad_file="$STATE_DIR/$name.bad"

  local first=0
  [[ -d $dir/.git ]] || { log "$name" "no repo at $dir; skipping"; return; }
  git -C "$dir" fetch -q origin "$branch" || { log "$name" "fetch failed"; return; }
  current=$(git -C "$dir" rev-parse HEAD)
  target=$(git -C "$dir" rev-parse "origin/$branch")
  if [[ $current == "$target" ]]; then
    # Up to date, unless it was just cloned and has never run, the Deploy tab
    # asked for a fresh build, or the container runs another commit's image.
    if docker inspect "$container" >/dev/null 2>&1; then
      if (( ! force )) && ! runs_checked_out "$dir" "$container"; then
        log "$name" "the container isn't running ${target:0:7}'s image; redeploying it"
        force=1
      fi
      (( force )) || return 0
      rm -f "$bad_file"
    fi
    first=1
  fi

  if [[ -f $bad_file && $(cat "$bad_file") == "$target" ]] && (( ! force )); then
    read -r last age <<<"$(recorded "$name")"
    if [[ $last == rollback-failed ]]; then
      (( ${age:-0} >= ROLLBACK_RETRY )) || return
      log "$name" "trying the rollback to ${current:0:7} again"
      if restart_service "$name" "$service" && wait_healthy "$container"; then
        log "$name" "${current:0:7} is running again"
        record "$name" "$target" rolled-back
      else
        record "$name" "$target" rollback-failed
      fi
    fi
    return   # wait for a newer commit
  fi
  (( force )) && rm -f "$bad_file"
  if [[ $(git -C "$dir" rev-parse --abbrev-ref HEAD) != "$branch" ]]; then
    log "$name" "not on $branch; skipping"; return
  fi
  if [[ -n $(git -C "$dir" status --porcelain --untracked-files=no) ]]; then
    log "$name" "has local changes; skipping"; return
  fi
  if ! git -C "$dir" merge-base --is-ancestor "$current" "$target"; then
    log "$name" "local branch has diverged from origin; skipping"; return
  fi

  if [[ $REQUIRE_CI == 1 ]]; then
    ci=$(ci_result "$(github_slug "$dir")" "$target")
    case $ci in
      passed) ;;
      running) log "$name" "${target:0:7}: CI still running; will check again"
               record "$name" "$target" waiting-for-ci; return ;;
      none)    log "$name" "${target:0:7}: no CI run for this commit; not deploying"
               record "$name" "$target" no-ci; return ;;
      unknown) log "$name" "${target:0:7}: couldn't ask GitHub about CI; will check again"; return ;;
      *)       log "$name" "${target:0:7}: CI failed; not deploying"
               echo "$target" >"$bad_file"; record "$name" "$target" ci-failed; return ;;
    esac
  fi

  record "$name" "$target" deploying
  if (( first )); then
    log "$name" "building and starting ${target:0:7}"
  else
    log "$name" "deploying ${current:0:7} -> ${target:0:7}"
    # Checked explicitly: set -e is off inside a function called with ||.
    git -C "$dir" merge -q --ff-only "$target" || { log "$name" "fast-forward failed"; record "$name" "$target" failed; return; }
  fi
  if restart_service "$name" "$service" && wait_healthy "$container"; then
    log "$name" "${target:0:7} is live"
    rm -f "$bad_file"
    record "$name" "$target" live
    return
  fi
  echo "$target" >"$bad_file"
  if (( first )); then
    log "$name" "${target:0:7} didn't start healthy; fix and push again"
    record "$name" "$target" failed
    return
  fi

  log "$name" "${target:0:7} failed to start healthy; rolling back to ${current:0:7}"
  git -C "$dir" reset -q --hard "$current"
  if restart_service "$name" "$service" && wait_healthy "$container"; then
    record "$name" "$target" rolled-back
  else
    log "$name" "rollback to ${current:0:7} is not healthy either; will try it again in 30 minutes"
    record "$name" "$target" rollback-failed
  fi
}

# "Deploy now" from the Deploy tab: one file per repo name.
declare -A FORCE=()
for req in "$STATE_DIR"/requests/*; do
  [[ -e $req ]] || continue
  FORCE[$(basename "$req")]=1
  rm -f "$req"
done

# Apps enabled in the Deploy tab: clone any that are new, then generate their
# compose services and nginx routes before anything is restarted.
APPS=()
APP_NAMES=()
while IFS= read -r line; do
  [[ -n $line ]] && APPS+=("$line")
done < <("${RENDER[@]}" apps 2>/dev/null)
for entry in ${APPS[@]+"${APPS[@]}"}; do
  IFS=: read -r name branch service container slug <<<"$entry"
  APP_NAMES+=("$name")
  if [[ ! -d $STACK_DIR/$name/.git ]]; then
    log "$name" "new app: cloning $slug" | tee -a "$LOG_DIR/$name.log"
    git clone -q --branch "$branch" "https://github.com/$slug.git" "$STACK_DIR/$name" 2>&1 | tee -a "$LOG_DIR/$name.log" \
      || log "$name" "clone failed; will try again next run" | tee -a "$LOG_DIR/$name.log"
  fi
done

# Apps switched off in the Deploy tab: stop and remove their containers (their
# folders and data stay on disk).
touch "$STATE_DIR/generated/running-apps"
while IFS= read -r gone; do
  [[ -n $gone ]] || continue
  log "$gone" "removed in the Deploy tab: stopping it" | tee -a "$LOG_DIR/$gone.log"
  docker rm -f "$gone" >/dev/null 2>&1 || true
done < <(grep -vxF -f <(printf '%s\n' "" ${APP_NAMES[@]+"${APP_NAMES[@]}"}) "$STATE_DIR/generated/running-apps" || true)
printf '%s\n' ${APP_NAMES[@]+"${APP_NAMES[@]}"} >"$STATE_DIR/generated/running-apps"

render_apps

for entry in "${REPOS[@]}" ${APPS[@]+"${APPS[@]}"}; do
  IFS=: read -r name branch service container _ <<<"$entry"
  {
    deploy_repo "$name" "$branch" "$service" "$container" "${FORCE[$name]:-0}" || log "$name" "deploy step errored"
  } 2>&1 | tee -a "$LOG_DIR/$name.log"
  # Keep each log to its last 3,000 lines.
  if [[ -f $LOG_DIR/$name.log ]] && (( $(wc -l <"$LOG_DIR/$name.log") > 3000 )); then
    tail -n 2000 "$LOG_DIR/$name.log" >"$LOG_DIR/$name.log.tmp" && mv "$LOG_DIR/$name.log.tmp" "$LOG_DIR/$name.log"
  fi
done

# The MCP server, when "Deploy now" asked for the dashboard or its container runs
# another commit's image (a dashboard deploy above restarts it as well).
if [[ -n ${FORCE[mcp]:-} ]] || { docker inspect mcp >/dev/null 2>&1 && ! runs_checked_out "$STACK_DIR/dashboard" mcp -mcp; }; then
  {
    log mcp "starting it on $(git -C "$STACK_DIR/dashboard" rev-parse --short HEAD)"
    restart_mcp || log mcp "deploy step errored"
  } 2>&1 | tee -a "$LOG_DIR/dashboard.log"
fi

"$COMPOSE_DIR/scripts/sign-apks.sh" || log phone-apps "couldn't sign a new version; will try again next run"

# Whatever happened above, nginx is the front door to everything: never
# leave it stopped.
if [[ $(docker inspect -f '{{.State.Running}}' home-nginx 2>/dev/null) != true ]]; then
  log nginx "found stopped at the end of the run; starting it"
  compose up -d nginx >/dev/null 2>&1 || log nginx "couldn't start it; needs a look"
fi

# What each repo has checked out right now, for the Deploy tab's "Running"
# column (true even for repos no deploy has touched yet).
heads=()
for entry in "${REPOS[@]}" ${APPS[@]+"${APPS[@]}"}; do
  IFS=: read -r name _ <<<"$entry"
  sha=$(git -C "$STACK_DIR/$name" rev-parse HEAD 2>/dev/null) && heads+=("$name=$sha")
done
python3 - "$STATE_DIR/status.json" ${heads[@]+"${heads[@]}"} <<'EOF'
import json, sys
path, pairs = sys.argv[1], sys.argv[2:]
try:
    data = json.load(open(path))
except (OSError, ValueError):
    data = {}
data["_heads"] = dict(p.split("=", 1) for p in pairs)
json.dump(data, open(path, "w"), indent=2)
EOF

# A commit whose CI was still running is looked at again soon, not at the timer's next tick.
# The whole script starts over, so "Deploy now" for another app is seen in the meantime.
export DEPLOY_SINCE=${DEPLOY_SINCE:-$(date +%s)}
for entry in "${REPOS[@]}" ${APPS[@]+"${APPS[@]}"}; do
  read -r state age <<<"$(recorded "${entry%%:*}")"
  if [[ $state == waiting-for-ci ]] && (( age <= SECONDS + 1 && $(date +%s) - DEPLOY_SINCE < CI_PATIENCE )); then
    sleep "$CI_LOOK"
    exec "$0"
  fi
done
