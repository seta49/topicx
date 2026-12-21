# TopicX

TopicX (shown as TopicDL in the window) is a Windows app for finding and downloading YouTube Topic tracks. Search by song or artist, or paste a YouTube video or playlist link.

## Windows portable

Download the Windows x64 ZIP from [Releases](https://github.com/seta49/topicx/releases), extract the whole ZIP, and open `TopicDL.exe`. Keep the files together. Python, FFmpeg, and the JavaScript runtime are already included.

Use **Download** to queue one song immediately, or **Add to Cart** to collect songs and download them together. Downloads are saved as `.opus` files in `Music\TopicDL` under your user folder. Use **Folder...** to change the destination.

## Run from source

Install Python 3.12 and make sure FFmpeg is on your PATH. Then run these commands once from the project folder.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Double-click `run.bat` in File Explorer, or run `.\run.bat` from the project folder.

## Build the portable ZIP

```powershell
.\.venv\Scripts\python.exe -m pip install "PyInstaller==6.22.3" "yt-dlp[default]==2026.12.12"
.\build-portable.ps1 -Version v0.1.0
```

The ZIP is written to `dist`. The bundle includes third-party notices and a link to the [corresponding FFmpeg source](https://github.com/NevermindNilas/TAS-FFMPEG/releases/download/v9.0.2/tas-ffmpeg-9.0.2-corresponding-source.tar.xz).
