# Add Video — YouTube into Kids TV

Built Dec 22, 2026 at Callan's request: paste a YouTube video, pick
the output name and quality, download it into Jellyfin for the kids
(mostly PBS content).

## How it works

Dashboard → **Add Video** → paste URL → **Fetch** (metadata preview,
nothing downloads yet) → check Show / Season / Episode / Title and
quality → **Download to Kids TV**.

- Destination: `/mnt/jellyfin/Media/Kids TV/<Show>/Season 01/<Show> - S01E03 - <Title>.mp4`
  (Jellyfin sees `/media/Kids TV/...`). Episode auto-fills as the
  next free number in that season; compilations can go in Season 00.
- Jellyfin library **Kids TV**: Shows-type (seasons, episode order,
  continue-watching) with every remote metadata/image fetcher off.
  Auto-assigned episode numbers must never pull wrong TMDB episode
  descriptions, so local NFO + thumbnail sidecars are the metadata.
  The page offers a one-click **Create Kids TV library** if it does
  not exist yet; after each download the app ensures the library and
  triggers a Jellyfin scan.
- Quality presets are MP4 H.264 + AAC (direct-plays on TV, phones,
  and the old iPad; no re-transcode): Best up to 1080p, **720p
  default**, 480p small, each with an approximate size. A lower
  H.264 height beats a higher VP9/AV1 one.
- English subtitles (manual preferred, auto otherwise) and chapters
  are embedded; thumbnail becomes the episode thumb and, for a new
  show, the poster.
- Downloads run immediately, one at a time, outside the transcode
  window. Progress/cancel/retry on the page; Discord notify on
  done/failed (same webhook + alerts toggle as health alerts).
- Staging under `Media/.incoming/youtube/<job>/`, ffprobe-verified
  (video + audio present, duration matches), then atomic move into
  Kids TV. Jellyfin never sees a partial file. Failed/cancelled
  jobs keep their partial for a resumable retry.
- Duplicates are refused by YouTube video ID; an existing output
  file is never overwritten.

## Limits (v1)

- Single public YouTube videos only. Playlists are a later phase
  (checkbox preview first). No Google cookies are stored on the
  server, so age-restricted/members-only/private videos fail with a
  plain-language error.
- yt-dlp breaks when YouTube changes. It runs from `/app/venv`
  (`yt-dlp[default]`, which carries yt-dlp-ejs) with Deno on PATH
  for YouTube's JavaScript challenges — without Deno, formats above
  360p quietly vanish. The Add Video page shows the version and has
  an **Update yt-dlp** button (pip-upgrades the venv in place; a
  container rebuild also gets the then-current release, and resets
  any in-place update).

## Deploy

Commit + push from the laptop, then pipe
`scripts/add-video-deploy.sh` over SSH (CRLF-safe form in the
script header). It pulls, refuses to recreate the app while a
transcode is encoding, creates the Kids TV folder, builds/recreates
only the `app` service, and verifies pages, yt-dlp/Deno, the
downloads API, and the `download_jobs` table (`ADD_VIDEO_OK`).
Schema migration 3 adds `download_jobs`; it applies on first open.

Config (compose env, all optional): `KIDS_TV_ROOT`,
`ENABLE_DOWNLOAD_WORKER`, plus `YT_DLP_BIN` / `DOWNLOAD_STAGING_ROOT`
overrides read by `canonical/downloads.py`.
