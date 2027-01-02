#!/bin/bash
# CI guard: skill index lists every rules file, every rule has a Why, JSON valid, agents pinned, hook tests pass.
cd "$(dirname "$0")/.."; M=.; A=../../agents; S=$M/skills/c3-infra; fail=0
bad(){ echo "GUARD FAIL: $*"; fail=$((fail+1)); }
[ "$(wc -l < $S/SKILL.md)" -le 150 ] || bad "SKILL.md over 150 lines"
for f in $S/rules/*.md; do b=$(basename $f); grep -q "rules/$b" $S/SKILL.md || bad "$b not in SKILL.md index"; done
for b in $(grep -o 'rules/[a-z-]*\.md' $S/SKILL.md | sort -u); do [ -f $S/$b ] || bad "index lists missing $b"; done
for f in $S/rules/*.md; do grep -E '^- ' $f | grep -vq 'Why:' && bad "$(basename $f): rule without Why"; grep -E '^- ' $f | grep -v 'Guard:' | grep -q . && bad "$(basename $f): rule without Guard"; done
grep -E '^[0-9]+\. ' $S/SKILL.md | grep -v 'Why:' | grep -q . && bad "SKILL.md hard rule without Why"
for j in ../.claude-plugin/marketplace.json $M/.claude-plugin/plugin.json $M/hooks/hooks.json $M/profiles.json $M/parity.json; do node -e 'JSON.parse(require("fs").readFileSync(process.argv[1]))' $j 2>/dev/null || bad "invalid JSON $j"; done
for a in $(ls $A/*.md | grep -v README); do grep -q '^model: sonnet' $a && grep -q '^tools:' $a || bad "$a: needs model: sonnet and tools:"; done
# #2110: every agent (lean ones included) may list exactly one MCP server, the fleet router; nothing else. tools-first: the
# router under its repo .mcp.json name and under this plugin's namespaced name (the plugin ships it in plugin.json mcpServers).
for a in $(ls $A/*.md | grep -v README); do x=$(grep '^tools:' $a | grep -o 'mcp__[A-Za-z0-9_-]*' | grep -vx -e 'mcp__cloudy-all-mcp' -e 'mcp__plugin_c3-infra_cloudy-all-mcp'); [ -z "$x" ] || bad "$(basename $a) lists a non-router MCP tool: $x"; done
for a in build general-purpose explore review; do grep -q 'search_tools' $A/$a.md || bad "lean agent $a lacks the router search line"; done
for h in $(grep -o 'hooks/[a-z/-]*\.sh' $M/hooks/hooks.json | sort -u); do [ -x $M/$h ] || bad "hook $h missing or not executable"; done
bash $M/hooks/tests/run.sh || bad "hook tests"
bash $M/hooks/principles/test-hooks.sh >/dev/null || bad "principles engine tests (run hooks/principles/test-hooks.sh)"
python3 tests/profiles.py || bad "profile, manifest, parity and catalog tests"
[ $fail = 0 ] && echo "guard OK"; [ $fail = 0 ]
