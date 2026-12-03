# Video Compressor

Re-encode videos in a folder into much smaller files from the command line.
It uses your GPU's hardware encoder automatically when one is available,
and keeps all audio tracks, subtitles, chapters, fonts and metadata.
10-bit video stays 10-bit, which helps avoid banding in things like anime.

## Requirements

- Python
- [FFmpeg](https://ffmpeg.org/) with `ffprobe`, available on your PATH

### Install FFmpeg

- Windows: `winget install ffmpeg`
- macOS: `brew install ffmpeg`
- Ubuntu/Debian: `sudo apt install ffmpeg`

Check it works with `ffmpeg -version` and `ffprobe -version`.

## Usage

```
python optimize_videos.py                          # asks for the folder path
python optimize_videos.py "D:\videos"              # saves results to D:\videos\optimized
python optimize_videos.py "D:\videos" -r           # include subfolders
python optimize_videos.py "D:\videos" --encoder cpu   # force CPU (best compression)
python optimize_videos.py "D:\videos" --replace    # replace originals (only if smaller)
```

By default your original files are not touched. Results go into an
`optimized` folder inside the one you choose.

## Options

| Option | Meaning |
|--------|---------|
| `-r`, `--recursive` | Also process subfolders |
| `-c`, `--codec` | `h265` (default), `h264` (most compatible), `av1` (smallest, slowest) |
| `-e`, `--encoder` | `auto` (default), `cpu`, `nvidia`, `intel`, `amd`, `apple` |
| `--container` | `auto` (default), `mp4`, `mkv` |
| `--crf` | Quality. Lower = better quality and bigger file |
| `--preset` | CPU only. Speed/size tradeoff (default `slow`) |
| `--audio-kbps` | AAC bitrate when audio is re-encoded (default 128) |
| `--copy-audio` | Always copy audio untouched |
| `--reencode-audio` | Re-encode audio to AAC even for .mkv output |
| `-o`, `--output` | Output folder (default `<folder>/optimized`) |
| `--replace` | Replace the originals (only when the new file is smaller) |
| `--overwrite` | Overwrite existing output files |

## How it behaves

- A file is skipped if the re-encoded version would not be smaller.
- Output is `.mkv` if the source is `.mkv` or has subtitles, otherwise `.mp4`
  (change this with `--container`).
- Image-based subtitles (PGS, DVD) cannot go into `.mp4` and are dropped
  there. Use `.mkv` to keep them.
- If a GPU encode fails on a file, it retries on CPU.

## Warning

`--replace` deletes your original files after conversion. Try the default
mode on a few files first, and check the results look right. Keep backups of
anything important.

## License

MIT. See `LICENSE`. FFmpeg is a separate program with its own license and
is not included in this repository.
