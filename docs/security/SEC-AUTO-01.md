# SEC-AUTO-01: continuous security monitoring, consolidated plan

Status: **design phase DONE (2026-12-13)**, with C's GO after K1/K2. The owner
approved the line and C's refinements T1–T6. Deployment is not started: every
phase needs C's review and the owner's decision.

Owner decision (2026-12-13): security event logging and alerting (phase 5,
A09/V16) is a **mandatory security requirement for production readiness**.
The phases stay in the shared task queue; DSQL integration comes first. Local document, not committed. Sources:
- A: `SEC-AUTO-01-A-github-cicd-iac.md`;
- B: `SEC-AUTO-01-B-dependencies-and-scanning.md` (B's worktree);
- C: `SEC-AUTO-01-C-security-matrix.md` (C's worktree).

Priority: DSQL integration first (P0/P1). This plan is P2.

## 1. Current state

- **CI:**
  - `ci.yml` runs pytest on PostgreSQL 16 for PRs and pushes to main and
    development.
  - `cloud-checks.yml` runs the D1 infra policy and is a required check.
  - `frontend-ci.yml` and `dsql-live.yml` (DSQL-AUTO-01) complete the set.
  - Every action is pinned to a full SHA, and `infra_checks.py` enforces the
    workflow and IAM rules.
- **Dependencies:**
  - `requirements.txt` pins only direct packages, without hashes (B, C: HIGH).
  - The botocore set and the check tools are hash-pinned.
  - `infra/package.json` has no lockfile (B: HIGH).
- **Repository:** private; default branch `main`. Work lands on `development`,
  and development → main (PR #81) stays a draft.
- **Security Layer and OWASP:** see section 6 (C).
- **Largest gaps:**
  - security event logging and alerting (C: A09/V16);
  - incomplete supply-chain locking (B, C);
  - field encryption off until SEC-V1-05, a known production blocker.

## 2. Selected tools and why (smallest complete set)

| Tool | Purpose | Why chosen / not chosen | Cost (private repo) |
| --- | --- | --- | --- |
| Dependabot alerts, security and version updates | SCA alerts and update PRs | Native, free; covers pip, npm, GitHub Actions | $0 |
| pip-audit | Python SCA in CI on the exact installed set (T5) | Covers `development`, which Dependabot alerts do not see | $0 (Apache-2.0) |
| npm audit | npm SCA (GUI; infra after the lockfile) | Built in; `--omit=dev` for runtime paths | $0 |
| Semgrep CE | SAST with reviewed, versioned project rules, `--metrics=off` (T4) | Python and TypeScript; replaces Bandit (overlap) and CodeQL (paid) | $0 (LGPL engine; registry rules not used at run time) |
| Gitleaks | Secret scanning: PR diff, weekly full history, `--redact`, no report artifact (T3) | Replaces GitHub Secret Protection (paid) | $0 (MIT) |
| CycloneDX (`cyclonedx-py`, `@cyclonedx/cyclonedx-npm`) | SBOM for each release | Native generators; does not wait for Trivy (C) | $0 |
| OWASP ZAP baseline | DAST against staging before production only | No running staging yet | $0 |
| `infra_checks.py` (existing) | IAM, workflow, deploy gate, secret markers | Already covers what Checkov and Trivy config would check here; SST is TypeScript | $0 |
| Deferred: Trivy | Container images and synthesized templates | No image yet | $0 |
| Not chosen: CodeQL, GitHub Secret Protection | – | Paid for private repositories | – |
| Not chosen: Bandit, Checkov | – | Overlap with Semgrep and with `infra_checks` | – |

### 2b. Tool details (agent B; prices and licences checked again at decision time)

| Tool | Added value | Overlap | CI time | False positives | Verdict |
| --- | --- | --- | --- | --- | --- |
| pip-audit | Fills the gap: no Python SCA in CI today; reads the hash locks (`--require-hashes --disable-pip`) | Dependabot alerts, which do not block PRs or see `development` | < 1 min | Low | Take |
| npm audit | Already in the GUI CI; infra after the lockfile; add `npm audit signatures` (registry signatures and provenance) | Dependabot | < 1 min | Medium (dev and unreachable paths) | Keep |
| Semgrep CE | Python, TypeScript/React and Actions YAML. Project rules: no `ClientCursor`, no f-string SQL, no `SET ROLE`, no `dangerouslySetInnerHTML`, actions pinned to a commit | Most of Bandit, part of CodeQL | 1–3 min | Low to medium with curated rules | Take (pinned CLI, no cloud upload) |
| Bandit | Python SAST (subprocess, assert, weak hashes, hard-coded secrets) | Semgrep | 1 min | Medium | Fallback only |
| CodeQL | Deep taint analysis | Semgrep | 5–15 min per language | Low | Defer (paid for private repositories) |
| Trivy | Container, file system, IaC and secrets scanning | pip-audit, npm audit, Gitleaks, `infra_checks` | 1–2 min + database | Medium | Defer until containers or Lambda layers exist |

Security regression tests stay the primary gate. They enforce project rules
that generic scanners cannot see:
- import closure and the admin signer;
- opener callers;
- KMS budgets, and no KMS in work units;
- the time tripwire, the permission matrices and parallel isolation;
- pins in the dependency files.

New tests to add:
- every requirements file used in CI is hash-locked;
- every npm project has a lockfile, and CI uses `npm ci`;
- every action is pinned to a 40-character commit.

CI speed:
- the scanners run in one job, about 3–5 minutes for each PR;
- a fast job without a database (about 7,900 tests in under a minute) gives
  feedback before the PostgreSQL suite;
- caches are keyed by the lockfile.

## 3. Dependabot and hash-locked requirements (owner's question)

Findings from the official documentation and the dependabot-core source:

- Dependabot updates "any `.txt` file" in the pip ecosystem. The page says
  nothing about `--hash`.
- dependabot-core rewrites the `--hash=` lines of the package it bumps. It
  fetches the new hashes through its Python helper
  (`requirement_replacer.rb`, `update_hashes?`, `package_hashes_for`).
- It touches **only the named package's line**. The transitive pins of a
  `--no-deps` file such as the botocore set are not updated, so a bump can
  leave an inconsistent set that still installs.
- Whether pip-compile outputs are regenerated as a whole (a pip-compile file
  updater) is not confirmed from the source that was read [VERIFY].
- **Cooldown** applies to version updates only, with a default of 3 days; it
  never applies to security updates.
- **`target-branch`** applies to version updates only; security updates
  always use the default branch.
- **`dependabot.yml`** must be on the default branch (`main`).

**Conclusion:**
- Hand-written hash files without an `.in` file are not updated reliably:
  only one line changes, and the transitive pins go stale.
- A complete pip-compile lock gives every transitive package a hash, so it is
  updated as a whole.
- B states that Dependabot re-runs pip-compile for `.in`/`.txt` pairs. This
  is still [VERIFY] against the official documentation, together with its
  support for transitive security updates, before phase 1.

**Safe automated procedure (B's design):**

1. **Structure:**
   - `requirements/runtime.in` holds the direct runtime dependencies,
     including botocore and XlsxWriter. It is compiled with
     `pip-compile --generate-hashes --allow-unsafe --strip-extras` into
     `requirements/runtime.txt`, which holds every transitive package with
     its hashes.
   - `requirements/test.in` (pytest, pytest-xdist, httpx) starts with
     `-c runtime.txt` and is compiled into `test.txt`.
   - pip-tools is pinned in its own hash file, and compiling runs on
     Python 3.12.
   - `requirements-hashes.txt` merges into `runtime.txt`, and
     `requirements.txt` goes away or becomes a pointer.
   - The DSQL, CloudShell and `infra/checks` hash files get their own `.in`
     pairs, or stay as separately updated files that the weekly pip-audit
     watches.
   - CI installs with `--require-hashes --no-deps --only-binary=:all:` and
     then runs `pip check`. `--no-deps` is safe only with a complete lock, and
     `pip check` proves the lock is complete.
2. **Dependabot** opens version PRs to `development` with a cooldown of 7
   days. Security PRs go to `main`. Security-sensitive packages get their own
   PRs (T2).
3. **CI lock check on every PR** that touches a requirements file. Dependabot
   PRs get a read-only token and no secrets, and this stays so.
   - Regenerate each `.txt` from its `.in` with the pinned pip-compile, with
     PyPI as the only index, and **compare byte for byte**. Any difference
     fails the check. This catches stale transitive pins and hashes that do
     not come from PyPI.
   - Install with `--require-hashes --no-deps`, then run `pip check`.
   - Run `pip-audit` on exactly that set (T5).
   - Run the full test suite and the security regressions.
   - A comparison script reads the old and the new lock. A changed hash set
     without a version change fails, because it is a re-release. New packages
     are listed in the PR summary for human review.
4. **On a failed lock check,** B regenerates the files in B's own branch with
   the reviewed command `make lock` (or a script), and C reviews. Nothing is
   pushed to the Dependabot branch by CI.
5. **Merges** stay manual (owner); there is no auto-merge.

**Agent C's refinements H1–H4:**
- **H1, reproducibility:**
  - Regenerate against the existing `.txt`, so that pip-compile keeps the
    current pins; the package to update is named only with
    `--upgrade-package NAME`.
  - Use the same cp312/Linux environment as the install, with pip-compile
    itself installed from a hash-locked file.
- **H2, sdists:**
  - Every CI install uses `--only-binary=:all:`, so pip never builds a source
    package or runs its build code.
  - An exception is allowed only for a named package, after C's review.
- **H3, hash changes (fail closed):**
  - Any change of the hash set without a version change fails the check.
  - C then reviews the case and tells the kinds apart:
    - a new wheel file of the same version (for example a new platform), with
      its file name and upload time checked on PyPI, may be allowed;
    - a replaced file (same file name, new hash) is refused and investigated;
    - a removed file is refused and investigated.
- **H4, index and dependency confusion:**
  - CI sets `PIP_INDEX_URL=https://pypi.org/simple` explicitly.
  - Any `PIP_EXTRA_INDEX_URL`, `--extra-index-url`, `--find-links` or
    `pip.conf` source fails the check. The same rule applies when the locks
    are regenerated.
- **npm:**
  - `npm ci` with the sha512 integrity hashes of `package-lock.json` is
    enough.
  - Install with `ignore-scripts=true`. B read the GUI lockfile: only
    `esbuild` (dev, through Vite; it finds its binary from
    `@esbuild/linux-x64`) and `fsevents` (macOS only) have install scripts.
    `package.json` has no install, postinstall or prepare script.
  - To verify in phase 1 with Node: `npm ci --ignore-scripts && npm run
    typecheck && npm test && npm run build && npm run test:e2e`. The only
    allowed exception is a named `npm rebuild esbuild`. The same check applies
    to `infra` after its lockfile exists.

## 4. CI/CD architecture and gates

| Trigger | Checks | Gate | Extra minutes |
| --- | --- | --- | --- |
| Commit (agent branch) | Optional local Gitleaks pre-commit | – | 0 |
| PR to development/main | `ci.yml`, `cloud-checks.yml` + new `security.yml`: Gitleaks diff, lock check, pip-audit, npm audit, Semgrep | Secret, high or critical, or a lock mismatch blocks | 3–5 / PR |
| Weekly (on `main` **and** an explicit `ref: development` checkout, T1) | Gitleaks full history, pip-audit, npm audit, SBOM | Opens issues; blocks the next release | about 10 / week |
| DSQL cloud tests | `dsql-live.yml` (DSQL-AUTO-01 gate) | Run cap and DPU | about 60–300 / month |
| Before production | All clean or accepted in writing, SBOM archived, ZAP baseline on staging, C's review, DSQL production blockers closed, owner's approval | NO-GO until all pass | about 15 |

Rules for findings:
- Ignore entries need C's review and an expiry date.
- Medium findings are reported, not blocking.
- Critical and high findings are reviewed within 2 days. Medium findings go
  into the weekly batch, and low ones monthly.

## 5. Costs (monthly)

| Item | Estimate |
| --- | --- |
| GitHub: Dependabot, alerts, dependency graph | $0 |
| Actions minutes added (`security.yml`, weekly, DSQL CI) | about 300–550 of the about 2,000 included with GitHub Free |
| Licences | $0 (all open source; no GitHub Code Security or Secret Protection) |
| AWS | $0 extra; optional free IAM Access Analyzer (external access only, T6) and S3 Block Public Access |

## 6. OWASP: ASVS 5.0 L2 matrix, Top 10:2025, API Top 10 (agent C)

**Chapter-level assessment**, not requirement by requirement. Requirement
counts would need a separate pass through ASVS one requirement at a time; C
can do this if the owner wants it.

Classes:
- V: implemented and verified;
- T: needs more testing;
- P: partial;
- M: missing;
- N/A: not applicable.

| ASVS 5.0 chapter | Class | Basis / main gap |
| --- | --- | --- |
| V1 Encoding and sanitization | V | Parameter binding; no HTML rendering in the API |
| V2 Validation and business logic | V/T | Business limits partly; API4/API6 limits [VERIFY] |
| V3 Web frontend security | P | API CSP `default-src 'none'`; GUI CSP and Trusted Types [VERIFY CareLog-GUI] |
| V4 API and web service | V/P | CSRF double submit, body limit; no route inventory test (API9) |
| V5 File handling | N/A | No uploads |
| V6 Authentication | V | Argon2id, TOTP MFA with replay steps, recovery codes, step-up, shared rate limiter |
| V7 Session management | V | `__Host-` cookies (HttpOnly, Secure, SameSite=Strict), generation and revocation markers |
| V8 Authorization | V | `authorize_*` at the start of each unit; organization and owner filters; fences; permission matrices with negative tests. DSQL verification open (T-PRIV-01, OC-*) |
| V9 Self-contained tokens | N/A | Server-side opaque sessions |
| V10 OAuth and OIDC | N/A | Only CI OIDC to AWS (reviewed in DSQL-AUTO-01) |
| V11 Cryptography | P | AES-256-GCM envelope, purpose KEKs, AAD v1/v2 done; field encryption not active (AAD v2 gate closed); DR v2 missing |
| V12 Secure communication | V | TLS verify-full, pinned root, HSTS in production |
| V13 Configuration | P | Production settings validator; `requirements.txt` without hashes in CI |
| V14 Data protection | P | Customer personal data in clear text until SEC-V1-05; retention cleanup (F36) done |
| V15 Secure coding and architecture | V/P | Strong layering; SAST not automated |
| V16 Security logging and error handling | P/M | Fixed error texts; **security event logging and alerting missing** |
| V17 WebRTC | N/A | – |

**OWASP Top 10:2025, real gaps:**
- **A03 Software Supply Chain Failures (P):** no hashes for `requirements.txt`,
  no Python vulnerability scan, no SBOM, no secret scanning.
- **A04 Cryptographic Failures (P):** field encryption not active.
- **A06 Insecure Design (P):** C-15 is open, and business writes on DSQL have
  no idempotency keys for an ambiguous commit.
- **A08 Software or Data Integrity Failures (P):** the DSQL replacements
  C-14/C-16 are missing, and there are no signed commits or release
  provenance.
- **A09 Security Logging and Alerting Failures (M/P):** no security event log
  and no alerts.
- **Verified:** A01, A02, A05, A07 and A10; the DSQL path fails closed.

**OWASP API Security Top 10 (2023), real gaps:**
- **API3 BOPLA (P):** `SELECT *` paths remain, and role-specific response
  models are not proven.
- **API4 Unrestricted Resource Consumption (P):** no rate limit on
  authenticated business reads and exports [VERIFY].
- **API6 Sensitive Business Flows (P):** reports and exports have no limit
  [VERIFY].
- **API9 Improper Inventory Management (T):** no test that fails on an
  unreviewed route.
- API7 and API10 are N/A or minor; the others are V.

**Security Layer gaps, in priority order:**
1. **P1:** security event logging and alerting (A09/V16): a structured,
   secret-free event stream for authentication, MFA, step-up, permission and
   membership changes, lockouts and gate refusals, with retention and an alert
   path.
2. **P1:** Python dependency hashes (A03/V13), which is section 3 and phase 1.
3. **P1, production blocker:** activate field encryption (A04/V14); the
   owner's decisions are open.
4. **P1, DSQL production:** C-15, the DSQL validators, timeouts, token
   transport and digests (DSQL-LIVE-03 document, chapter 8).
5. **P2:** idempotency of business writes on DSQL.
6. **P3:** route inventory test (API9) and rate limits on business reads
   (API4/API6); verify first.

**Development GO; production NO-GO** (A09, A03, A04/V14, C-15 and the DSQL
blockers).

## 7. Phased implementation and approval gates

| Phase | Content | Owner | Gate |
| --- | --- | --- | --- |
| 1 | Lockfiles: `infra/package-lock.json`; Python `.in` + pip-compile hashes; `npm ci` | B | Owner: dependency change; C review |

Phase 1 risks (B):
- The first lock freezes what resolves today, possibly including a
  compromised version. Reviewing the resolved tree, `npm audit signatures` and
  the full suite with the PostgreSQL run before the merge are therefore
  mandatory.
- The binary packages (cryptography, pydantic-core, cffi,
  argon2-cffi-bindings, psycopg-binary) need cp312 wheels, so Python 3.12
  becomes mandatory and other versions fail closed.
- SST and Pulumi download providers and plugins at run time, outside the npm
  lock. Their versions must be pinned in `sst.config.ts` or its configuration
  (A), and a dry-run deploy checks them (A).
- One reviewed PR for each ecosystem.
| 2 | `security.yml` (Gitleaks, lock check, pip-audit, npm audit, Semgrep with C's rule file) + `infra_checks` rules and negative tests | A + B | Owner: new CI workflow; C review |
| 3 | GitHub settings (dependency graph, alerts, security updates); `dependabot.yml` to `main` | A | Owner: GitHub settings and a merge to `main` |
| 4 | Weekly schedule (T1) + SBOM; vulnerability routine | A | Owner: CI change; C review |
| 5 | Security event logging and alerting (C's P1 gap; a production blocker). It does not depend on phases 2–4: when the owner decides, its design and implementation run in parallel with them (K2) | B + C | Owner: design decision |
| 5b | API9 route inventory test; API4/API6 rate limits on business reads and exports (after VERIFY) | B + C | Owner: change to the security layer |
| 6 | Pre-production gate: ZAP baseline on staging, SBOM, C's sign-off | A + C | With the production plan (NO-GO now) |
| AWS | IAM Access Analyzer external access (T6), S3 Block Public Access | A | Owner: AWS change; C review |

## 8. Agent prompts for the phases

Each phase prompt is written in the owning agent's plan. Every prompt states:
- work in the agent's own branch;
- no push or merge without approval;
- the tests and C's review that are needed;
- what is out of scope.

## 9. Definition of done (design phase)

- One consolidated plan, reviewed by C. ✔ after C's review of this document.
- The owner has the phase list with its gates.
- The SEC-AUTO-01 design task is marked done in the shared queue.
- Deployment is not started.
