#!/usr/bin/env bash
# build.sh msrv-guard: green on a lockfile the toolchain can build; the mutant
# (one package bumped past it) must go red and name the package.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
meta() { printf '{"packages":[{"name":"serde","version":"1.0.0","rust_version":null},{"name":"cargo-platform","version":"0.3.x","rust_version":"%s"}]}' "$1"; }
for ok in 1.91 1.96 1.96.1; do
  meta "$ok" | ./build.sh msrv-guard 1.96.1 || { echo "FAIL: $ok rejected on 1.96.1"; exit 1; }
done
for mutant in 1.96.2 1.97 1.100; do
  if out="$(meta "$mutant" | ./build.sh msrv-guard 1.96.1 2>&1)"; then echo "FAIL: mutant $mutant passed"; exit 1; fi
  grep -q "cargo-platform@0.3.x requires rustc $mutant" <<<"$out" || { echo "FAIL: package not named: $out"; exit 1; }
done
echo "msrv-guard: ok"
