#!/usr/bin/env python3
"""
Re-encode videos in a folder to much smaller files with near-identical quality.
Uses your GPU's hardware encoder automatically when one is available.
Keeps all audio tracks, subtitles, chapters, fonts and metadata.
Preserves 10-bit color (important for anime, avoids banding).

Usage:
    python optimize_videos.py                       # asks for the folder path
    python optimize_videos.py "D:\\videos"           # saves results to D:\\videos\\optimized
    python optimize_videos.py "D:\\videos" -r        # include subfolders
    python optimize_videos.py "D:\\videos" --replace # replace originals (only if smaller)
    python optimize_videos.py "D:\\videos" --encoder cpu   # force CPU (best compression)

Requires:  FFmpeg (with ffprobe) installed and available in PATH
           Windows:  winget install ffmpeg      macOS:  brew install ffmpeg
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

SUPPORTED = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".3gp"}

# Subtitle formats that can be stored as text (convertible to MP4's mov_text).
# Anything else (PGS, DVD, DVB...) is image-based and only fits in MKV.
TEXT_SUBS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}

# CPU defaults (CRF: lower = better quality, bigger file)
CPU_CRF = {"h265": 24, "h264": 20, "av1": 30}

# GPU encoders are less size-efficient than CPU, so a slightly lower number keeps similar quality
GPU_Q = {
    "nvidia": {"h265": 26, "h264": 23, "av1": 30},
    "intel":  {"h265": 25, "h264": 22, "av1": 30},
    "amd":    {"h265": 25, "h264": 22, "av1": 30},
    "apple":  {"h265": 24, "h264": 20},  # mapped to VideoToolbox's q:v scale below
}

GPU_ENCODERS = {
    "nvidia": {"h265": "hevc_nvenc", "h264": "h264_nvenc", "av1": "av1_nvenc"},
    "apple":  {"h265": "hevc_videotoolbox", "h264": "h264_videotoolbox"},
    "intel":  {"h265": "hevc_qsv", "h264": "h264_qsv", "av1": "av1_qsv"},
    "amd":    {"h265": "hevc_amf", "h264": "h264_amf", "av1": "av1_amf"},
}
DETECT_ORDER = ["nvidia", "apple", "intel", "amd"]


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def gpu_works(encoder_name: str) -> bool:
    """Actually try a tiny encode - an encoder can be compiled into ffmpeg but have no hardware behind it."""
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
             "-i", "color=c=black:s=320x240:d=0.2:r=25", "-c:v", encoder_name, "-f", "null", "-"],
            capture_output=True, timeout=30,
        )
        return r.returncode == 0
    except Exception:
        return False


def pick_encoder(choice: str, codec: str):
    """Returns (vendor, ffmpeg_encoder_name) for GPU, or None for CPU."""
    if choice == "cpu":
        return None
    vendors = DETECT_ORDER if choice == "auto" else [choice]
    for v in vendors:
        name = GPU_ENCODERS[v].get(codec)
        if name and gpu_works(name):
            return v, name
    if choice != "auto":
        print(f"WARNING: {choice} encoder for {codec} is not available here - falling back to CPU.\n")
    return None


def _probe(src: Path, stream_select: str, entries: str):
    if not shutil.which("ffprobe"):
        return []
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", stream_select,
             "-show_entries", entries, "-of", "csv=p=0", str(src)],
            capture_output=True, text=True, timeout=60,
        )
        return [line.strip().rstrip(",") for line in r.stdout.splitlines() if line.strip()]
    except Exception:
        return []


def probe_subtitles(src: Path):
    """Subtitle codec names in the file (empty if none or ffprobe unavailable)."""
    return _probe(src, "s", "stream=codec_name")


def probe_is_10bit(src: Path) -> bool:
    """True if the first video stream is 10-bit (or higher)."""
    out = _probe(src, "v:0", "stream=pix_fmt")
    return bool(out) and any(tag in out[0] for tag in ("10le", "10be", "12le", "12be", "p010"))


def video_args(codec: str, crf: int, preset: str, gpu, container: str, ten_bit: bool):
    tag = ["-tag:v", "hvc1"] if (codec == "h265" and container == "mp4") else []

    if gpu is None:  # CPU
        if codec == "h265":
            pix = "yuv420p10le" if ten_bit else "yuv420p"
            return ["-c:v", "libx265", "-crf", str(crf), "-preset", preset, "-pix_fmt", pix] + tag
        if codec == "h264":  # most ffmpeg builds only have 8-bit x264
            return ["-c:v", "libx264", "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p"]
        return ["-c:v", "libsvtav1", "-crf", str(crf), "-preset", "6", "-pix_fmt", "yuv420p10le"]

    vendor, name = gpu
    ten = ten_bit and codec != "h264"  # H.264 hardware encoders don't do 10-bit
    base = ["-c:v", name, "-pix_fmt", "p010le" if ten else "yuv420p"]
    if ten and codec == "h265":
        base += ["-profile:v", "main10"]
    if vendor == "nvidia":
        return base + ["-preset", "p6", "-tune", "hq", "-rc", "vbr", "-cq", str(crf), "-b:v", "0"] + tag
    if vendor == "intel":
        return base + ["-preset", "slow", "-global_quality", str(crf)] + tag
    if vendor == "amd":
        return base + ["-quality", "quality", "-rc", "cqp", "-qp_i", str(crf), "-qp_p", str(crf)] + tag
    # apple VideoToolbox: q:v is 1-100 where higher = better
    return base + ["-q:v", str(max(1, min(100, 100 - 2 * crf)))] + tag


def build_cmd(src, dst, codec, crf, preset, audio_kbps, copy_audio, gpu, container, sub_mode, ten_bit):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-y", "-i", str(src),
           "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "0", "-map_chapters", "0"]

    if sub_mode != "none":
        cmd += ["-map", "0:s?"]
    if container == "mkv":
        cmd += ["-map", "0:t?"]  # embedded fonts (needed for styled .ass subtitles)

    cmd += video_args(codec, crf, preset, gpu, container, ten_bit)
    cmd += ["-c:a", "copy"] if copy_audio else ["-c:a", "aac", "-b:a", f"{audio_kbps}k"]

    if sub_mode == "copy":
        cmd += ["-c:s", "copy"]
    elif sub_mode == "mov_text":
        cmd += ["-c:s", "mov_text"]
    if container == "mkv":
        cmd += ["-c:t", "copy"]
    else:
        cmd += ["-movflags", "+faststart"]

    cmd.append(str(dst))
    return cmd


def main():
    p = argparse.ArgumentParser(description="Optimize videos to smaller files with near-identical quality.")
    p.add_argument("folder", nargs="?", help="Folder containing the videos")
    p.add_argument("-r", "--recursive", action="store_true", help="Also process subfolders")
    p.add_argument("-c", "--codec", choices=["h265", "h264", "av1"], default="h265",
                   help="h265 (default, best size/quality), h264 (most compatible), av1 (smallest, slowest)")
    p.add_argument("-e", "--encoder", choices=["auto", "cpu", "nvidia", "intel", "amd", "apple"], default="auto",
                   help="auto (default): use GPU if available, else CPU. cpu: force CPU (smallest files).")
    p.add_argument("--container", choices=["auto", "mp4", "mkv"], default="auto",
                   help="auto (default): .mkv if the source is .mkv or has subtitles, otherwise .mp4. "
                        "mp4: always .mp4 (text subtitles converted, image subtitles dropped). mkv: always .mkv.")
    p.add_argument("--crf", type=int,
                   help="Quality (lower = better/bigger). CPU defaults: h265=24, h264=20, av1=30. GPU defaults differ slightly.")
    p.add_argument("--preset", default="slow",
                   help="CPU only. Speed/size tradeoff: ultrafast ... medium ... slow (default) ... veryslow")
    p.add_argument("--audio-kbps", type=int, default=128, help="AAC bitrate when audio is re-encoded (default 128)")
    p.add_argument("--copy-audio", action="store_true", help="Always copy audio untouched")
    p.add_argument("--reencode-audio", action="store_true",
                   help="Re-encode audio to AAC even for .mkv output (saves space if you have big FLAC tracks)")
    p.add_argument("-o", "--output", help="Output folder (default: <folder>/optimized)")
    p.add_argument("--replace", action="store_true",
                   help="Replace the originals with the optimized file (only when smaller)")
    p.add_argument("--overwrite", action="store_true", help="Overwrite existing output files")
    args = p.parse_args()

    if not shutil.which("ffmpeg"):
        sys.exit("FFmpeg not found. Install it and make sure 'ffmpeg' works in your terminal.\n"
                 "  Windows: winget install ffmpeg   |   macOS: brew install ffmpeg   |   Linux: sudo apt install ffmpeg")
    if not shutil.which("ffprobe"):
        print("WARNING: ffprobe not found - subtitles and 10-bit video can't be detected.\n")

    folder_str = args.folder or input("Enter folder path: ").strip().strip('"').strip("'")
    folder = Path(folder_str).expanduser()
    if not folder.is_dir():
        sys.exit(f"Not a valid folder: {folder}")

    out_root = Path(args.output).expanduser() if args.output else folder / "optimized"

    gpu = pick_encoder(args.encoder, args.codec)
    if gpu:
        crf = args.crf if args.crf is not None else GPU_Q[gpu[0]][args.codec]
        enc_label = f"GPU ({gpu[1]})"
    else:
        crf = args.crf if args.crf is not None else CPU_CRF[args.codec]
        enc_label = "CPU"

    pattern = "**/*" if args.recursive else "*"
    files = []
    for f in sorted(folder.glob(pattern)):
        if not (f.is_file() and f.suffix.lower() in SUPPORTED):
            continue
        if out_root in f.parents:  # don't re-process our own output
            continue
        files.append(f)

    if not files:
        sys.exit("No video files found.")

    print(f"Found {len(files)} video(s). Codec: {args.codec} | Encoder: {enc_label} | Quality: {crf}\n")

    total_before = total_after = 0
    converted = skipped = failed = 0

    for i, src in enumerate(files, 1):
        rel = src.relative_to(folder)
        print(f"[{i}/{len(files)}] {rel}")

        # Decide container, subtitle handling and bit depth from what's actually in the file
        subs = probe_subtitles(src)
        ten_bit = probe_is_10bit(src)

        container = args.container
        if container == "auto":
            container = "mkv" if (subs or src.suffix.lower() == ".mkv") else "mp4"

        if not subs:
            sub_mode = "none"
        elif container == "mkv":
            sub_mode = "copy"
        elif all(s in TEXT_SUBS for s in subs):
            sub_mode = "mov_text"
        else:
            sub_mode = "none"
            print("  NOTE  image-based subtitles can't go into .mp4 - they will be dropped "
                  "(use --container mkv or auto to keep them)")

        if sub_mode != "none":
            print(f"  subtitles: keeping {len(subs)} track(s) in .{container}")

        keeping_10bit = ten_bit and args.codec != "h264"
        if ten_bit and args.codec == "h264":
            print("  NOTE  source is 10-bit but h264 output is 8-bit (may cause banding) - use -c h265 to keep 10-bit")
        elif keeping_10bit:
            print("  10-bit source: keeping 10-bit output")

        # MKV can hold any audio codec, so copy audio untouched by default there
        copy_audio = args.copy_audio or (container == "mkv" and not args.reencode_audio)

        ext = "." + container
        dst = src.with_suffix(ext) if args.replace else out_root / rel.with_suffix(ext)
        tmp = dst.with_name(dst.stem + ".tmp" + ext)
        dst.parent.mkdir(parents=True, exist_ok=True)

        if not args.replace and dst.exists() and not args.overwrite:
            print("  SKIP  output already exists\n")
            skipped += 1
            continue

        before = src.stat().st_size

        try:
            result = subprocess.run(build_cmd(src, tmp, args.codec, crf, args.preset, args.audio_kbps,
                                              copy_audio, gpu, container, sub_mode, ten_bit))
            # GPU failed on this file (unsupported format, out of VRAM...) -> retry on CPU
            if (result.returncode != 0 or not tmp.exists()) and gpu is not None:
                print("  GPU encode failed for this file, retrying on CPU...")
                if tmp.exists():
                    tmp.unlink()
                result = subprocess.run(build_cmd(src, tmp, args.codec, CPU_CRF[args.codec], args.preset,
                                                  args.audio_kbps, copy_audio, None, container, sub_mode, ten_bit))
        except KeyboardInterrupt:
            if tmp.exists():
                tmp.unlink()
            sys.exit("\nStopped by user.")

        if result.returncode != 0 or not tmp.exists():
            print("  FAIL  ffmpeg could not convert this file\n")
            if tmp.exists():
                tmp.unlink()
            failed += 1
            continue

        after = tmp.stat().st_size

        if after >= before:
            tmp.unlink()
            print(f"  SKIP  already efficient ({human(before)} -> {human(after)}), keeping original\n")
            skipped += 1
            continue

        os.replace(tmp, dst)
        if args.replace and src.resolve() != dst.resolve():
            src.unlink()

        total_before += before
        total_after += after
        converted += 1
        print(f"  OK    {human(before)} -> {human(after)}  (-{(1 - after / before) * 100:.0f}%)\n")

    print("-" * 50)
    print(f"Converted: {converted}   Skipped: {skipped}   Failed: {failed}")
    if converted:
        print(f"Total: {human(total_before)} -> {human(total_after)} "
              f"(saved {human(total_before - total_after)}, -{(1 - total_after / total_before) * 100:.0f}%)")


if __name__ == "__main__":
    main()
