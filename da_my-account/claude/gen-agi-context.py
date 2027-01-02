#!/usr/bin/env python3
"""#2332 Render the AGI catalog (cloudy-u-android data/fleet/agi-context.json) from the plugin manifest and the sources.

  gen-agi-context.py --out FILE [--containers DIR] [--mirror-sync FILE] [--check]

Read: cloud-marketplace/c3-infra/profiles.json and parity.json, the skill front matter, the rule files, the hook wiring
(hooks.json, settings.project.json, ponytail), the agent definitions, mcp-policy.json, mcp-sizes.json and the user-ai_*
declarations of cloudy-u-containers. Names, paths and descriptions only: never an env value, URL or token.
--check exits 1 when FILE differs; last_deploy and mirror_sync (history and a live check) are not compared.
Schema: c3-infra rules/plugin-profiles.md."""
import argparse, glob, json, os, re, subprocess, sys

SOT = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.join(SOT, "cloud-marketplace/c3-infra")
VOLATILE = ("last_deploy", "mirror_sync")


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def rel(path):
    """Repository path of a source file (links resolved, so the profile file is named, not the view of it)."""
    return os.path.relpath(os.path.realpath(path), os.path.dirname(SOT))


def last_deploy(path):
    try:
        return subprocess.run(["git", "-C", os.path.dirname(SOT), "log", "-1", "--format=%cI", "--", rel(path)],
                              capture_output=True, text=True, check=True).stdout.strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


def front(path):
    """Front matter of a markdown file: scalar, quoted and folded (> |) values, in full."""
    m = re.match(r"---\n(.*?)\n---", read(path), re.S)
    out, key, block = {}, None, []
    for line in (m.group(1).split("\n") if m else []):
        kv = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
        if kv:
            if key and block:
                out[key] = " ".join(block)
            key, val, block = kv.group(1), kv.group(2).strip(), []
            if val in (">", "|", ">-", "|-", ""):
                continue
            if len(val) > 1 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1].replace('\\"', '"')
            out[key] = val
        elif key and line.strip():
            block.append(line.strip())
    if key and block:
        out[key] = " ".join(([out[key]] if key in out else []) + block)
    return out


def headings(path):
    return [m.group(2).strip() for m in re.finditer(r"^(#{1,3})\s+(.*)$", read(path), re.M)]


def split_rule(text):
    text = text.replace("**", "").strip()
    guard = ""
    if "Guard:" in text:
        text, guard = text.rsplit("Guard:", 1)
    why = ""
    if "Why:" in text:
        text, why = text.split("Why:", 1)
    return text.strip(), why.strip(), guard.strip().rstrip(".")


def rule_rows(item, path):
    """One row per rule bullet; a file without rule bullets gives one row per ## section."""
    base = {"kind": "rule", "profile": item["profile"], "source": rel(path), "plugin": "c3-infra", "hard": False}
    if item["id"] == "hard-rules":
        section = read(path).split("## Hard rules", 1)[1].split("\n## ", 1)[0]
        rows = []
        for m in re.finditer(r"^(\d+)\. (.*)$", section, re.M):
            name, why, guard = split_rule(m.group(2))
            rows.append(dict(base, id="hard-%s" % m.group(1), name=name, why=why, guard=guard, hard=True, description="Hard rule %s" % m.group(1)))
        return rows
    text = read(path)
    title = text.split("\n", 1)[0].lstrip("# ").strip()
    bullets = [m.group(1) for m in re.finditer(r"^- (.*)$", text, re.M) if "Why:" in m.group(1)]
    if bullets:
        rows = []
        for n, b in enumerate(bullets, 1):
            name, why, guard = split_rule(b)
            rows.append(dict(base, id="%s-%d" % (item["id"], n), name=name, why=why, guard=guard, description=title))
        return rows
    return [dict(base, id="%s-%d" % (item["id"], n), name=h, why="", guard="", description=title)
            for n, h in enumerate(re.findall(r"^## (.*)$", text, re.M) or [title], 1)]


def wiring():
    """script (basename with arguments) -> {events, matcher, timeout, wired_in}."""
    out = {}
    sources = [("plugin", os.path.join(PLUGIN, "hooks/hooks.json")), ("mirrors", os.path.join(SOT, "settings.project.json")),
               ("ponytail", os.path.join(SOT, "cloud-marketplace/ponytail/hooks/hooks.json"))]
    for where, path in sources:
        for event, groups in load(path).get("hooks", {}).items():
            for g in groups:
                for h in g.get("hooks", []):
                    cmd = h["command"]
                    m = re.search(r"([\w-]+\.js)\b", cmd) if where == "ponytail" else None
                    if m:
                        key = m.group(1)
                    elif "jev-gate" in cmd:
                        key = "exec jev-gate claude"
                    else:   # the script name; the engine's mode is part of its name, other arguments are not
                        m = re.search(r"([\w-]+\.sh)\b(.*)$", re.sub(r".*/", "", cmd))
                        key = m.group(1) + (m.group(2) if m.group(1) == "hook-engine.sh" else "") if m else cmd
                        m = None
                    w = out.setdefault(key, {"events": [], "matcher": [], "timeout": [], "wired_in": []})
                    for k, v in (("events", event), ("matcher", g.get("matcher", "")), ("timeout", h.get("timeout")), ("wired_in", where)):
                        if v not in (None, "") and v not in w[k]:
                            w[k].append(v)
    return out


def header(path):
    """The leading comment block of a script."""
    lines = []
    for line in read(path).split("\n"):
        if line.startswith("#!"):
            continue
        if line.startswith(("#", "//")):
            lines.append(line.lstrip("#/").rstrip()[1:] if line[1:2] == " " else line.lstrip("#/").rstrip())
        elif lines or line.strip():
            break
    return "\n".join(lines).strip()


LOADED_BY = {"shared": ["orchestration", "agent"], "orchestration": ["orchestration"], "agent": ["agent"], "packs": ["on demand"]}


def build_items(manifest, version):
    wired = wiring()
    items = []
    for it in manifest["items"]:
        path = os.path.normpath(os.path.join(PLUGIN, it["path"]))
        common = {"version": version, "last_deploy": last_deploy(path), "loaded_by": LOADED_BY[it["profile"]]}
        kind = it["kind"]
        if kind == "rule":
            items += [dict(r, **common) for r in rule_rows(it, path)]
            continue
        row = {"id": it["id"], "kind": kind, "profile": it["profile"], "name": it.get("name", it["id"]), "source": rel(path),
               "plugin": it.get("plugin", "c3-infra"), "description": it.get("description", "")}
        if it.get("pack"):
            row["pack"] = it["pack"]
        if kind == "skill":
            fm = front(path)
            row.update(name=fm.get("name", it["id"]), description=fm.get("description", ""), headings=headings(path))
        elif kind == "agent":
            fm = front(path)
            row.update(name=fm.get("name", it["id"]), description=fm.get("description", ""), model=fm.get("model", ""),
                       tools=[t.strip() for t in fm.get("tools", "").split(",") if t.strip()], start_tokens=20000)
        elif kind == "hook":
            w = wired.get(it["script"], {})
            row.update(category=it.get("category", ""), events=w.get("events", it.get("events", [])), matcher=" / ".join(w.get("matcher", [])),
                       timeout=max(w.get("timeout", []) or [0]) or None, script=it["script"], wired_in=w.get("wired_in", []),
                       blocks_or_posts=it.get("blocks_or_posts", ""), header="" if it["id"] == "jev-gate" else header(path))
        items.append(dict(row, **common))
    items += mcp_items(version)
    return items


def mcp_items(version):
    """The router is a manifest item; its backends are reached through it, with the declared tool counts and token cost."""
    policy, sizes = load(os.path.join(SOT, "mcp-policy.json")), load(os.path.join(SOT, "mcp-sizes.json"))["servers"]
    router = policy["router"]["server"]
    rows = []
    for name in policy["router"]["backends"]:
        s = sizes.get(name, {})
        rows.append({"id": "mcp-" + name, "kind": "mcp", "profile": "shared", "name": name, "plugin": "c3-infra", "source": "0_claude-sot/mcp-policy.json",
                     "description": "Backend of the router %s, reached through call_tool; never loaded directly" % router,
                     "tools_count": s.get("tools"), "token_cost": s.get("tokens"), "loaded_by": ["through the router"], "version": version, "last_deploy": None})
    return rows


def plugins(items, version):
    meta = {}
    for name, path in (("c3-infra", PLUGIN), ("ponytail", os.path.join(SOT, "cloud-marketplace/ponytail")),
                       ("skill-claude-api-plugin", os.path.join(SOT, "cloud-marketplace/skill-claude-api-plugin"))):
        meta[name] = (load(os.path.join(path, ".claude-plugin/plugin.json")), path)
    rows = []
    for name, (pj, path) in meta.items():
        mine = [i for i in items if i["plugin"] == name]
        for profile in ("shared", "orchestration", "agent", "packs"):
            part = [i for i in mine if i["profile"] == profile]
            if not part:
                continue
            count = lambda k: len([i for i in part if i["kind"] == k and not i["id"].startswith("mcp-")])
            rows.append({"name": name, "profile": profile, "version": pj.get("version", ""), "description": pj.get("description", ""),
                         "counts": {"agents": count("agent"), "skills": count("skill"), "rules": count("rule"), "hooks": count("hook"), "mcps": count("mcp")},
                         "source": rel(path), "last_deploy": last_deploy(path)})
    return rows


def dig(doc, dotted):
    for part in dotted.split("."):
        doc = doc.get(part, {}) if isinstance(doc, dict) else {}
    return doc if isinstance(doc, str) else ""


def carries(root, needle):
    """A file under root (vendored code aside) that names needle, else ''."""
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in ("vendor", "node_modules", "dist", ".git"))
        for f in sorted(files):
            p = os.path.join(base, f)
            if os.path.isfile(p) and os.path.getsize(p) < 1_000_000 and not f.startswith("test"):
                with open(p, encoding="utf-8", errors="ignore") as fh:
                    if needle in fh.read():
                        return os.path.relpath(p, root)
    return ""


def fleet_agents(decl, containers):
    out = []
    for s in decl["sessions"]:
        wired = read(os.path.normpath(os.path.join(PLUGIN, s["wiring_file"])))
        script = next((n for n in ("agent-tracker.sh", "ai-usage-post.sh") if n in wired), "")
        out.append({"id": s["id"], "name": s["name"], "harness": s["harness"], "provider": s["provider"], "model": s["model"], "location": s["location"],
                    "container": "", "profile": "orchestration, agent for its subagents", "plugin_wiring": s["plugin_wiring"], "agent_key": s["agent_key"],
                    "tracker": {"covered": bool(script), "evidence": script + " wired in " + os.path.basename(s["wiring_file"]) if script else "no tracker hook wired"}})
    pattern = os.path.join(containers, decl["discover"])
    runner, fire = (os.path.join(containers, "_dispatch", n) for n in ("run.sh", "fire.sh"))
    dispatched = set()   # engines the dispatch runner publishes itself, as external agents (#2330)
    if os.path.isfile(runner) and os.path.isfile(fire) and 'external "$ENGINE"' in read(runner):
        m = re.search(r"Usage: fire\.sh <([a-z|]+)>", read(fire))
        dispatched = set(m.group(1).split("|")) - {"claude"} if m else set()
    for d in sorted(glob.glob(pattern)):
        service = os.path.basename(d).split("_", 1)[1]
        build = os.path.join(d, "build.json")
        if service in decl["not_agents"] or not os.path.isfile(build):
            continue
        b = load(build)
        h = decl["harness"].get(service, {})
        host = dig(b, "deploy.host")
        app = next(iter((b.get("containers") or {}).values()), {})
        container = app.get("container_name", "") if isinstance(app, dict) else ""
        found = carries(os.path.join(d, "src"), "agent-tracker") if os.path.isdir(os.path.join(d, "src")) else ""
        model = ", ".join(v for v in (dig(b, p) for p in h.get("model_paths", [])) if v)
        out.append({"id": service, "name": h.get("name", service), "harness": h.get("harness", "not declared"), "provider": h.get("provider", "not declared"),
                    "model": model or "not declared", "location": host or "not declared", "container": container, "profile": "agent",
                    "plugin_wiring": h.get("plugin_wiring", "not declared"), "agent_key": h.get("agent_key", service), "description": b.get("description", ""),
                    "tracker": {"covered": True, "evidence": "src/" + found} if found
                    else {"covered": True, "evidence": "dispatched runs only, through _dispatch/run.sh; its own sessions are not published"} if h.get("agent_key") in dispatched
                    else {"covered": False, "evidence": "no agent-tracker in its sources"}})
    if not any(os.path.isdir(d) for d in glob.glob(pattern)):
        sys.exit("gen-agi-context: no %s under %s (pass --containers)" % (decl["discover"], containers))
    return out


def build(containers, mirror_sync):
    manifest = load(os.path.join(PLUGIN, "profiles.json"))
    version = load(os.path.join(PLUGIN, ".claude-plugin/plugin.json"))["version"]
    items = build_items(manifest, version)
    doc = {"schemaVersion": manifest["schemaVersion"], "generated_by": "_git-repos-master 0_claude-sot/gen-agi-context.py, never edit by hand",
           "version": version, "profiles": manifest["profiles"], "categories": manifest["categories"], "plugins": plugins(items, version),
           "archived": [{k: p[k] for k in ("name", "version", "description", "mapped_to")} for p in load(os.path.join(PLUGIN, "parity.json"))["plugins"]],
           "items": items, "fleet_agents": fleet_agents(manifest["fleet_agents"], containers)}
    if mirror_sync:
        doc["mirror_sync"] = load(mirror_sync)
    return doc


def stable(doc):
    if isinstance(doc, dict):
        return {k: stable(v) for k, v in doc.items() if k not in VOLATILE}
    return [stable(v) for v in doc] if isinstance(doc, list) else doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--containers", default=os.path.join(SOT, "../../cloudy-u-containers"))
    ap.add_argument("--mirror-sync")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    doc = build(a.containers, a.mirror_sync)
    if a.check:
        ok = os.path.isfile(a.out) and stable(load(a.out)) == stable(doc)
        print("agi-context: up to date" if ok else "agi-context: STALE, regenerate with gen-agi-context.py")
        sys.exit(0 if ok else 1)
    if not a.mirror_sync and os.path.isfile(a.out):   # keep the last real check rather than dropping it
        old = load(a.out).get("mirror_sync")
        if old:
            doc["mirror_sync"] = old
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    print("agi-context: %d items, %d plugins, %d fleet agents -> %s" % (len(doc["items"]), len(doc["plugins"]), len(doc["fleet_agents"]), a.out))


if __name__ == "__main__":
    main()
