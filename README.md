<div align="center">

# Mobster

**Discover media. Connect with people. Create together.**

Android-first · Source-available · Actively developed

[Download APK](https://github.com/inzyhere/UniversalVideoExtractor/releases) · [Vision](#the-vision) · [Features](#what-mobster-does) · [Showcase](#showcase) · [Architecture](#architecture) · [Contribute](#build-with-us)

</div>

> **Development preview:** Android 0.6.0. The source is public, but this is not a production-ready app. Public testing builds, when available, are listed in GitHub Releases. Provider support, playback, offline availability and cross-device synchronization vary. Web and iOS are planned.

## The vision

Mobster began as a universal media downloader. The goal is bigger: a relationship- and collaboration-first platform where discovery helps people find shared interests, build meaningful connections, and create together.

From independent artists, filmmakers, actors, musicians, writers and developers to educators and everyday users, Mobster aims to help people connect through what they care about, not just how many followers they have. Media is a starting point for relationships and creative work, not the entire product.

Our pillars are identity, relationships, communities, collaboration, and media & conversation. We want one coherent experience across Android, web and iOS, backed by a shared API rather than three disconnected products.

Read the [product vision](docs/MOBSTER_PRODUCT_VISION.md) and [universal media platform design](docs/MOBSTER_UNIVERSAL_MEDIA_PLATFORM.md).

## What Mobster does

| Area | Development capabilities |
| --- | --- |
| Discovery | Mixed-source Home, Shorts, Live and Music surfaces; search, ranking, deduplication, cache-first and automatic pagination work in progress. |
| Playback | Native Media3 player, supported official embedded players, shared playback lifecycle, captions and quality controls where available. |
| Offline media | URL analysis, available video/audio format selection, scheduled downloads, background queue, playlist workflows and supported torrent transfers. |
| Contextual capture | Android Share, clipboard link detection, optional accessibility/media-session access and companion Firefox extension. |
| Accounts | Passkey-first native accounts, username identity, profile and private library; guest access and legacy migration paths. |
| Community | Profiles, follows, people discovery, text/audio posts, blocking and moderation foundations; not all flows are production-verified. |
| Personalization | Interest-based ranking, explicit feedback, local recommendation controls and optional account synchronization. |
| Video search | Independent open-web video discovery, Rust crawler, persistent frontier and metadata index under development. Provider adapters are optional inputs, not the intended coverage boundary. |

Live audience expression is designed around **Pulse**: shared, voluntary feelings during a live moment, not a separate reaction counter. Full live and collaboration experiences remain evolving work.

## What makes Mobster different

- **Entire playlist as one video:** combine compatible, authorized playlist videos into one MP4, or download selected entries individually.
- **Media detection outside Mobster:** receive shared links, detect clipboard links and optionally surface contextual media actions from Android-exposed information in supported apps and browsers. User permission is required.
- **One media hub:** discover, stream and save supported public media from multiple providers, without switching between separate download and playback apps.
- **Download your way:** choose available video/audio formats and quality, schedule downloads, manage the background queue and play offline files.
- **Persistent playback:** native video mini-player and a dedicated artwork-led music player with queue controls; provider-controlled playback where required.
- **Personalized discovery:** interest-ranked Home, Shorts, Live and Music feeds with predictive pagination and continuous video recommendations.
- **Playlist library:** open videos by artwork or title, browse an ordered queue, and save playlists locally for later.

These are development capabilities, not a guarantee that every provider or file is supported. Download only authorized media; protected streams and access controls are not bypassed.

## Showcase

Development-build illustrations based on actual app screenshots. Tap an image for a larger view.

<p align="center">
  <a href="docs/showcase/01-download-formats.jpg"><img src="docs/showcase/01-download-formats.jpg" width="30%" alt="Video and audio format selection"></a>
  <a href="docs/showcase/02-offline-options.jpg"><img src="docs/showcase/02-offline-options.jpg" width="30%" alt="Offline quality selection and scheduling"></a>
  <a href="docs/showcase/03-link-detection.jpg"><img src="docs/showcase/03-link-detection.jpg" width="30%" alt="Detected link preview"></a>
</p>
<p align="center">
  <a href="docs/showcase/04-clipboard.jpg"><img src="docs/showcase/04-clipboard.jpg" width="30%" alt="Clipboard link detection"></a>
  <a href="docs/showcase/05-instagram.jpg"><img src="docs/showcase/05-instagram.jpg" width="30%" alt="Contextual floating action on Instagram web"></a>
  <a href="docs/showcase/06-youtube.jpg"><img src="docs/showcase/06-youtube.jpg" width="30%" alt="Contextual floating action on YouTube web"></a>
</p>
<p align="center">
  <a href="docs/showcase/07-whatsapp.jpg"><img src="docs/showcase/07-whatsapp.jpg" width="30%" alt="Contextual action in WhatsApp with private details obscured"></a>
  <a href="docs/showcase/09-settings.jpg"><img src="docs/showcase/09-settings.jpg" width="30%" alt="User-controlled permissions and settings"></a>
  <a href="docs/showcase/10-community.jpg"><img src="docs/showcase/10-community.jpg" width="30%" alt="Community and personalization controls"></a>
</p>
<p align="center">
  <a href="docs/showcase/08-about.jpg"><img src="docs/showcase/08-about.jpg" width="30%" alt="About Mobster and source repository"></a>
</p>

Detection is conditional on permissions and supported inputs. A floating action does not guarantee download availability. Third-party media and marks are illustrative and remain subject to their respective rights; no affiliation or endorsement is implied.

## Architecture

| Layer | Technology / direction |
| --- | --- |
| Android | Kotlin, Jetpack Compose, Material 3, Coroutines, Media3, WorkManager |
| Extraction and processing | Python via Chaquopy, yt-dlp, FFmpegKit; optional Firefox WebExtension |
| Shared backend | Python HTTPS API, WebAuthn/passkeys, opaque sessions, PostgreSQL migrations |
| Data and storage | PostgreSQL (Neon), S3-compatible object storage, legacy Firebase integrations during migration |
| Discovery | Independent URL discovery, Rust/SQLite crawl frontier, WARC archive, Tantivy indexing, PostgreSQL video serving index, shared ranking and continuation cursors |
| Hosting | Render backend services; isolated development configuration required |

Architecture is designed for incremental scaling, not claimed to have proven mass-market capacity. Keep provider metadata, playback permissions and download rights separate. Keep credentials and production data on the server.

## Independent video search

Mobster is building its own video-only search engine for public web media, rather than embedding another search engine or restricting discovery to a fixed provider catalogue. Search results are intended to represent actual videos, with verified watch-page metadata and source attribution, not a general list of articles, forums or text documents.

The development architecture reuses Common Crawl URL-index samples, publisher video sitemaps and discovered links, a robots-aware Rust crawler, persistent SQLite scheduling, WARC/Tantivy and the existing PostgreSQL serving index. Local dataset checkpoints support resumable discovery; provider adapters remain optional. Acquisition is designed around a zero-paid-service budget, not a claim of unlimited free compute or global index completeness.

**Current search milestone (December 16, 2026; isolated rehearsal, not production):**

| Measurement | Latest live rehearsal |
| --- | ---: |
| Distinct public searchable records, combined snapshots | 944 |
| Indexed publisher domains | 21 |
| Exact-title controls | 20/20 |
| Basic queries with results | 1/10 |
| Synthetic complex/multilingual queries with results | 0/16 |
| Mean local lexical retrieval and ranking | 8.77 ms |

The complex-query workload is synthetic, not actual user traffic. Nonempty results do not prove judged relevance, and local retrieval latency excludes network, crawling and Android rendering. Search coverage remains insufficient for release. Subsequent development changes improve discovery fairness, seed reuse, restart recovery and transfer failure isolation, but have not been remeasured in a complete native run.

Follow the [binding search roadmap](docs/MOBSTER_GLOBAL_SEARCH_ROADMAP.md), [search architecture](docs/MOBSTER_VIDEO_SEARCH_REPLACEMENT.md), [release verification notes](search-engine/AUTONOMOUS_SEARCH_RELEASE.md) and [active draft implementation](https://github.com/inzyhere/UniversalVideoExtractor/pull/161). The draft is not yet merged or deployed.

## Roadmap

1. Backend foundation, identity and account security.
2. Profiles and reliable private account data.
3. Discovery, search, feeds, Shorts, music, playback, downloads and live.
4. Individual personalization and measurable performance.
5. Social graph, communities, collaboration, web and iOS clients.
6. Community-wide intelligence only after privacy and safety foundations are dependable.

Advertising and creator monetization are future possibilities, not current features. See [platform extensibility](docs/MOBSTER_PLATFORM_EXTENSIBILITY.md) and the [completion tracker](docs/MOBSTER_COMPLETION_TRACKER.md). Source changes are not automatically device-verified.

## Downloads and release status

[**Download Mobster for Android**](https://github.com/inzyhere/UniversalVideoExtractor/releases)

Android 10+ · ARM64-v8a. The one-time maintainer-authorized CI build publishes a debug-signed 0.6.0 testing pre-release only if compilation and APK signature verification succeed. The release includes an APK and SHA-256 checksum. It is not a stable or device-verified release. A different signing certificate may prevent updating an existing installation; back up data before changing installations.

Recent development: artwork-led native Music, continuous recommendations using Home ranking, native-account notification routing, public audio-track discovery improvements, and publish-on-submit for new community posts with eligible attachments. Actual provider playback and passkey creation still depend on real-device verification. Uploaded media must pass storage, safety and rights checks before becoming publicly accessible; legacy drafts are not automatically exposed.

Playlist browsing now includes a device-local saved playlist library, playback from track titles/artwork and a bounded next-video queue. Returning from the player keeps the playlist screen on the activity stack. Native Music discovery uses the shared provider continuation and lookahead machinery; Shorts embeds preserve official controls and forward vertical swipe gestures to the pager. These are development changes pending compilation and device verification.

## Development

Canonical branch: `feature/mobster-discovery-feed`.

```sh
git clone --branch feature/mobster-discovery-feed https://github.com/inzyhere/UniversalVideoExtractor.git
cd UniversalVideoExtractor
```

Android baseline: Android 10 (API 29) or later, target SDK 36, ARM64-v8a. Inspect [app build configuration](app/build.gradle.kts) for exact toolchain versions and local overrides. Configure your own development endpoints, signing and Firebase resources; never use production credentials.

- [Native authentication](docs/MOBSTER_NATIVE_AUTH.md)
- [Local Firebase configuration](docs/MOBSTER_LOCAL_FIREBASE_CONFIG.md)
- [Backend architecture](docs/backend-architecture.md)
- [Endless feed implementation](docs/MOBSTER_ENDLESS_FEED.md)
- [Music API](docs/MOBSTER_MUSIC_API.md)
- [Global web search](docs/MOBSTER_GLOBAL_WEB_SEARCH.md)
- [Independent video search roadmap](docs/MOBSTER_GLOBAL_SEARCH_ROADMAP.md)
- [Search verification and release notes](search-engine/AUTONOMOUS_SEARCH_RELEASE.md)
- [Platform extraction](docs/platform-extraction.md)

GitHub Actions APK publishing is restricted to the explicit one-time maintainer release trigger; ordinary pushes and contributions do not build APKs. Local development/testing is permitted under the license. No production deployment is authorized by a contribution.

## Build with us

**Developers, designers, researchers and curious builders: we'd like to hear from you.**

Whether you're learning your first Kotlin screen or experienced in distributed systems, there's meaningful work here. Help us make media discovery faster, playback more reliable, interfaces more accessible, account boundaries safer, and collaboration more useful.

Explore the code, study the architecture, and discuss ideas or reproducible bugs with [@inzyhere](https://github.com/inzyhere). Start small: a clear bug report, focused design improvement, documentation correction or thoughtful architecture proposal matters more than a giant rewrite.

[Browse issues](https://github.com/inzyhere/UniversalVideoExtractor/issues) · [Contribution guide](CONTRIBUTING.md) · [Contributor License Agreement](CLA.md)

The source is public; formal external code acceptance remains gated until the maintainer establishes the private CLA assent process and opens intake. Do not submit private legal identity or credentials in public issues. Accepted contributions require affirmative CLA assent and maintainer review. No payment or revenue share is implied.

## Privacy, safety and responsible media access

- Download or import only media you own or are authorized to save, consistent with applicable law and provider terms.
- No DRM, paywall, login or access-control bypass; no cross-app cookie extraction or private app-storage scraping.
- Optional detection uses Android-exposed information with user consent. WhatsApp examples do not imply access to private messages, statuses or files.
- Keep private account data and secrets out of public reports. Test security changes in isolated environments; see [SECURITY.md](SECURITY.md).
- Provider support depends on current interfaces, permissions and formats. Android manages scheduling and background execution.

## License

Copyright © 2026 SHAIKH IJMAM SHAIKH MUKHTAR.

Mobster's original covered work is licensed under the [Mobster Development License v1.0](LICENSE), a **source-available** license, not an OSI open-source license. Learning, local development and preparing contributions are permitted under its terms. Commercial exploitation and independent distribution are reserved, subject to applicable law, GitHub's terms and separate permissions. Third-party rights remain governed by their own licenses; see [third-party notices](app/src/main/assets/licenses/) and the [license audit](docs/THIRD_PARTY_LICENSE_AUDIT.md). Review these before redistribution.

Maintained by [inzyhere](https://github.com/inzyhere).

**Let's build something worth using.**
