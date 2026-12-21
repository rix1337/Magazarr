# Magazarr

<img src="https://raw.githubusercontent.com/rix1337/Magazarr/main/assets/magazarr-icon.png" data-canonical-src="https://raw.githubusercontent.com/rix1337/Magazarr/main/assets/magazarr-icon.png" width="64" height="64" />

Magazarr is a small magazine-only companion for Quasarr.

It keeps a free-text magazine list, searches Quasarr for recent issues, sends chosen releases back to Quasarr for download, imports the largest PDF from completed JDownloader folders, and exposes the library through OPDS.

<img src="https://raw.githubusercontent.com/rix1337/Magazarr/main/assets/magazarr-screenshot.jpg" data-canonical-src="https://raw.githubusercontent.com/rix1337/Magazarr/main/assets/magazarr-screenshot.jpg" alt="Magazarr web UI showing magazine covers with download and error status" width="100%" />

Magazarr automatically searches active titles every 60 minutes by default and checks completed downloads for import every minute by default. Set either interval to `0` to disable that background task.

## Run

```bash
uv run magazarr
```

Open `http://127.0.0.1:8090`.

## Docker

Local build:

```bash
uv build
mkdir -p docker/dist
cp dist/*.whl docker/dist/
docker build -t magazarr:local docker
```

Local run:

```bash
docker run --rm \
  -p 8090:8090 \
  -v "$PWD/config:/config" \
  -v "$PWD/library:/library" \
  -v "$PWD/output:/output" \
  magazarr:local
```

Compose template lives at `docker/docker-compose.yml`. Replace `ghcr.io/your-github-user/magazarr:latest` with your published image.

## Required Settings

- Quasarr URL and API key.
- Completed package folders reported by Quasarr must be visible to Magazarr at the exact `output_path` Quasarr reports.
- Library directory for imported PDFs. Docker defaults to `/library`; local runs default to `library`.

## Run Quasarr Locally For Testing

In a second terminal:

```bash
cd ~/PythonProjects/Quasarr
INTERNAL_ADDRESS=http://127.0.0.1:8080 uv run quasarr
```

Use the API key printed by Quasarr in Magazarr settings:

- Quasarr URL: `http://127.0.0.1:8080`
- Search category: `7000`
- Download category: `docs`

Quasarr still needs working JDownloader credentials and at least one configured magazine-capable hostname before a real download can complete.

## Quasarr Integration

Magazarr talks to Quasarr through its DDL API v1 at `/api/v1`, with the API key in the `X-Api-Key` header. It needs a Quasarr release that offers this API.

- Search: `GET /api/v1/releases?category=7000&q=<title>`, paged until `has_more` is false.
- Download: `POST /api/v1/downloads` with the release ID and the download category (`docs`).
- Status and import: `GET /api/v1/downloads`. Magazarr imports a download once it is `import_ready`, then removes it with `DELETE /api/v1/downloads/{id}`.

Magazarr stores each release as `ddl://<source>/<release ID>`. Releases saved before the switch keep their legacy Quasarr links: retrying or unskipping one finds the same release again by title and source, and only falls back to the legacy `/api` endpoint when Quasarr no longer lists it. Downloads already running keep their package IDs, which the DDL API reports as download IDs, so they finish and import without any action.

## OPDS

OPDS root is:

```text
http://127.0.0.1:8090/opds
```

Optional basic auth applies only to OPDS routes.

Imported PDF issue entries expose a cover image link. Magazarr renders page 1 of the
PDF as a cached PNG on first cover request.

## License

MIT License. Copyright (c) 2026 RiX.
