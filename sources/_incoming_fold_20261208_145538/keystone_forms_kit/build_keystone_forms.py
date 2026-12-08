#!/usr/bin/env python3
"""build_keystone_forms.py - Keystone Health printable forms (PDF + TXT + CSV).

Pure standard library (no pip installs). Works in Termux / proot-Debian.
Writes:   <out>/pdf/*.pdf   <out>/txt/*.txt   <out>/csv/*.csv   <out>/MANIFEST.sha256
Usage:    python3 build_keystone_forms.py [--out DIR] [--only KH-04]
Then:     python3 kh_forms_check.py verify DIR

Citation policy: only authorities listed in csv/kh_form_authorities.csv appear in
the letters. Known-bad citations (see FORBIDDEN) are never emitted; the build
fails if one slips in.
"""
import argparse
import csv
import hashlib
import os
import re
import sys

VERSION = "1.0.0"
FORMSET_DATE = "2026-12-03"
FOOT = ("Keystone Health forms v%s | formset %s | Information, not legal advice. "
        "Check each citation against the primary source." % (VERSION, FORMSET_DATE))

FORBIDDEN = [r"SB\s?1071", r"Act\s+252", r"28-725", r"29-8719",
             r"Bulletin\s+#?23-04", r"Notice\s+2023-04", r"\bHB\s?289\b"]

# --------------------------------------------------------------------------
# Helvetica / Helvetica-Bold advance widths for ASCII 32..126 (1000 units/em)
# --------------------------------------------------------------------------
_REG = ([278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278] +
        [556] * 10 +
        [278, 278, 584, 584, 584, 556, 1015] +
        [667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
         667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611] +
        [278, 278, 278, 469, 556, 333] +
        [556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
         556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500] +
        [334, 260, 334, 584])
_BLD = ([278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278] +
        [556] * 10 +
        [333, 333, 584, 584, 584, 611, 975] +
        [722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
         667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611] +
        [333, 278, 333, 584, 556, 333] +
        [556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
         611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500] +
        [389, 280, 389, 584])
assert len(_REG) == 95 and len(_BLD) == 95, (len(_REG), len(_BLD))
ALLOWED = set(chr(c) for c in range(32, 127)) | {"\u00a7"}


def tw(s, size, bold=False):
    tab = _BLD if bold else _REG
    t = 0
    for ch in s:
        o = ord(ch)
        t += tab[o - 32] if 32 <= o <= 126 else 556
    return t * size / 1000.0


def wrap(text, width, size, bold=False):
    lim = width * 0.985
    out = []
    for para in text.split("\n"):
        cur = ""
        for w in para.split(" "):
            cand = w if not cur else cur + " " + w
            if tw(cand, size, bold) <= lim:
                cur = cand
                continue
            if cur:
                out.append(cur)
            while tw(w, size, bold) > lim:
                k = len(w)
                while k > 1 and tw(w[:k], size, bold) > lim:
                    k -= 1
                out.append(w[:k])
                w = w[k:]
            cur = w
        out.append(cur)
    return out


def esc(s):
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


# --------------------------------------------------------------------------
# PDF layout
# --------------------------------------------------------------------------
PW, PH, MX = 612, 792, 54
CW = PW - 2 * MX
TOP, BOT = PH - 64, 62


def op_text(x, y, s, size=9.5, bold=False, ital=False, gray=None):
    font = "/F2" if bold else ("/F3" if ital else "/F1")
    g = ("%.2f g " % gray) if gray is not None else ""
    r = " 0 g" if gray is not None else ""
    return "%sBT %s %.1f Tf %.2f %.2f Td (%s) Tj ET%s" % (g, font, size, x, y, esc(s), r)


def op_line(x1, y1, x2, y2, w=0.5):
    return "%.2f w %.2f %.2f m %.2f %.2f l S" % (w, x1, y1, x2, y2)


def op_rect(x, y, w, h, w_line=0.5, fill=None):
    if fill is not None:
        return "%.2f g %.2f %.2f %.2f %.2f re f 0 g" % (fill, x, y, w, h)
    return "%.2f w %.2f %.2f %.2f %.2f re S" % (w_line, x, y, w, h)


class PdfDoc:
    def __init__(self, form_id):
        self.form_id = form_id
        self.pages = []
        self.ops = None
        self.y = TOP
        self.new_page()

    def new_page(self):
        self.ops = []
        self.pages.append(self.ops)
        self.ops.append(op_text(MX, PH - 34, "KEYSTONE HEALTH  |  Printable Forms", 8, True, gray=0.35))
        self.ops.append(op_text(PW - MX - tw(self.form_id, 8, True), PH - 34, self.form_id, 8, True, gray=0.35))
        self.ops.append(op_line(MX, PH - 40, PW - MX, PH - 40, 0.6))
        self.y = TOP

    def need(self, h):
        if self.y - h < BOT:
            self.new_page()

    # -- blocks ---------------------------------------------------------
    def title(self, fid, title):
        self.y -= 2
        self.ops.append(op_text(MX, self.y - 10, fid, 9, True, gray=0.4))
        self.y -= 14
        for ln in wrap(title, CW, 17, True):
            self.y -= 21
            self.ops.append(op_text(MX, self.y, ln, 17, True))
        self.y -= 6
        self.ops.append(op_line(MX, self.y, PW - MX, self.y, 1.4))
        self.y -= 10

    def h(self, text):
        self.need(78)
        self.y -= 8
        self.y -= 12
        self.ops.append(op_text(MX, self.y, text, 11, True))
        self.y -= 4
        self.ops.append(op_line(MX, self.y, PW - MX, self.y, 0.5))
        self.y -= 6

    def p(self, text, size=9.5, indent=0, bold=False, ital=False, after=5):
        lead = size * 1.3
        for ln in wrap(text, CW - indent, size, bold):
            self.need(lead + 2)
            self.y -= lead
            self.ops.append(op_text(MX + indent, self.y, ln, size, bold, ital))
        self.y -= after

    def block(self, lines):
        for ln in lines:
            self.p(ln, after=0)
        self.y -= 6

    def kv(self, key, value):
        lines = wrap(value, CW - 74, 9)
        self.need(12 * min(len(lines), 2) + 4)
        first = True
        for ln in lines:
            self.need(13)
            self.y -= 12
            if first:
                self.ops.append(op_text(MX, self.y, key, 9, True, gray=0.25))
                first = False
            self.ops.append(op_text(MX + 74, self.y, ln, 9))
        self.y -= 3

    def note(self, text):
        lines = wrap(text, CW - 16, 8.5)
        h = len(lines) * 11 + 10
        self.need(h + 6)
        self.y -= 4
        self.ops.append(op_rect(MX, self.y - h, CW, h, fill=0.94))
        self.ops.append(op_rect(MX, self.y - h, CW, h, 0.5))
        yy = self.y - 7
        for ln in lines:
            yy -= 11
            self.ops.append(op_text(MX + 8, yy + 3, ln, 8.5))
        self.y -= h + 6

    def row(self, fields):
        gap = 12
        tot = float(sum(w for _, w in fields))
        avail = CW - gap * (len(fields) - 1)
        self.need(32)
        x = MX
        for label, w in fields:
            wd = avail * w / tot
            if tw(label, 7.5) > wd:
                raise ValueError("field label too long for width: %r" % label)
            self.ops.append(op_text(x, self.y - 10, label, 7.5, gray=0.35))
            self.ops.append(op_line(x, self.y - 27, x + wd, self.y - 27, 0.6))
            x += wd + gap
        self.y -= 33

    def chk(self, text, indent=0):
        lines = wrap(text, CW - indent - 16, 9.5)
        self.need(len(lines) * 12.4 + 2)
        for i, ln in enumerate(lines):
            self.y -= 12.4
            if i == 0:
                self.ops.append(op_rect(MX + indent, self.y - 1, 8, 8, 0.7))
            self.ops.append(op_text(MX + indent + 14, self.y, ln, 9.5))
        self.y -= 3

    def tbl(self, cols, rows, rowh=22):
        tot = float(sum(w for _, w in cols))
        widths = [CW * w / tot for _, w in cols]
        if isinstance(rows, int):
            rows = [[""] * len(cols) for _ in range(rows)]

        def header():
            hl = max(len(wrap(n, wd - 8, 7.5, True)) for (n, _), wd in zip(cols, widths))
            hh = hl * 9 + 7
            self.need(hh + rowh + 6)
            x = MX
            for (n, _), wd in zip(cols, widths):
                self.ops.append(op_rect(x, self.y - hh, wd, hh, fill=0.88))
                self.ops.append(op_rect(x, self.y - hh, wd, hh, 0.5))
                yy = self.y - 3
                for ln in wrap(n, wd - 8, 7.5, True):
                    yy -= 9
                    self.ops.append(op_text(x + 4, yy, ln, 7.5, True))
                x += wd
            self.y -= hh

        self.y -= 2
        header()
        for r in rows:
            cells = [wrap(c, wd - 8, 8.5) if c else [] for c, wd in zip(r, widths)]
            rh = max([rowh] + [len(c) * 10.2 + 8 for c in cells])
            if self.y - rh < BOT:
                self.new_page()
                header()
            x = MX
            for c, wd in zip(cells, widths):
                self.ops.append(op_rect(x, self.y - rh, wd, rh, 0.5))
                yy = self.y - 3
                for ln in c:
                    yy -= 10.2
                    self.ops.append(op_text(x + 4, yy - 1, ln, 8.5))
                x += wd
            self.y -= rh
        self.y -= 8

    def ln(self, n, label=None, gap=19):
        self.need(n * gap + 26)
        if label:
            self.p(label, after=1)
        for _ in range(n):
            self.need(gap + 2)
            self.y -= gap
            self.ops.append(op_line(MX, self.y, PW - MX, self.y, 0.5))
        self.y -= 6

    def sp(self, pts):
        self.y -= pts

    def pb(self):
        self.new_page()


def render_pdf(form):
    d = PdfDoc(form["id"])
    d.title(form["id"], form["title"])
    for b in form["blocks"]:
        k = b[0]
        if k == "h":
            d.h(b[1])
        elif k == "p":
            d.p(b[1])
        elif k == "pi":
            d.p(b[1], indent=14)
        elif k == "b":
            d.block(b[1])
        elif k == "kv":
            d.kv(b[1], b[2])
        elif k == "note":
            d.note(b[1])
        elif k == "row":
            d.row(b[1])
        elif k == "chk":
            d.chk(b[1])
        elif k == "chks":
            for t in b[1]:
                d.chk(t)
        elif k == "tbl":
            d.tbl(b[1], b[2], *(b[3:] or ()))
        elif k == "ln":
            d.ln(b[1], b[2] if len(b) > 2 else None)
        elif k == "sp":
            d.sp(b[1])
        elif k == "pb":
            d.pb()
        elif k == "close":
            d.need(125)
            d.p("Sincerely,")
            d.sp(8)
            d.row([("Signature", 3), ("Date", 1)])
            d.row([("Printed name", 3), ("Phone / email", 2)])
        else:
            raise ValueError("unknown block %r" % (k,))
    return d.pages


def write_pdf(path, pages, title, footers):
    """pages: list of op-lists; footers: list of right-hand footer strings."""
    out = bytearray()
    offs = {}

    def add(num, body):
        offs[num] = len(out)
        out.extend(("%d 0 obj\n" % num).encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    out.extend(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    n = len(pages)
    first = 7
    kids = " ".join("%d 0 R" % (first + 2 * i + 1) for i in range(n))
    add(1, b"<< /Type /Catalog /Pages 2 0 R >>")
    add(2, ("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, n)).encode("ascii"))
    for num, name in ((3, "Helvetica"), (4, "Helvetica-Bold"), (5, "Helvetica-Oblique")):
        add(num, ("<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>" % name).encode("ascii"))
    add(6, ("<< /Title (%s) /Producer (build_keystone_forms.py %s) >>" % (esc(title), VERSION)).encode("cp1252"))
    for i, ops in enumerate(pages):
        right = footers[i]
        fs = 7.0
        while tw(FOOT, fs) + tw(right, fs, True) + 14 > CW and fs > 5:
            fs -= 0.25
        allops = list(ops) + [
            op_line(MX, 48, PW - MX, 48, 0.4),
            op_text(MX, 37, FOOT, fs, gray=0.35),
            op_text(PW - MX - tw(right, fs, True), 37, right, fs, True, gray=0.35),
        ]
        stream = "\n".join(allops).encode("cp1252")
        cid, pid = first + 2 * i, first + 2 * i + 1
        add(cid, ("<< /Length %d >>\nstream\n" % len(stream)).encode("ascii") + stream + b"\nendstream")
        add(pid, ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R "
                  "/F2 4 0 R /F3 5 0 R >> >> /Contents %d 0 R >>" % cid).encode("ascii"))
    xref = len(out)
    total = first + 2 * n
    out.extend(("xref\n0 %d\n" % total).encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for num in range(1, total):
        out.extend(("%010d 00000 n \n" % offs[num]).encode("ascii"))
    out.extend(("trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (total, xref)).encode("ascii"))
    with open(path, "wb") as f:
        f.write(bytes(out))


# --------------------------------------------------------------------------
# TXT rendering (78 columns)
# --------------------------------------------------------------------------
TW = 78


def render_txt(form):
    L = []
    L.append("=" * TW)
    L.append("%s  %s" % (form["id"], form["title"].upper()))
    L.append("=" * TW)

    def wr(text, ind=0, hang=0, width=TW):
        lines = wrap(text, 1000, 10) if False else None  # placeholder to keep linters quiet
        import textwrap
        return textwrap.wrap(text, width=width, initial_indent=" " * ind,
                             subsequent_indent=" " * (ind + hang), break_long_words=True) or [""]

    for b in form["blocks"]:
        k = b[0]
        if k == "h":
            L.append("")
            L.append(b[1].upper())
            L.append("-" * len(b[1]))
        elif k == "p":
            L.extend(wr(b[1]))
            L.append("")
        elif k == "pi":
            L.extend(wr(b[1], 4))
            L.append("")
        elif k == "b":
            L.extend(b[1])
            L.append("")
        elif k == "kv":
            L.extend(wr("%s: %s" % (b[1], b[2]), 0, 4))
        elif k == "note":
            L.extend(wr("NOTE: " + b[1], 0, 6))
            L.append("")
        elif k == "row":
            for label, _ in b[1]:
                L.append(("%s: " % label) + "_" * max(8, 60 - len(label)))
            L.append("")
        elif k == "chk":
            L.extend(wr("[ ] " + b[1], 0, 4))
        elif k == "chks":
            for t in b[1]:
                L.extend(wr("[ ] " + t, 0, 4))
            L.append("")
        elif k == "tbl":
            cols, rows = b[1], b[2]
            tot = float(sum(w for _, w in cols))
            cw = [max(5, int((TW - 3 * (len(cols) - 1)) * w / tot)) for _, w in cols]
            if isinstance(rows, int):
                rows = [[""] * len(cols) for _ in range(rows)]
            import textwrap

            def cell_lines(txt, w):
                return textwrap.wrap(txt, w, break_long_words=True) or [""]

            hdr = [cell_lines(n, w) for (n, _), w in zip(cols, cw)]
            hl = max(len(x) for x in hdr)
            for i in range(hl):
                L.append(" | ".join((x[i] if i < len(x) else "").ljust(w) for x, w in zip(hdr, cw)).rstrip())
            L.append("-+-".join("-" * w for w in cw))
            for r in rows:
                cl = [cell_lines(c, w) for c, w in zip(r, cw)]
                n = max(2, max(len(x) for x in cl))
                for i in range(n):
                    L.append(" | ".join((x[i] if i < len(x) else "").ljust(w) for x, w in zip(cl, cw)).rstrip())
                L.append("-+-".join("-" * w for w in cw))
            L.append("")
        elif k == "ln":
            if len(b) > 2 and b[2]:
                L.append(b[2])
            for _ in range(b[1]):
                L.append("")
                L.append("_" * TW)
            L.append("")
        elif k in ("sp", "pb"):
            L.append("")
        elif k == "close":
            L.extend(["Sincerely,", "", "Signature: " + "_" * 40 + "  Date: " + "_" * 12,
                      "Printed name: " + "_" * 30, "Phone / email: " + "_" * 30, ""])
    L.append("-" * TW)
    import textwrap
    L.extend(textwrap.wrap(FOOT, TW))
    return "\n".join(x.rstrip() for x in L) + "\n"


# --------------------------------------------------------------------------
# FORM CONTENT
# --------------------------------------------------------------------------
H = lambda t: ("h", t)
P = lambda t: ("p", t)
PI = lambda t: ("pi", t)
B = lambda *ls: ("b", list(ls))
KV = lambda k, v: ("kv", k, v)
NOTE = lambda t: ("note", t)
ROW = lambda *f: ("row", list(f))
CHK = lambda t: ("chk", t)
CHKS = lambda *t: ("chks", list(t))
TBL = lambda cols, rows, *rest: ("tbl", cols, rows) + tuple(rest)
LN = lambda n, label=None: ("ln", n, label)
SP = lambda n: ("sp", n)
PB = ("pb",)
CLOSE = ("close",)

SENDER = B("[Your name]", "[Street address]", "[City, PA ZIP]", "[Phone]  |  [Email]", "[Date]")
SIGN = [ROW(("Signature", 3), ("Date", 1)), ROW(("Printed name", 3), ("Phone / email", 2))]

PHONES = [
    ["PA Insurance Department, Consumer Services", "1-877-881-6388 (TTY/TDD 717-783-3898)",
     "Complaints and questions. Confirm at pa.gov/agencies/insurance."],
    ["Pennie (state marketplace)", "1-844-844-8040", "Enrollment and plan help. Confirm at pennie.com."],
    ["Federal No Surprises Help Desk", "1-800-985-3059", "Confirm at cms.gov/nosurprises."],
    ["PA Health Law Project helpline", "1-800-274-3258",
     "Free help if you lost Medicaid or think a coverage decision was wrong."],
]


def build_forms():
    forms = []

    # ---------------------------------------------------------------- IDX
    forms.append(dict(
        id="KH-IDX", title="Start Here: Which Form Do I Use?", slug="START_HERE",
        use_when="Choosing the right form", send_to="Not sent", auth=[],
        blocks=[
            KV("What this is", "Printable Pennsylvania patient forms: call logs, letters, worksheets and trackers. "
                               "Print, fill in the [BRACKETS] and blanks, and keep a copy of everything you send."),
            H("Pick your situation"),
            TBL([("Situation", 3), ("Use these forms", 2.3)], [
                ["Starting a case or organizing papers", "KH-00 cover sheet, KH-11 log"],
                ["Before a procedure: confirm network status and your cost", "KH-01"],
                ["A bill arrived and it does not match the EOB", "KH-02, KH-03. If it looks like balance billing: KH-07 and KH-08"],
                ["The insurer denied a claim or service", "KH-04 internal appeal, then KH-05 (PA external review, 4-month clock)"],
                ["A drug is not covered or needs an exception", "KH-06"],
                ["Out-of-network bill after emergency care, or from an out-of-network provider at an in-network facility",
                 "KH-07 (to provider) and KH-08 (to insurer)"],
                ["A collection agency contacted you", "KH-09, in writing, inside the validation period (30 days from receipt). Do not ignore it."],
                ["The plan or provider will not fix it", "KH-10 complaint to the PA Insurance Department"],
            ], 24),
            H("Before you start"),
            CHK("I know my plan type (insurance card or plan documents): individual/Pennie, fully insured employer, "
                "self-funded employer (ERISA), Medicare, or Medicaid."),
            NOTE("Plan type matters. Pennsylvania's state external review (Act 146 of 2022) covers state-regulated plans, "
                 "not self-funded employer plans. Self-funded employer plans follow federal ERISA claim rules and a federal "
                 "external review process. This kit does not cover Medicare or Medicaid appeals."),
            H("Rules this kit follows"),
            PI("- Letters cite only authorities that were checked against a primary source on %s. The list, with "
               "tiers and sources, is in csv/kh_form_authorities.csv." % FORMSET_DATE),
            PI("- [BRACKETS] mean fill something in or delete the line."),
            PI("- Take deadlines from your own letters first. The dates in this kit are shortcuts, not substitutes."),
            PI("- Send by a method that leaves proof (certified mail with return receipt, or a portal message you "
               "save). Log it in KH-11."),
            PI("- Phone numbers below were not re-checked on %s. Confirm before you rely on them." % FORMSET_DATE),
            H("Key phone numbers"),
            TBL([("Who", 2), ("Number", 2), ("Note", 3)], PHONES, 24),
            H("Forms in this kit"),
            TBL([("ID", 0.7), ("Form", 3.5), ("Goes to", 1.6)], [
                ["KH-00", "Case File Cover Sheet", "Your folder"],
                ["KH-01", "Verification of Benefits (VoB) Call Record", "Your folder"],
                ["KH-02", "Itemized Bill and Billing Records Request", "Provider billing office"],
                ["KH-03", "EOB vs. Bill Reconciliation Worksheet", "Your folder"],
                ["KH-04", "Internal Appeal Letter", "Insurer appeals address"],
                ["KH-05", "Pennsylvania External Review Checklist", "PA Insurance Department"],
                ["KH-06", "Prescription Formulary Exception Request", "Insurer / pharmacy benefit manager"],
                ["KH-07", "No Surprises Act Balance-Bill Dispute", "Provider or facility"],
                ["KH-08", "No Surprises Act Reprocessing Request", "Insurer"],
                ["KH-09", "Debt Dispute and Validation Request", "Collection agency"],
                ["KH-10", "PA Insurance Department Complaint Worksheet", "PA Insurance Department"],
                ["KH-11", "Correspondence and Deadline Log", "Your folder"],
            ], 18),
        ]))

    # ---------------------------------------------------------------- 00
    forms.append(dict(
        id="KH-00", title="Case File Cover Sheet", slug="Case_File_Cover_Sheet",
        use_when="Start of any billing, claim or coverage problem", send_to="Not sent; top of your case folder",
        auth=["A18"],
        blocks=[
            KV("Use when", "Start of any billing, claim or coverage problem. Keep this sheet on top of the case folder."),
            KV("Keep", "Private. Do not email this sheet; it holds your member ID."),
            H("1. Case"),
            ROW(("Case ID (example: KH-2026-001)", 2), ("Date opened", 1)),
            ROW(("Patient name", 2), ("Person handling this (if not the patient)", 2)),
            H("2. Plan"),
            ROW(("Insurance company", 2), ("Plan name", 2)),
            ROW(("Member ID", 1), ("Group number", 1), ("Customer service phone", 1)),
            P("Plan type (check one):"),
            CHKS("Individual or Pennie plan (state-regulated)",
                 "Employer plan, fully insured (state-regulated)",
                 "Employer plan, self-funded (ERISA: federal claim rules; ask HR or the insurer if unsure)",
                 "Medicare or Medicaid (different appeal rights; this kit does not cover them)"),
            NOTE("Plan type decides the appeal route. Pennsylvania's state external review (Act 146 of 2022) covers "
                 "state-regulated plans. Self-funded employer plans use federal ERISA claim rules and a federal "
                 "external review process."),
            H("3. What is wrong"),
            CHKS("Claim denied or underpaid", "Prior authorization denied", "Bill is higher than the EOB, or a surprise bill",
                 "Collection notice received", "Drug not covered", "Provider or network status was wrong",
                 "Other: ________________________________________"),
            ROW(("Provider or facility", 2), ("Date(s) of service", 1)),
            ROW(("Amount in dispute $", 1), ("Claim / account / reference numbers", 2)),
            H("4. Key dates"),
            TBL([("Event", 3), ("Date on document", 1.3), ("Deadline", 1.3), ("Done", 0.6)], 8),
            NOTE("Copy deadlines from your letters first. Reference shortcuts are in csv/kh_deadline_rules.csv."),
            H("5. Documents in the folder"),
            CHKS("Denial letter(s) and plan decision letters", "EOB(s)", "Itemized bill(s) and statements",
                 "Plan documents (Evidence of Coverage / Summary Plan Description)",
                 "Call records (KH-01) and correspondence log (KH-11)",
                 "Letters sent, with certified-mail receipts or portal confirmations",
                 "Doctor letters and medical records that support the claim",
                 "Collection notices (keep the envelope or the postmark date)"),
            NOTE("Send copies, never originals."),
        ]))

    # ---------------------------------------------------------------- 01
    forms.append(dict(
        id="KH-01", title="Verification of Benefits (VoB) Call Record", slug="VoB_Call_Record",
        use_when="Before non-emergency care", send_to="Not sent; keep in folder", auth=[],
        blocks=[
            KV("Use when", "Before non-emergency care, to confirm network status, coverage and your likely cost."),
            KV("Keep", "A verbal answer is not a guarantee of payment. The reference number and a written follow-up "
                       "are your evidence."),
            H("1. Call details"),
            ROW(("Date", 1), ("Time started", 1), ("Time ended", 1)),
            ROW(("Insurance company", 2), ("Number dialed", 1.5)),
            ROW(("Agent name or ID", 2), ("Call reference number", 2)),
            CHKS("I asked whether the call is recorded and asked for a reference number",
                 "I asked for written confirmation of the answers below (portal message, letter or email)"),
            H("2. The service"),
            ROW(("Provider name", 2), ("Provider NPI", 1)),
            ROW(("Facility name", 2), ("Facility NPI", 1)),
            ROW(("CPT / HCPCS code(s)", 2), ("Diagnosis (if known)", 1.5)),
            ROW(("Planned date of service", 1), ("Setting (office, outpatient, inpatient, ER)", 2)),
            H("3. Questions to ask (write each answer)"),
            TBL([("Question", 3.4), ("Answer", 2), ("Notes", 1.6)], [
                ["Is the provider in-network for my plan today? (name, NPI)", "", ""],
                ["Is the facility in-network? (name, NPI)", "", ""],
                ["Will anesthesia, pathology, radiology and assistants at this facility be in-network? How do I confirm each?", "", ""],
                ["Is each CPT/HCPCS code covered? Any limits (visits, frequency, site of care)?", "", ""],
                ["Is prior authorization or a referral required? Number and date approved", "", ""],
                ["Deductible remaining (individual / family)", "", ""],
                ["Out-of-pocket maximum remaining (individual / family)", "", ""],
                ["Coinsurance % or copay for this service", "", ""],
                ["Separate facility or outpatient fees? Who bills them?", "", ""],
                ["Will you send written confirmation? Where and by when?", "", ""],
            ], 30),
            H("4. Planning estimate of your cost"),
            NOTE("Planning model only. Your EOB controls. Copays and plan-specific rules can change the result. "
                 "Formula: let D = the lesser of A and B. Cost = D + (C x (A - D)), capped at E."),
            ROW(("A. Allowed amount quoted $", 1), ("B. Deductible remaining $", 1), ("C. Coinsurance %", 1)),
            ROW(("D. Lesser of A and B $", 1), ("E. Out-of-pocket max remaining $", 1), ("Estimated cost (capped at E) $", 1.2)),
            H("5. Close-out"),
            CHKS("I wrote down the agent name or ID and the reference number",
                 "I followed up in writing with a summary of the answers",
                 "I entered this call in the KH-11 log"),
        ]))

    # ---------------------------------------------------------------- 02
    forms.append(dict(
        id="KH-02", title="Itemized Bill and Billing Records Request", slug="Itemized_Bill_Request",
        use_when="A bill has no line-item detail, or does not match the EOB", send_to="Provider or facility billing office",
        auth=["A13"],
        blocks=[
            KV("Use when", "A bill or statement has no line-item detail, or does not match your EOB."),
            KV("Send to", "The provider's billing office. For hospital bills, also the hospital's patient financial services."),
            KV("Authority", "HIPAA right of access to billing records (45 CFR 164.524; 45 CFR 164.501)."),
            KV("Keep", "A copy of the letter and proof of delivery. Log it in KH-11."),
            SP(6),
            SENDER,
            B("[Provider or facility name]", "Attn: Billing Department", "[Address]", "[City, State ZIP]"),
            P("RE: Request for itemized statement and billing records"),
            B("Account / statement number: [ACCOUNT NUMBER]", "Patient: [PATIENT NAME]",
              "Date(s) of service: [DATES]", "Amount billed to me: $[AMOUNT]"),
            P("To the Billing Department:"),
            P("I am requesting a complete itemized statement and the billing records for the account above. For every "
              "line, please include: the date of service; CPT/HCPCS code and modifiers; revenue code (facility bills); "
              "description; units; place of service; the billed charge; each payment, contractual adjustment and "
              "write-off; the insurer(s) billed, with claim numbers and dates submitted; the names and NPIs of the "
              "rendering and billing providers; and the current patient balance with the calculation."),
            P("Please also send: (1) a copy of each claim submitted to my insurer (UB-04 or CMS-1500); (2) the "
              "insurer's remittance or EOB for this account; and (3) a statement of your network status with my plan "
              "on the date of service."),
            P("Billing records are part of the designated record set under HIPAA. I am requesting access to them "
              "under 45 CFR 164.524 and ask for a response within 30 days. Please send electronic copies if "
              "available. If you charge a copy fee, please tell me the amount before you send the records."),
            P("While I review these records, please place the account on hold, do not refer it to collections, and "
              "do not report it to a credit bureau. Please confirm the hold in writing."),
            CLOSE,
            P("Enclosures: [copy of the statement you received] [copy of the EOB]"),
        ]))

    # ---------------------------------------------------------------- 03
    forms.append(dict(
        id="KH-03", title="EOB vs. Bill Reconciliation Worksheet", slug="EOB_vs_Bill_Worksheet",
        use_when="Comparing a provider bill with the insurer's EOB", send_to="Not sent; keep in folder", auth=[],
        blocks=[
            KV("Use when", "Compare each provider bill with the insurer's EOB for the same service, line by line."),
            KV("Keep", "One worksheet per claim. Attach the EOB and the bill."),
            SP(6),
            ROW(("Case ID", 1), ("EOB claim number", 1.4), ("Provider", 2), ("Date of service", 1)),
            H("Line comparison"),
            TBL([("Line", 0.5), ("CPT / HCPCS", 1), ("Billed $", 1), ("EOB allowed $", 1), ("Plan paid $", 1),
                 ("EOB patient resp. $", 1.1), ("Provider bill to me $", 1.1), ("Bill minus EOB $", 1.1)], 6, 20),
            ROW(("Total EOB patient responsibility $", 1), ("Total provider bill to me $", 1), ("Total difference $", 1)),
            H("Flags (check all that apply)"),
            CHKS("The provider's bill to me is higher than the EOB patient responsibility (possible balance billing)",
                 "The same CPT/HCPCS code appears twice on one date (possible duplicate; ask the provider to explain)",
                 "A service is billed separately that looks like part of another billed service (ask the provider to "
                 "explain; do not assume)",
                 "An out-of-network provider appears on a visit to an in-network facility (go to KH-07 and KH-08)",
                 "Emergency care was processed as out-of-network (go to KH-07 and KH-08)",
                 "Deductible or out-of-pocket totals on this EOB do not match earlier EOBs",
                 "The claim was denied (go to KH-04)",
                 "Service dates, provider or services do not match the care I received",
                 "A collection notice arrived (go to KH-09; watch the 30-day clock)"),
            NOTE("This worksheet compares your own documents with each other. It does not use Medicare fee-schedule "
                 "benchmarks; those need a locality- and year-specific lookup and are UNVERIFIED in this kit."),
            H("Next step"),
            ROW(("Action I will take", 3), ("Form used", 1), ("Date sent", 1)),
        ]))

    # ---------------------------------------------------------------- 04
    forms.append(dict(
        id="KH-04", title="Internal Appeal Letter (Claim or Service Denial)", slug="Internal_Appeal_Letter",
        use_when="The insurer denied a claim, prior authorization or service", send_to="Appeals address on the denial letter",
        auth=["A01", "A04", "A08", "A18"],
        blocks=[
            KV("Use when", "The insurer denied a claim, a prior authorization or a service."),
            KV("Send to", "The appeals address printed on your denial letter."),
            KV("Deadline", "Use the date printed on your denial letter. Group health plans must allow at least 180 days "
                           "from receipt of the denial to appeal (29 CFR 2560.503-1(h))."),
            KV("Authority", "Act 146 of 2022 (state external review rights); ERISA 29 U.S.C. 1133 and 29 CFR 2560.503-1 "
                            "(employer plans)."),
            P("Plan type (check one):"),
            CHKS("Individual, Pennie or fully insured plan (Pennsylvania rules apply)",
                 "Self-funded employer plan (ERISA; Pennsylvania's external review does not apply)"),
            SP(4),
            SENDER,
            B("[Insurance company]", "Attn: Appeals Department", "[Appeals address from the denial letter]"),
            P("RE: Internal appeal of denial"),
            B("Patient: [PATIENT NAME]    Member ID: [MEMBER ID]", "Claim / authorization number: [NUMBER]",
              "Date(s) of service: [DATES]    Provider: [PROVIDER]", "Date of denial letter: [DATE]",
              "Reason given for denial: [REASON STATED IN THE LETTER]"),
            P("To the Appeals Department:"),
            P("I am appealing the denial described above and ask for a full and fair review. Please treat this letter as "
              "my formal request for internal review and reconsideration."),
            P("Reason for appeal (check all that apply and complete):"),
            CHKS("The service is medically necessary. My physician's statement is enclosed.",
                 "The claim was processed incorrectly. Explain: [EXPLANATION]",
                 "Prior authorization was obtained or was not required. Reference: [NUMBER OR DATE]",
                 "The service is covered under my plan. Plan section and page: [SECTION / PAGE]",
                 "Other: [EXPLANATION]"),
            P("[Quote or summarize the plan's definition of medical necessity and explain how this service meets it. "
              "Attach your doctor's letter.]"),
            P("Please send me, free of charge: the specific plan provisions and clinical criteria used to decide my "
              "claim; the name and credentials of the reviewer(s) consulted; and all documents and records relevant to "
              "my claim. For a denial based on medical judgment, I ask that the review be done by a qualified "
              "clinician who was not involved in the first decision."),
            P("If you uphold the denial, please give me the specific reasons, the plan provisions you relied on, and "
              "instructions for further review. If my plan is regulated by Pennsylvania, I reserve my right to request "
              "an independent external review through the Pennsylvania Insurance Department under Act 146 of 2022. "
              "Please send your decision within the time limit that applies to my claim."),
            CLOSE,
            P("Enclosures (check all that apply):"),
            CHKS("Denial letter", "EOB", "Physician letter of medical necessity", "Relevant medical records",
                 "Prior authorization approval", "Plan section excerpts", "Other: [LIST]"),
        ]))

    # ---------------------------------------------------------------- 05
    forms.append(dict(
        id="KH-05", title="Pennsylvania External Review Checklist", slug="PA_External_Review_Checklist",
        use_when="The plan issued a Final Adverse Benefit Determination letter", send_to="PA Insurance Department",
        auth=["A01", "A02", "A03", "A09", "A18"],
        blocks=[
            KV("Use when", "Your plan issued a 'Final Adverse Benefit Determination' letter (its answer to your internal "
                           "appeal) and you want an independent review."),
            KV("Deadline", "Within four months of the date on that letter (PID)."),
            KV("Who", "Individual, Pennie and fully insured plans. Self-funded employer plans use a federal external review "
                      "process instead. Federal rules require at least four months from the denial notice; use the date "
                      "in your letter."),
            KV("Authority", "Act 146 of 2022, effective January 1, 2024."),
            H("1. Eligibility check"),
            CHKS("I have the Final Adverse Benefit Determination letter",
                 "My plan is individual, Pennie or fully insured (not self-funded employer, not Medicare)",
                 "I am inside the four-month window"),
            ROW(("Date printed on the letter", 1), ("Four-month deadline (write it here)", 1)),
            H("2. Gather"),
            CHKS("The Final Adverse Benefit Determination letter", "Insurance card, front and back",
                 "Medical records or materials that show why the service should be covered",
                 "A letter from the treating physician", "Your internal appeal and the plan's decisions"),
            H("3. Submit (PID lists these ways)"),
            PI("Online: iro.insurance.pa.gov"),
            PI("Email: RA-IN-ExternalReview@pa.gov    Fax: 717-231-7960"),
            PI("Mail: Pennsylvania Insurance Department, Attn: Bureau of Managed Care, 1311 Strawberry Square, "
               "Harrisburg, PA 17120"),
            NOTE("Use the current PID request form from the PID page; this checklist does not replace it. If your "
                 "life or health is at risk, PID describes an expedited process that needs a physician certification "
                 "form."),
            H("4. After you file"),
            ROW(("Date submitted", 1), ("Method", 1), ("Confirmation / reference #", 1.5)),
            ROW(("Decision date PID told me to expect", 2), ("Date decision received", 1)),
            CHKS("I entered the filing in the KH-11 log",
                 "If the plan or provider also acted wrongly, I started a complaint (KH-10)"),
        ]))

    # ---------------------------------------------------------------- 06
    forms.append(dict(
        id="KH-06", title="Prescription Formulary Exception Request", slug="Formulary_Exception_Request",
        use_when="A needed drug is excluded, non-preferred or step-limited", send_to="Insurer or its pharmacy benefit manager",
        auth=[],
        blocks=[
            KV("Use when", "A drug your prescriber ordered is excluded, non-preferred, or blocked by step therapy."),
            KV("Send to", "The insurer or pharmacy benefit manager (see your card or the denial notice)."),
            KV("Deadline", "Use the timeline printed in the denial notice. Exception timelines vary by plan "
                           "[UNVERIFIED]: ask the plan for its exception procedure."),
            SP(4),
            SENDER,
            B("[Insurer / pharmacy benefit manager]", "Attn: Formulary Exceptions", "[Address or fax]"),
            P("RE: Request for formulary exception"),
            B("Patient: [PATIENT NAME]    Member ID: [MEMBER ID]", "Drug requested: [NAME, STRENGTH, DOSE]",
              "Diagnosis: [DIAGNOSIS]", "Prescriber: [NAME]    NPI: [NPI]    Phone: [PHONE]"),
            P("I request an exception so that the drug above is covered. Please process this request as:"),
            CHKS("Standard", "Expedited (the prescriber certifies that waiting could seriously harm the patient)"),
            P("Reason for the exception (check all that apply and complete):"),
            CHKS("Contraindication or adverse reaction to formulary alternatives. Drug, dates, reaction: [DETAILS]",
                 "The formulary alternatives are not clinically equivalent. The requested drug is the standard of care "
                 "for this condition. Guideline or source: [CITATION]",
                 "The patient is stable on the requested drug and switching poses a clinical risk. Explain: [DETAILS]",
                 "Step therapy has already been met. Drugs tried, dates, outcome: [DETAILS]"),
            P("Please send your decision in writing, with the specific reasons and the steps to appeal."),
            H("Prescriber statement"),
            P("I certify that the information above is accurate and that the requested drug is medically necessary "
              "for this patient."),
            ROW(("Prescriber signature", 3), ("Date", 1)),
            ROW(("Printed name", 3), ("NPI", 1.5)),
            ROW(("Patient signature (optional)", 3), ("Date", 1)),
        ]))

    # ---------------------------------------------------------------- 07
    forms.append(dict(
        id="KH-07", title="No Surprises Act Balance-Bill Dispute (to Provider)", slug="NSA_Balance_Bill_Dispute",
        use_when="Billed more than in-network cost sharing", send_to="Provider or facility billing office",
        auth=["A05", "A06", "A19"],
        blocks=[
            KV("Use when", "A provider or facility billed you more than your in-network cost sharing for (a) emergency "
                           "services, or (b) non-emergency services by an out-of-network provider at an in-network "
                           "facility."),
            KV("Authority", "No Surprises Act (Consolidated Appropriations Act, 2021, Division BB, Title I): PHS Act "
                            "sections 2799B-1 and 2799B-2; 45 CFR 149.410 and 149.420."),
            KV("Send to", "The billing office on the bill. Send KH-08 to your insurer at the same time."),
            H("Before you send, check"),
            CHKS("The care was emergency services, OR it was non-emergency care by an out-of-network provider (for "
                 "example anesthesia, pathology, radiology or an assistant) at an in-network hospital, outpatient "
                 "department or surgical center",
                 "I did not sign a notice-and-consent form to give up these protections (if I did, attach it and "
                 "check it against the rules)",
                 "My EOB shows my cost sharing is $__________ and the provider billed me $__________"),
            NOTE("Ground ambulance is not covered by these provider protections (per PID; confirm). Some exceptions "
                 "apply where proper notice and consent were given."),
            NOTE("Page 2 is the letter. Mail page 2 only; keep page 1 in your folder."),
            PB,
            SENDER,
            B("[Provider or facility]", "Attn: Billing Department", "[Address]", "[City, State ZIP]"),
            P("RE: Balance-billing dispute under the No Surprises Act"),
            B("Account number: [ACCOUNT NUMBER]", "Patient: [PATIENT NAME]", "Date(s) of service: [DATES]",
              "Facility where care was provided: [FACILITY]"),
            P("To the Billing Department:"),
            P("I received the bill referenced above. The services were [ ] emergency services [ ] non-emergency "
              "services provided by an out-of-network provider at an in-network facility. My insurer's EOB (enclosed) "
              "shows my cost sharing for these services is $[AMOUNT]. You billed me $[AMOUNT], which is $[AMOUNT] "
              "more."),
            P("Under the No Surprises Act, a provider may not bill a patient more than the in-network cost-sharing "
              "amount for these services unless an exception applies and the patient was given proper notice and "
              "gave written consent. I did not receive or sign such a notice and consent [or: attached is a copy of "
              "what I was given]."),
            P("I ask that you: (1) reissue my statement for no more than the in-network cost-sharing amount on my EOB; "
              "(2) refund any amount I paid above that amount; (3) stop collection activity and do not report this "
              "account to a credit bureau while this is resolved; and (4) confirm in writing within 30 days."),
            P("If this is not resolved, I may file complaints with the federal No Surprises Help Desk "
              "(1-800-985-3059) and the Pennsylvania Insurance Department."),
            CLOSE,
            P("Enclosures: [EOB] [bill] [notice and consent form, if any]"),
        ]))

    # ---------------------------------------------------------------- 08
    forms.append(dict(
        id="KH-08", title="No Surprises Act Reprocessing Request (to Insurer)", slug="NSA_Insurer_Reprocessing",
        use_when="Claim processed with out-of-network cost sharing for protected care", send_to="Insurer claims or appeals address",
        auth=["A05", "A07"],
        blocks=[
            KV("Use when", "Your insurer applied out-of-network cost sharing (or denied the claim) for emergency care or "
                           "for an out-of-network provider at an in-network facility."),
            KV("Authority", "No Surprises Act (Consolidated Appropriations Act, 2021, Division BB, Title I). Cost sharing "
                            "for these services must be no higher than in-network and must count toward your in-network "
                            "deductible and out-of-pocket maximum (CMS)."),
            KV("Send to", "The claims or appeals address on your EOB. Send KH-07 to the provider at the same time."),
            SP(4),
            SENDER,
            B("[Insurance company]", "Attn: Claims / Appeals", "[Address]"),
            P("RE: Request to reprocess claim under the No Surprises Act"),
            B("Patient: [PATIENT NAME]    Member ID: [MEMBER ID]", "Claim number(s): [NUMBERS]",
              "Date(s) of service: [DATES]    Provider / facility: [NAMES]"),
            P("To the Claims Department:"),
            P("The claim above was processed with cost sharing of $[AMOUNT] [or: was denied]. The services were "
              "[ ] emergency services [ ] non-emergency services by an out-of-network provider at an in-network "
              "facility. I believe the No Surprises Act applies."),
            P("Please reprocess the claim applying in-network cost sharing, and count my payments toward my in-network "
              "deductible and out-of-pocket maximum. Please send me:"),
            CHKS("A corrected EOB showing my cost-sharing amount",
                 "How that amount was calculated, and whether the provider was treated as in-network or out-of-network",
                 "Confirmation that the provider has been paid or notified of the corrected amount",
                 "Confirmation that my deductible and out-of-pocket totals were updated",
                 "The date by which you will respond"),
            CHK("Please also treat this letter as an internal appeal of any denial (see KH-04 for what to attach)."),
            CLOSE,
            P("Enclosures: [EOB] [provider bill] [KH-07 letter, if sent]"),
        ]))

    # ---------------------------------------------------------------- 09
    forms.append(dict(
        id="KH-09", title="Debt Dispute and Validation Request (to Collector)", slug="Debt_Validation_Request",
        use_when="A collection agency contacted you about a medical bill", send_to="Address for disputes on the validation notice",
        auth=["A05", "A10", "A11", "A12"],
        blocks=[
            KV("Use when", "A collection agency contacted you about a medical bill."),
            KV("Deadline", "Send this in writing inside the validation period. It ends 30 days after you receive (or "
                           "are assumed to receive) the validation notice. The notice should print the end date "
                           "(12 CFR 1006.34). Do not ignore it."),
            KV("Authority", "Fair Debt Collection Practices Act, 15 U.S.C. 1692g; Regulation F, 12 CFR 1006.34 and "
                            "1006.38; Pennsylvania Fair Credit Extension Uniformity Act, 73 P.S. 2270.1 et seq."),
            KV("Send", "Certified mail, return receipt. Keep the receipt and a copy. Log it in KH-11."),
            H("Dates (fill in first)"),
            ROW(("Date I received the first notice", 1), ("Validation period end date on notice", 1), ("Date I mailed this", 1)),
            NOTE("Page 2 is the letter. Mail page 2 only; keep page 1 in your folder."),
            PB,
            SENDER,
            B("[Collection agency]", "[Address for disputes, from the validation notice]"),
            P("RE: Dispute of debt and request for validation"),
            B("Reference / account number: [NUMBER]", "Original creditor named: [NAME]", "Amount claimed: $[AMOUNT]"),
            P("To the Collections Department:"),
            P("I dispute this debt in writing [ ] in full [ ] in part (amount disputed: $[AMOUNT]) and ask for "
              "verification under 15 U.S.C. 1692g and 12 CFR 1006.34 and 1006.38. Reason (check all that apply):"),
            CHKS("I do not recognize this debt",
                 "My insurance should have paid, or the amount is wrong",
                 "The amount is more than my in-network cost sharing (No Surprises Act protections may apply)",
                 "I have not received an itemized bill from the provider",
                 "Other: [EXPLANATION]"),
            P("Please send me: the name and address of the original creditor; an itemization of the debt (balance, "
              "interest, fees, payments and credits); and a copy of the provider's itemized bill showing dates of "
              "service and CPT/HCPCS codes. Please stop collection on the disputed amount until you have provided "
              "verification, and please do not report the debt to a credit bureau until then."),
            P("Please communicate with me in writing only, at the address above."),
            P("This letter is not an acknowledgment that the debt is valid and is not a promise to pay."),
            CLOSE,
            NOTE("In Pennsylvania, a debt collector's violation of the federal law is also a violation of the state "
                 "Fair Credit Extension Uniformity Act (73 P.S. 2270.4(a)), and the state act also covers creditors. "
                 "Problems can be reported to the Pennsylvania Office of Attorney General (attorneygeneral.gov) and "
                 "the CFPB (consumerfinance.gov/complaint)."),
        ]))

    # ---------------------------------------------------------------- 10
    forms.append(dict(
        id="KH-10", title="PA Insurance Department Complaint Worksheet", slug="PID_Complaint_Worksheet",
        use_when="The plan or provider will not fix the problem", send_to="PA Insurance Department",
        auth=["A01", "A04", "A05", "A06", "A14", "A18"],
        blocks=[
            KV("Use when", "You tried the plan or provider first and the problem is not fixed."),
            KV("Contact", "PID Consumer Services 1-877-881-6388 (TTY/TDD 717-783-3898). Use PID's current complaint "
                          "form or online portal at pa.gov/agencies/insurance; this worksheet organizes what you will "
                          "need."),
            NOTE("PID regulates state-regulated plans. For a self-funded employer plan, contact the U.S. Department of "
                 "Labor's Employee Benefits Security Administration (dol.gov/ebsa). For balance billing, a federal "
                 "complaint route also exists (cms.gov/nosurprises)."),
            H("1. Complaint type"),
            CHKS("Claim denial or delay", "Balance bill or surprise bill", "Network directory or network status was wrong",
                 "Prior authorization problem", "Premium, rate or coverage change", "Other: [DESCRIBE]"),
            H("2. Who and what"),
            ROW(("Your name", 2), ("Phone", 1), ("Email", 1.5)),
            ROW(("Insurance company", 2), ("Plan name / type", 2), ("Member ID", 1)),
            ROW(("Provider or facility", 2), ("Date(s) of service", 1), ("Amount in dispute $", 1)),
            ROW(("Claim / reference numbers", 3), ("What I want PID to help me get", 3)),
            H("3. Authorities to mention if they fit"),
            CHKS("Act 146 of 2022 (prior authorization and state external review)",
                 "Article XXI of the Insurance Company Law of 1921 (40 P.S. 991.2101-991.2193): managed care "
                 "accountability and disclosure",
                 "No Surprises Act (balance billing; PID takes consumer complaints)"),
            H("4. What happened"),
            LN(6, "Dates, who you spoke to, what they said:"),
            H("5. Steps already taken"),
            TBL([("Date", 1), ("What I did (call, appeal, letter)", 3), ("Result", 2.2)], 6),
            H("6. Attach copies"),
            CHKS("Denial or decision letters", "EOBs and bills", "Call records (KH-01) and the KH-11 log",
                 "Letters I sent and proof of delivery", "Doctor letters", "Other: [LIST]"),
            NOTE("Never send your only copy."),
        ]))

    # ---------------------------------------------------------------- 11
    forms.append(dict(
        id="KH-11", title="Correspondence and Deadline Log", slug="Correspondence_Deadline_Log",
        use_when="Every call, letter and deadline in a case", send_to="Not sent; keep in folder", auth=[],
        blocks=[
            KV("Use when", "Log every call, letter, portal message and deadline. S = sent by you, R = received."),
            ROW(("Case ID", 1), ("Patient", 2), ("Insurance company", 2)),
            H("Log"),
            TBL([("Date", 0.9), ("S/R", 0.5), ("Method", 1), ("To / from", 1.3), ("Summary", 2.4),
                 ("Reply due", 0.9), ("Tracking / ref #", 1.3)], 14, 24),
            PB,
            H("Deadlines"),
            TBL([("Deadline for", 1.8), ("Trigger date", 1), ("Due date", 1), ("Source (letter, rule)", 1.6), ("Done", 0.5)], 10, 24),
            NOTE("Reference shortcuts: PA external review - four months from the date of the Final Adverse Benefit "
                 "Determination letter. Employer-plan internal appeal - at least 180 days from receipt of the denial. "
                 "Debt dispute - inside the validation period, 30 days from receipt of the validation notice. Records "
                 "request (HIPAA) - the provider must act within 30 days. Always confirm against your own letters. "
                 "See csv/kh_deadline_rules.csv."),
        ]))
    return forms


# --------------------------------------------------------------------------
# CSV content
# --------------------------------------------------------------------------
AUTH = [
    # id, authority, used_for, tier, basis, verified_on
    ["A01", "Act 146 of 2022 (SB 225)", "Prior authorization standards and state external review; effective 2024-01-01",
     "VERIFIED", "PID/CODE PA announcement (state-specific standards effective January 1, 2024); project fact base", "2026-12-03"],
    ["A02", "PID: request external review within four months of the Final Adverse Benefit Determination letter",
     "KH-05 deadline", "VERIFIED", "pa.gov/services/insurance/request-a-review-if-your-health-insurance-denied-a-treatment-medication-or-service", "2026-12-03"],
    ["A03", "PID external review channels: iro.insurance.pa.gov; RA-IN-ExternalReview@pa.gov; fax 717-231-7960; Bureau of Managed Care, 1311 Strawberry Square, Harrisburg PA 17120",
     "KH-05 submission", "VERIFIED", "PID external review print page (pa.gov/services/insurance/.../print)", "2026-12-03"],
    ["A04", "Article XXI, Insurance Company Law of 1921 (40 P.S. 991.2101-991.2193)",
     "Managed care accountability and disclosure", "VERIFIED", "PID preamble to MCO regulations (prior session); external review sections 991.2164.x seen 2026-12-03", "2026-12-03"],
    ["A05", "No Surprises Act (CAA 2021, Div. BB, Title I); PHS Act 2799B-1 and 2799B-2; 45 CFR 149.410 and 149.420",
     "Balance-billing prohibitions for emergency and certain non-emergency services", "VERIFIED", "CMS fact sheets; eCFR 45 CFR part 149", "2026-12-03"],
    ["A06", "45 CFR 149.450 - complaints process for balance billing", "KH-10", "VERIFIED", "45 CFR part 149 table of contents (govinfo)", "2026-12-03"],
    ["A07", "NSA cost sharing is limited to in-network levels and counts toward in-network deductible and out-of-pocket maximum",
     "KH-08", "VERIFIED", "CMS interim final rule fact sheet (Part I)", "2026-12-03"],
    ["A08", "ERISA 29 U.S.C. 1133; 29 CFR 2560.503-1(h): at least 180 days from receipt of an adverse benefit determination to appeal (group health plans)",
     "KH-04 deadline note", "VERIFIED", "eCFR/Cornell text and DOL/IRS notice summary of 29 CFR 2560.503-1(h)(2)(i), (h)(3)(i)", "2026-12-03"],
    ["A09", "Federal external review process: at least four months after notice of an adverse or final internal determination (29 CFR 2590.715-2719(d)(2))",
     "KH-05 note for self-funded plans", "VERIFIED", "DOL/IRS joint notice summary (secondary); confirm the date in your denial letter", "2026-12-03"],
    ["A10", "FDCPA 15 U.S.C. 1692g - validation of debts; timely written dispute requires verification",
     "KH-09", "VERIFIED", "govinfo US Code 2024 edition", "2026-12-03"],
    ["A11", "Regulation F 12 CFR 1006.34 (validation notice; validation period ends 30 days after receipt) and 1006.38 (disputes)",
     "KH-09", "VERIFIED", "CFPB regulation text and eCFR", "2026-12-03"],
    ["A12", "PA Fair Credit Extension Uniformity Act, 73 P.S. 2270.1 et seq.; FDCPA violation by a debt collector is a violation of the Act (73 P.S. 2270.4(a)); applies to creditors (2270.4(b))",
     "KH-09", "VERIFIED", "PA General Assembly text; PA Office of Attorney General", "2026-12-03"],
    ["A13", "HIPAA right of access to billing records in the designated record set: 45 CFR 164.524 and 164.501; act within 30 days; cost-based copy fee only",
     "KH-02", "VERIFIED", "HHS OCR guidance and eCFR", "2026-12-03"],
    ["A14", "Contact: PID Consumer Services 1-877-881-6388, TTY/TDD 717-783-3898", "KH-IDX, KH-10",
     "UNVERIFIED", "Project status report (August 2026) citing PID; not re-fetched. Confirm before use", ""],
    ["A15", "Contact: Pennie 1-844-844-8040", "KH-IDX", "UNVERIFIED", "PHLP article (2026-08-28) and project status report; confirm at pennie.com", ""],
    ["A16", "Contact: federal No Surprises Help Desk 1-800-985-3059", "KH-IDX, KH-07", "UNVERIFIED",
     "Provider notice cited in the project; confirm at cms.gov/nosurprises", ""],
    ["A17", "Contact: PA Health Law Project helpline 1-800-274-3258", "KH-IDX", "UNVERIFIED", "PHLP article (2026-08-28); confirm at phlp.org", ""],
    ["A18", "State external review excludes self-funded employer plans", "KH-00, KH-04, KH-05, KH-10",
     "VERIFIED", "Project citation triage 2026-10-09 (PID/PAMED/HAP sources); not re-fetched 2026-12-03", "2026-10-09"],
    ["A19", "Ground ambulance is not covered by the provider balance-billing prohibitions", "KH-07 note", "UNVERIFIED",
     "PID No Surprises Act page as cited in the project status report; re-confirm", ""],
]

RULES = [
    ["DL-01", "PA external review request", "four months", "from the date of the Final Adverse Benefit Determination letter",
     "A02", "VERIFIED", "2026-12-03", "Use the date on the letter."],
    ["DL-02", "Internal appeal, group health plan (ERISA)", "at least 180 days", "from receipt of the adverse benefit determination",
     "A08", "VERIFIED", "2026-12-03", "The plan's own letter controls if it gives longer."],
    ["DL-03", "Federal external review (self-funded / federal process)", "at least four months",
     "after receipt of the adverse or final internal determination", "A09", "VERIFIED", "2026-12-03", "Secondary source; confirm in the denial letter."],
    ["DL-04", "Debt dispute and validation request", "30 days", "after the consumer receives (or is assumed to receive) the validation information; the notice prints the end date",
     "A10;A11", "VERIFIED", "2026-12-03", "Send in writing inside the period."],
    ["DL-05", "Provider response to a HIPAA records request", "30 days", "from receipt of the request (one 30-day extension possible)",
     "A13", "VERIFIED", "2026-12-03", "Request in writing; KH-02."],
    ["DL-06", "Internal appeal, individual or fully insured plan", "use the date printed in the denial letter", "receipt of denial",
     "", "UNVERIFIED", "", "Not confirmed in this pass; do not rely on this row."],
]

CSV_SETS = {
    "kh_claim_tracker.csv": [
        "case_id", "date_opened", "patient_initials", "carrier", "plan_type", "member_id_last4", "claim_number", "provider",
        "facility", "date_of_service", "cpt_hcpcs", "billed_amount", "allowed_amount", "plan_paid", "eob_patient_resp",
        "provider_billed_patient", "difference", "status", "denial_reason", "internal_appeal_filed", "appeal_deadline",
        "external_review_deadline", "nsa_dispute_sent", "collection_agency", "validation_letter_sent", "next_action",
        "next_action_due", "notes"],
    "kh_vob_call_log.csv": [
        "case_id", "call_date", "call_start", "call_end", "carrier", "number_dialed", "agent_name_or_id", "reference_number",
        "recorded_call", "provider_npi", "facility_npi", "cpt_hcpcs", "provider_network_status", "facility_network_status",
        "ancillary_network_status", "prior_auth_required", "prior_auth_number", "deductible_remaining", "oop_max_remaining",
        "coinsurance_or_copay", "estimated_patient_cost", "written_confirmation_requested", "notes"],
    "kh_bill_line_audit.csv": [
        "case_id", "line_no", "date_of_service", "cpt_hcpcs", "modifier", "revenue_code", "units", "description",
        "place_of_service", "provider_npi", "billed_charge", "eob_allowed", "eob_plan_paid", "eob_patient_resp",
        "provider_patient_bill", "bill_minus_eob", "duplicate_line", "possible_unbundling", "oon_at_in_network_facility",
        "emergency_service", "flag_for_dispute", "notes"],
    "kh_correspondence_log.csv": [
        "case_id", "date_sent", "date_received", "direction", "method", "tracking_number", "to_party", "from_party",
        "document_type", "form_id_used", "summary", "response_due", "response_received", "attachments", "notes"],
    "kh_deadline_calendar.csv": [
        "case_id", "deadline_type", "trigger_event", "trigger_date", "period", "due_date", "source",
        "rule_id", "confirmed_from_own_letter", "status", "notes"],
}


def write_csv(path, header, rows=()):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        for r in rows:
            w.writerow(r)


def slugify(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(65536), b""):
            h.update(ch)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build Keystone Health printable forms (pdf/txt/csv).")
    ap.add_argument("--out", default="keystone_forms", help="output directory (default: ./keystone_forms)")
    ap.add_argument("--only", default=None, help="build a single form id, e.g. KH-04 (skips packet and manifest)")
    a = ap.parse_args(argv)

    forms = build_forms()
    if a.only:
        forms = [f for f in forms if f["id"] == a.only]
        if not forms:
            print("error: unknown form id", a.only)
            return 1

    for sub in ("pdf", "txt", "csv"):
        os.makedirs(os.path.join(a.out, sub), exist_ok=True)

    all_text = []
    packet_pages, packet_footers = [], []
    index_rows = []
    problems = []

    # character-set and forbidden-citation guard on source text
    def walk_text(blocks):
        for b in blocks:
            for item in b[1:]:
                if isinstance(item, str):
                    yield item
                elif isinstance(item, list):
                    for sub in item:
                        if isinstance(sub, str):
                            yield sub
                        elif isinstance(sub, (tuple, list)):
                            for s2 in sub:
                                if isinstance(s2, str):
                                    yield s2
                                elif isinstance(s2, list):
                                    for s3 in s2:
                                        if isinstance(s3, str):
                                            yield s3

    for fm in forms:
        for s in list(walk_text(fm["blocks"])) + [fm["title"]]:
            bad = sorted(set(ch for ch in s if ch not in ALLOWED))
            if bad:
                problems.append("%s: unsupported characters %r in %r" % (fm["id"], bad, s[:40]))
            for pat in FORBIDDEN:
                if re.search(pat, s, re.I):
                    problems.append("%s: forbidden citation /%s/ in %r" % (fm["id"], pat, s[:50]))
    if problems:
        for p in problems:
            print("error:", p)
        return 1

    for fm in forms:
        pages = render_pdf(fm)
        n = len(pages)
        base = "%s_%s" % (fm["id"], fm["slug"])
        write_pdf(os.path.join(a.out, "pdf", base + ".pdf"), pages, "%s %s" % (fm["id"], fm["title"]),
                  ["%s  p.%d of %d" % (fm["id"], i + 1, n) for i in range(n)])
        txt = render_txt(fm)
        with open(os.path.join(a.out, "txt", base + ".txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write(txt)
        all_text.append(txt)
        for i, pg in enumerate(pages):
            packet_pages.append(pg)
            packet_footers.append("%s  p.%d/%d" % (fm["id"], i + 1, n))
        index_rows.append([fm["id"], fm["title"], base, fm["use_when"], fm["send_to"], n, ";".join(fm["auth"])])

    if not a.only:
        total = len(packet_pages)
        packet_footers = ["%s  |  packet %d/%d" % (f, i + 1, total) for i, f in enumerate(packet_footers)]
        write_pdf(os.path.join(a.out, "pdf", "KH_Forms_Packet.pdf"), packet_pages,
                  "Keystone Health Printable Forms - Complete Packet", packet_footers)
        for name, header in CSV_SETS.items():
            write_csv(os.path.join(a.out, "csv", name), header)
        write_csv(os.path.join(a.out, "csv", "kh_form_authorities.csv"),
                  ["authority_id", "authority", "used_for", "tier", "basis", "verified_on"], AUTH)
        write_csv(os.path.join(a.out, "csv", "kh_deadline_rules.csv"),
                  ["rule_id", "rule", "period", "starts_from", "authority_ids", "tier", "verified_on", "notes"], RULES)
        write_csv(os.path.join(a.out, "csv", "kh_forms_index.csv"),
                  ["form_id", "title", "file_base", "use_when", "send_to", "pdf_pages", "authority_ids"], index_rows)

        # forbidden-citation scan of everything generated (txt + csv)
        for root, _, files in os.walk(a.out):
            for fn in files:
                if fn.endswith((".txt", ".csv")):
                    with open(os.path.join(root, fn), encoding="utf-8") as f:
                        t = f.read()
                    for pat in FORBIDDEN:
                        if re.search(pat, t, re.I):
                            problems.append("%s: forbidden citation /%s/" % (fn, pat))
        if problems:
            for p in problems:
                print("error:", p)
            return 1

        lines = []
        for root, _, files in os.walk(a.out):
            for fn in sorted(files):
                if fn == "MANIFEST.sha256":
                    continue
                full = os.path.join(root, fn)
                lines.append("%s  %s" % (sha256(full), os.path.relpath(full, a.out).replace(os.sep, "/")))
        lines.sort(key=lambda s: s.split("  ", 1)[1])
        with open(os.path.join(a.out, "MANIFEST.sha256"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")

    nfiles = sum(len(fs) for _, _, fs in os.walk(a.out))
    print("built %d form(s); %d files under %s" % (len(forms), nfiles, a.out))
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
