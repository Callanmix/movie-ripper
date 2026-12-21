# Transcode profile research (2026-12-20)

Status: implemented 2026-12-20 (chunk 1: hw decode, per-class qp,
thermal 88/80; chunk 2: audio policy + classification below).
Playback decision: best quality, TV/phone now, theater later.
Queue at research time: 8,616 files, ~8.0 TB, 2,559 h
(DVD features 923/4,737 GB, Blu-ray features 34/1,060 GB,
DVD extras 7,144/1,740 GB, Blu-ray extras 515/466 GB).
Worker paused via `/data/PAUSE` until profiles are settled.

## Principles (industry practice: Tdarr/FileFlows/Unmanic/HandBrake)

- HEVC in MKV is the standard library-shrink target; AV1 is smaller
  but client support is still patchy. Quality-based rate control
  (CRF/QP), never fixed bitrate, so easy scenes shrink and hard
  scenes keep bits. Resolution-tiered quality is normal practice
  (e.g. x265 CRF 20 SD / 21 720p / 22 1080p in one Tdarr flow;
  CRF 22 "visually transparent" is the common Tdarr default).
- Hardware encoders (VAAPI) are 5-10x faster than CPU x265 but less
  bit-efficient at the same quality. VAAPI `-qp` is constant QP,
  which does not adapt to scene complexity like CRF; `-global_quality`
  tries ICQ and falls back to CQP on AMD/Mesa. QP numbers are NOT
  comparable to CRF numbers. With 2,559 h queued, VAAPI speed wins;
  CPU x265 only makes sense for a small high-value subset
  (the 34 Blu-ray features, 70 h) if samples show VAAPI waste.
- Test on a small batch (~10 files), keep originals until verified,
  process overnight. All already true here; add: verify by full
  decode + duration/audio checks (worker already does duration,
  codec, loudness), and replace only on a size win (already 90%).
- Strip unwanted audio/subtitle tracks: on Blu-ray remuxes this
  alone saves 1-5 GB/movie. Track selection is an audio decision
  as much as codec choice.

## Video profiles (provisional, confirm with samples)

| Class | Encode | Quality | Notes |
|---|---|---|---|
| Blu-ray feature | HEVC 1080p keep res | qp 22-24 | 34 files; quality first |
| DVD feature / episode | HEVC keep res+SAR | qp 24-26 | deinterlace/detelecine per source |
| HD extra | HEVC max 720p | qp 28-30 | was 480p qp32: too aggressive |
| SD extra | HEVC max 480p | qp 30-32 | already SD, shrink hard |
| Shows | same as source class | +0-1 qp | volume argues slightly smaller |

DVD specifics: film DVDs are usually progressive with 3:2 pulldown
flags (inverse telecine territory), TV/animation is often truly
interlaced or hard-telecined. Current worker deinterlaces (bwdif)
only when field_order flags interlaced. Risks to check in samples:
combing on unflagged interlaced content, duplicate frames/judder
on telecined content, anamorphic SAR preserved through hwupload,
and black-bar cropping (not currently done; bars waste bits but
cropping changes geometry for Jellyfin - probably skip).

Classification must be fixed before mass encode: kind is currently
folder/suffix only, so 2-minute fragments queue as "features"
(923 DVD features vs ~650 movies). Add duration + largest-title-
per-folder logic; audit duplicates (e.g. DVD + Blu-ray of same film).

## Audio policy (the 3 GB problem)

A lossless Blu-ray track (TrueHD/DTS-HD MA, ~3-5 Mbps) is ~3 GB
per 2 h. Nobody needs to keep that unless they have an Atmos/
lossless setup they care about. Options for the main track:

| Target | 5.1 bitrate | per 2 h | Compatibility |
|---|---|---|---|
| E-AC3 (Dolby Digital+) | 640k | 576 MB | TVs/soundbars/receivers bitstream it; streaming standard |
| AC3 (Dolby Digital) | 640k max | 576 MB | most universal, incl. optical; 5.1 ceiling |
| Opus | 256k | 230 MB | most efficient; clients decode, receivers don't bitstream |
| AAC | 384-448k | ~400 MB | browsers/phones; weak receiver support |

Recommended defaults:

- Main surround track: **E-AC3 640k** (5.1). Near-transparent for
  movie mixes, bitstreams to TV/soundbar/receiver, Jellyfin
  direct-plays on Android TV/Roku/Safari-class clients. Choose
  Opus 256k instead only if playback is mostly phones/browsers
  and size beats receiver compatibility. AC3 640k if optical
  output is in play (E-AC3 doesn't fit S/PDIF).
- 7.1 sources: ffmpeg's E-AC3 encoder is effectively 5.1, so 7.1
  either downmixes to 5.1 E-AC3 or goes Opus 384-448k to keep
  channels. Decide by whether 7.1 playback exists in the house.
- Atmos: converting TrueHD Atmos to E-AC3 loses Atmos (ffmpeg
  can't write E-AC3 JOC). If Atmos matters now or soon, keep the
  TrueHD track on those titles and accept the size, or keep both
  (TrueHD + E-AC3 compatibility track, the common Jellyfin fix).
- DVD AC3 448k: **copy, don't re-encode** - already lossy at a
  sane bitrate; re-encoding only loses quality. Same for any
  AC3/E-AC3/AAC track already at/below target bitrate.
- DVD/Blu-ray DTS core 768k-1.5 Mbps: convert to E-AC3 640k
  (DTS is bitrate-inefficient and poorly supported on clients).
- Stereo main (old movies, shows): AAC or Opus 160k; mono 96k.
- Commentary/secondary tracks: AAC/Opus 96-128k stereo, or drop.
  Foreign dubs: drop unless wanted - biggest easy saving after
  the main-track conversion. Decision needed.
- No extra stereo compatibility track by default: Jellyfin audio
  transcoding is cheap; a second track costs 115-230 MB/movie.
  Add one only if a specific client misbehaves.
- Extras: first track only, AAC/Opus 96-128k stereo (current
  96k AAC is fine; Opus 96k slightly better).

## Subtitles

Keep original tracks (forced subs matter). But PGS (Blu-ray) and
VobSub (DVD) are picture subtitles: clients that can't render
them force Jellyfin to burn them in = full video transcode at
playback. Long-term fix is adding SRT (OCR or OpenSubtitles)
alongside, not instead. Separate project; don't block encoding.

## Rollout

1. Sample encodes + audit (`phase2-profile-samples.sh`).
2. Fix classification; decide track-keep policy + Atmos question.
3. One-file test per class, watch/listen, check Jellyfin direct play.
4. Encode in tranches (Blu-ray features first: biggest GB/hour),
   verify, swap, then delete/move originals before next tranche -
   originals archive on the same disk, 4.3 TB free vs 8 TB queued,
   so staging everything first does not fit.
5. Shows added to sources only after movie profiles prove out.

## Sources

- Tdarr/Jellyfin workflow defaults: https://jellywatch.app/blog/jellyfin-tdarr-automated-library-transcoding-2026
- Resolution-tiered CRF flow: https://aicowboi.dev/blog/shrinking-media-library-tdarr-hevc.html
- VAAPI rate control: https://dev.encode.wiki/tools/hardware-encoders/vaapi
- Jellyfin codec support: https://jellyfin.org/docs/general/clients/codec-support/
- Audio bitrate starting points: https://fileverdict.com/docs/guides/audio/
- DVD deinterlace/detelecine: https://sekin.in/dvd-ripping-and-deinterlacing-when-to-leave-video-alone-and-when-to-convert-it/
- PGS/VobSub burn-in: https://swiftlyplayer.com/blog/jellyfin-subtitles-guide/


## Implemented 2026-12-20 (chunk 2)

Audio policy supersedes the E-AC3-main recommendation above:
the main track is copied untouched on every feature (TrueHD/DTS-HD/
Atmos and DVD AC3/DTS survive for the future theater), and an
E-AC3 640k compatibility track of the same audio is added only
when the main codec is not AC3/E-AC3/AAC, so TV/phone clients
still direct-play. Commentary/descriptive tracks shrink to AAC
128k stereo; isolated scores copy; duplicate same-language mixes
and foreign dubs drop (`keep_foreign_audio = true` to keep them).
Main-track pick: non-commentary English/untagged, default flag,
then channels, then bitrate - probe now records title/default/
bitrate, and scan re-probes rows that predate those fields.

Classification: extra-named folders/suffixes, plus duration -
under 10 min is an extra; a file under 60 min and under half the
longest sibling in its folder is an extra; a lone short film
keeps the feature profile. Scan prints reclassifications (first
20) and queue composition for audit before any mass encode.

One-file test: `worker --job-id N` encodes exactly that job,
ignoring PAUSE/window, while the entrypoint worker stays paused.
`scripts/phase2-test-one.sh` lists a candidate per class, or
runs and reports on one job id. Queue stays PAUSED until the
four class tests pass and originals-tranche space is planned.
