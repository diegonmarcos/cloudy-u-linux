#!/usr/bin/env python3
"""#2332 tests of the plugin profiles, the manifest, the parity list and the catalog generator. Every check carries a mutant
that must make it fail.  python3 tests/profiles.py"""
import json, os, re, shutil, subprocess, sys, tempfile

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOT = os.path.dirname(os.path.dirname(PLUGIN))


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def commands(root):
    """(event, matcher, key) of every hook the plugin and the mirrors wire."""
    for path in ("cloud-marketplace/c3-infra/hooks/hooks.json", "settings.project.json"):
        for event, groups in load(os.path.join(root, path))["hooks"].items():
            for g in groups:
                for h in g["hooks"]:
                    c = h["command"]
                    if "jev-gate" in c:
                        yield event, g.get("matcher", ""), "exec jev-gate claude"
                        continue
                    name, args = re.search(r"([\w-]+\.sh)\b(.*)$", re.sub(r".*/", "", c)).groups()
                    yield event, g.get("matcher", ""), name + (args if name == "hook-engine.sh" else "")


def check_manifest(root):
    plugin = os.path.join(root, "cloud-marketplace/c3-infra")
    m = load(os.path.join(plugin, "profiles.json"))
    errors = []
    ids = [i["id"] for i in m["items"]]
    errors += ["duplicate item %s" % i for i in set(ids) if ids.count(i) > 1]
    profiles = {p["id"] for p in m["profiles"]}
    cats = {c["id"] for c in m["categories"]}
    for i in m["items"]:
        if not os.path.isfile(os.path.join(plugin, i["path"])):
            errors.append("item %s: %s is missing" % (i["id"], i["path"]))
        if i["profile"] not in profiles:
            errors.append("item %s: unknown profile %s" % (i["id"], i["profile"]))
        if i["kind"] == "hook" and i.get("category") not in cats:
            errors.append("hook %s has no category" % i["id"])
    listed = {os.path.realpath(os.path.join(plugin, i["path"])) for i in m["items"]}
    for profile in ("shared", "orchestration", "agent"):
        base = os.path.join(plugin, "profiles", profile)
        for d, _, files in os.walk(base):
            sub = os.path.relpath(d, base)
            for f in files:
                p = os.path.join(d, f)
                wanted = (sub == "rules" and f.endswith(".md")) or (sub.startswith("skills") and f == "SKILL.md") \
                    or (sub == "agents" and f.endswith(".md") and f != "README.md") or (sub == "hooks" and f.endswith(".sh") and not f.startswith("_"))
                if wanted and os.path.realpath(p) not in listed:
                    errors.append("%s is in no manifest entry" % os.path.relpath(p, plugin))
    hooks = {i["script"]: i for i in m["items"] if i["kind"] == "hook"}
    wired = {}
    for event, _, key in commands(root):
        wired.setdefault(key, set()).add(event)
    for key, events in wired.items():
        if key not in hooks:
            errors.append("wired hook %s is not in the manifest" % key)
        elif not events <= set(hooks[key]["events"]):
            errors.append("hook %s: wired on %s, declared %s" % (key, sorted(events), hooks[key]["events"]))
    return errors


def tree(p):
    """{relative name: bytes} of a file or a directory"""
    if os.path.isfile(p):
        with open(p, "rb") as f:
            return {"": f.read()}
    return {os.path.relpath(os.path.join(d, n), p): tree(os.path.join(d, n))[""] for d, _, files in os.walk(p) for n in files}


def check_links(root):
    plugin = os.path.join(root, "cloud-marketplace/c3-infra")
    # the generated child mirror (no engine/, deploy-all.sh never copies it) holds every link as a real file: there each
    # view must be byte for byte the profile file it stands for
    mirror = not os.path.isdir(os.path.join(root, "engine"))
    errors = []
    for view in ("hooks", "skills/c3-infra/rules"):
        for f in sorted(os.listdir(os.path.join(plugin, view))):
            p = os.path.join(plugin, view, f)
            if f in ("hooks.json", "tests"):
                continue
            if mirror:
                sources = [s for s in (os.path.join(plugin, "profiles", n, os.path.basename(view), f)
                                       for n in ("shared", "orchestration", "agent")) if os.path.exists(s)]
                if len(sources) != 1 or tree(sources[0]) != tree(p):
                    errors.append("%s/%s is not the file of profiles/" % (view, f))
                continue
            if not os.path.islink(p) or "/profiles/" not in os.path.realpath(p) or not os.path.exists(p):
                errors.append("%s/%s is not a link into profiles/" % (view, f))
    return errors


def check_parity(root):
    plugin = os.path.join(root, "cloud-marketplace/c3-infra")
    ids = {i["id"] for i in load(os.path.join(plugin, "profiles.json"))["items"]}
    rules = {r["id"] for r in load(os.path.join(plugin, "profiles/shared/hooks/principles/hooks-rules.json"))["rules"]}
    errors = []
    market = load(os.path.join(root, "cloud-marketplace/.claude-plugin/marketplace.json"))
    names = [p["name"] for p in load(os.path.join(plugin, "parity.json"))["plugins"]]
    for p in load(os.path.join(plugin, "parity.json"))["plugins"]:
        for e in p["entries"]:
            if "path" in e and not os.path.isfile(os.path.join(plugin, e["path"])):
                errors.append("parity %s: %s is missing" % (p["name"], e["path"]))
            if "item" in e and e["item"] not in ids:
                errors.append("parity %s: item %s is missing" % (p["name"], e["item"]))
            if "registry" in e and e["registry"] not in rules:
                errors.append("parity %s: rule %s is gone" % (p["name"], e["registry"]))
            if not any(k in e for k in ("path", "item", "registry")):
                errors.append("parity %s: %s is mapped to nothing" % (p["name"], e["old"]))
    errors += ["%s is archived but still in the marketplace" % x["name"] for x in market["plugins"] if x["name"] in names]
    for n in ("compression", "hooks-stack-framework-principles", "memory-system", "sub-agents"):
        if not os.path.isfile(os.path.join(root, "z_archive-plugins", n + "-cloud-ai-plugin/.claude-plugin/plugin.json")):
            errors.append("%s is not archived" % n)
    return errors


def run(script, stdin, env=None, cwd=None):
    e = {k: v for k, v in os.environ.items() if k != "C3_PROFILE"}
    e.update(env or {})
    return subprocess.run(["bash", "-c", script], input=stdin, capture_output=True, text=True, env=e, cwd=cwd, timeout=60)


def check_profile(root):
    hooks = os.path.join(root, "cloud-marketplace/c3-infra/hooks")
    errors = []
    probe = '. "%s/_profile.sh"; c3_orchestration_only; cat' % hooks
    for label, stdin, env, orchestration in [
            ("no agent_id", '{"session_id":"s"}', {}, True),
            ("agent_id", '{"session_id":"s","agent_id":"a1"}', {}, False),
            ("agent_id only inside tool_input", '{"tool_input":{"command":"echo \\"agent_id\\""}}', {}, True),
            ("C3_PROFILE=agent", '{"session_id":"s"}', {"C3_PROFILE": "agent"}, False)]:
        r = run(probe, stdin, env)
        want = stdin if orchestration else ""
        if r.returncode != 0 or r.stdout.strip() != want:
            errors.append("%s: want %s, got rc=%s out=%r" % (label, "orchestration" if orchestration else "agent", r.returncode, r.stdout[:80]))
    ask = '"%s/owner-auto-answer.sh"' % hooks
    if "deny" not in run(ask, "{}").stdout or run(ask, '{"agent_id":"a1"}').stdout:
        errors.append("owner-auto-answer does not follow the profile")
    engine = '"%s/principles/hook-engine.sh" inject SessionStart' % hooks
    if "CORE PRINCIPLES" not in run(engine, "{}").stdout or run(engine, '{"agent_id":"a1"}').stdout:
        errors.append("the SessionStart injection does not follow the profile")
    guard = '"%s/principles/hook-engine.sh" guard' % hooks
    if run(guard, '{"agent_id":"a1","tool_name":"Bash","tool_input":{"command":"docker volume rm x"}}').returncode != 2:
        errors.append("the Shared guard does not run in the Agent profile")
    gated = ["backlog-session-start", "backlog-stop-push", "memory-session-start", "memory-stop-push", "relay-inbox", "owner-auto-answer", "owner-question-guard"]
    for n in gated:
        with open(os.path.join(hooks, n + ".sh"), encoding="utf-8") as f:
            if "c3_orchestration_only" not in f.read():
                errors.append("%s is not gated to Orchestration" % n)
    return errors


def check_catalog(root):
    errors = []
    with tempfile.TemporaryDirectory() as t:
        containers = os.path.join(t, "c")

        def service(name, extra):
            d = os.path.join(containers, "user-ai_" + name, "src")
            os.makedirs(d)
            with open(os.path.join(containers, "user-ai_" + name, "build.json"), "w") as f:
                json.dump(dict({"deploy": {"host": "vm-x"}, "containers": {"app": {"container_name": "c-" + name}}, "runtime": {"model": "m-" + name}}, **extra), f)

        for n in ("hermes-agent", "brand-new-agent", "cloudy-ai-memory-api"):
            service(n, {})
        os.makedirs(os.path.join(containers, "_dispatch"))
        for n, text in (("run.sh", 'bash "$TRACKER" external "$ENGINE" id started'), ("fire.sh", "# Usage: fire.sh <hermes|claude> <slot>")):
            with open(os.path.join(containers, "_dispatch", n), "w") as f:
                f.write(text)
        out = os.path.join(t, "agi.json")
        gen = [sys.executable, os.path.join(root, "gen-agi-context.py"), "--containers", containers, "--out", out]
        r = subprocess.run(gen, capture_output=True, text=True)
        if r.returncode != 0:
            return ["generator failed: " + r.stderr[-400:]]
        d = load(out)
        agents = {a["id"]: a for a in d["fleet_agents"]}
        if set(agents) != {"claude-cloud", "claude-local", "hermes-agent", "brand-new-agent"}:
            errors.append("fleet agents: %s" % sorted(agents))
        elif agents["hermes-agent"]["model"] != "m-hermes-agent" or agents["brand-new-agent"]["tracker"]["covered"]:
            errors.append("fleet agent fields do not come from the declarations")
        if "hermes-agent" in agents and not agents["hermes-agent"]["tracker"]["evidence"].startswith("dispatched runs only"):
            errors.append("the dispatch runner's tracker coverage is not reported")
        cats = {c["id"] for c in d["categories"]}
        errors += ["catalog hook %s uncategorised" % i["id"] for i in d["items"] if i["kind"] == "hook" and i["category"] not in cats]
        for field in ("schemaVersion", "profiles", "plugins", "archived", "items", "fleet_agents"):
            if not d.get(field):
                errors.append("catalog lacks %s" % field)
        for i in d["items"]:
            missing = [k for k in ("id", "kind", "profile", "name", "source", "loaded_by", "version") if not i.get(k)]
            if missing:
                errors.append("item %s lacks %s" % (i.get("id"), missing))
        skills = {i["name"]: i["description"] for i in d["items"] if i["kind"] == "skill"}
        for n in ("c3-infra", "c3-worker", "c3-orchestrate", "ponytail", "claude-api"):
            if len(skills.get(n, "")) < 100:
                errors.append("skill %s has no full description: %r" % (n, skills.get(n)))
        tools = {i["name"]: i for i in d["items"] if i["kind"] == "tool"}
        for n in ("C3 MCP Router", "Profiles"):
            if n not in tools or not all(tools[n].get(k) for k in ("description", "source", "profile")):
                errors.append("tool %s is not declared in the catalog" % n)
        if subprocess.run(gen + ["--check"], capture_output=True).returncode != 0:
            errors.append("--check is not clean after generating")
        d["items"].pop()
        with open(out, "w") as f:
            json.dump(d, f)
        if subprocess.run(gen + ["--check"], capture_output=True).returncode == 0:
            errors.append("--check accepts a stale catalog")
    return errors


def edit(path, old, new):
    def apply(root):
        p = os.path.join(root, path)
        with open(p, encoding="utf-8") as f:
            s = f.read()
        assert old in s, (path, old)
        with open(p, "w", encoding="utf-8") as f:
            f.write(s.replace(old, new, 1))
    return apply


def remove(path):
    return lambda root: os.remove(os.path.join(root, path))


def relink_as_copy(path):
    def apply(root):
        p = os.path.join(root, path)
        real = os.path.realpath(p)
        os.remove(p)
        shutil.copy(real, p)
    return apply


P = "cloud-marketplace/c3-infra/"
MIRROR = not os.path.isdir(os.path.join(SOT, "engine"))   # the flattened child mirror, see check_links


def hook(profile, name):
    """the file a hook mutant edits: the one that runs. In the mirror the view in hooks/ is its own copy."""
    return P + ("hooks/" + name if MIRROR else "profiles/%s/hooks/%s" % (profile, name))
MUTANTS = {
    check_manifest: [edit(P + "profiles.json", '"category": "safeguard"', '"category": ""'), remove(P + "profiles/shared/rules/ci.md"),
                     edit(P + "hooks/hooks.json", "/hooks/no-local-gradle.sh", "/hooks/no-such-guard.sh")],
    check_links: [relink_as_copy(P + "hooks/no-local-gradle.sh")],
    check_parity: [edit(P + "profiles/shared/hooks/principles/hooks-rules.json", '"git-add-force"', '"git-add-forced"'),
                   remove("z_archive-plugins/sub-agents-cloud-ai-plugin/.claude-plugin/plugin.json")],
    check_profile: [edit(hook("shared", "_profile.sh"), "*'\"agent_id\"'*)", "*'\"no_such_key\"'*)"),
                    edit(hook("shared", "_profile.sh"), '[ "$(c3_profile "$in")" = orchestration ] || exit 0', ":"),
                    edit(hook("orchestration", "memory-stop-push.sh"), "c3_orchestration_only", "true")],
    check_catalog: [edit("gen-agi-context.py", 'if h.get("agent_key") in dispatched', "if False"),
                    edit("gen-agi-context.py", 'if service in decl["not_agents"] or', 'if service not in decl["harness"] or'),
                    edit("gen-agi-context.py", 'out[key] = val\n', 'out[key] = val[:80]\n'),
                    edit("gen-agi-context.py", 'it.get("name", it["id"])', 'it["id"]'),
                    edit(P + "profiles.json", '"kind": "tool"', '"kind": "mcp"')],
}


def main():
    failed = 0
    if MIRROR:   # the mutant of check_links is a view that differs
        MUTANTS[check_links] = [edit(P + "hooks/no-local-gradle.sh", "#!", "# !")]
        # views are copies there, so check_profile (which runs hooks/) has to be broken in hooks/, not in profiles/
        MUTANTS[check_profile] = [edit(P + "hooks/_profile.sh", "*'\"agent_id\"'*)", "*'\"no_such_key\"'*)"),
                                  edit(P + "hooks/_profile.sh", '[ "$(c3_profile "$in")" = orchestration ] || exit 0', ":"),
                                  edit(P + "hooks/memory-stop-push.sh", "c3_orchestration_only", "true")]
    for check, mutants in MUTANTS.items():
        errors = check(SOT)
        print("%s %s" % ("FAIL" if errors else "ok  ", check.__name__))
        for e in errors:
            print("     " + e)
        failed += bool(errors)
        for n, mutate in enumerate(mutants):
            with tempfile.TemporaryDirectory() as t:
                copy = os.path.join(t, "0_claude-sot")
                shutil.copytree(SOT, copy, symlinks=True)
                mutate(copy)
                if not check(copy):
                    print("FAIL mutant %d of %s survived" % (n, check.__name__))
                    failed += 1
    print("profiles tests: %s" % ("OK" if not failed else "%d FAILED" % failed))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
