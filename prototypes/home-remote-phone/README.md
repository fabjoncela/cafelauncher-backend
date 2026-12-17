# Café Home Remote phone prototype

Open `index.html` directly in a browser. It is a self-contained review artifact, not an entry point for the backend or the live private dashboard. The prototype requires no network connection. The optional **Backend status** link opens the existing read-only status page. **Download Web Runner** links to the same Windows installer as the Café dashboard. Neither link runs anything on the paired PC.

## Review paths

- **Home:** Use the **Simulate** selector to compare ready, offline, waking, awaiting Windows sign-in, and unpaired states. Reachability, agent readiness, and the last wake check each have their own description.
- **Web Runner:** A sticky top-right card is available across views on wide screens. On phones and narrow windows, expand **Web Runner** below Quick actions on Home. Runner status stays **Not checked**. Web app version and update date are a static reference snapshot. **Backend status** links to the live, read-only page; **Download Web Runner** links to the GitHub release.
- **Play:** Preview the real Café profile names and CFGs, including **FabMode** and **ArliMode**. Other profile values are not loaded. **Do All** is the main shortcut; **Apply profile**, **Apply game graphics**, and **Play + Exec** remain separate. Expand FACEIT tools to find **logFc** and **rdyrepeek**.
- **Activity:** See an example with a command in progress, a failed FACEIT action, and a completed wake check. These are examples, not your personal action history.
- **Settings → Paired PC:** See the paired device and last check-in. **Replace pairing** and **Unpair PC** are mock controls. In the unpaired scenario, the **Pair a PC** placeholder is also prominent on Home. Device tools and the read-only readiness check preview live below pairing.

## UX from the current dashboard

The existing phone screen has a single high-level state line and puts power, app launches, history, and pairing on one long page. As a result, a reachable PC and a ready Café agent aren’t easily compared, and replacing pairing sits beside routine controls. This prototype gives each status a separate label, puts the state-appropriate next step near the top, and moves pairing into Settings.

The Café web app supplies the action inventory, not the visual design. The prototype uses an independent, mobile-first layout with a wider desktop sidebar view.

## Scope boundary

Only view navigation, scene selection, profile preview, and disclosure work locally. No forms submit, all mock PC controls are disabled, the content security policy blocks network connections, and no profile is applied and no private device address, credential, or real wake event is used. There are no backend, Windows agent, Tailscale, or deployment changes.

For a later implementation, connect read-only live status first, then the already-supported Home Remote actions, then individual Café workflows. Add the combined **Do All** only after the individual actions report progress, failure, and results clearly. Keep the named-action allowlist and the sign-in and CS2 safeguards.
