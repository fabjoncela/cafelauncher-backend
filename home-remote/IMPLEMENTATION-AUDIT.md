# Cafe Home Remote implementation audit

## Evidence and scope

Read-only audit of [backend main e03fd87](https://github.com/fabjoncela/cafelauncher-backend/tree/e03fd87), [Cs-script main a969a0f](https://github.com/fabjoncela/Cs-script/tree/a969a0f), and the matching [mobile prototype 767c4b4](https://github.com/fabjoncela/cafelauncher-backend/tree/767c4b4/prototypes/home-remote-phone). The [tray badge and name c23a381](https://github.com/fabjoncela/Cs-script/commit/c23a381) were review-only. The public Cafe home and status pages and the private dashboard and health page answered GET requests. The private dashboard said “Offline or signed out”; this did not establish the PC's power or sign-in state. Deployed hashes, non-owner tailnet policy and Windows command execution were not verified in this audit. No command, enrollment, deployment, or replacement was performed.

## Decisions and blockers

1. Keep the public browser-local Web Runner separate. Its ticket opens an installed Windows protocol handler on the browser's PC. Home Remote uses the private ProDesk queue and Cafe Home Agent on the paired PC. Reuse vetted Windows actions and contracts, not the public browser handlers. Keep private Serve, owner identity and same-origin writes, scoped device credentials, and fixed allowlists on both sides.
2. Use fresh check-ins and honest power labels. The original 15-second readiness window does not prove the PC is signed out if stale. A Tailscale reply is evidence from one check, not proof of current power, a reboot, or sign-in. Separate **Windows sign-in not independently measured**, **last agent heartbeat / readiness**, **last peer evidence**, **last wake request**, **private dashboard health**, and **public Web Runner status**. Allow pairing pending, unconfirmed wake and unconfigured probing. A heartbeat can end a wake probe before a reply is recorded.
3. Preserve compatibility. The current device poll schema is strict and does not negotiate versions. Keep old payloads intact and gate new actions on explicit paired-client support. Test old agent/new server and new agent/rolled-back server. Don't share agent credentials with the phone UI. The ProDesk updater currently deploys only dashboard.py, tests a candidate, defers active jobs and rolls back on failed health. Standalone prototype HTML is not deployed by it. If adding external assets later, ship/test/roll back the whole bundle atomically.
4. Don't use the current short-job queue for long workflows. It allows one live job and deduplicates the same request ID. Unclaimed jobs expire after 12 seconds, claimed jobs become outcome unknown after 60 seconds, and the Windows helper waits up to 30 seconds. A missing result is not failure or permission to rerun. Add structured progress, explicit terminal/uncertain outcomes, coordinated local/remote execution and cancellation before longer jobs.

## Control and status inventory

| Preview surface | Reusable path, gap, or intended behavior |
| --- | --- |
| Home / Play / Activity / Settings; Go to Play; Pairing settings; disclosure panels | Local navigation/layout can be reused. Remove simulation controls and fixture history. Preserve the sticky desktop runner card and inline mobile disclosure. |
| Power on | Reuse guarded ProDesk Wake-on-LAN for a paired PC that has checked in, cooldown and optional bounded peer check. Show sent, checking, reply, no confirmed reply and unavailable separately. Don't auto-repeat or claim sign-in. |
| Open Steam / Open NVIDIA / Open Cafe, wherever shown | Reuse the four-action private protocol's three launch commands and local permission checks. Steam and NVIDIA already block when CS2 is running in the same Windows session. “Launch requested” is not “opened.” |
| Check this PC, readiness details | Existing private Detect PC only confirms Steam presence. Label the first control **Check Steam**. Steam session, CS2 install and full diagnostics need a separate sanitized contract. Logitech DPI verification happens during Apply profile. |
| Paired PC / device name / last check-in; Pair, Replace, Unpair | Reuse the one-PC workflow, 10-minute one-use enrollment and user-protected device token. Show pending before first check-in. Label the PC generically unless a name is available. Confirm replacement and revocation; replacement revokes the prior pairing immediately. Neither undo already started work. Pause/Quit are not unpairing. |
| Active profile / selector / details | Live profile IDs are FabMode → fab.cfg, ArliMode → arli.cfg, BrileMode → brile.cfg, ArmlMode → arml.cfg, OliMode → oli.cfg and Provmode → prov.cfg. Read profile metadata and revision from trusted backend data. **Selected profile** is not applied state. Pin ID/revision for each job and surface changes before resubmission. |
| Apply profile | Reuse the Windows preflight and verified revision. Verify the unique Steam/CS2 target; Steam login is optional for this action. Configured apps may launch; make that visible before submission. Needs a new named Home action. |
| Apply game graphics | Reuse the verified preset and pinned helper, preserving partial/skipped results. Gate unsafe changes while CS2 is running. Needs a new named Home action. |
| Play + Exec | Reuse the verified CFG install and Steam/CS2 launch logic after validating session, unique config target, pending edits and whether CS2 started. Needs a new named Home action. |
| Do All | Checks Steam is signed in, waits up to 10 minutes for FACEIT Anti-Cheat to show an account and Connected, then Apply profile → Apply game graphics → Play + Exec. Rechecks FACEIT before launch. Known partial can continue; failed/skipped/interrupted/unknown stops later steps. Does not run logFc or rdyrepeek. Wire last. |
| logFc / rdyrepeek | Separate later Windows work. logFc needs opted-in Home FACEIT settings and interactive session. rdyrepeek needs the local Chrome profile, verified helper and extension/prompt handling. Never send credentials or prompt input through the phone/ProDesk. |
| History / progress / Stop / log download | Reuse sanitized private recent outcomes, not public per-tab history. No private progress, Stop or export contract now. Distinguish canceled before launch from stop requested after work could have changed the PC. Export redacted per-job summaries rather than raw logs. |
| Runner status / Web app version / Updated / public status / Windows installer download | Public Cafe metadata is separate from the paired agent and private ProDesk health. At audit the public app showed v0.1.0 and Dec 17 2026. Treat a public runner reply as browser-local, not a paired PC check. Links can remain links; the installer is a local Windows download, not remote installation. |

## Delivery and test plan

1. Add an owner-only read-only preview beside the existing private UI. Show separate reachability, last wake, readiness, and recent jobs. No PC controls, pairing edits or public deployment.
2. Wire only existing private wake, three launches and Check Steam. Keep the proven pairing screen and old dashboard available; verify automatic deployment and rollback.
3. Add version-gated Play actions individually with structured job results, then Do All. Keep FACEIT helpers, full diagnostics, Stop and log export disabled until separately tested.

**Fixtures:** owner boundary, stale check-in and misordered wake events, pairing pending/expired, missing probe, no repeated POSTs or job replay, withheld outcomes, concurrent taps, both mixed-version directions, rollback, partial/cancel and stale profile revisions, mobile/desktop no overflow and all preview commands disabled.

**Physical acceptance (later, with approval):** full shutdown on cellular with wired Ethernet, wake/peer evidence before sign-in, fresh readiness after sign-in, pause/resume and quit/start, missing launcher, CS2-safe Steam/NVIDIA guard, absence of side effects across an update/rollback, and replacement/unpair on a disposable pairing. Test each Play action against real Steam/CS2, and verify FACEIT loss prevents launch. Keep the existing dashboard available until this passes.

## Follow-up: staged private Play/FACEIT protocol

The v2 dashboard advertises no Play actions until the paired Home Agent supplies a fresh heartbeat with locally enabled names. Existing v1 polls, result posts, pairing, wake, and quick actions keep their prior wire format and shared one-job queue. The owner-only Play form sends the action, a unique request ID, and a selected known profile when applicable. The ProDesk reads the profile revision from its fixed loopback CafeLauncher API, pins that revision, and shows it in Activity. rdyrepeek carries no profile. The Home Agent does the Windows work; this does not start or install a public Web Runner.

Only the named per-profile actions Apply profile, Apply game graphics, Play + Exec, and logFc and the profile-free action rdyrepeek can be opted in through the paired Windows PC. Do All stays disabled. Public-facing HTML and API routes do not acquire access to the private queue. Activity reports allowlisted outcomes and does not accept arbitrary logs, paths, URLs, or credentials. An unreported action is shown as an unknown outcome, not run again automatically.

Compatibility checks cover old/current agents and the shared queue, plus profile revision validation, expired results, and replay behavior. Real launch, FACEIT login and Repeek checks on the paired PC are not part of backend CI or a substitute for rollout acceptance.
