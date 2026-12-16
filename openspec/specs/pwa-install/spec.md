# PWA Install

## Purpose

Drover installs to the phone's home screen as a standalone app and always runs the latest pushed code when online.
The install plumbing is served without authentication so installation and icons always work.

## Requirements

### Requirement: Unauthenticated PWA assets

The server SHALL serve `/sw.js` (`application/javascript`, `Cache-Control: no-cache`, `Service-Worker-Allowed: /`),
`/manifest.webmanifest` (`application/manifest+json`, no-cache) and `/icon-180.png`, `/icon-192.png`,
`/icon-512.png` (`image/png`, public, one day) without requiring the token. A missing icon SHALL return 404.

#### Scenario: Install before login

- WHEN a browser fetches `/manifest.webmanifest` with no cookie
- THEN it receives the manifest, not 401

### Requirement: Manifest

The manifest SHALL declare name "herdr voice", short name "herdr", `start_url` `/`, scope `/`, `display`
`standalone`, portrait orientation, background and theme color `#07080c`, and 192 and 512 px icons (the 512 icon
also as maskable). The page SHALL also set apple-mobile-web-app meta tags and an apple-touch-icon.

#### Scenario: Standalone launch

- WHEN the app is launched from the home screen
- THEN it opens `/` in standalone display, which still requires the `hv` cookie

### Requirement: Network-first service worker

The service worker SHALL skip non-GET requests, cross-origin requests and `/api/*`. It SHALL fetch pages and static
assets network-first and fall back to the cache (`hv-cache-v1`) only when offline; navigations SHALL be cached by
path so `?k=` URLs share one entry. It SHALL `skipWaiting`, claim clients, and delete old caches on activate.

#### Scenario: Offline

- WHEN the network is down and the page was cached
- THEN the cached page is served

### Requirement: Self-updating page

The v3 page SHALL register the service worker on load, check for a new worker every 60 seconds, and reload once
when the controlling worker changes. It SHALL also compare a hash of the live page and reload if it changed while
the app is idle.

#### Scenario: New version

- WHEN a new sw.js is deployed
- THEN the app takes it over and reloads once
