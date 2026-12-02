# PMB gold-rule sieve: eligible events, alias/canonical/content matching with
# insert-delete-transpose typos (substitution never), excluded-name blocking,
# supersession flow, relation lift, pinned budget, residence fallback. [] if none.
import json, os, re

W = re.compile(r"[a-z0-9]+")
STOP = set("""a about all am and any are as at be been before but by can do does did
for from get got give good how i idea if in into is it its just like make me more
most much my no not of on one or our please so some stuff than that the their them
then there these they thing things this those to too us very was we what whats
when where which who will with want wants need needs tell know summary use used
uses using you your go open way done stack tools overview summarize preferences
questions decisions unresolved respond working work""".split())
LIVE = set("live lives lived living reside resides resided move moved moving relocate relocated home hometown".split())

def tk(s):
    return W.findall(str(s).lower())

def oneoff(a, b):
    lo, hi = (a, b) if len(a) < len(b) else (b, a)
    return len(hi) - len(lo) == 1 and any(hi[:i] + hi[i+1:] == lo for i in range(len(hi)))

def fuzzy(a, b):  # insert/delete or adjacent swap; a plain substitution never fires
    if abs(len(a) - len(b)) > 1 or min(len(a), len(b)) < 3:
        return False
    if len(a) != len(b):
        return oneoff(a, b)
    d = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    return len(a) > 4 and len(d) == 2 and d[1] == d[0] + 1 and a[d[0]] == b[d[1]] and a[d[1]] == b[d[0]]

def feats(a):
    nm = set(tk(a.get("canonical_name"))) if a.get("canonical_name") else set()
    sh = []
    for al in a.get("aliases") or []:
        p = tk(al)
        if len(p) == 1:
            nm.add(p[0])
        elif len(p) > 1:
            sh.append(set(p))
    return nm, sh

def sig(q, nm, sh, ct):
    ex = len(q & (nm | ct))
    n = bool(q & nm) or any(fuzzy(t, u) for t in q for u in nm)
    s = any(x <= q for x in sh)
    return (n or s or ex > 1, ex + 3*n + 2*s)

def retrieve(ev, req):
    user, scope = req["user"], req.get("scope") or []
    sc = set(scope)
    q = set(t for t in tk(req.get("query") or "") if t not in STOP and len(t) > 1)
    if not q:
        return []
    keep, ids, succ, dead, npin = [], set(), {}, [], 0
    F, SQ = {}, {}
    for e in ev:
        a = e.get("attributes") or {}
        nm, sh = feats(a)
        ct = set(t for t in tk(e.get("content")) if t not in STOP and len(t) > 1) if e.get("content") else set()
        F[e["id"]] = (nm, sh, ct)
        SQ[e["id"]] = e["sequence"]
        s = set(a.get("scope") or ())
        sup = a.get("superseded_by")
        st = a.get("epistemic_status")
        pin, res, oq = bool(a.get("pinned")), bool(a.get("resolved_at")), a.get("type") == "open_question"
        if sup:
            succ[e["id"]] = sup
        if e.get("owner") != user:
            continue
        if pin and (not scope or not s or sc & s):
            npin += 1
        out = sup or pin or res or oq or st in ("superseded", "archived")
        if not out and "user:universal" not in s and not (scope and s and not sc & s):
            keep.append(e)
            ids.add(e["id"])
        if not (pin or res or oq) and (sup or st in ("superseded", "archived")):
            dead.append(e)
    mb = (req.get("budget") or {}).get("maxBeliefs")
    if isinstance(mb, int) and mb <= npin:
        return []
    doc = {}
    for e in keep + dead:
        ok, s0 = sig(q, *F[e["id"]])
        if not ok:
            continue
        cur, seen = e["id"], {e["id"]}
        while cur not in ids and cur in succ and succ[cur] not in seen:
            cur = succ[cur]
            seen.add(cur)
        if cur in ids and (cur not in doc or s0 > doc[cur][0]):
            doc[cur] = (s0, SQ[cur])
    if not doc and q & LIVE:
        doc = {e["id"]: (1, SQ[e["id"]]) for e in keep if F[e["id"]][2] & LIVE}
    k = (req.get("budget") or {}).get("top_k", 10)
    return sorted(doc, key=lambda x: (-doc[x][0], -doc[x][1]))[: int(k)]

def main():
    ind = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    outd = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(outd, exist_ok=True)
    for f in sorted(os.listdir(ind)):
        if f.endswith(".in"):
            ans = []
            try:
                d = json.load(open(os.path.join(ind, f)))
                ans = retrieve(d["events"], d["request"])
            except Exception:
                pass
            with open(os.path.join(outd, f[:-3] + ".out"), "w") as fh:
                json.dump(ans, fh)

main()
