# TopicX

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)

TopicX (shown as TopicDL in the window) is a Windows app for finding and downloading YouTube Topic tracks. Search by song or artist, or paste a YouTube video or playlist link.

See the [changelog](CHANGELOG.md) for development history and release notes.

## Download and run

1. Download the Windows x64 portable ZIP from the [latest release](https://github.com/seta49/topicx/releases/latest).
2. Extract the entire ZIP into a folder.
3. Open `TopicDL.exe` from that folder.

Python, FFmpeg, and Node.js are included. Keep the extracted files together. You need an internet connection to search and download.

## Use TopicDL

Use **Download** to queue one song immediately or **Add to Cart** to collect songs for a batch. Follow progress in **Queue**. Downloads are saved as `.opus` files in `Music\TopicDL` under your user folder. Use **Folder...** to change the destination.

TopicDL downloads one song at a time and waits seven seconds between downloads. If YouTube rate-limits a request, **Queue** shows when work can resume.

## Run from source

Install Python 3.12 and make sure FFmpeg is on your PATH. Then run these commands once from the project folder.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Double-click `run.bat` in File Explorer, or run `.\run.bat` from the project folder.

## Build the portable ZIP

```powershell
.\.venv\Scripts\python.exe -m pip install "PyInstaller==6.22.3" "yt-dlp==2026.12.12" "yt-dlp-ejs==0.9.0" brotli pycryptodomex websockets
.\build-portable.ps1 -Version v0.1.1
```

The ZIP is written to `dist`. The bundle includes third-party notices and a link to the [corresponding FFmpeg source](https://github.com/NevermindNilas/TAS-FFMPEG/releases/download/v9.0.2/tas-ffmpeg-9.0.2-corresponding-source.tar.xz).

## License

TopicX is licensed under the [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE). See the [third-party notices](THIRD-PARTY.md) for backend credits, licenses, and source links.
