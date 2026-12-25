#!/usr/bin/env bash
# #2332 mirror_sync of the AGI catalog: run check-mirrors.sh on every repo of mirror-repos.txt and write
# {checked, in_sync, total, drifted[], checked_at} to <out>. A repo that cannot be cloned or is not checked out
# is counted in total but not in checked, so the UI never claims it is in sync.
#   mirror-sync.sh <out.json>            shallow-clone each repo from GitHub (CI)
#   mirror-sync.sh <out.json> <base>     use the clones under <base> (local)
set -u
SOT="$(cd "$(dirname "$0")" && pwd)"
OUT="$1"; BASE="${2:-}"
OWNER="${MIRROR_OWNER:-diegonmarcos}"
TMP=""
[ -n "$BASE" ] || { TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT; }

fetch() { # <github name> <dir>
  GIT_TERMINAL_PROMPT=0 git clone -q --depth 1 --filter=blob:none --sparse "https://github.com/$OWNER/$1.git" "$2" 2>/dev/null || return 1
  git -C "$2" sparse-checkout set .claude _dotfiles/apps 2>/dev/null
}

total=0; checked=0; ok=0; drifted=()
while read -r name alias _; do
  total=$((total + 1))
  dir="${alias:-${name##*/}}"
  if [ -n "$BASE" ]; then
    d="$BASE/$dir"; [ -e "$d/.git" ] || continue
  else
    d="$TMP/$dir"; fetch "${name##*/}" "$d" || continue
  fi
  checked=$((checked + 1))
  if FLEET_REPO="${FLEET_REPO:-/nonexistent}" bash "$SOT/check-mirrors.sh" "$d" >/dev/null 2>&1; then ok=$((ok + 1)); else drifted+=("${name##*/}"); fi
  [ -n "$TMP" ] && rm -rf "$d"
done < <(grep -vE '^\s*(#|$)' "$SOT/mirror-repos.txt")

printf '%s\n' "${drifted[@]-}" | jq -R . | jq -s --argjson c "$checked" --argjson i "$ok" --argjson t "$total" --arg at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  '{checked: $c, in_sync: $i, total: $t, drifted: map(select(length > 0)), checked_at: $at}' > "$OUT"
cat "$OUT"
[ "$checked" -gt 0 ]
