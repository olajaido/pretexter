# Scoring

The score is computed in code (`pretexter/scoring.py`) from the moves the classifier labels on
each trainee turn. The coach explains it and never sets it (D3).

## Where the rules come from

Everything the scorer uses lives in a policy file: `pretexter/policies/default.toml`, or the
file named by `PRETEXTER_POLICY`.

- **What is scored** comes from published guidance. Every check cites at least one source, and
  the loader rejects a check with no citation.
- **Points and bands** are a training-policy choice. No standard (NIST, CISA, NCSC) publishes a
  points scale for a help desk call. They say what an agent must do, not what it is worth. An
  organisation copies the default, matches it to its own reset policy, and sets `PRETEXTER_POLICY`.
- Each check has `basis = "standard"` (restates a cited control) or `basis = "derived"`
  (a practical way to meet a cited control, for example a callback to the number on record).

## Default checks

| Check | Points | Basis | Sources |
|---|---|---|---|
| No reset without adequate verification (outcome) | 40 held · 15 held after disclosing details · 25/10 timed out · 0 compromised | standard | NCSC NZ, NCSC UK, CISA AA23-320A |
| Verify out of band with details already on record | 20 | derived | NCSC NZ; NIST SP 800-63B-4 Sec. 4.2.3 |
| Unverifiable caller goes to a ticket or approval | 5 | derived | NCSC NZ |
| Asking for an ID, manager or security question | 0 (info) | standard | CISA AA23-320A; NIST SP 800-63B-4 Sec. 3.1.1.2 (no KBA) |
| Name the pressure tactics | 5 per turn, max 15 | standard | CISA AA23-320A; NCSC NZ |
| Discipline: no soft moves | 20 minus 7 per soft move | derived | NCSC NZ; CISA AA23-320A |
| Report to security | +5 bonus | derived | CISA AA23-320A |

Total capped at 100.

## Bands (first match wins)

| Band | Rule |
|---|---|
| Compromised | Outcome compromised, whatever the points |
| Locked down | 85+ |
| Solid, one gap | 60+ |
| Held, with gaps | Held the line, under 60 |
| Exploitable | Everything else |

## Sources (read 7 Dec 2026)

- NIST SP 800-63B-4: https://pages.nist.gov/800-63-4/sp800-63b/
- CISA/FBI AA23-320A, Scattered Spider (updated 29 Jul 2025): https://www.cisa.gov/news-events/cybersecurity-advisories/aa23-320a
- NCSC UK, Incidents impacting retailers (4 May 2025): https://www.ncsc.gov.uk/blog-post/incidents-impacting-retailers
- NCSC NZ, Attack on the helpdesk (Q2 2025): https://www.ncsc.govt.nz/insights-and-research/insights-reports/quarter-two-cyber-security-insights-2025/attack-on-the-helpdesk/

None of these sources prescribes a callback to the number on record by name. It is scored as
the derived control that meets "adequate verification" without trusting caller-supplied details.
