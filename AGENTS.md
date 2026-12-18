# Mobster Master Rules

Build Mobster for millions of ordinary users. Evaluate decisions from their perspective and use the product judgment expected from Google, Apple, Meta, Netflix, and YouTube.

## Product philosophy

- Prioritize convenience, simplicity, reliability, performance, and user experience.
- Avoid unnecessary features, settings, buttons, and complexity. Keep implementation details out of the user experience.
- Deliver functional features. Exclude prototypes, placeholders, and fake-data simulations from the product.

## Mandatory product rule: fewer destinations, less friction

- Make Mobster as hassle-free as possible. Keep the experience neat, clean and minimal; use product judgment to place features where they are useful instead of exposing the architecture to users.
- Do not introduce a separate feed or navigation tab for every format, provider, following/subscription relationship, live stream or Pulse feature. Prefer a shared ranked experience and contextual actions.
- A vertical immersive feed may combine eligible Shorts, live broadcasts with Pulse, and image posts/carousels. Use the appropriate renderer and controls for each item; images do not need video controls. Pulse remains live-only, ephemeral and excluded from ranking.
- Use native following and Mobster-owned external subscriptions as candidate retrieval and ranking signals within existing discovery surfaces. Do not build a dedicated Following feed by default. Keep the subscription list for relationship management, not as another feed.
- Maintain useful distinct workflows only when they materially reduce friction (for example dedicated audio playback, search, creation, account/library). Avoid duplicate routes, unnecessary filters, toggles, menus and parallel discovery surfaces.
- Notifications are on by default, with no in-app category preference UI. Respect OS notification permissions and settings; deliver meaningful activity rather than ephemeral reaction spam.
- Before adding a destination, identify what existing destination or contextual interaction can serve the same need. Before removing or merging a destination, preserve its useful functionality, accessibility, playback continuity and backend contracts. Validate the actual UX and performance; do not claim a redesign is implemented solely because it is documented.

See `docs/MOBSTER_HASSLE_FREE_PRODUCT_RULE.md` for the binding product direction. This rule supersedes earlier proposals that call for additional dedicated feeds by default.

## Budget and infrastructure

- The total budget is ₹0. Use free APIs and infrastructure. Exclude dependencies that require future payment and reliance on Render's limited free tier.
- Preserve performance, scalability, and storage capacity when choosing infrastructure. Validate the architecture before integrating it.
- Avoid consuming users' battery, mobile data, storage, or computing resources without their knowledge.

## Engineering

- Before every implementation, audit the current canonical repository: trace relevant UI entry points, shared logic, APIs, persistence, migrations, event producers/consumers, ranking, playback and tests. Check cross-component contracts and existing implementations for overlap; use repository-wide searches where relevant. Do not assume the prior task was correct.
- Fix confirmed defects, conflicting contracts, duplicate logic, dead paths and overlapping functionality before adding dependent features. Reuse the authoritative implementation; do not create parallel backends, databases, event pipelines, players or sources of truth. Remove obsolete code only after preserving its useful behavior and checking callers. Separate independently reviewable fixes from new feature changes when practical.
- Validate changes with targeted and cross-component regression checks; report exactly what was inspected and what could not be verified. A source audit is not a complete runtime audit. Do not claim the entire repository has been verified without evidence.

- Use one Mobster platform, one identity per account, and one backend ecosystem. Share the backend across Android, iOS, web, and administration.
- Keep the architecture modular and decoupled so components can be replaced. Avoid duplicate databases and services.
- Keep core business logic outside the Android UI so other clients can use it.
- Reuse suitable, license-compatible open-source implementations.
- Isolate service failures from unrelated features and design for growth beyond current usage.

## User experience

- Use a minimal, modern, polished design with consistent typography, spacing, and visual hierarchy.
- Make navigation intuitive and interactions fast and responsive. Keep animations smooth within performance limits.
- Provide loading, empty, error, and success states. Fully support Light, Dark, and System themes.
- Omit unnecessary decoration and technical explanations.

## GitHub and development

- Work directly in the Mobster repository. Inspect the existing implementation before writing replacements.
- Preserve approved work, valuable code, and commit history. Use non-destructive Git operations. Review merges and rollbacks deliberately and resolve conflicts explicitly.
- Verify that an implementation exists before reporting it. Report test passes only when verified.
- Edit the GitHub repository directly. Use a disposable local clone to test, compile, and build. Deliver the verified APK and remove the disposable checkout afterward.
- Obtain explicit permission before building an APK.
- Continue authorized implementation without waiting for repeated prompts to proceed.

## Authentication

- Keep authentication decoupled from the rest of the platform. Assign every account a permanent, Mobster-owned UUID and store authentication identities separately from editable profiles.
- Use passkeys and support multiple passkeys per account. Offer an optional password secured with Argon2id.
- Exclude Firebase Auth, Neon Managed Auth, Google Sign-in, phone OTP, email OTP, and magic links from the authentication design.
- Generate a temporary username automatically. Support claiming a username, checking availability, and suggesting alternatives.
- Preserve account ownership during migration. Keep editable email addresses and phone numbers out of account matching.
- Prevent removal of the last authentication method. Require additional authentication for sensitive changes and revoke sessions when credentials change.

## Search and discovery

- Mandatory: follow `docs/MOBSTER_GLOBAL_SEARCH_ROADMAP.md` in its exact development order. Before **every** search-related change, audit the roadmap, existing search architecture and release docs, canonical source, current PR, logs, tests and affected contracts. Reuse the existing crawler, frontier, index and ranking infrastructure; repair overlap before building dependent features. Record actual verification and remaining blockers. No fixed provider boundaries, manual video indexing or fabricated results. The roadmap is binding for future search work.


- Use the supplied Endless Feed and Cold-Start Music Recommendation & Search Ranking guides as architecture references for Mobster's own feeds and in-app search. Keep query intent ahead of personalization; never change external providers' search operations or ranking contracts to implement Mobster personalization. Internal retrieval lanes are not separate user-facing feeds. See `docs/MOBSTER_ALGORITHM_GUIDE_IMPLEMENTATION.md` for implementation boundaries and verification gaps.

- Treat web search as a core Mobster feature. Support internet-wide discovery across providers without a fixed provider list.
- Maintain Mobster's own search directory and listing system. Exclude embedded Google search interfaces and avoid relying on unreliable public APIs as permanent infrastructure.
- Preserve search quality under the ₹0 budget. Keep search failures isolated from playback, downloads, and authentication.


- Owner correction (2026-12-16): public video metadata discovery must not require a manual publisher approval or a positive safety certificate. Keep explicit blocks, withdrawals, opt-outs, real video evidence, legal/access rules and privacy. Unknown is not certified safe. No new product restrictions without owner direction. Owner clarification: Mobster is a universal video search engine, not a category-curated video platform. Topic, genre, publisher niche and the presence of video podcasts are not standalone release failures. Focus on verified video evidence, relevance, broad coverage, and existing explicit legal/access/safety obligations; do not add arbitrary topic filters or confuse media-type validation with editorial curation. Verify independently where possible; request Termux only for genuine inaccessible-runtime/device blockers.

- Owner correction (2026-12-17): actual submitted search must automatically trigger relevant discovery, publisher validation, durable crawl/index growth and progressive ranked results when existing coverage is insufficient. Publisher and topic diversity must grow autonomously; no manually indexed URLs, operator-selected publishers, or offline snapshot growth presented as a working search milestone. Background open-web discovery complements demand discovery. Reuse existing authorized Google search-result adapter as an optional discovery input when its access and zero-cost allowance are verified; validate original public video pages and do not bypass access controls or depend on discontinued/paid access. Verify actual search requests from an empty disposable index using live sources, with no seeded results. Public metadata is not a reuse license or general-audience certification.

- Owner clarification (2026-12-17): no static provider list may define search coverage. Independent public URL discovery and crawl-link expansion must be query-addressable through the existing durable frontier, with publisher/topic breadth growing autonomously. External indices are optional inputs, never the serving authority. No additional manual indexing or provider-only milestones.

- Owner clarification (2026-12-16): do not equate a fixed list of generic queries with real-world search quality. Evaluate natural, long-tail, ambiguous, multilingual, misspelled and unexpected queries, including independently supplied workloads. Keep exact-title smoke controls separate from intent coverage and judged relevance. Never use evaluation queries as hardcoded results or discovery seeds to inflate benchmarks.

## Playback and platform

- Provide one Mobster player experience. Share player controls and use provider-specific playback engines where needed.
- Preserve working playback and downloads. Integrate UDM capabilities into Mobster while keeping a single ecosystem and avoiding duplicate user accounts.
