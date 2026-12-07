# HarvWave

Search for music across several sources, pick the songs you want, convert them
to MP3 in one go, and copy them onto a USB stick your car stereo can read.

HarvWave runs entirely on your own computer. It opens in your browser, but
nothing is uploaded anywhere: searches go straight from your machine to the
source, and the files stay on your disk.

```
Search  ->  press + on the songs  ->  they convert  ->  Library  ->  Copy to USB
```

Five screens in the sidebar, in the order you use them: **Search** (the
landing screen), **Downloads**, **Library**, **Converter** and **Settings**.

## What it does

- **Search several sources at once** — YouTube, SoundCloud and the Apple Music
  catalogue, side by side. A song found on several sources is **one row**, not
  three: HarvWave picks the source most likely to hand over a clean file and
  takes the title, album and artwork from the catalogue entry. Tabs narrow it
  to tracks, albums or artists; opening an album lists its songs in order.
- **Hear it first** — press play on any row and the whole song plays, not a
  thirty-second sample. It is the same upload the converter would fetch, passed
  straight through: nothing is written to disk and nothing joins the queue, so
  you can tell a remaster from a karaoke version before committing to it. The
  playing row grows a bar you can drag to any point in the song, with the time
  played and the running time either side of it; every row shows its length
  whether or not it is playing.
- **The + button is what queues a song** — clicking a row does nothing. Queueing
  is the one thing in that list a second click will not undo, so it is worth
  aiming for: reading down a page of results cannot start a download by
  accident.
- **Paste a link instead** — a YouTube video or playlist, a SoundCloud track or
  set, an Apple Music album or song link, or anything else yt-dlp supports.
- **Take the lot** — **Add all** queues every result at once. The same song
  found on three sources is only converted once.
- **Convert files you already own** — drop FLACs, WAVs or M4As on the Converter,
  or point it at a folder with Browse. Your originals are never moved or deleted.
- **Tags that car stereos actually read** — ID3v2.3, square cover art, track
  numbers, and filenames that survive a FAT32 stick.
- **Copy to USB** — detects the drive, numbers the files so they play in order,
  and writes an `.m3u` playlist.

## Quality: what "no loss" really means

MP3 is a lossy format, so the only way to get bit-for-bit identical audio is to
not re-encode at all. HarvWave is built around that:

| What the source gives you | What HarvWave does |
| --- | --- |
| An MP3 (SoundCloud, some sites) | **Copies the audio through untouched.** Bit-identical. Re-encoding an MP3 can only ever remove audio, so it never does it. |
| Opus or AAC (YouTube, most streams) | Encodes once at **LAME V0** (~245 kbps). That is far above the information the source actually contains, so the conversion is not audibly different. |
| FLAC/WAV (Bandcamp, your own rips) | One encode at V0 from the lossless master — the best MP3 you can make of it. |
| Anything, and you want zero loss | The **Keep original file** profile does no conversion at all. Check your stereo plays Opus/M4A first; most do not. |

Two things worth knowing:

- **320 kbps does not rescue a YouTube rip.** The source is roughly 128–160 kbps
  of actual audio; encoding it at 320 makes a bigger file, not a better one. The
  option is there because a few older head units prefer constant bitrate.
- HarvWave always asks each source for its **highest-quality audio stream**, and
  on SoundCloud it asks for the uploader's original file when downloads are
  enabled — which is sometimes lossless.

Hi-res files (88.2/96 kHz) are resampled to 48/44.1 kHz, because MP3 cannot hold
more. Everything else keeps its sample rate; nothing is resampled needlessly.

## Apple Music, and what HarvWave will not do

HarvWave uses Apple Music as a **catalogue**, not as an audio source. Apple's
public Search API gives accurate titles, albums, track numbers and square cover
art; HarvWave then finds the same recording on a source that serves open streams
and attaches Apple's tags to it.

**HarvWave does not break DRM.** Apple Music and Spotify streams are encrypted,
and nothing here decrypts them — that is a line the project does not cross. If
you want a protected stream, there is no feature to add.

You are responsible for what you download. Copyright law varies by country and
most streaming services' terms do not permit ripping; use this for music you own,
music that is freely licensed, your own uploads, or wherever personal copying is
lawful where you live.

## Install

### Windows: the app

Download **HarvWave-0.1.0-Setup.exe** and run it. It needs no administrator,
installs for you alone, and puts HarvWave in the Start menu. ffmpeg comes with
it, so there is nothing else to fetch and nothing to set up.

HarvWave then opens in a window of its own rather than a browser tab. It is the
same interface either way - the window is the system's own web view - but there
is no address to remember and nothing left running once you close it.

Settings and the record of what you have converted live in `.harvwave` in your
user folder. Uninstalling leaves both alone, so reinstalling picks up where you
left off.

### Running from source

You need **Python 3.10+** and **ffmpeg**.

### macOS / Linux

```bash
git clone https://github.com/GNBiggles/HarvWave.git
cd HarvWave
./scripts/install.sh
./scripts/harvwave
```

### Windows (PowerShell)

```powershell
git clone https://github.com/GNBiggles/HarvWave.git
cd HarvWave
.\scripts\install.ps1
.\scripts\harvwave.cmd
```

If ffmpeg is missing, the installer tells you the one-line command for your
system (`brew install ffmpeg`, `winget install Gyan.FFmpeg`,
`sudo apt install ffmpeg`, `sudo dnf install ffmpeg`).

HarvWave opens at <http://127.0.0.1:8733> in your browser.

Sources change their sites often, so keep the downloader current:

```bash
./.venv/bin/pip install --upgrade yt-dlp      # Windows: .\.venv\Scripts\pip install --upgrade yt-dlp
```

### Building the Windows app yourself

Everything the build needs is in `packaging/`. From a source checkout with a
`.venv`, and with ffmpeg installed:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

That draws the icon, runs PyInstaller, and compiles the installer with
[Inno Setup](https://jrsoftware.org/isinfo.php) (`winget install
JRSoftware.InnoSetup`). It copies ffmpeg in, so the app folder comes to about
500 MB and the installer to 145 MB; the compression step takes a few minutes.
Point `HARVWAVE_FFMPEG_BIN` at a folder holding `ffmpeg.exe` and `ffprobe.exe`
if yours is somewhere the spec does not expect.

To run the window without packaging anything, install the extra and start it
directly:

```powershell
.venv\Scripts\pip install -e ".[desktop]"
.venv\Scripts\harvwave-desktop
```

## Using it with a car stereo

Most factory head units are fussy in the same few ways, and the defaults already
account for them:

- **FAT32** is the format nearly all of them read. Format the stick as FAT32
  (exFAT and NTFS often fail). Note FAT32 cannot hold a file over 4 GB.
- **Play order** usually follows the filename, not the tags — leave *Number
  files 001, 002…* switched on.
- **Tags**: HarvWave writes ID3v2.3, which old units read; ID3v2.4 often shows
  as blank.
- **Artwork** is cropped square and kept small, because large images make some
  units stutter or ignore the art.
- **Plain ASCII filenames** avoids the garbled-characters problem on displays
  with a limited font. Titles in other scripts are kept as-is rather than being
  blanked, so songs stay distinguishable.
- **One folder** is the most reliable layout; some units only scan a limited
  number of folders or files.
- Let the copy finish before pulling the stick out — HarvWave flushes the write,
  but eject it properly all the same.

## Command line

The app is the main way in, but everything works from a terminal too:

```bash
harvwave                       # start the app (same as: harvwave serve)
harvwave search blue monday    # search without the browser
harvwave get "https://..."     # convert a link or playlist straight away
harvwave get "artist - song" --profile mp3_320
harvwave usb /media/you/MUSIC  # copy your output folder to a stick
harvwave drives                # list removable drives
harvwave doctor                # check ffmpeg, yt-dlp and your output folder
```

## If something goes wrong

| What you see | What to do |
| --- | --- |
| "asked HarvWave to prove it is not a bot" | Settings → *Use cookies from browser* → pick the browser you normally watch in. |
| "rate-limiting you" | Settings → lower *Downloads at once*, wait a few minutes. |
| A song downloads but is the wrong version | Paste the link for that one instead of using search; HarvWave's matcher avoids karaoke/sped-up/live uploads but cannot be perfect. |
| "ffmpeg was not found" | Install ffmpeg (see above), then restart HarvWave. |
| Search suddenly fails everywhere | `pip install --upgrade yt-dlp` — sites change and the downloader needs updating. |
| The stereo shows no song names | Make sure *Embed cover art* is on and re-convert; some units need the file re-copied to rescan. |

Settings live in `~/.harvwave/config.json`, and the record of what you have
converted is in `~/.harvwave/library.sqlite3`. Deleting either is harmless.

## How it fits together

```
harvwave/
  quality.py     decides copy-vs-re-encode, and the ffmpeg arguments
  convert.py     download -> ffmpeg -> tag -> move into place
  matching.py    scores candidate uploads so the right recording wins
  jobs.py        the queue: worker threads, progress, cancel, retry
  names.py       FAT32-safe filenames
  tags.py        ID3v2.3 tags and cover art
  usb.py         copying to the stick, playlist, drive detection
  localfiles.py  converting files already on disk
  stream.py      playing a song through before deciding to keep it
  processes.py   starting other programs without a console window appearing
  library.py     what has been converted already
  server.py      JSON API + serves the UI
  sources/       YouTube and SoundCloud (yt-dlp), Apple Music catalogue
  web/           the interface: one HTML file, one CSS file, one JS file
```

## Tests

```bash
./.venv/bin/python -m pytest
```

118 tests covering the quality rules, filename handling, the matcher, tagging,
the queue, the HTTP API and USB export. The conversion tests run real ffmpeg
over generated audio and assert, among other things, that an MP3 passed through
HarvWave decodes to a bit-identical waveform.

## Licence

MIT. See [LICENSE](LICENSE).
