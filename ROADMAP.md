# LocumView roadmap

Status as of 2026-11-30. Labels: **Done** (built and verified), **Open** (version-one work not finished), **In progress** (work has started outside version one, not finished or shipped), **Planned** (after version one, or alongside it only if it doesn't delay it), **Parked** (deliberately not pursued for now). The build log ([notes/phase1-changelog.md](notes/phase1-changelog.md)) and [docs/PLAN.md](docs/PLAN.md) hold the detail.

## Core product portfolio

LocumView is an organization-led workspace designed to be Linux distribution agnostic. The clinical reference
implementation is built on RHEL. Organizations should be able to choose the distribution, infrastructure and
jurisdiction that fit their needs, with data sovereignty as the offering goal. Other distribution targets need
their own builds and validation. Catalyst is a core development and learning product alongside that workspace.

| ID | Product | Purpose | Status | Release scope |
|---|---|---|---|---|
| workspace | LocumView workspace | An organization-led Linux workspace designed for data sovereignty and control over distribution, infrastructure and jurisdiction | **Built**: the clinical reference implementation runs on RHEL; version one and the Phase 4 core release milestone verified | Linux distribution agnostic by design; RHEL evidence applies to the RHEL build, and other targets require independent validation |
| catalyst | Catalyst | An AI-focused development platform helping clinicians and other domain experts deepen IT engineering and building skills | **In progress**: Debian 13 desktop installed with an encrypted root and in daily use on a laptop; desktop opened in the browser through the LocumView access layer with MFA; first contributor development workspace running | Core LocumView product and open-source contribution project; public source release, unified Vera, persistent Learning Mode and hosted delivery remain Planned |

## Workspace deployment targets

Distribution choice is driven by the organization's requirements. These targets describe implementation status,
not a limit on the distribution-agnostic design or a promise that all Linux distributions are supported today.

| ID | Distribution | Status | Validation scope |
|---|---|---|---|
| rhel | Red Hat Enterprise Linux | **Built**: clinical reference desktop and browser delivery verified | RHEL image, hardening, identity and signed-release evidence |
| suse | SUSE Linux Enterprise / openSUSE | **In progress**: infrastructure work has begun; not supported or shipped | Distribution-specific builds, delivery and equivalent-hardening evidence remain open |
| debian | Debian | **Planned**: community-governed, vendor-neutral deployment target | Build from the shared definitions and validate according to organizational need |

## Catalyst build and contribution plan

Mission: help people who understand a domain become more capable builders of its tools. AI should explain,
help implement and support review while learners develop their own command of Linux, programming, debugging,
testing, APIs, infrastructure and maintainable systems. Engineering Mode remains the default; optional Learning
Mode supports guided practice and increasing independence. See [the product build plan](docs/plans/catalyst-product.md).

One platform, two bases by role (owner decision, 2026-11-02): Debian stable for the workstation and headless
developer profiles, because contributors' toolchains assume glibc and one stable base keeps troubleshooting simple;
Alpine for edge nodes and gateway images, where a small footprint matters. C and Rust are core to the planned
systems/embedded learning path, including device simulation, target-specific tooling and measured resource use.

| ID | Workstream | Status | Acceptance |
|---|---|---|---|
| workstation | Reproducible engineering workstation | **In progress**: Debian 13 with systemd and Sway installed on a laptop with an encrypted root, and the desktop profile converges in disposable Debian VMs; the earlier prototype's native Rust fmt, Clippy, tests, C FFI, GDB and managed LazyVim LSP checks are to be repeated on Debian | Prove clean rebuild and recovery, both editors, rootless project workflows and the selected hardware; a working VM is not a released distribution |
| ai-workflow | Vera and AI-assisted engineering | **Planned**: persona and backend contracts exist; clients are provisioned, but unified Vera and authenticated end-to-end tool use are unverified | Show actual provider, scoped project context, reviewable diffs, tests and safe failure without silent cloud escalation |
| learning | Optional persistent Learning Mode | **Planned**: mode contract and private progress design only | Original practical exercises, including lightweight Linux/containers and C/Rust embedded projects with measured resource use; feedback, private progress across restarts and demonstrated independent explanation, debugging and testing |
| contribution | Public source and contribution program | **Planned**: open-source direction and Apache-2.0 selected; public implementation repository and formal license adoption pending | Reviewed license and notices, public source, reproducible quick start, contribution guide, code of conduct, issue templates and a small tested starter project |
| integration | LocumView secure VDI development workspace | **In progress**: a Catalyst desktop opens in the browser through the LocumView access layer with MFA, and the first contributor development workspace runs as a persistent VM with its own directory account; standalone use stays available | Independently test transport, identity, storage, reconnect, isolation and AI data permissions; existing RHEL/SUSE security evidence does not transfer automatically |

## Version one (scope locked by ADR 0009)

**Version one is complete: all five items Done, 2026-10-20** (changelog #59). The list below is locked; changing it needs a new ADR.

| # | Requirement | Status | Notes |
|---|---|---|---|
| 1 | One RHEL 10 desktop built as a bootc image from a Containerfile and provisioned on the reference hypervisor (libvirt) from a clean clone, with zero manual steps | **Done** | 2026-10-20 (changelog #51 to #59).  The image builds, boots and updates in place (changelog #51, #52); no FIPS mode (ADR 0012). Desktops install from an ISO with LUKS bound to the vTPM and provision themselves on first boot: IdM, RDP, break-glass, firewall (changelog #53). OpenTofu creates and destroys a desktop with its IdM host entry, Guacamole connection and Red Hat registration (changelog #54 to #56, ADR 0013). CI builds, signs (cosign) and attests (SBOM) the image, and the installer is built from the signed image (changelog #57). Desktops track the registry and accept only images signed with the project key, proven on a desktop provisioned with no manual steps (changelog #58). The destroy-and-rebuild proof from a clean clone passed on 2026-10-20 (changelog #59): a fresh clone plus the site values file, `tofu apply` to a provisioned desktop in 8 minutes, checked, then `tofu destroy` with nothing left behind. The final STIG scan, of a third desktop built from a clean clone and installed from an ISO with the provisioning fixes the first rescan led to: the image STIG profile passes 405 rules with 0 failures, and the HIPAA profile fails 37 rules, 2 fewer than the reference desktop; reports in docs/evidence/stig/20261020-image and 20261020-hipaa. ADR 0007. |
| 2 | Reached in a browser through Guacamole, Keycloak SSO with enforced MFA, no exposed RDP | **Done** | Live at login.locumview.com since 2026-10-02 (changelog #17 to #21). |
| 3 | DISA STIG profile applied, OpenSCAP report committed, exceptions documented | **Done** | 2026-10-19 on the reference desktop: DISA STIG with GUI, tailored; 417 pass, 0 open failures; reports in docs/evidence/stig, exceptions in hardening/stig/README.md (changelog #47). The bootc image applies the same profile at build time and has the separate file systems (changelog #51 to #53); FIPS mode is an exception (ADR 0012). |
| 4 | Encryption in transit everywhere | **Done** | 2026-10-19: every hop that crosses a network is encrypted. Browser to Cloudflare (TLS), the tunnel, pod traffic between cluster nodes (k3s WireGuard backend, changelog #49), Keycloak to IdM (LDAPS), and RDP to the desktop (TLS). Traffic between pods on the same node does not leave the host. |
| 5 | README with architecture diagram, quick start, HIPAA technical-safeguard mapping, honest status | **Done** | 2026-10-19 (changelog #50): quick start for the checks and the access layer; HIPAA mapping in docs/hipaa-technical-safeguards.md, with its gaps stated (encryption at rest partly met since #53). The desktop part of the quick start points to image/desktop/README.md (item 1 done 2026-10-20). |

### Version-one housekeeping (small, not scope items)

- Remaining ADRs written: Terraform vs OpenTofu (0013), GNOME (0014), Guacamole (0015). **Done**
- CI that re-runs the pre-commit checks on every push. **Done**
- Scoped kubeconfig for operators; admin GDM connection credentials into SOPS; Tomcat error page; cluster-wide egress policies. **Open**
- Backup procedure for desktop VMs on node1. **Open**
- `scan-stig.sh` accepts an explicit profile and auto-selects the image profile on bootc desktops, with the chosen profile recorded in the results (#69); live auto-profile scan 405 pass / 0 fail ([evidence](docs/evidence/stig/20261023-live-profile/README.md)). **Done**
- Encryption at rest for desktop disks and cluster nodes. Desktops installed from the bootc image: LUKS bound to the vTPM (changelog #53). The hand-built reference desktop (until it is replaced) and the cluster nodes: **Open**
- The rules the SSG HIPAA profile still fails: 39 on the reference desktop, 37 on desktops built from the bootc image (2026-10-20, which pass partition_for_var_log_audit and rpm_verify_permissions): applied through the tailoring or documented. **Open**

## Planned after version one

Order after version one (revised 2026-10-22): move the live demo to an image-built desktop (done 2026-10-21); Phase 4 (core release milestone Done, 2026-10-24; packaging extensions Planned); Phase 9 lite (clinical AI demo ending in a frozen evaluation build, ADR 0017); Phase 8 lite (demo video and first write-ups); Phase 7 (AWS, alongside SAA-C03); the Clinical Review Workspace, the first slice of the full Phase 9 (ADR 0018); then Phase 6 and the full Phase 9. The Review Workspace must not delay Phase 8 lite. Phase 5 (SUSE) keeps running in parallel. The phases are described in [docs/PLAN.md](docs/PLAN.md); Phase 9 lite and the Review Workspace in [docs/plans/phase9-lite-and-review-workspace.md](docs/plans/phase9-lite-and-review-workspace.md), under the rules in [docs/policy/synthetic-data-and-independence.md](docs/policy/synthetic-data-and-independence.md).

### Phase 4 closeout

**Core release milestone Done (2026-10-24, changelog #70):** signed images and SPDX SBOMs, per-image STIG
attestations, verified promotion, signed RPM installation, tested version pinning, stage-only update service,
and the deployed-desktop scanner's profile selection. The disposable staging-test desktop was destroyed and
its encrypted secret and saved plans removed. Main checks run 137 and image run 138 succeeded for `e7079eb`.

Remaining work is explicit rather than counted as complete: **Planned** public COPR mirror and optional mock
build integration; Fedora/EPEL dependency packages when a concrete need is established; SBOM resource
optimization; cosign flag maintenance. These do not block Phase 9 lite's first spike. Production rollout of
the tested stage-only images is a separate owner decision; the live demo remains on its existing stable image
with its timer masked. See [closeout scope](docs/PLAN.md#phase-4-closeout-scope).

### Follow-on work

| Area | Item | Status | Reference |
|---|---|---|---|
| Identity | Red Hat IdM directory (`corp.locumview.com`, first server on node1), Keycloak federation, organizational login on desktops; Keycloak stays the MFA authority | **Built** 2026-10-05, ahead of version one by owner decision (#32 to #36): idm01, read-only federation, owner's account in IdM, reference desktop enrolled (GNOME login, lock screen, sudo via IdM), nightly encrypted backups. Open: replica on node2, password policy, backup alerting | ADR 0006 |
| Identity | WebAuthn / passkeys; MFA for the demo login | Planned | ADR 0005 |
| Access | Guacamole session recording; edge rate limiting | Planned | |
| Access | Per-evaluator demo accounts with an expiry date (disabled at expiry, deleted later) | Planned | When real evaluators exist; until then the shared guest password is rotated after each evaluation (docs/runbooks.md) |
| Access | Close abandoned demo connections: idle logout or screen lock on the demo desktop | Planned | Guacamole keeps a session alive while a desktop connection is open, and the demo desktop has no screen lock (#42) |
| Access | Clipboard DLP: copy-out blocked, 5-minute clipboard clear in sessions | Built; lock-screen fix in #28, live clipboard tests pending | changelog #26, #28 |
| Desktop | Browser baseline (ADR 0016): Google Chrome for web EHRs in the image, managed policies following the DISA Chrome STIG, a default EHR launcher, Firefox ESR policies following the DISA Firefox STIG; an audit of Chrome's outbound traffic, published | **Built** 2026-10-20 (changelog #60): with the EHR launcher open for 15 minutes no DNS query or HTTPS connection left the desktop (docs/evidence/browser/). Open: a 24-hour capture (Safe Browsing), egress rules on the desktop firewall | ADR 0016 |
| Desktop | Image signing (cosign), SBOMs (syft), registry and build pipeline | **Built** (changelog #57); desktops accept only signed images (changelog #58) | ADR 0007 |
| Supply chain | Every image build scanned against the STIG image profile before it is pushed, the result attached as a signed attestation; verified promotion: builds go to `:testing`, desktops follow `:stable`, which moves only after the signature, SBOM and scan are verified | **Built** in Phase 4 (changelog #62, #66): first promotions 2026-10-22; the second tested on a test desktop first (upgrade, full STIG scan, rollback and forward). Live demo moved to `:stable`, verified in #66 | ADR 0007 |
| Supply chain | LocumView's own pieces (shell extensions, branding, tour, EHR launcher) as signed RPMs, built and published by CI; the image installs them and checks every signature | **Built** in Phase 4 (changelog #62, #66). Version pinning **Done** (#67): two builds of one commit have the same four expected package versions in verified signed SBOMs ([evidence](docs/evidence/rpm-pinning/20261022/README.md)). Planned: a public COPR mirror | |
| Desktop | Background image updates download and stage signed releases; the operator plans the reboot | **Done** (#68): stage-only service; newer signed candidate staged without reboot, then exact digest booted at an owner-planned restart ([evidence](docs/evidence/update-policy/20261023/README.md)). Existing desktop timer masks remain; production rollout is separate | |
| Desktop | Organization-set desktop layout (Mac, Windows or GNOME style), locked centrally | Built; Mac style and lock verified, Windows/GNOME not exercised | changelog #25, #28 |
| Desktop | The live demo (login.locumview.com) on an image-built desktop, replacing the hand-built reference desktop | Done (2026-10-21) | Changelog #61; the reference desktop stays as a fallback for about a week, then retires |
| Desktop | Separate, resettable demo desktop | Planned | First KubeVirt workload |
| Hypervisors | Proxmox VE (practical production target) | Planned | ADR 0007, 0009 |
| Hypervisors | A dedicated desktop network (own subnet or VLAN); guacd's RDP egress narrowed from the LAN to it | Planned | With Proxmox (Phase 6); today guacd may reach RDP ports on the LAN (changelog #55) |
| Hypervisors | Host configuration as an Ansible role (bridge, nftables, libvirt, k3s prerequisites; node1, node2, then Proxmox hosts), replacing the shell scripts in hypervisor/ | Planned | With Proxmox (Phase 6); the desktop itself stays an image (ADR 0007) |
| Hypervisors | KubeVirt / OpenShift Virtualization (scoped learning piece) | Planned | ADR 0007, 0009 |
| Hypervisors | Public or sovereign cloud (AWS alongside SAA-C03) | Planned | ADR 0009 |
| Integrations | Nextcloud (files) via Keycloak OIDC, as a reference integration | Planned | ADR 0009 |
| Integrations | Synthetic FHIR server, Matrix messaging | Planned | ADR 0009 |
| Clinical AI | Detachable clinical AI module (US only, FDA CDS design principles): one web app in the hardened Chrome, launched from the desktop and as a SMART on FHIR app from the EHR; deterministic rules flag, a local model explains; Antimicrobial Stewardship, IV to PO and ADE Monitoring queues. First, Phase 9 lite: a clinical AI demo on OpenEMR with synthetic patients, showing a stewardship and an IV to PO finding; then the full Phase 9. Watch item: Epic Connectors (announced 2026-10-21) as a possible read-only delivery path for stewardship findings; revisit when Epic publishes developer documentation | Planned | ADR 0008, 0017 |
| Clinical AI | Phase 9 lite: first a spike (a scenario loaded into OpenEMR reproducibly, cultures and susceptibilities read back through its FHIR API), then a versioned scenario library of 10 to 20 synthetic cases (20 to 30 for evaluation, with negative controls and ambiguous cases), the clinical app with EHR launch, rules and explanations, internal refinement; exit: a frozen, versioned evaluation build | **In progress**: M1 spike Done (changelog #72): the scenario loads reproducibly; microbiology reads back partly (organism not coded, qualified MICs as text, no susceptibility-to-organism link). Owner decision: continue on OpenEMR with one organism per culture, and contribute fixes upstream in parallel. M2 Done (#73 to #75): case format checked in CI, one-command idempotent loader, 14 cases (7 findings, 5 negative controls, 2 ambiguous) all approved in the owner's clinical review, and 20 reproducible Synthea background patients. M3 Done (#76 to #98, #144 to #165, #207; closed 2026-11-21): the app and its gateway run on k3s behind IdM names and certificates and Keycloak with TOTP; the desktop image's EHR launcher opens OpenEMR, and the SMART launch passes end to end on a desktop (#93); that image is `:stable` (#95). ADR 0019's spike passed (#96): with a key held in each desktop's TPM, renewed by a small root helper from an IdM sub-CA, the desktop's Chrome reaches a mutual-TLS endpoint with no prompt, and Traefik refuses any other client at the handshake. ADR 0019 revised to match (#97). Owner decision: M3 closes once ADR 0019 is built, so the EHR opens with one MFA sign-in. M4 Done (#110, #112 to #118), live on the cluster since 2026-11-10, and M5, the demo walkthrough, Done on a desktop on 2026-11-11 (#119 to #121): seven deterministic rules give exactly the expected findings for all 14 cases, from the case files and from OpenEMR's FHIR read-back, checked in CI; an agent service with no EHR credential returns them to the app, which shows each finding with its data and references in a browser launch test; its image and manifests are built (#114, #115); a pinned local model explains each finding from the finding alone, behind a guard that withholds any explanation naming data the finding lacks (#116). ADR 0019 accepted and cut over on 2026-11-13 (#144 to #165): the EHR and the clinical app answer only to LocumView desktops, which present a short-lived certificate from an IdM sub-CA with a key held in the desktop's TPM (Traefik refuses any other client at the handshake, checked); the EHR now opens with one MFA sign-in, in the owner's and the guest demo desktop; the unused Keycloak proxy was removed on 2026-11-21 (step 4b, #207), which closed M3; ADR 0019 is Built (#208). M6 in progress (#122 to #219): 32 cases (16 findings, 12 negative controls, 4 ambiguous) in four modules: stewardship, IV to PO, ADE monitoring (duplicate anticoagulation) and opioid stewardship (an opioid with a benzodiazepine or gabapentinoid, and an opioid without a bowel regimen; naloxone dropped for want of an inpatient source, #202); knowledge base 0.13.0. 30 of the 32 are approved in the owner's clinical review (after an OpenEvidence check where needed, #136, #140, #212); the AmpC finding on two pyelonephritis cases is pending (#212). The SMART launch without a second EHR sign-in (#142), fuller synthetic charts with AI-generated portraits for every patient (#146 to #160, #190), the SMART card first and always open on the patient dashboard (#181 to #185), a patient list with sex, chief complaint and last visit (#186), a non-admin demo login with a nightly reset of the EHR to a saved baseline (#178 to #180), explanations kept in memory so a reload does not run the model again (#193), and the rules' "now" taken from clinical data only (#204, #205). AmpC at every site, live since 2026-11-22 (#212, #216): a moderate-risk AmpC organism in blood or urine on a third-generation cephalosporin is flagged, with the alternative fitted to the site, following IDSA's 2026 guidance. Case library v2 (#213 to #219), so that every patient in the demo flags something: every scenario patient has a surname of their own (#214); each negative control names the finding it must not produce, and CI fails if a silenced rule fires (#217). Batch A, eleven patients gaining a finding from rules already built, is approved by the owner (#217, #218) and goes live with its image pin. Batch B, eleven new rules (suspected HIT, linezolid with serotonergic drugs, daptomycin with a high CK or for pneumonia, warfarin and nirmatrelvir-ritonavir interactions, a fluoroquinolone with a prolonged QTc, untreated bacteriuria in pregnancy, and three de-escalations): sources read, owner decisions open (#219). Next: Batches B and C (renal dosing, after the dose groundwork), then the frozen evaluation build that ends M6, whose plan is written and nothing built yet (#209) | ADR 0017 (update 2026-10-22), ADR 0019 (Accepted), docs/plans/phase9-lite-and-review-workspace.md, docs/plans/opioid-stewardship.md, docs/plans/adr-0019-spike.md, docs/evidence/clinical/20261025-openemr-m1-spike/ |
| Clinical AI | Clinical Review Workspace: invited external clinicians assess the frozen build's findings on synthetic cases, through Keycloak with MFA, Guacamole and a short-lived desktop that opens the Review app; minimal reviewer data, no license numbers; first round three clinical pharmacists. A structured expert review, not clinical validation | Planned | ADR 0018 |
| Clinical AI | Synthetic data and independence policy: synthetic patients only, no data from any employer, own resources only, not used in the owner's clinical work, no implied affiliation, reviewers recruited externally only | Adopted 2026-10-22 | docs/policy/synthetic-data-and-independence.md |
| Distributions | SUSE / openSUSE build from the same definitions | **In progress, not shipped** | Infrastructure work has begun and runs largely in parallel with the RHEL build; not supported or shipped yet |
| Distributions | Debian build from the same definitions | Planned | |

## Parked

- **FIPS mode on desktops:** GNOME Remote Desktop's RDP sign-in uses NTLM, which FIPS mode disables (tested 2026-10-19). Revisited when LocumView targets sectors that require FIPS 140 validated cryptography in FIPS mode (federal and defense health, FedRAMP), or when the remote display stack gains a FIPS-compatible sign-in. ADR 0012.
- **Clinical decision support in the EU:** requires MDR certification (Rule 11, Class IIa or higher; ISO 13485 QMS; notified body). Parked until there is a company with the capital and QMS to pursue it. In the EU, AI is limited to productivity verbs (draft, summarize, organize, retrieve). ADR 0008.

## Done so far (highlights)

- Hand-built RHEL 10.2 reference desktop: UEFI + Secure Boot, vTPM, headless GNOME Remote Desktop, branding (changelog #1 to #13).
- Strict LAN RDP validation, including GNOME's double redirection (changelog #14).
- VM moved to node1 on a LAN bridge (changelog #15).
- SOPS + age secrets with a pre-commit guard (changelog #16).
- Guacamole, Keycloak (TOTP), straight-to-desktop sessions, RDP firewalled to the cluster (changelog #17 to #19).
- Branding, public access through the tunnel, guest demo, LocumView Tour, layout switch, marketing site and email (changelog #20 to #23).
- DISA STIG with GUI applied to the reference desktop through a tailoring file reusable in the bootc build; 164 to 417 passing rules (changelog #47).
- CI on every push, with the website preview following this roadmap (changelog #48).
- Pod traffic between cluster nodes encrypted with WireGuard, closing the last unencrypted network hop (changelog #49).
- README quick start and a HIPAA technical-safeguard mapping with its evidence (changelog #50).
- The desktop as a bootc image: builds, boots with Secure Boot and the STIG's separate file systems, updates in place; FIPS mode tested and set aside (changelog #51, #52, ADR 0012).
- Desktops install from an ISO with LUKS on the vTPM and provision themselves on first boot (IdM, RDP, break-glass), with no manual steps on the VM (changelog #53).
- OpenTofu creates a desktop with its IdM host entry and removes all of it again; state encrypted (changelog #54, ADR 0013).
- CI builds, signs and attests the desktop image on a dedicated runner; the installer is built only from the signed image (changelog #57).
- Desktops accept only signed updates: the signature policy rejects unsigned images and other registries; a desktop installed by OpenTofu moved to the signed CI build on first boot and booted it (changelog #58).
- Browser baseline: Chrome for the EHR and Firefox ESR, both locked down to the DISA STIG settings; Chrome measured silent for 15 minutes (changelog #60, ADR 0016).
- Version one complete, 2026-10-20: a desktop built from a clean clone with zero manual steps, destroyed with nothing left behind, and rebuilt; its STIG scan passes 405 rules with 0 failures (changelog #59).
