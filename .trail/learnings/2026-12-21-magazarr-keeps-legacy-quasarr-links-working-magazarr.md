---
title: Magazarr keeps legacy Quasarr links working after moving to the DDL API
author: Magazarr
date: 2026-12-21
branch: main
cost: { minutes: 7, tokens: 197390 }
id: l-15f7472e
scope: repo
status: active
src: agent
touches:
  - magazarr/quasarr_client.py
  - tests/test_quasarr_client.py
  - magazarr/utils.py
  - assets/magazarr-screenshot.jpg
  - assets/magazarr-icon.png
---

## Decided
Magazarr uses Quasarr's DDL API v1 for search, grab, status and delete. New releases are stored as ddl://<source>/<release_id> in the existing download_url column, so no schema migration is needed and the source key stays readable for same-title duplicate checks. Rows written before the switch keep legacy payload links: grabbing one searches the title again and grabs the release with the same title and source, then falls back to the legacy addurl endpoint.

## Tried and ruled out
Converting legacy links to release IDs offline: release IDs are sealed with a per-installation key, so only Quasarr can mint them.

## Watch out
Native downloads report downloader_connected false with a stale list during JDownloader outages; the client raises so the sync never marks downloads as disappeared. An unknown download category is retried without one, matching the legacy fallback to docs. Download IDs equal the old SABnzbd nzo_id, so in-flight packages keep matching.

In the code: magazarr/quasarr_client.py (add_url, grab, queue_and_history, download_slot), magazarr/utils.py release_source.
