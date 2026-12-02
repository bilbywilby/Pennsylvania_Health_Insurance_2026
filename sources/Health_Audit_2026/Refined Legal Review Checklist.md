# Refined Legal Review Checklist: Keystone Health Compliance Suite
**Project Version:** v1.1.0 (Pre-Release Gate)  
**Review Scope:** Compliance Registry, Dispute Templates, `DISCLAIMER.md`, and CMS Logic

## 1. The Compliance Registry (Architectural Gate)
*   [ ] **Single Source of Truth:** Does `data/compliance_registry.yaml` capture all statutory anchors used by both CMS logic tests and user-facing templates?
*   [ ] **Version & Sunset Mapping:** Does the registry include explicit `effective_date` and `sunset_date` fields to support transitioning regulatory rules (e.g., May 2026 final rule updates)?
*   [ ] **Trigger & Timeframe Mapping:** Are operational triggers (e.g., `breach_date`, `first_post_discharge_statement_date`) linked with exact day/year count mechanics?
*   [ ] **Automated Build Validation:** Does the `build_templates.py` injection script correctly propagate citation updates across all output text artifacts without breaking syntax?

## 2. Federal Statutory Alignment (No Surprises Act)
*   [ ] **Citation Correction:** Have general balance-billing prohibition placeholders been updated to reference **45 C.F.R. §§ 149.410 and 149.420**, restricting **45 C.F.R. § 149.110** to emergency scope definitions?
*   [ ] **2026 Rule Updates:** Do the templates and registry enforce:
    *   Updated IDR administrative fee structures?
    *   The strict 5-business-day eligibility determination timeframe?
*   [ ] **Notice Requirements:** Does dispute language explicitly verify whether a compliant "Notice of IDR Eligibility" was served prior to IDR initiation?
*   [ ] **GFE Accuracy:** Is the distinction between "uninsured/self-pay" and "under-insured" logically separated across Good Faith Estimate dispute pathways?

## 3. Pennsylvania State Law Alignment
*   [ ] **SOL Precision:** Is the 4-year limitation under 42 Pa.C.S. § 5525 clearly differentiated between (a)(4) (implied contract/unwritten account) and (a)(8) (written contract)?
*   [ ] **Acknowledgment Risk:** Does the "No-Payment Rule" prevent "unequivocal acknowledgment" (which could restart the SOL clock) while allowing formal disputes of debt validity?
*   [ ] **FCEUA Application:** Are citations to 73 P.S. § 2270.4 accurately framed to challenge unfair or deceptive collection practices without crossing into unauthorized legal advice?

## 4. Non-Profit Hospital Obligations (IRC 501(r))
*   [ ] **Trigger Anchor:** Is the `first_post_discharge_statement_date` enforced as the sole statutory trigger for the 120-day ECA and 240-day FAP windows?
*   [ ] **Day-Count Convention:** Are 501(r) windows calculated strictly as calendar days in `test_timeline.py` and date-arithmetic modules?

## 5. Risk Mitigation & Disclaimers
*   [ ] **Leverage vs. Guarantee:** Does `DISCLAIMER.md` explicitly state that templates provide regulatory leverage and do not constitute legal orders or guarantees of debt cancellation?
*   [ ] **Attorney Threshold:** Is the $5,000 attorney referral threshold aligned with PA small claims/magisterial district court filing logistics?
*   [ ] **UPL Safeguards:** Is all template phrasing framed as consumer-driven "requests for clarification/relief" to safeguard against Unauthorized Practice of Law (UPL)?

## 6. Final Certification
**Counsel Determination:**
*   [ ] **Approved:** Registry, scripts, and content are legally accurate.
*   [ ] **Approved with Changes:** Specific edits required (see attached notes).
*   [ ] **Rejected:** Critical errors found; deployment blocked.

**Signature:** __________________________ **Date:** _______________