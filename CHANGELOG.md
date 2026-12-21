# TopicX changelog

This log tracks project changes, verification, and releases. The earliest entries come from the initial development handoff and the first Git commit.

## Unreleased

### Added

- Added TopicDL application artwork in `assets/` and configured it for the Windows window and portable executable.
- Added this changelog and documented how to maintain it in [AGENTS.md](AGENTS.md).

### Fixed

- Resolve the Windows icon from the project folder so PyInstaller can embed it and bundle the window icon when its spec file is generated in a separate folder.

## [v0.1.1](https://github.com/seta49/topicx/releases/tag/v0.1.1) · 2026-12-21

### Changed

- Replaced Mutagen cover embedding with Pillow and FFmpeg. The new process crops cover art to a square and copies Opus audio packets without re-encoding them. The portable build excludes Mutagen. [377e483](https://github.com/seta49/topicx/commit/377e483)
- Added third-party credits, licenses, and source links to the repo and portable bundle. [377e483](https://github.com/seta49/topicx/commit/377e483)
- Added a seven-second gap between downloads. HTTP 429 pauses the Queue and displays a countdown. The pause lasts at least 30 seconds and honors a longer server delay. Download jobs can retry temporary HTTP 429 and 503 responses up to twice. [188f120](https://github.com/seta49/topicx/commit/188f120)

### Fixed

- Tightened Topic filtering for search and links. Rejected archived livestreams, music videos with copied distribution credits, and search results without a confirmed Art Track type.
- Prevented results or errors from older searches from replacing the latest search.
- Allowed completed, failed, and canceled tracks to be downloaded again. Active tracks remain deduplicated, and existing files are preserved.
- Kept duplicate rows in sync through queued, active, and terminal states. The Queue badge tracks active jobs, while its summary reflects completed attempts.
- Shortened long Unicode filenames on Windows while preserving the `.opus` extension and collision suffix.
- Made cancellation interrupt the HTTP retry wait and FFmpeg cover step, with temporary files cleaned up.

### Verified

- Passed 28 tests, including a simulated 100-track Queue, local HTTP retries, cover and metadata preservation, and cancellation cleanup. See the [audit follow-up](audits/2026-12-21-topicx-tasks.md) for individual results.
- Verified a live YouTube download with a 720 × 720 cover and a portable launch from the extracted ZIP. Published the Windows x64 ZIP and corresponding FFmpeg source.
- Measured the portable build at 0.63–0.90 seconds to open and about 67 MiB RAM at idle on the test PC. A simulated 271-track list rendered in 0.13 seconds. Creating and displaying its Queue took 9.40 seconds.

### Release history

- After v0.1.0, adopted MIT + NO CLAUDE for TopicX and added the license badge and download instructions. [76a9d07](https://github.com/seta49/topicx/commit/76a9d07)
- Made the repository public, then temporarily returned it to private and moved v0.1.0 to draft while reviewing the bundled Mutagen dependency. [8e22718](https://github.com/seta49/topicx/commit/8e22718)
- Restored public access after building the Mutagen-free app. Published v0.1.1 from [188f120](https://github.com/seta49/topicx/commit/188f120). v0.1.0 remained a draft.

## v0.1.0 · 2026-12-21 · now a draft

- Shipped the first self-contained Windows x64 portable ZIP with `TopicDL.exe`, Python, FFmpeg, and Node.js. Running from source still used `run.bat`. Added the README and portable build script. [22f9464](https://github.com/seta49/topicx/commit/22f9464)
- Added Cart for selections across searches, direct download alongside Add to Cart, and a live Queue count. Fixed a blank Queue panel when the count updated.
- Added asynchronously loaded cover previews and displayed the Opus format ID next to the bitrate. Moved Results to pixel scrolling on a single canvas to fix redraw artifacts at high scroll speeds. [f32d033](https://github.com/seta49/topicx/commit/f32d033)
- Closed the three high-priority audit findings. Preserved files with colliding names, cached quality checks by video ID during a session, and isolated playlist-entry failures. [ef99c3e](https://github.com/seta49/topicx/commit/ef99c3e)
- Tested 271 playlist entries locally using CSV metadata. The UI queue used simulated downloads, the backend used synthetic audio, and a separate sample used live YouTube Music searches.

## Initial development · through 2026-12-21

- Built the Windows desktop app with a dark CustomTkinter interface, a download queue, progress and cancellation, and output-folder selection.
- Added YouTube Music search and YouTube video or playlist inspection for Topic and Art Tracks.
- Downloaded the best available Opus stream with metadata and a square cover. Added a per-result quality label and kept the app interface in English.
- Added the `run.bat` launcher, dependency declarations, `.gitignore`, six initial filter tests, and the [first audit](audits/2026-12-21-topicx.md). This baseline was recorded in the [initial commit](https://github.com/seta49/topicx/commit/95adb58).
