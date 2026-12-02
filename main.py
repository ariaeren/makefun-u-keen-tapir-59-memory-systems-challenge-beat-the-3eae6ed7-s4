# PMB gold-rule retriever: eligibility, alias/canonical matching with typo
# tolerance (insert/delete/transpose), pinned-name blocking, supersession
# chains, relation expansion, and meta-query guards.
import json
import os
import re
import sys

def tk(s):
    return re.findall(r"[a-z0-9]+", s.lower())

STOP = set("""a about all am and any are as at be been before but by can do does
did for from get got give how i if in into is it its just like me more most
much my no not of on one or our please so some than that the their them then
there these they this those to too us very was we what whats when where which
who will with you your""".split())

UWANT = set("use used uses using want wants need needs tell give know summary".split())
COMMON = {"go", "open", "way", "done", "make", "stuff", "things", "idea", "good"}
META = {"stack", "tools", "overview", "summarize", "preferences", "questions",
        "decisions", "unresolved", "respond", "working", "work"}
LIVE = set("live lives lived living reside resides resided move moved moving "
           "relocate relocated relocated home hometown".split())

def insdel(a, b):
    lo, hi = (a, b) if len(a) < len(b) else (b, a)
    return len(hi) - len(lo) == 1 and any(hi[:i] + hi[i + 1:] == lo for i in range(len(hi)))

def transp(a, b):
    if len(a) != len(b) or len(a) < 5:
        return False
    d = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    return len(d) == 2 and d[1] == d[0] + 1 and a[d[0]] == b[d[1]] and a[d[1]] == b[d[0]]

def fuzzy(a, b):
    return a != b and abs(len(a) - len(b)) <= 1 and min(len(a), len(b)) >= 4 \
        and (insdel(a, b) or transp(a, b))

def A(e, k):
    return (e.get("attributes") or {}).get(k)

def name_parts(e):
    names, shingles = set(), []
    canon = A(e, "canonical_name")
    if canon:
        names.update(p for p in re.split(r"[^a-z0-9]+", str(canon).lower()) if p)
    for raw in A(e, "aliases") or []:
        if not raw:
            continue
        parts = [p for p in re.split(r"[^a-z0-9]+", str(raw).lower()) if p]
        if len(parts) == 1:
            names.add(parts[0])
        else:
            shingles.append(set(parts))
    return names, shingles

def blocked(e, user):
    return (e.get("owner") != user or A(e, "pinned") or A(e, "resolved_at")
            or A(e, "type") == "open_question"
            or "user:universal" in (A(e, "scope") or [])
            or A(e, "epistemic_status") == "inferred")

def eligible(e, user, scope):
    if e.get("owner") != user:
        return False
    if A(e, "superseded_by") or A(e, "epistemic_status") in ("superseded", "archived"):
        return False
    if A(e, "resolved_at") or A(e, "pinned") or A(e, "type") == "open_question":
        return False
    s = A(e, "scope") or []
    if "user:universal" in s:
        return False
    return not (scope and s and not set(scope) & set(s))

def hit(q, names, shingles, content):
    exact = sum(1 for t in q if t in names or t in content)
    name = any(t in names for t in q) or any(fuzzy(t, u) for t in q for u in names)
    return name, exact, any(s <= q for s in shingles)

def retrieve(events, req):
    user, scope = req["user"], req.get("scope") or []
    q = set(t for t in tk(req.get("query") or "")
            if t not in STOP and t not in UWANT and len(t) > 1)
    if not q:
        return []
    pool = [e for e in events if eligible(e, user, scope)]
    owned, bset = set(), set()
    for e in events:
        names, shingles = name_parts(e)
        alln = names | set(t for s in shingles for t in s)
        if e in pool:
            owned |= alln
        elif blocked(e, user):
            bset |= alln
    q = {t for t in q if t not in COMMON and t not in (bset - owned)}
    if not q or q <= META:
        return []
    budget = req.get("budget") or {}
    mb = budget.get("maxBeliefs", budget.get("max_beliefs"))
    if isinstance(mb, int):
        scope_set = set(scope)
        npin = sum(1 for e in events if e.get("owner") == user and A(e, "pinned")
                   and (not scope or not A(e, "scope") or scope_set & set(A(e, "scope"))))
        if mb <= npin:
            return []
    docs, byid = [], {}
    for e in pool:
        names, shingles = name_parts(e)
        content = {t for t in tk(e.get("content", "")) if t not in STOP and len(t) > 1}
        d = (e["id"], names, shingles, content, A(e, "type") == "relation",
             A(e, "participants") or [], e["sequence"])
        docs.append(d)
        byid[d[0]] = d
    fired = {}
    for d in docs:
        name, exact, sh = hit(q, d[1], d[2], d[3])
        if name or sh or exact >= 2:
            fired[d[0]] = exact + 3 * name + 2 * sh
    succ = {}
    for e in events:
        if A(e, "superseded_by"):
            succ[e["id"]] = A(e, "superseded_by")
    for e in events:
        if not (A(e, "superseded_by") or A(e, "epistemic_status") == "archived"):
            continue
        if not eligible_owner_free(e, user):
            continue
        names, shingles = name_parts(e)
        content = {t for t in tk(e.get("content", "")) if t not in STOP and len(t) > 1}
        name, exact, sh = hit(q, names, shingles, content)
        if not (name or sh or exact >= 2):
            continue
        cur, seen = e["id"], {e["id"]}
        while cur in succ and succ[cur] not in seen:
            cur = succ[cur]
            seen.add(cur)
        if cur in byid and cur not in fired:
            fired[cur] = exact + 3 * name + 2
    for d in docs:
        if d[4] and d[0] in fired and fired[d[0]] >= 2:
            for p in d[5]:
                if p in byid:
                    fired[p] = max(fired.get(p, 0), fired[d[0]])
    if not fired:
        fam = q & LIVE
        if fam:
            for d in docs:
                if (d[3] | d[1]) & LIVE:
                    fired[d[0]] = 1
    top = sorted(fired, key=lambda x: (-fired[x], -byid[x][6]))
    return top[: int(budget.get("top_k", 10))]

def eligible_owner_free(e, user):
    return e.get("owner") == user and not A(e, "pinned") and not A(e, "resolved_at") \
        and A(e, "type") != "open_question"

def solve(doc):
    return retrieve(doc["events"], doc["request"])

def main():
    indir = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    outdir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    args = [a for a in sys.argv[1:] if a.endswith(".in")]
    files = args or [os.path.join(indir, f) for f in sorted(os.listdir(indir))
                     if f.endswith(".in")]
    for path in files:
        try:
            with open(path) as fh:
                doc = json.load(fh)
            ans = solve(doc)
        except Exception:
            if os.environ.get("MF_DEBUG"):
                raise
            ans = []
        od = (os.path.dirname(path) or ".") if args else outdir
        os.makedirs(od, exist_ok=True)
        with open(os.path.join(od, os.path.basename(path)[:-3] + ".out"), "w") as fh:
            json.dump(ans, fh)

main()
