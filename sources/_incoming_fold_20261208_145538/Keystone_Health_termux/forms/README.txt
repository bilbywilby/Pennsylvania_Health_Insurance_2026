KEYSTONE HEALTH PRINTABLE FORMS KIT  v1.0.0  (formset 2026-12-03)
===================================================================
Pennsylvania patient forms: call logs, letters, worksheets, trackers.
Standard library only (python3 >= 3.8). No pip installs.

WHAT IS IN HERE
  keystone_forms/pdf/KH_Forms_Packet.pdf   all 13 forms, 21 pages, ready to print
  keystone_forms/pdf/KH-xx_*.pdf           one PDF per form
  keystone_forms/txt/KH-xx_*.txt           plain-text copy of each form (78 columns)
  keystone_forms/csv/                      trackers (blank), authorities, deadline rules, index
  keystone_forms/MANIFEST.sha256           sha256 of every file above
  build_keystone_forms.py                  rebuilds everything (byte-identical output)
  kh_forms_check.py                        preflight ("pre") and verifier ("verify")

FORMS
  KH-IDX Start Here            KH-06 Formulary Exception Request
  KH-00  Case File Cover Sheet KH-07 NSA Balance-Bill Dispute (to provider)
  KH-01  VoB Call Record       KH-08 NSA Reprocessing Request (to insurer)
  KH-02  Itemized Bill Request KH-09 Debt Dispute / Validation (to collector)
  KH-03  EOB vs Bill Worksheet KH-10 PA Insurance Dept Complaint Worksheet
  KH-04  Internal Appeal       KH-11 Correspondence and Deadline Log
  KH-05  PA External Review Checklist

RUN (Termux or any Linux/macOS shell)
  python3 -m zipfile -e keystone_forms_kit.zip ~/
  cd ~/keystone_forms_kit
  python3 kh_forms_check.py pre                      # what is on this device; paste the
                                                     # PASTE BACK block into the chat
  python3 build_keystone_forms.py --out keystone_forms   # optional: rebuild
  python3 kh_forms_check.py verify keystone_forms    # last line must be: ok

  "pre" scans only Keystone-named repos and ~/pa_health_repos. It skips dot-dirs,
  credential files, salts and keys. It flags known-bad citations for review
  (SB 1071, Act 252-2023, 28-725, 29-8719, Bulletin 23-04, HB 289).

CITATION POLICY
  Letters cite only authorities in csv/kh_form_authorities.csv. VERIFIED rows were
  checked against primary or agency sources on 2026-12-03 (A18 on 2026-10-09).
  UNVERIFIED rows are phone numbers and one note (ground ambulance); the forms tell
  the reader to confirm them. CPT/Medicare benchmark figures are deliberately NOT
  included (unverified in this project).

LIMITS
  Not legal advice. Medicare and Medicaid appeals are not covered. Self-funded
  employer plans use federal ERISA rules, not Pennsylvania external review.
  Deadlines: copy them from your own letters first.
