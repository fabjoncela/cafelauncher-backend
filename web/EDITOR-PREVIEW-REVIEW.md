# Public Edit Profile / CS2 Settings preview integration (review only)

The actual public web frontend is a static asset application served by the
backend. This draft adds an opt-in review surface, default OFF unless the
server environment explicitly contains CAFE_EDITOR_PREVIEW_REVIEW=1. It does not
change deployment configuration, existing actions, authentication, Runner,
Home controls or profile update mechanisms. Without that flag the entry is
absent and every preview asset returns 404. Do not enable on the current public
deployment as part of source review. There is no Save, Apply, or editor grant.

The six reviewed browser modules and one schema catalogue are byte-identical
vendored upstream files from Cs-script 64f848566ec5978515edf8c78e495e63de86e082,
recorded in source-manifest.json. CI checks the exact pinned Git objects and
all seven bytes/digests, not mutable main or a separately implemented schema.
Future source updates must intentionally review a new pin and regenerate all
affected files together. This is not a runtime cross-repository download.

The button opens both read-only typed preview panels for the selected profile.
The adapter uses only same-origin credential-omitting bounded GET to the fixed
schema, current public bundle and graphics history routes. It rejects redirects,
unexpected paths, invalid responses, stale selection and changed current base,
and rechecks current bundle on both sides of the history fetch. The existing
reviewed modules verify exact revision/ETag, canonical typed draft, history and
explicit partial-restore refusal. These are previews of the displayed revision,
not ongoing live freshness or authority to change it; opening another preview
gets a new current revision. No action endpoint, custom URI, private sync token,
public mutation, browser storage or local PC execution is introduced.

CI exercises actual disposable API and all six synthetic profiles, fixed asset
routing/default-off denial, unchanged CSP/ordinary action UI, no non-GET editor
route, typed form/history preview via inert DOM, stale selection cancellation,
and unchanged profile history/action queue counts. Earlier exact native browser
review qualified isolated component labels, focus, keyboard and narrow viewport;
this integration fixture is not full native browser/mobile/production UI or
authenticated Save acceptance. Actual owner authorization, append-only Save,
server-side mutation and local Apply remain separate review work.
