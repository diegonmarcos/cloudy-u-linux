#!/usr/bin/env bash
# #2362: each mutant removes one auth rule from src/lib.rs. It must compile, and
# the test suite must then fail. Run from the engine directory (CI).
set -euo pipefail
cd "$(dirname "$0")/.."
orig="$(mktemp)"
cp src/lib.rs "$orig"
trap 'cp "$orig" src/lib.rs; rm -f "$orig"' EXIT

mutant() { # name, exact source text, replacement
  cp "$orig" src/lib.rs
  python3 -I - "$2" "$3" <<'PY'
import sys
s = open("src/lib.rs").read()
if s.count(sys.argv[1]) != 1:
    sys.exit("mutant source text not found exactly once: " + sys.argv[1])
open("src/lib.rs", "w").write(s.replace(sys.argv[1], sys.argv[2]))
PY
  cargo test --quiet --no-run >/dev/null 2>&1 || { echo "BROKEN mutant (does not compile): $1"; exit 1; }
  if timeout 300 cargo test --quiet >/dev/null 2>&1; then
    echo "SURVIVED: $1"; exit 1
  fi
  echo "killed: $1"
}

refuse='let token = token.ok_or_else(|| {
        format!("no auth for {addr}: set MYK_ENGINE_TOKEN or MYK_ENGINE_TOKEN_FILE")
    })?;'
mutant "starts without a token" "$refuse" \
  'let token = token.unwrap_or(Token(String::new()));'
mutant "non-loopback bind without auth" "$refuse" \
  'let token = match token { Some(t) => t, None if !addr.starts_with("127.") => Token(String::new()), None => return Err("no auth".into()) };'
mutant "blank token accepted" '.filter(|t| !t.is_empty())' ''
mutant "wrong token accepted" 'if token.matches(&t) => return true' 'if token.matches(&t) || !t.is_empty() => return true'
mutant "right token rejected" 'if token.matches(&t) => return true' 'if token.matches(&t) && t.is_empty() => return true'
mutant "auth not checked before spawn" '!authenticate(&mut ws, token)' '{ let _ = token; false }'
mutant "no error frame on rejection" '    reject(ws);
    false' '    let _ = reject;
    false'
