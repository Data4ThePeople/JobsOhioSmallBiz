#!/usr/bin/env python3
"""Compute every published number from data/grants_raw.csv and
data/parents.csv, and write dist/data.json for the page and the static
charts, plus TIEOUT.md.

Units of analysis:
  row       one Schedule I line (recipient, fiscal year, cash)
  recipient one distinct payee entity (EIN or normalized name)
  parent    the ultimate parent the recipient resolves to; the headline
            "share of recipients" counts parents, not rows

Size: emp_bucket of the parent at the time of the grant, one of
<100, 100-499, 500-4999, 5000+. "Small" at the default cutoff means under
500. Home: parent_hq_state == OH. Class: business, site_development,
government, university, hospital, nonprofit. The headline denominator is
class == business; the page can toggle to all classes.

Uncertain rows (confidence C or D, or no bucket) are shown as their own
group and the worst-case bounds reassign them against the thesis.

Two later findings ride along on the parent record so the page can show them
beside the size and home-state calls: `conditions`, the weakest conditions
published for any program that paid this parent (19_grant_conditions.py), and
`failure`, the verified post-grant outcome where there is one
(21_failures.py). Both are optional inputs: the analysis runs without them."""
import csv, json, re, sys
from collections import defaultdict, Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from names import normalize_name

ROOT = Path(__file__).resolve().parent.parent
GRANTS = ROOT / "data" / "grants_raw.csv"
PARENTS = ROOT / "data" / "parents.csv"
CONDITIONS = ROOT / "data" / "grant_conditions.csv"
FAILURES = ROOT / "data" / "failures.csv"
LAWSUITS = ROOT / "data" / "jobsohio_lawsuits.csv"
FAILURE_SOURCES = ROOT / "data" / "failure_sources.csv"
FAILURE_WARN = ROOT / "data" / "failure_warn.csv"
SITECHECK = ROOT / "data" / "research3" / "sitecheck.json"
PARENT_LINKS = ROOT / "data" / "parent_links.csv"
OUT = ROOT / "dist" / "data.json"
TIEOUT = ROOT / "TIEOUT.md"

# weakest published terms win when a parent was paid by several programs,
# because the payment cannot be tied to one of them
# strongest evidence of recourse first; a parent paid under several programs
# takes the weakest, because the payment cannot be tied to one of them
RECOURSE_ORDER = {"agreement seen": 6, "standard form": 5, "published clawback": 4,
                  "loan": 3, "service not cash": 2, "none found": 1, "program unknown": 0}

BUCKETS = ["<100", "100-499", "500-4999", "5000+"]
# 1000 is the SBA's median employee size standard for manufacturing (13 CFR
# 121.201), which is most of what JobsOhio funds. Our bands cannot split
# 500-4999, so a 1000 cutoff is approximated by that band; see TIEOUT.
CUTOFFS = {"100": ["<100"], "500": ["<100", "100-499"],
           "5000": ["<100", "100-499", "500-4999"]}


def load():
    grants = list(csv.DictReader(GRANTS.open()))
    parents = {r["recipient_id"]: r for r in csv.DictReader(PARENTS.open())}
    # recipient_id for each grant row, same rule as 04_normalize
    import re
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from names import normalize_name
    for g in grants:
        ein = re.sub(r"\D", "", g["recipient_ein"])
        g["recipient_id"] = f"EIN:{ein}" if len(ein) == 9 and ein.strip("0") else f"NAME:{normalize_name(g['recipient_name'])}"
        g["cash"] = int(g["cash_amt"])
        g["fy"] = int(g["fiscal_year"])
        if g["recipient_id"] not in parents:
            sys.exit(f"grant row without a parents.csv entry: {g['recipient_id']} (run 04 and 05)")

    # The review columns are the record of who decided what, but the analysis
    # reads emp_bucket and parent_hq_state. 18_apply_review.py merges one into
    # the other. If that merge is ever skipped, a changed review answer would be
    # silently ignored and the headline would not move, so check it here.
    SMALL, LARGE = ("<100", "100-499"), ("500-4999", "5000+")
    bad = []
    for p in parents.values():
        rs, rh, bucket = p.get("review_size", ""), p.get("review_hq", ""), p["emp_bucket"]
        if rs == "Large" and bucket in SMALL or rs == "Small" and bucket in LARGE:
            bad.append(f"{p['name']}: review says {rs}, emp_bucket is {bucket}")
        if rh and bucket:  # home state only; a blank review means not reviewed
            want = "OH" if rh.strip().lower() in ("yes", "y", "oh") else ""
            if want and p["parent_hq_state"] and p["parent_hq_state"] != want:
                bad.append(f"{p['name']}: review says Ohio, parent_hq_state is {p['parent_hq_state']}")
    if bad:
        sys.exit("review answers not merged into the analysis columns; rerun "
                 "scripts/18_apply_review.py:\n  " + "\n  ".join(bad[:10]))
    return grants, parents


# a research pass that could not find an owner wrote the word rather than
# leaving the cell empty, and keying on it merged 12 unrelated project LLCs
# into two companies called "unknown" and "unresolved". A recipient whose
# owner was not found is its own parent, which is also what the page should
# show the reader.
NO_PARENT = {"", "unknown", "unresolved", "none", "n/a", "not found"}


def parent_key(p):
    name = p["parent"].strip()
    return name if name.lower() not in NO_PARENT else p["name"].strip()


def load_side_findings(parents, moved=None):
    """(recourse, failure, suits) by parent. Every input file is optional."""
    import re
    def key(parent, fallback):
        parent = parent.strip()
        return parent if parent.lower() not in NO_PARENT else fallback.strip()

    def follow(k):
        """A key the merge may have folded into another."""
        return (moved or {}).get(k, k)

    def parent_of(rid, fallback_parent, fallback_name):
        """The parent key for a row, by recipient_id where the file carries one.

        Parent NAMES are rewritten by the ownership pass, so a name join
        silently drops rows. An audit found 34 companies losing their repayment
        grade, 2 losing their suit, and 25 losing a resolved link, all to this.
        """
        rec = parents.get(rid or "")
        if rec:
            return follow(parent_key(rec))
        return follow(key(fallback_parent, fallback_name))

    cond = {}
    if CONDITIONS.exists():
        for r in csv.DictReader(CONDITIONS.open()):
            k = parent_of(r.get("recipient_id"), r["parent"], r["recipient"])
            call = r["recourse"]
            # a parent paid under several programs takes the weakest grade, since
            # the payment cannot be tied to one of them
            if k and (k not in cond or RECOURSE_ORDER.get(call, 0) < RECOURSE_ORDER.get(cond[k]["grade"], 0)):
                cond[k] = {"grade": call, "note": r["recourse_note"]}
    # a resolved URL for each confirmed failure, where one was found
    fail_url = {}
    if FAILURE_SOURCES.exists():
        for r in csv.DictReader(FAILURE_SOURCES.open()):
            if r.get("url"):
                fail_url[normalize_name(r["name"])] = {
                    "url": r["url"], "kind": r.get("url_kind", ""),
                    "title": r.get("title", ""), "publisher": r.get("publisher", ""),
                    "published": r.get("published", ""),
                    "paywalled": r.get("paywalled", ""), "verified": r.get("verified", "")}
    fail = {}
    if FAILURES.exists():
        # parents.csv is keyed by recipient, failures.csv by payee name, so the
        # payee is mapped up to its parent the same way the table is keyed
        by_name = {p["name"].strip(): parent_key(p) for p in parents.values()}
        for r in csv.DictReader(FAILURES.open()):
            if r["verdict"] != "Confirmed failure":
                continue
            # recipient_id first: two recipients can share a name under
            # different EINs, and a name join silently picks one of them
            rec = parents.get(r.get("recipient_id", ""))
            k = follow(key(r["parent"], (rec or {}).get("parent", "").strip()
                           or (rec or {}).get("name", "").strip()
                           or by_name.get(r["name"].strip()) or r["name"].strip()))
            fail[k] = {"category": r["category"], "event": r["event"],
                       "date": r["event_date"], "confidence": r["confidence"],
                       "cite": (r.get("source") or "")[:400],
                       "court": r.get("court", ""), "docket": r.get("docket", ""),
                       # the payee that actually failed, and what it was paid.
                       # The table groups by parent, so a group can hold a
                       # failed payee and a thriving one: Nestle closed Solon
                       # while Purina's Clermont plant opened, and reading the
                       # parent row as failed overstates it by $6m.
                       "payee": r["name"], "payee_paid": int(r["paid"] or 0),
                       "caveat": (r.get("caveat") or "")[:400],
                       "rid": r.get("recipient_id", ""),
                       "src": fail_url.get(normalize_name(r["name"]))}
    # JobsOhio's own suits against the recipient, keyed the same way. A company
    # can be sued more than once, so they are collected into a list.
    sued, suits_filed, sought_total = defaultdict(list), 0, 0.0
    if LAWSUITS.exists():
        by_name = {p["name"].strip(): parent_key(p) for p in parents.values()}
        for r in csv.DictReader(LAWSUITS.open()):
            if r["kind"] != "suit":
                continue
            # every suit counts toward the totals, matched to a 990 recipient
            # or not: 12 defendants were paid under another name, paid $5,000
            # or less, or are individuals
            suits_filed += 1
            m2 = re.search(r"\$\s*([\d,]+(?:\.\d{2})?)", r["amount_sought"] or "")
            if m2:
                sought_total += float(m2.group(1).replace(",", ""))
            if not r["recipient"]:
                continue
            # recipient_id first, as for conditions: Wayne Trail's parent is
            # spelled without ", Inc." and a name key dropped its suit
            k = parent_of(r.get("recipient_id"), r["parent"],
                          by_name.get(r["recipient"].strip()) or r["recipient"].strip())
            # the clerk serves a case only behind its disclaimer, so the link
            # goes to the case search with the case already filled in; a reader
            # accepts the disclaimer once and lands on the docket
            m = re.match(r"(\d{2})([A-Z]{2})(\d+)", r["case"].replace(" ", ""))
            url = ("https://fcdcfcjs.co.franklin.oh.us/CaseInformationOnline/caseSearch"
                   f"?caseYear={m.group(1)}&caseType={m.group(2)}&caseSeq={m.group(3)}&reallySubmit=true"
                   ) if m else ""
            sued[k].append({"case": r["case"], "filed": r["filed"], "url": url,
                            "sought": r["amount_sought"][:120], "outcome": r["outcome"][:120]})
    return (cond, fail, dict(sued),
            {"suits_filed": suits_filed, "sought_total": round(sought_total)}, fail_url)


def resolve_class(a, b):
    """The parent's class when two of its payees disagree.

    `site_development` describes a payee: a single-project LLC built to hold a
    building. It says nothing about who owns it, so it loses to any other class.
    Tractor Supply Company pays through NAVARRE FACILITY LLC, and Tractor Supply
    is a retailer, not a developer. Among the rest the more specific class wins
    over `business`, which both keeps Nationwide Children's Hospital a hospital
    rather than a business and is the conservative call for a headline whose
    denominator is operating businesses.
    """
    if a == b:
        return a
    pair = {a, b}
    if "site_development" in pair:
        return (pair - {"site_development"}).pop()
    return next((c for c in (a, b) if c != "business"), a)


def build_parents(grants, parents):
    """One record per parent with class, bucket, home state, confidence, dollars."""
    agg = {}
    for g in grants:
        p = parents[g["recipient_id"]]
        k = parent_key(p)
        a = agg.setdefault(k, {"parent": k, "class": "", "bucket": "", "hq": "", "conf": "", "founded_oh": "",
                               "recipients": set(), "rows": 0, "cash": 0, "years": set(), "by_fy": Counter(),
                               "sources": set(), "programs": set(), "resolved": False,
                               "grades": set(), "auto_class": "", "returned": 0})
        a["recipients"].add(g["recipient_id"]); a["rows"] += 1; a["cash"] += g["cash"]
        a["years"].add(g["fy"]); a["by_fy"][g["fy"]] += g["cash"]
        # Money this parent gave back, summed off the raw negative rows
        # rather than read off by_fy, which nets within a fiscal year and so
        # hides a reversal that lands in the same year as a payment.
        if g["cash"] < 0:
            a["returned"] += -g["cash"]
        cls = p["recipient_class"] or p["recipient_class_auto"]
        # every payee's grade is kept, not just the first one read: the worst
        # case sweeps on the weakest grade under the parent, so a parent with
        # one A-graded payee and one C-graded payee is swept
        if p["confidence"]:
            a["grades"].add(p["confidence"])
        if not a["auto_class"]:
            a["auto_class"] = p["recipient_class_auto"] or cls
        # a parent's attributes come from its researched recipients; the first
        # researched one wins, and any disagreement is reported
        if p["parent"]:
            a["resolved"] = True
            for field, col in (("class", cls), ("bucket", p["emp_bucket"]), ("hq", p["parent_hq_state"]),
                               ("conf", p["confidence"]), ("founded_oh", p["founded_in_ohio"])):
                # Evidence takes the WEAKEST grade among a parent's payees, not
                # whichever was read first. The worst-case bounds already sweep
                # on the weakest, so first-wins meant the page displayed one
                # grading and computed its bounds on another. An independent
                # tie-out found the Evidence column reproducible under no rule
                # at all, which is what arbitrary order looks like from outside.
                if field == "conf" and col:
                    a[field] = max([x for x in (a[field], col) if x], key="ABCD".index)
                elif col and not a[field]:
                    a[field] = col
                elif col and a[field] and a[field] != col and field in ("bucket", "hq", "class"):
                    # Two recipients of one parent were researched to different
                    # answers. Rather than let whichever was read first win, the
                    # conflict is resolved against the finding: the smaller size
                    # band, which moves the dollars into "small"; Ohio, which
                    # moves them into "homegrown"; and for class, out of
                    # "business", which is the headline denominator. The
                    # conflict is still reported.
                    a.setdefault("conflicts", set()).add(f"{field}: {a[field]} vs {col} ({p['name']})")
                    if field == "bucket":
                        a[field] = min(a[field], col, key=lambda b: BUCKETS.index(b) if b in BUCKETS else 99)
                    elif field == "hq" and "OH" in (a[field], col):
                        a[field] = "OH"
                    elif field == "class":
                        a[field] = resolve_class(a[field], col)
            for s in (p["hq_source"], p["emp_source"]):
                if s:
                    a["sources"].add(s)
        elif not a["class"]:
            a["class"] = cls
        for prog in p["metrics_programs"].split(";"):
            if prog.strip():
                a["programs"].add(prog.strip())
    return agg


def merge_duplicate_names(agg):
    """Collapse parents that are the same company written two ways.

    "Berkshire Hathaway Inc." appears four times with different parentheticals,
    "McKesson Corporation" twice in different case. Counting them separately
    overstated the recipient count by about 22. Two records merge only when the
    normalized name, size bucket, home state and class all agree, so a genuine
    disagreement is never papered over; those stay separate and are reported.
    """
    # The merge key must ignore the research note a parent name often carries.
    # "Berkshire Hathaway Inc." and "Berkshire Hathaway Inc. (via Johns
    # Manville)" are one company, and keying on the full string left Berkshire
    # as five parents and First Solar as two, which is exactly what this
    # function's docstring claimed it had fixed.
    def merge_key(name):
        base = re.sub(r"\s*\([^)]*\)", " ", name)
        # Guard: for an unidentified owner the parenthetical IS the identity
        # ("Unknown (B&T Associates, Navarre, OH)"). Stripping it would reduce
        # several different companies to the word "unknown" and merge any two
        # that happened to share a band, state and class.
        if normalize_name(base) in NO_PARENT:
            return normalize_name(name)
        return normalize_name(base)

    groups = defaultdict(list)
    for k, a in agg.items():
        groups[(merge_key(k), a["bucket"], a["hq"], a["class"])].append(k)
    merged, notes, moved = {}, [], {}
    by_norm = defaultdict(set)
    for k in agg:
        by_norm[merge_key(k)].add(k)
    for (norm, *_), keys in groups.items():
        if len(keys) == 1:
            merged[keys[0]] = agg[keys[0]]
            continue
        # Prefer the cleanest spelling. A parenthetical is a research note
        # about ONE payee ("Berkshire Hathaway Inc. (via Johns Manville)"), so
        # it must not become the label for the merged company; among names
        # without one, the longest carries the most ownership detail.
        plain = [k for k in keys if "(" not in k]
        keep = max(plain or keys, key=len)
        a = agg[keep]
        for k in keys:
            if k == keep:
                continue
            b = agg[k]
            a["recipients"] |= b["recipients"]; a["rows"] += b["rows"]; a["cash"] += b["cash"]
            a["years"] |= b["years"]; a["by_fy"].update(b["by_fy"])
            a["returned"] += b["returned"]
            a["sources"] |= b["sources"]; a["programs"] |= b["programs"]
            a["grades"] |= b["grades"]
            a["conflicts"] = a.get("conflicts", set()) | b.get("conflicts", set())
        notes.append(f"{keep}  <=  {', '.join(sorted(k for k in keys if k != keep))}")
        for k in keys:
            moved[k] = keep
        merged[keep] = a
    # same company name, different attributes, so not merged: report them
    unmerged = []
    for norm, keys in by_norm.items():
        live = sorted(k for k in keys if k in merged)
        if len(live) < 2:
            continue
        unmerged.append(" | ".join(
            f"{k} [{merged[k]['bucket'] or '?'}, {merged[k]['hq'] or '?'}, "
            f"{merged[k]['class'] or '?'}, ${merged[k]['cash']:,}]" for k in live))
    return merged, notes, unmerged, moved


def size_group(a, cutoff="500"):
    """small / large / unknown at a cutoff, using the bucket and confidence."""
    if a["bucket"] not in BUCKETS:
        return "unknown"
    return "small" if a["bucket"] in CUTOFFS[cutoff] else "large"


def home_group(a):
    if not a["hq"]:
        return "unknown"
    return "ohio" if a["hq"].upper() == "OH" else "other"


def shares(items, key, weight):
    c = Counter()
    for a in items:
        c[key(a)] += weight(a)
    tot = sum(c.values())
    return {k: {"n": v, "share": (v / tot if tot else 0)} for k, v in sorted(c.items())}, tot


def main():
    grants, parents = load()
    agg = build_parents(grants, parents)
    agg, merge_notes, unmerged, moved = merge_duplicate_names(agg)

    def follow(k):
        """A parent key the merge may have folded into another one."""
        return moved.get(k, k)
    # A parent whose payments net to zero or less (JobsOhio reversed or clawed
    # back everything) is not counted as a recipient. Its negative dollars
    # stay in the net totals.
    clawed = [a for a in agg.values() if a["cash"] <= 0]
    allp = [a for a in agg.values() if a["cash"] > 0]
    biz = [a for a in allp if a["class"] == "business"]
    from datetime import date
    out = {"meta": {"built": date.today().strftime("%B %-d, %Y"), "rows": len(grants), "recipients": len({g['recipient_id'] for g in grants}), "parents": len(allp),
                    "fy_min": min(g["fy"] for g in grants), "fy_max": max(g["fy"] for g in grants),
                    "cash_total": sum(g["cash"] for g in grants),
                    "reversal_rows": sum(1 for g in grants if g["cash"] < 0),
                    "reversal_dollars": sum(g["cash"] for g in grants if g["cash"] < 0),
                    "parents_net_zero_or_less": len(clawed),
                    "net_negative_dollars": sum(a["cash"] for a in clawed),
                    "resolved_parents": sum(1 for a in allp if a["resolved"]),
                    "resolved_cash": sum(a["cash"] for a in allp if a["resolved"]),
                    # NOT the sum of positive payments, which is what the old
                    # name "cash_positive" said and an independent tie-out
                    # caught. It is net cash across the parents that kept
                    # something, so it excludes the 16 whose grants were fully
                    # reversed. Anyone reading the old key as gross payments
                    # was off by $25,282,836. Both figures are published now.
                    "cash_counted": sum(a["cash"] for a in allp),
                    "cash_payments_gross": sum(g["cash"] for g in grants if g["cash"] > 0),
                    "cash_reversals": sum(g["cash"] for g in grants if g["cash"] < 0)}}
    out["by_class"] = {k: {"parents": v["n"], "cash": 0} for k, v in shares(allp, lambda a: a["class"], lambda a: 1)[0].items()}
    for a in allp:
        out["by_class"][a["class"]]["cash"] += a["cash"]

    def block(items):
        b = {}
        for cut in CUTOFFS:
            b[cut] = {
                "parents": shares(items, lambda a: size_group(a, cut), lambda a: 1)[0],
                "cash": shares(items, lambda a: size_group(a, cut), lambda a: a["cash"])[0],
            }
        b["home"] = {"parents": shares(items, home_group, lambda a: 1)[0], "cash": shares(items, home_group, lambda a: a["cash"])[0]}
        b["two_by_two"] = {"parents": shares(items, lambda a: f"{size_group(a)}|{home_group(a)}", lambda a: 1)[0],
                           "cash": shares(items, lambda a: f"{size_group(a)}|{home_group(a)}", lambda a: a["cash"])[0]}
        # worst case for the thesis "most dollars go to large": unknown and low-confidence -> small
        # worst case for "most recipients are small": unknown and low-confidence -> large
        def wc_size(a, against):
            g = size_group(a)
            # sweep on the WEAKEST grade among the parent's payees, not the one
            # inherited from whichever payee was read first. An independent
            # tie-out found 6 parents escaping the sweep although they had a
            # C-graded payee, $16.4m of it, which made the published floor less
            # unfavorable than its own wording promised.
            weakest = max(a["grades"] or {a["conf"] or "D"})
            if g == "unknown" or weakest in ("C", "D"):
                return against
            return g
        b["worst_case"] = {
            "cash_large_min": shares(items, lambda a: wc_size(a, "small"), lambda a: a["cash"])[0].get("large", {"share": 0})["share"],
            "parents_small_min": shares(items, lambda a: wc_size(a, "large"), lambda a: 1)[0].get("small", {"share": 0})["share"],
        }
        by_fy = defaultdict(Counter)
        for a in items:
            for fy, c in a["by_fy"].items():
                by_fy[fy][size_group(a)] += c
        b["by_fy"] = {str(fy): dict(v) for fy, v in sorted(by_fy.items())}
        return b

    out["business"] = block(biz)
    out["all"] = block(allp)
    out["confidence"] = {"parents": shares(allp, lambda a: a["conf"] or "none", lambda a: 1)[0],
                         "cash": shares(allp, lambda a: a["conf"] or "none", lambda a: a["cash"])[0]}
    out["conflicts"] = sorted(c for a in allp for c in a.get("conflicts", set()))
    cond, fail, sued, suit_totals, fail_url = load_side_findings(parents, moved)

    # The two files that let a reader check a failure rather than take it on
    # trust: the funded-site verdict, and the employer's own notice to the
    # state. Both are keyed on recipient_id, because a name join has already
    # cost this project 34 grades and 25 links once.
    site = {x["recipient_id"]: x for x in json.loads(SITECHECK.read_text())} \
        if SITECHECK.exists() else {}
    warn = {r["recipient_id"]: r for r in csv.DictReader(FAILURE_WARN.open())} \
        if FAILURE_WARN.exists() else {}

    def provenance(rid):
        """What a reader can click to check this row, as the files recorded it."""
        s, w = site.get(rid, {}), warn.get(rid, {})
        out = {}
        if s:
            out["site"] = {"verdict": s.get("verdict", ""),
                           "funded": (s.get("funded_site") or "")[:400],
                           "failed": (s.get("failed_site") or "")[:400],
                           "survives": (s.get("what_survives") or "")[:300],
                           "conf": s.get("confidence", "")}
        if w and w.get("state_notice") == "matched":
            out["warn"] = {"employer": w["warn_employer"], "place": w["warn_place"],
                           "affected": w["warn_affected"], "received": w["warn_received"],
                           "pdf": w["warn_pdf"], "year": w["warn_year"],
                           # a notice at a site the money never reached is
                           # evidence about somewhere else, and says so
                           "at_funded_site": w.get("notice_at_funded_site", ""),
                           "months": w.get("months_from_event", "")}
        elif w:
            out["warn_none"] = (w.get("why_none") or "")[:400]
        return out

    # the parent table's failure cell gets the same provenance as the payee view
    for f in fail.values():
        f["prov"] = provenance(f.get("rid", ""))

    # one link per company that was fetched and returned 200. A company with no
    # link that resolves is shown unlinked rather than sent somewhere broken.
    links = {}
    if PARENT_LINKS.exists():
        for r in csv.DictReader(PARENT_LINKS.open()):
            if not r.get("url"):
                continue
            rec = parents.get(r.get("recipient_id") or "")
            links[follow(parent_key(rec)) if rec else follow(r["parent"])] = {
                "url": r["url"], "kind": r["kind"], "as_of": r.get("as_of", "")}
    out["parents_table"] = sorted([{
        "parent": a["parent"], "class": a["class"], "bucket": a["bucket"], "hq": a["hq"], "conf": a["conf"],
        "founded_oh": a["founded_oh"], "cash": a["cash"], "rows": a["rows"], "recipients": len(a["recipients"]),
        "years": sorted(a["years"]), "programs": sorted(a["programs"]), "sources": sorted(a["sources"])[:3],
        "by_fy": {str(k): v for k, v in sorted(a["by_fy"].items())},
        "payees": " | ".join(sorted({parents[r]["name"] for r in a["recipients"]}))[:400],
        "recourse": cond.get(a["parent"], None),
        "failure": (dict(fail[a["parent"]],
                         parent_paid=a["cash"],
                         partial=a["cash"] > fail[a["parent"]]["payee_paid"] * 1.01,
                         other_payees=sorted({parents[r]["name"] for r in a["recipients"]}
                                             - {fail[a["parent"]]["payee"]})[:6])
                    if a["parent"] in fail else None),
        # The "recorded as returned" tile filters the table on this. It was
        # never emitted, so clicking that tile showed an empty table. Only the
        # 17 parents that gave money back carry the key; emitting a null on
        # the other 1,683 rows put 29 KB of nothing in every page.
        **({"returned": a["returned"]} if a["returned"] else {}),
        "sued": sued.get(a["parent"], None), "link": links.get(a["parent"], None),
    } for a in allp], key=lambda d: -d["cash"])
    # dollars by published conditions, and the verified post-grant failures,
    # on the same parent universe the headline uses
    cond_agg = defaultdict(lambda: {"parents": 0, "cash": 0})
    for a in allp:
        c = cond_agg[(cond.get(a["parent"]) or {}).get("grade", "program unknown")]
        c["parents"] += 1; c["cash"] += a["cash"]
    out["recourse"] = dict(cond_agg)
    # Two dollar figures, and the post must use the payee one. Rolling a failed
    # payee up to its parent sweeps in the parent's other payees, which did not
    # fail: Nestle USA's closed Solon plant took $3.2M, but Nestle S.A. as a
    # parent took $9.2M across Ohio. The payee figure is the amount paid to the
    # thing that failed; the parent figure is an upper bound on exposure.
    fail_agg = defaultdict(lambda: {"parents": 0, "parent_cash": 0, "payee_cash": 0})
    payee_cash = defaultdict(int)
    if FAILURES.exists():
        for r in csv.DictReader(FAILURES.open()):
            if r["verdict"] == "Confirmed failure":
                payee_cash[r["parent"].strip() or r["name"].strip()] += int(r["paid"] or 0)
    matched = 0
    for a in allp:
        f = fail.get(a["parent"])
        if not f:
            continue
        matched += 1
        g = fail_agg[f["category"] or "Uncategorised"]
        g["parents"] += 1; g["parent_cash"] += a["cash"]; g["payee_cash"] += payee_cash.get(a["parent"], 0)
    sued_parents = [a for a in allp if sued.get(a["parent"])]
    # Suits naming a company that never appears on Schedule I at all. Not the
    # same as "did not match the parents table": Hynes Industries and JBK Group
    # are both on the schedule and both net to zero or less because the grant
    # was clawed back, so the table drops them. An earlier version of this
    # counted those as absent and the page said 11 where the answer is 9.
    sched_names = set()
    for g in grants:
        for n in (g["recipient_name"], g.get("recipient_name_2") or ""):
            if n.strip():
                sched_names.add(normalize_name(n))
    no_sched = sum(1 for r in (csv.DictReader(LAWSUITS.open()) if LAWSUITS.exists() else [])
                   if r["kind"] == "suit"
                   and normalize_name(r.get("recipient") or r.get("defendant") or "")
                   not in sched_names)

    out["lawsuits"] = {
        "parents_sued": len(sued_parents),
        "suits_not_on_schedule_i": no_sched,
        "suits": sum(len(sued[a["parent"]]) for a in sued_parents),
        "cash_to_parents_sued": sum(a["cash"] for a in sued_parents),
        "suits_matched": sum(len(v) for v in sued.values()),
        "suits_filed": suit_totals["suits_filed"],
        "sought_total": suit_totals["sought_total"],
    }
    out["failures"] = {"by_category": dict(fail_agg), "confirmed": len(fail),
                       "matched_to_a_parent": matched,
                       "payee_cash_total": sum(payee_cash.values()),
                       "parent_cash_total": sum(g["parent_cash"] for g in fail_agg.values())}
    # ---- the summary panel -------------------------------------------------
    # Every figure here is computed from the file that was actually verified,
    # NOT from the parent table. Rolling a failed payee up to its parent loses
    # companies (two failed payees can share one parent) and inflates dollars
    # (the parent's other payees come along): 29 payees and $86,537,093 become
    # 26 parents and $96,452,820. The verified payee figure is the publishable
    # one and the panel says which unit it is counting.
    import re, statistics
    fail_rows = [r for r in csv.DictReader(FAILURES.open())
                 if r["verdict"] == "Confirmed failure"] if FAILURES.exists() else []
    suit_rows = [r for r in csv.DictReader(LAWSUITS.open())
                 if r["kind"] == "suit"] if LAWSUITS.exists() else []
    sought = []
    for r in suit_rows:
        hit = re.search(r"\$\s*([\d,]+(?:\.\d{2})?)", r["amount_sought"] or "")
        if hit:
            sought.append(float(hit.group(1).replace(",", "")))

    cat_agg = defaultdict(lambda: {"companies": 0, "paid": 0})
    for r in fail_rows:
        c = cat_agg[r["category"] or "Uncategorised"]
        c["companies"] += 1; c["paid"] += int(r["paid"] or 0)

    def band_mix(rows):
        c = Counter(r["emp_bucket"] or "unresolved" for r in rows)
        return {k: c[k] for k in BUCKETS + ["unresolved"] if c.get(k)}

    def weak_grades(rows):
        """How much of a BAND MIX rests on a company website, a directory or a
        guess. The size contrast is read off bands, so the reader is owed the
        strength of the evidence on each side of it. A/B/C/D in parents.csv
        grades the employee count and nothing else."""
        c = Counter(r["confidence"] for r in rows)
        return {"n": len(rows), "weak": c["C"] + c["D"], "a_or_b": c["A"] + c["B"]}

    def doc_kinds(rows):
        """What KIND of document each finding rests on, which is a different
        question from how firmly it is established. The page conflated them
        and said 22 findings rest on reporting; 14 of those 22 rest on a
        government notice or a court filing, and only 6 of all 44 rest on a
        news report."""
        hard = {"court filing", "court docket", "state warn notice",
                "government notice", "sec filing"}
        k = Counter()
        for r in rows:
            kind = (fail_url.get(normalize_name(r["name"]), {}).get("kind") or "").lower()
            k["document" if kind in hard else "reporting" if kind else "none"] += 1
        return {"n": len(rows), "document": k["document"],
                "reporting": k["reporting"] + k["none"]}

    def failure_grades(rows):
        """How firmly the FAILURES themselves are evidenced, which is a
        different question from how firmly the companies are sized.

        The page used the band grade for both and the sentence it produced was
        wrong in both directions at once: Petmin's Chapter 7 docket counted as
        weak evidence, because its employee count came off the parent's South
        African website, while CoverMyMeds counted as firm, because McKesson's
        10-K gives a headcount, although its Ohio job loss was never disclosed
        and Ohio holds no notice for it. On the grade that actually measures
        the finding it is 21 of 43, not 35."""
        c = Counter(r["confidence"] for r in rows)
        return {"n": len(rows), "firm": c["High"], "softer": c["Medium"] + c["Low"]}

    by_name = {normalize_name(p2["name"]): p2 for p2 in parents.values()}
    # One row per COMPANY, not per suit. Olive AI is a defendant in two of the
    # 63, and counting the suits made the panel say 52 companies where there
    # are 51, overstating what they were paid by $560,770 and dragging the
    # median and the band mix with it. An independent recomputation caught
    # this; the published panel had the wrong number in it.
    seen_sued, sued_recs = set(), []
    for r in suit_rows:
        k = normalize_name(r.get("recipient") or "")
        if not k or k not in by_name or k in seen_sued:
            continue
        seen_sued.add(k)
        sued_recs.append(by_name[k])
    # failures carry an explicit recipient_id; use it rather than the name
    fail_recs = [parents[r["recipient_id"]] for r in fail_rows
                 if r.get("recipient_id") in parents]
    sued_cash = [int(r["total_cash"] or 0) for r in sued_recs]
    fail_cash = [int(r["paid"] or 0) for r in fail_rows]

    # Two single companies move the home-state share by about five points
    # each, in opposite directions, and the page has to name both rather than
    # let a reader find them. Intel is the largest recipient in the data and
    # is Californian, so dropping it raises Ohio's share. Ultium Cells is a
    # 50/50 General Motors and LG joint venture recorded as Michigan, and
    # counting it as Ohio raises the share by almost as much.
    #
    # Ultium stays Michigan, and the reason is consistency rather than
    # preference: its plant is in Warren, but Honda's plants are all in Ohio
    # and Fuyao's is in Moraine, and both are recorded to their operating
    # parents abroad. Recoding Ultium on plant location would mean recoding
    # those too, which is the whole finding. Schedule I also shows $20,000,000
    # of the $50,000,000 remitted to 300 Renaissance Center, Detroit, which is
    # GM's head office.
    biz_rows = [a for a in allp if a["class"] == "business" and a["cash"] > 0]
    biz_total = sum(a["cash"] for a in biz_rows)
    oh_now = sum(a["cash"] for a in biz_rows if home_group(a) == "ohio")

    def swing(name):
        # the LARGEST match, not the first: a bare substring search for "Intel"
        # finds Intelligrated, Inc. and quietly reports a $1.5m company as the
        # one carrying the home-state finding
        hits = [a for a in biz_rows if name.lower() in a["parent"].lower()]
        hit = max(hits, key=lambda a: a["cash"]) if hits else None
        if not hit or not biz_total:
            return None
        if home_group(hit) == "ohio":          # drop it from the Ohio column
            after = (oh_now - hit["cash"]) / biz_total
        elif hit["cash"] >= biz_total:
            return None
        else:                                   # count it, or leave it out
            after = ((oh_now + hit["cash"]) / biz_total if name == "Ultium"
                     else oh_now / (biz_total - hit["cash"]))
        # where the money was actually remitted, off Schedule I, so the page
        # never has to hardcode the split
        where = defaultdict(int)
        for g in grants:
            if name.lower() in g["recipient_name"].lower():
                where[f"{g['city'].title()}, {g['state']}"] += g["cash"]
        return {"parent": hit["parent"], "cash": hit["cash"],
                "share_of_business": hit["cash"] / biz_total,
                "hq": hit["hq"], "ohio_now": oh_now / biz_total, "ohio_after": after,
                "paid_at": sorted(where.items(), key=lambda kv: -kv[1])}

    out["concentration"] = {k: v for k, v in
                            (("intel", swing("Intel")), ("ultium", swing("Ultium")))
                            if v}

    out["summary"] = {
        "unit": "companies as named on Schedule I (the payee), not their parent groups",
        "sued": {"suits": len(suit_rows), "recipients_matched": len(sued_recs),
                 "sought": round(sum(sought)),
                 "median_sought": round(statistics.median(sought)) if sought else 0,
                 "paid_to_them": sum(sued_cash),
                 "median_paid": round(statistics.median(sued_cash)) if sued_cash else 0,
                 "mean_paid": round(statistics.mean(sued_cash)) if sued_cash else 0,
                 "bands": band_mix(sued_recs), "evidence": weak_grades(sued_recs)},
        "failures": {"companies": len(fail_rows), "paid": sum(fail_cash),
                     "median_paid": round(statistics.median(fail_cash)) if fail_cash else 0,
                     "mean_paid": round(statistics.mean(fail_cash)) if fail_cash else 0,
                     # The mean of the failed grants is one company. Ultium
                     # Cells alone is 58% of the failed dollars, so a reader
                     # given only the mean will take $3.1m for a typical
                     # failure when the typical failure is $500,000. The page
                     # leads on the median and names the concentration.
                     "largest": max(fail_cash) if fail_cash else 0,
                     "largest_name": (max(fail_rows, key=lambda r: int(r["paid"] or 0))["name"]
                                      if fail_rows else ""),
                     "largest_share": (max(fail_cash) / sum(fail_cash)) if fail_cash else 0,
                     "bands": band_mix(fail_recs), "evidence": weak_grades(fail_recs),
                     "failure_evidence": failure_grades(fail_rows),
                     "failure_docs": doc_kinds(fail_rows),
                     # How many of the failures JobsOhio also sued. The two
                     # sets are different questions and the page shows them
                     # side by side, so it has to be able to say how far they
                     # overlap rather than let a reader add the tiles up.
                     "sued_overlap": len({r["recipient_id"] for r in fail_rows}
                                         & {s["recipient_id"] for s in suit_rows
                                            if s.get("recipient_id")}),
                     "by_category": dict(cat_agg)},
        # The returned figure is one company wearing a trend's clothes. The
        # largest single reversal is most of it, so the page has to be able to
        # name it and say how much of the total it is, computed here rather
        # than typed into the template where it would go stale.
        "returned": {"dollars": abs(out["meta"]["reversal_dollars"]),
                     "share_of_paid": abs(out["meta"]["reversal_dollars"])
                                      / (out["meta"]["cash_total"] - out["meta"]["reversal_dollars"]),
                     **(lambda g: {"largest": abs(g["cash"]),
                                   "largest_name": g["recipient_name"],
                                   "largest_fy": g["fy"],
                                   "largest_share": abs(g["cash"])
                                                    / abs(out["meta"]["reversal_dollars"])}
                        )(min((g for g in grants if g["cash"] < 0),
                              key=lambda g: g["cash"]))},
    }

    # One row per company that actually failed, at the PAYEE level, because
    # that is the unit each finding was verified against. The table normally
    # groups by parent, which is right for counting companies and wrong for
    # reading an outcome: Nestle S.A. holds the Solon factory that is closing
    # and the Clermont plant that opened. Clicking a failure tile swaps the
    # table to these rows so the money lines up with the finding. They are a
    # disclosure view, never counted as companies.
    out["failed_payees"] = []
    for r in (csv.DictReader(FAILURES.open()) if FAILURES.exists() else []):
        if r["verdict"] != "Confirmed failure":
            continue
        rec = parents.get(r["recipient_id"], {})
        pk = follow(parent_key(rec)) if rec else r["parent"]
        grp = next((a for a in allp if a["parent"] == pk), None)
        out["failed_payees"].append({
            "payee": r["name"], "parent": pk,
            "cash": int(r["paid"] or 0),
            "parent_cash": grp["cash"] if grp else int(r["paid"] or 0),
            "bucket": rec.get("emp_bucket", ""), "hq": rec.get("parent_hq_state", ""),
            "conf": rec.get("confidence", ""), "class": rec.get("recipient_class", ""),
            "years": rec.get("years", r["grant_years"]),
            "category": r["category"], "event": r["event"], "date": r["event_date"],
            "confidence": r["confidence"], "caveat": r.get("caveat", ""),
            "cite": (r.get("source") or "")[:400],
            "court": r.get("court", ""), "docket": r.get("docket", ""),
            "src": fail_url.get(normalize_name(r["name"])),
            "sued": bool(sued.get(pk)),
            "prov": provenance(r["recipient_id"]),
        })

    # The three companies that failed somewhere other than the site the money
    # paid for. They are not in the count and not hidden: "the company closed a
    # plant in Ohio" is true of all three and is a different claim from "the
    # plant Ohio paid for closed", which is the claim the count makes.
    out["failed_elsewhere"] = []
    for r in (csv.DictReader(FAILURES.open()) if FAILURES.exists() else []):
        if r["verdict"] != "Failed away from the funded site":
            continue
        rec = parents.get(r["recipient_id"], {})
        out["failed_elsewhere"].append({
            "payee": r["name"], "cash": int(r["paid"] or 0),
            "event": r["event"], "date": r["event_date"],
            "caveat": (r.get("caveat") or "")[:500],
            "bucket": rec.get("emp_bucket", ""), "hq": rec.get("parent_hq_state", ""),
            "years": rec.get("years", r["grant_years"]),
            "src": fail_url.get(normalize_name(r["name"])),
            "prov": provenance(r["recipient_id"]),
        })
    out["failed_elsewhere"].sort(key=lambda x: -x["cash"])

    # Every candidate we checked and threw out, with the reason. A reader's
    # first question about a count of failures is what was excluded, and the
    # honest answer has to be in the tool rather than in a CSV in a repo.
    # 71 of the 102 candidates were rejected, most because the company turned
    # up in somebody else's bankruptcy.
    out["rejected"] = []
    for r in (csv.DictReader(FAILURES.open()) if FAILURES.exists() else []):
        # the three that failed away from the funded site are not rejects: they
        # have their own view above, because the company really did fail
        if r["verdict"] in ("Confirmed failure", "Failed away from the funded site"):
            continue
        rec = parents.get(r["recipient_id"], {})
        out["rejected"].append({
            "payee": r["name"], "verdict": r["verdict"],
            "cash": int(r["paid"] or 0),
            "flagged_by": r.get("flagged_by", ""),
            "why": (r.get("ohio_outcome") or r.get("notes") or "")[:300],
            "notes": (r.get("notes") or "")[:300],
            "confidence": r.get("confidence", ""),
            "bucket": rec.get("emp_bucket", ""), "hq": rec.get("parent_hq_state", ""),
            "years": rec.get("years", r.get("grant_years", "")),
        })
    out["rejected"].sort(key=lambda x: -x["cash"])

    out["rows"] = [{"fy": g["fy"], "recipient": g["recipient_name"], "city": g["city"], "state": g["state"],
                    "cash": g["cash"], "parent": parent_key(parents[g["recipient_id"]])} for g in grants]
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(out, separators=(",", ":")))

    # console summary and TIEOUT.md
    def pct(x):
        return f"{100 * x:.1f}%"
    lines = ["# Tie-out", "", "Every number below is recomputed from `data/grants_raw.csv` and `data/parents.csv` by `scripts/09_analyze.py`.", ""]
    m = out["meta"]
    lines += [f"- Schedule I rows: {m['rows']:,}; distinct recipients: {m['recipients']:,}; parents: {m['parents']:,}; FY{m['fy_min']} to FY{m['fy_max']}; cash ${m['cash_total']:,}",
              f"- Reversed payments (negative Schedule I rows): {m['reversal_rows']} rows, ${m['reversal_dollars']:,}; parents netting to zero or less, not counted as recipients: {m['parents_net_zero_or_less']} (net ${m['net_negative_dollars']:,})",
              f"- Parents counted (net payment above zero): {m['parents']:,}; with a classification: {m['resolved_parents']:,}, carrying ${m['resolved_cash']:,} of the ${m['cash_counted']:,} they were paid on net ({pct(m['resolved_cash'] / m['cash_counted'])})", ""]
    lines += ["## By recipient class (all parents)", ""]
    for k, v in sorted(out["by_class"].items(), key=lambda kv: -kv[1]["cash"]):
        lines.append(f"- {k}: {v['parents']:,} parents, ${v['cash']:,} ({pct(v['cash'] / m['cash_total'])})")
    for label, key in (("Businesses only", "business"), ("All recipients", "all")):
        b = out[key]
        lines += ["", f"## {label}", ""]
        for cut in CUTOFFS:
            p, c = b[cut]["parents"], b[cut]["cash"]
            lines.append(f"- Cutoff {cut} employees: parents small {pct(p.get('small', {'share': 0})['share'])}, large {pct(p.get('large', {'share': 0})['share'])}, unknown {pct(p.get('unknown', {'share': 0})['share'])}; "
                         f"dollars small {pct(c.get('small', {'share': 0})['share'])}, large {pct(c.get('large', {'share': 0})['share'])}, unknown {pct(c.get('unknown', {'share': 0})['share'])}")
        h = b["home"]
        lines.append(f"- Home state: parents Ohio {pct(h['parents'].get('ohio', {'share': 0})['share'])}, other {pct(h['parents'].get('other', {'share': 0})['share'])}, unknown {pct(h['parents'].get('unknown', {'share': 0})['share'])}; "
                     f"dollars Ohio {pct(h['cash'].get('ohio', {'share': 0})['share'])}, other {pct(h['cash'].get('other', {'share': 0})['share'])}, unknown {pct(h['cash'].get('unknown', {'share': 0})['share'])}")
        lines.append(f"- Worst case: dollars to large at least {pct(b['worst_case']['cash_large_min'])}; parents small at least {pct(b['worst_case']['parents_small_min'])}")
        lines.append("- Two-by-two (dollars): " + ", ".join(f"{k} {pct(v['share'])}" for k, v in b["two_by_two"]["cash"].items()))
    if out["conflicts"]:
        lines += ["", "## Conflicts between recipients of one parent", "",
                  "Resolved against the finding, not by read order: the smaller size band, Ohio, "
                  "and out of the `business` denominator.", ""] + [f"- {c}" for c in out["conflicts"]]

    # Sensitivities. The worst case moves size inside the business set; it never
    # reconsiders which recipients are businesses, and it never asks what one
    # payment is carrying. Both of those move the headline more than size does,
    # so both are computed here and belong in the post.
    lines += ["", "## Sensitivities", "",
              "These are not errors. They are the places the headline is most exposed, "
              "computed so the post can state them before a reader finds them.", ""]

    auto = [a for a in allp if (a["auto_class"] or a["class"]) == "business"]
    a_small = sum(a["cash"] for a in auto if size_group(a) == "small")
    a_tot = sum(a["cash"] for a in auto)
    b_small = sum(a["cash"] for a in biz if size_group(a) == "small")
    b_tot = sum(a["cash"] for a in biz)
    moved = [a for a in allp if a["class"] != "business"
             and (a["auto_class"] or a["class"]) == "business"]
    moved_small = [a for a in moved if size_group(a) == "small"]
    lines += [
        f"**The class boundary, and it is the largest one.** {len(moved)} parents carrying "
        f"${sum(a['cash'] for a in moved):,} were classed out of `business` by hand after the "
        f"automatic classifier called them businesses, mostly into site_development: project "
        f"LLCs and industrial developers rather than operating companies. "
        f"{len(moved_small)} of them, carrying ${sum(a['cash'] for a in moved_small):,}, would "
        f"have scored small. Recompute the headline on the automatic class instead and the "
        f"business universe goes {len(biz):,} parents / ${b_tot:,} to {len(auto):,} / ${a_tot:,}, "
        f"and the small share of business dollars goes "
        f"**{pct(b_small / b_tot)} to {pct(a_small / a_tot)}**. The published worst case does not "
        f"cover this: it reassigns size inside the business set and never reconsiders the class "
        f"boundary. The post should state this figure itself rather than wait to be asked why a "
        f"company that builds and leases industrial buildings is not a small business.", ""]

    top = sorted(biz, key=lambda a: -a["cash"])[:3]
    one = top[0]
    rest = [a for a in biz if a is not one]
    r_oh = sum(a["cash"] for a in rest if home_group(a) == "ohio")
    r_lg = sum(a["cash"] for a in rest if size_group(a) == "large")
    r_tot = sum(a["cash"] for a in rest)
    # read these off the business block by name: `b` and `h` are loop variables
    # above and hold the "all recipients" block by the time we get here
    bb = out["business"]
    h_oh = bb["home"]["cash"].get("ohio", {"share": 0})["share"]
    b_large = bb["500"]["cash"].get("large", {"share": 0})["share"]
    lines += [
        f"**One payment carries the home-state finding.** {one['parent']} alone is "
        f"${one['cash']:,}, {pct(one['cash'] / b_tot)} of all business dollars. The top three "
        f"({', '.join(a['parent'][:28] for a in top)}) are {pct(sum(a['cash'] for a in top) / b_tot)}. "
        f"Leave {one['parent']} out and Ohio's share of business dollars goes "
        f"**{pct(h_oh)} to {pct(r_oh / r_tot)}**, and the large share goes "
        f"{pct(b_large)} to {pct(r_lg / r_tot)}. "
        f"Its classification is not in doubt, so this is leverage rather than error. Name it "
        f"beside the number.", ""]

    # a single D-graded size band can carry several million dollars into "small";
    # name the biggest one so the post can caveat it rather than be caught by it
    weak = sorted((a for a in biz if size_group(a) == "small" and (a["conf"] or "D") in ("C", "D")),
                  key=lambda a: -a["cash"])[:3]
    if weak:
        lines += ["**The small share leans on a few weakly-graded size bands.** " + "; ".join(
            f"{a['parent'][:46]} (${a['cash']:,}, grade {a['conf']})" for a in weak)
            + f". Together the C and D graded small parents carry $"
            + f"{sum(a['cash'] for a in biz if size_group(a) == 'small' and (a['conf'] or 'D') in ('C', 'D')):,} "
            + f"of the ${b_small:,} in the small column. The worst case already reassigns all of them, "
            + "but the largest deserves a sentence of its own in the post.", ""]
    sm = sorted((a for a in biz if size_group(a) == "small"), key=lambda a: -a["cash"])[:1]
    if sm:
        lines.append(f"**The small side is not outlier-driven,** which is the reassuring half: the "
                     f"largest small parent is {sm[0]['parent']} at ${sm[0]['cash']:,}, "
                     f"{pct(sm[0]['cash'] / b_small)} of small dollars.")
    lines += ["",
              f"**Two denominators, on purpose.** The size and home-state shares run on dollars "
              f"net of the 33 reversed payments (${m['cash_total']:,}). The conditions shares in "
              f"`data/grant_conditions.csv` run on positive payments only "
              f"(${m['cash_total'] - m['reversal_dollars']:,}), because a reversal has no program "
              f"to label. The post must say which denominator each number uses.", ""]

    if merge_notes:
        lines += ["## Parents merged as the same company written two ways", "",
                  "Merged only where the normalized name, size bucket, home state and class all "
                  "agree, so a real disagreement is never papered over.", ""]
        lines += [f"- {n}" for n in sorted(merge_notes)]
    if unmerged:
        lines += ["", "### Same normalized name, left separate because an attribute disagrees", "",
                  "Each of these is worth one look before publishing: either they are genuinely "
                  "different entities, or one of the two records is wrong.", ""]
        lines += [f"- {n}" for n in sorted(unmerged)]
    TIEOUT.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nwrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size:,} bytes) and {TIEOUT.name}")


if __name__ == "__main__":
    main()
