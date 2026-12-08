#!/usr/bin/env python3
"""kh_forms_check.py - preflight + verifier for the Keystone Health forms kit.

  python3 kh_forms_check.py pre [--home DIR]   what is on this device (repos, inputs, tools);
                                               prints a PASTE-BACK block, reads no secrets
  python3 kh_forms_check.py verify [DIR]       verify built forms (hashes, PDFs, CSVs, content)

Standard library only. Exit 0 = ok, 1 = error. Last line is "ok" or "error".
Scope: `pre` scans only Keystone-named repos and ~/pa_health_repos. It never opens
dot-directories, credential files, salts or keys.
"""
import csv
import hashlib
import os
import re
import shutil
import subprocess
import sys

FORBIDDEN = [(r"SB\s?1071", "SB 1071 (real bill, wrong subject)"),
             (r"Act\s+252", "Act 252-2023 (not found)"),
             (r"28-725", "Insurance Code 28-725 (not found)"),
             (r"29-8719", "Insurance Code 29-8719 (not found)"),
             (r"Bulletin\s+#?23-04", "Bulletin 23-04 (wrong subject)"),
             (r"Notice\s+2023-04", "Notice 2023-04 (wrong subject)"),
             (r"\bHB\s?289\b", "HB 289 (wrong subject)")]
QUARANTINE_NAME = re.compile(r"cross.?sectional.?meta", re.I)
TEXT_EXT = (".md", ".txt", ".csv", ".json", ".yaml", ".yml", ".py", ".sh", ".html")
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", ".pytest_cache", ".tmp_pytest", "dist"}
SECRET_NAME = re.compile(r"(credential|secret|\.salt|\.key$|\.pem$|id_rsa|id_ed25519|token|\.gpg$|\.age$)", re.I)
KEY_FILES = ["References.md", "REFERENCES.csv", "quarterly_audit.yaml", "validate_audit.py",
             "quarterly_audit.schema.pdf"]
TEMPLATE_HINT = re.compile(r"(template|form|letter|appeal|checklist|worksheet|tracker|script)", re.I)

# content that must appear in the built TXT for each form (critical-content check)
REQUIRED = {
    "KH-IDX": ["Act 146 of 2022", "1-877-881-6388"],
    "KH-01": ["Call reference number", "Out-of-pocket maximum"],
    "KH-02": ["45 CFR 164.524", "itemized statement"],
    "KH-04": ["Act 146 of 2022", "2560.503-1", "180 days"],
    "KH-05": ["four months", "RA-IN-ExternalReview@pa.gov", "iro.insurance.pa.gov"],
    "KH-07": ["No Surprises Act", "149.410", "149.420"],
    "KH-08": ["No Surprises Act", "out-of-pocket maximum"],
    "KH-09": ["1692g", "1006.34", "1006.38", "2270.1"],
    "KH-10": ["1-877-881-6388", "Article XXI", "991.2101-991.2193"],
}
CSV_EXPECT = {
    "kh_claim_tracker.csv", "kh_vob_call_log.csv", "kh_bill_line_audit.csv", "kh_correspondence_log.csv",
    "kh_deadline_calendar.csv", "kh_form_authorities.csv", "kh_deadline_rules.csv", "kh_forms_index.csv"}
FORM_IDS = ["KH-IDX"] + ["KH-%02d" % i for i in range(12)]

_fail = []


def ok(msg):
    print("  [ok]   " + msg)


def bad(msg):
    print("  [FAIL] " + msg)
    _fail.append(msg)


def warn(msg):
    print("  [warn] " + msg)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(65536), b""):
            h.update(ch)
    return h.hexdigest()


def run(cmd, cwd=None, timeout=10):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip()
    except Exception:
        return ""


# ----------------------------------------------------------------------------
def cmd_pre(argv):
    home = os.path.expanduser("~")
    if "--home" in argv:
        home = argv[argv.index("--home") + 1]
    print("== PREFLIGHT: what the Keystone forms kit needs ==")
    print("python:", sys.version.split()[0], "| platform:", sys.platform)
    if sys.version_info < (3, 8):
        bad("python 3.8+ required")
    else:
        ok("python 3.8+ (standard library only; no pip installs)")
    for t in ("git", "pdftotext", "pdftoppm", "qpdf", "sha256sum", "zip", "unzip"):
        print("  tool %-10s %s" % (t, "present" if shutil.which(t) else "missing (optional)"))

    # candidate repos: Keystone-named dirs (depth<=3) + children of pa_health_repos
    cands = []
    for root, dirs, _ in os.walk(home):
        depth = root[len(home):].count(os.sep)
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
        if depth >= 3:
            dirs[:] = []
        base = os.path.basename(root)
        if "keystone" in base.lower() or os.path.basename(os.path.dirname(root)) == "pa_health_repos":
            cands.append(root)
    cands = sorted(set(cands))
    print("\n== candidate repos (%d) ==" % len(cands))
    hits = []
    block = []
    for c in cands:
        git = os.path.isdir(os.path.join(c, ".git"))
        head = run(["git", "rev-parse", "--short", "HEAD"], c) if git else "-"
        dirty = len(run(["git", "status", "--short"], c).splitlines()) if git else 0
        present = [k for k in KEY_FILES if os.path.exists(os.path.join(c, k))]
        tmpl = []
        for root, dirs, files in os.walk(c):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
            for fn in files:
                if SECRET_NAME.search(fn):
                    continue
                if TEMPLATE_HINT.search(fn) and fn.lower().endswith((".md", ".txt", ".csv", ".pdf", ".docx")):
                    tmpl.append(os.path.relpath(os.path.join(root, fn), c))
        for root, dirs, files in os.walk(c):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
            for fn in files:
                if QUARANTINE_NAME.search(fn):
                    hits.append("%s: quarantined-source filename" % os.path.relpath(os.path.join(root, fn), home))
                if not fn.lower().endswith(TEXT_EXT) or SECRET_NAME.search(fn):
                    continue
                full = os.path.join(root, fn)
                try:
                    if os.path.getsize(full) > 2_000_000:
                        continue
                    with open(full, encoding="utf-8", errors="ignore") as f:
                        for n, line in enumerate(f, 1):
                            for pat, why in FORBIDDEN:
                                if re.search(pat, line, re.I):
                                    hits.append("%s:%d: %s :: %s" % (os.path.relpath(full, home), n, why, line.strip()[:90]))
                except OSError:
                    pass
        rel = os.path.relpath(c, home)
        print("- %s  git=%s head=%s dirty=%d" % (rel, git, head, dirty))
        print("    key files present: %s" % (", ".join(present) or "none"))
        print("    template-like files: %d%s" % (len(tmpl), (" e.g. " + ", ".join(sorted(tmpl)[:6])) if tmpl else ""))
        block.append((rel, git, head, dirty, present, len(tmpl)))

        rc = os.path.join(c, "REFERENCES.csv")
        if os.path.exists(rc):
            try:
                with open(rc, newline="", encoding="utf-8", errors="ignore") as f:
                    rows = list(csv.reader(f))
                print("    REFERENCES.csv header: %s" % ",".join(rows[0]))
                print("    REFERENCES.csv ids: %s" % ",".join(r[0] for r in rows[1:31] if r))
            except Exception as e:
                warn("could not read REFERENCES.csv: %s" % e)

    print("\n== forbidden / quarantined citation scan ==")
    if hits:
        for h in hits[:40]:
            print("  [review] " + h)
        if len(hits) > 40:
            print("  ... %d more" % (len(hits) - 40))
        print("  (a hit inside a 'do not use' appendix is fine; a hit used as authority is not)")
    else:
        ok("no forbidden citations found in scanned repos")

    print("\n== what the generator needs vs what was found ==")
    need = [("python3 >= 3.8", sys.version_info >= (3, 8)),
            ("writable output dir (./keystone_forms)", os.access(".", os.W_OK))]
    for n, v in need:
        (ok if v else bad)(n)
    anyref = any("REFERENCES.csv" in b[4] for b in block)
    (ok if anyref else warn)("REFERENCES.csv found (optional: lets forms be cross-mapped to REF ids)" if anyref else
                             "REFERENCES.csv not found in any repo (optional; forms still build)")
    anyq = any("quarterly_audit.yaml" in b[4] for b in block)
    (ok if anyq else warn)("quarterly_audit.yaml found (optional)" if anyq else "quarterly_audit.yaml not found (optional)")

    print("\n=== PASTE BACK THIS BLOCK ===")
    print("kh_forms_check pre | python %s | repos=%d | forbidden_hits=%d" % (sys.version.split()[0], len(block), len(hits)))
    for rel, git, head, dirty, present, nt in block:
        print("repo %s git=%s head=%s dirty=%d keyfiles=%s templates=%d" % (rel, git, head, dirty, "+".join(present) or "-", nt))
    for h in hits[:15]:
        print("hit " + h)
    print("=== END ===")
    print("ok" if not _fail else "error")
    return 1 if _fail else 0


# ----------------------------------------------------------------------------
def cmd_verify(argv):
    d = argv[0] if argv else "keystone_forms"
    print("== VERIFY %s ==" % d)
    if not os.path.isdir(d):
        bad("directory not found: %s" % d)
        print("error")
        return 1

    # 1. manifest hashes
    man = os.path.join(d, "MANIFEST.sha256")
    listed = {}
    if not os.path.exists(man):
        bad("MANIFEST.sha256 missing")
    else:
        with open(man, encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line:
                    continue
                h, _, rel = line.partition("  ")
                listed[rel] = h
        mism = [r for r, h in listed.items() if not os.path.exists(os.path.join(d, r)) or sha256(os.path.join(d, r)) != h]
        extra = []
        for root, _, files in os.walk(d):
            for fn in files:
                rel = os.path.relpath(os.path.join(root, fn), d).replace(os.sep, "/")
                if rel != "MANIFEST.sha256" and rel not in listed:
                    extra.append(rel)
        (bad if mism else ok)("manifest: %d files, %d mismatched/missing %s" % (len(listed), len(mism), mism[:3]))
        if extra:
            warn("files not in manifest: %s" % extra[:5])

    # 2. forms present in pdf + txt
    for fid in FORM_IDS:
        pdfs = [f for f in os.listdir(os.path.join(d, "pdf"))] if os.path.isdir(os.path.join(d, "pdf")) else []
        txts = [f for f in os.listdir(os.path.join(d, "txt"))] if os.path.isdir(os.path.join(d, "txt")) else []
        p = [f for f in pdfs if f.startswith(fid + "_")]
        t = [f for f in txts if f.startswith(fid + "_")]
        if not p or not t:
            bad("%s missing pdf or txt" % fid)
    ok("expected form ids checked: %d" % len(FORM_IDS))
    if not os.path.exists(os.path.join(d, "pdf", "KH_Forms_Packet.pdf")):
        bad("KH_Forms_Packet.pdf missing")

    # 3. PDF structure
    npdf = 0
    for fn in sorted(os.listdir(os.path.join(d, "pdf"))) if os.path.isdir(os.path.join(d, "pdf")) else []:
        path = os.path.join(d, "pdf", fn)
        with open(path, "rb") as f:
            data = f.read()
        npdf += 1
        if not data.startswith(b"%PDF-"):
            bad("%s: bad header" % fn)
            continue
        if not data.rstrip().endswith(b"%%EOF"):
            bad("%s: missing %%%%EOF" % fn)
        m = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", data)
        if not m or data[int(m.group(1)):int(m.group(1)) + 4] != b"xref":
            bad("%s: startxref does not point at xref" % fn)
        pages = len(re.findall(rb"/Type /Page /", data))
        cnt = re.search(rb"/Count (\d+)", data)
        if not cnt or int(cnt.group(1)) != pages:
            bad("%s: page count mismatch" % fn)
        if shutil.which("qpdf"):
            r = subprocess.run(["qpdf", "--check", path], capture_output=True, text=True)
            if r.returncode not in (0, 3):
                bad("%s: qpdf --check failed" % fn)
        if shutil.which("pdftotext"):
            txt = run(["pdftotext", "-layout", path, "-"], timeout=30)
            if "Keystone Health forms" not in txt:
                bad("%s: footer text not extractable" % fn)
    ok("PDFs checked: %d" % npdf)

    # 4. TXT content + width + forbidden
    alltxt = {}
    tdir = os.path.join(d, "txt")
    for fn in sorted(os.listdir(tdir)) if os.path.isdir(tdir) else []:
        with open(os.path.join(tdir, fn), encoding="utf-8") as f:
            alltxt[fn] = f.read()
    for fid, needs in REQUIRED.items():
        body = " ".join(v for k, v in alltxt.items() if k.startswith(fid + "_"))
        body = re.sub(r"\s+", " ", body)
        for s in needs:
            if s not in body:
                bad("%s: required text missing: %r" % (fid, s))
    long_lines = [k for k, v in alltxt.items() if any(len(x) > 80 for x in v.splitlines())]
    (bad if long_lines else ok)("txt line width <= 80 %s" % long_lines[:3])

    # 5. CSV sanity
    cdir = os.path.join(d, "csv")
    found = set(os.listdir(cdir)) if os.path.isdir(cdir) else set()
    miss = CSV_EXPECT - found
    (bad if miss else ok)("csv files present %s" % sorted(miss))
    allcsv = {}
    for fn in sorted(found):
        with open(os.path.join(cdir, fn), newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        allcsv[fn] = "\n".join(",".join(r) for r in rows)
        if not rows or len(set(rows[0])) != len(rows[0]):
            bad("%s: empty or duplicate header" % fn)
            continue
        if any(len(r) != len(rows[0]) for r in rows[1:]):
            bad("%s: ragged rows" % fn)
    a = os.path.join(cdir, "kh_form_authorities.csv")
    if os.path.exists(a):
        with open(a, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["tier"] not in ("VERIFIED", "UNVERIFIED", "NOT_FOUND"):
                    bad("authorities: bad tier %r" % r["tier"])
                if r["tier"] == "VERIFIED" and not r["verified_on"]:
                    bad("authorities: VERIFIED row without verified_on: %s" % r["authority_id"])

    # 6. forbidden citations anywhere in outputs
    for name, text in list(alltxt.items()) + list(allcsv.items()):
        for pat, why in FORBIDDEN:
            if re.search(pat, text, re.I):
                bad("%s: forbidden citation: %s" % (name, why))
    ok("forbidden-citation scan done")

    print("ok" if not _fail else "error")
    return 1 if _fail else 0


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("pre", "verify"):
        print(__doc__)
        print("error")
        return 1
    return cmd_pre(sys.argv[2:]) if sys.argv[1] == "pre" else cmd_verify(sys.argv[2:])


# --- ALIGNED_WITH_BUILD_KEYSTONE_FORMS ---
import ast
from pathlib import Path
BUILDER_PATH = '/data/data/com.termux/files/home/build_keystone_forms.py'
EXPECTED_BUILDER_SYMBOLS = ['VERSION', 'FORMSET_DATE', 'FOOT', 'FORBIDDEN', '_REG', '_BLD', 'ALLOWED', 'tw', 'wrap', 'esc', 'CW', 'op_text', 'op_line', 'op_rect', 'PdfDoc', 'render_pdf', 'write_pdf', 'TW', '_wr', '_cell_lines', 'render_txt', 'H', 'P', 'PI', 'B', 'KV', 'NOTE', 'ROW', 'CHK', 'CHKS', 'TBL', 'LN', 'SP', 'PB', 'SENDER', 'PHONES', 'build_forms', 'AUTH', 'RULES', 'CSV_SETS', 'write_csv', 'sha256', 'main']
EXPECTED_BLOCKS = ("h", "p", "pi", "b", "kv", "note", "row", "chk", "chks", "tbl", "ln", "sp", "pb")
REQUIRED_FORM_MARKERS = ("KH-10", "991.2101", "991.2193", "149.450")

def check_builder_alignment(builder_file: str = BUILDER_PATH) -> "list[str]":
    p = Path(builder_file)
    if not p.exists():
        return [f"missing builder: {p}"]
    text = p.read_text(encoding="utf-8", errors="replace")
    parsed = ast.parse(text)
    present = set()
    for n in parsed.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            present.add(n.name)
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    present.add(t.id)
    missing_syms = [s for s in EXPECTED_BUILDER_SYMBOLS if s not in present]
    missing_markers = [m for m in REQUIRED_FORM_MARKERS if m not in text]
    issues = []
    if missing_syms:
        issues.append(f"missing builder symbols: {missing_syms}")
    if missing_markers:
        issues.append(f"missing form markers: {missing_markers}")
    return issues


if __name__ == "__main__":
    for _i in check_builder_alignment():
        print('  [warn] builder alignment: ' + _i,
              file=__import__('sys').stderr)
    sys.exit(main())
