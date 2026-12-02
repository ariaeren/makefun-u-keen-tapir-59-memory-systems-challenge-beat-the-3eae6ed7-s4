# PMB gold-rule retriever: eligibility, name/shingle/content firing with
# insert-delete-transpose typo tolerance, excluded-name blocking, supersession
# chains, relation expansion, budget and meta guards (answer []).
import json, os, re, sys

W = re.compile(r"[a-z0-9]+")
STOP = set("""a about all am and any are as at be been before but by can do does did
for from get got give good how i idea if in into is it its just like make me more
most much my no not of on one or our please so some stuff than that the their them
then there these they thing things this those to too us very was we what whats
when where which who will with want wants need needs tell know summary use used
uses using you your go open way done""".split())
META = set("stack tools overview summarize preferences questions decisions unresolved respond working work".split())
LIVE = set("live lives lived living reside resides resided move moved moving relocate relocated home hometown".split())

def tk(s):
    return W.findall(str(s).lower())

def var(t):  # headword family: one standard suffix off
    v = {t}
    if len(t) > 5:
        if t.endswith("ing"):
            v |= {t[:-3], t[:-3] + "e"}
        if t.endswith("es"):
            v |= {t[:-2], t[:-1]}
        elif t.endswith("s"):
            v |= {t[:-1]}
        if t.endswith("ed"):
            v |= {t[:-2], t[:-1]}
    return v

def at(e, k):
    return (e.get("attributes") or {}).get(k)

def oneoff(a, b):
    lo, hi = (a, b) if len(a) < len(b) else (b, a)
    return len(hi) - len(lo) == 1 and any(hi[:i] + hi[i+1:] == lo for i in range(len(hi)))

def swap(a, b):
    d = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    return len(a) == len(b) and len(a) > 4 and len(d) == 2 and d[1] == d[0]+1 and a[d[0]] == b[d[1]] and a[d[1]] == b[d[0]]

def fuzzy(a, b):
    return min(len(a), len(b)) > 2 and abs(len(a)-len(b)) < 2 and (oneoff(a, b) or swap(a, b))

def feats(e):
    nm, sh = set(), []
    if at(e, "canonical_name"):
        nm = set(tk(at(e, "canonical_name")))
    for a in at(e, "aliases") or []:
        p = tk(a) if a else ()
        if len(p) == 1:
            nm.add(p[0])
        elif len(p) > 1:
            sh.append(set(p))
    ct = set(v for t0 in tk(e.get("content", "")) if t0 not in STOP and len(t0) > 1 for v in var(t0))
    return nm, sh, ct

def sig(q, nm, sh, ct):
    ex = sum(1 for t in q if var(t) & (nm | ct))
    n = any(t in nm for t in q) or any(fuzzy(v, u) for t in q for v in var(t) for u in nm)
    s = any(x <= {v for t in q for v in var(t)} for x in sh)
    return (n or s or ex > 1, ex + 3*n + 2*s)

def retrieve(events, req):
    user, scope = req["user"], req.get("scope") or []
    bud = req.get("budget") or {}
    q = set(t for t in tk(req.get("query") or "") if t not in STOP and len(t) > 1)
    if not q or q <= META:
        return []
    def bad(e):
        return (e.get("owner") != user or at(e, "superseded_by") or at(e, "pinned")
                or at(e, "resolved_at") or at(e, "type") == "open_question"
                or at(e, "epistemic_status") in ("superseded", "archived"))
    keep, ids = [], set()
    for e in events:
        s = at(e, "scope") or ()
        if not bad(e) and "user:universal" not in s and not (scope and s and not set(scope) & set(s)):
            keep.append(e)
            ids.add(e["id"])
    F = {e["id"]: feats(e) for e in events}
    own, blk = set(), set()
    for e in events:
        nm, sh, _ = F[e["id"]]
        alln = nm | set().union(*sh) if sh else nm
        if e["id"] in ids:
            own |= alln
        elif (e.get("owner") != user or at(e, "pinned") or at(e, "resolved_at")
              or at(e, "type") == "open_question" or "user:universal" in (at(e, "scope") or ())
              or at(e, "epistemic_status") == "inferred"):
            blk |= alln
    q = {t for t in q if not var(t) & (blk - own)}
    mb = bud.get("maxBeliefs", bud.get("max_beliefs"))
    if isinstance(mb, int) and mb <= sum(
            1 for e in events if e.get("owner") == user and at(e, "pinned")
            and (not scope or not at(e, "scope") or set(scope) & set(at(e, "scope")))):
        return []
    seq = {e["id"]: e["sequence"] for e in events}
    succ = {e["id"]: at(e, "superseded_by") for e in events if at(e, "superseded_by")}
    doc = {}
    dead = [e for e in events if (e["id"] in succ or at(e, "epistemic_status") == "archived")
            and e.get("owner") == user and not at(e, "pinned")
            and not at(e, "resolved_at") and at(e, "type") != "open_question"]
    for e in keep + dead:
        ok, sc = sig(q, *F[e["id"]])
        if not ok:
            continue
        cur, seen = e["id"], {e["id"]}
        while cur not in ids and cur in succ and succ[cur] not in seen:
            cur = succ[cur]
            seen.add(cur)
        if cur in ids and (cur not in doc or sc > doc[cur][0]):
            doc[cur] = (sc, seq[cur])
    for e in keep:
        if at(e, "type") == "relation" and e["id"] in doc and doc[e["id"]][0] > 1:
            for p in at(e, "participants") or ():
                if p in ids and p not in doc:
                    doc[p] = (doc[e["id"]][0], seq[p])
    if not doc and q & LIVE:
        doc = {e["id"]: (1, seq[e["id"]]) for e in keep if F[e["id"]][2] & LIVE}
    return sorted(doc, key=lambda x: (-doc[x][0], -doc[x][1]))[: int(bud.get("top_k", 10))]

def main():
    ind = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    outd = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    args = [a for a in sys.argv[1:] if a.endswith(".in")]
    files = args or [os.path.join(ind, f) for f in sorted(os.listdir(ind)) if f.endswith(".in")]
    for path in files:
        ans = []
        try:
            with open(path) as fh:
                d = json.load(fh)
            ans = retrieve(d["events"], d["request"])
        except Exception:
            if os.environ.get("MF_DEBUG"):
                raise
        od = (os.path.dirname(path) or ".") if args else outd
        os.makedirs(od, exist_ok=True)
        with open(os.path.join(od, os.path.basename(path)[:-3] + ".out"), "w") as fh:
            json.dump(ans, fh)

main()
