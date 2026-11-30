#!/usr/bin/env python3
"""
vdl - fast multi-video downloader (command-line version)

  vdl                          interactive: paste links, empty line to start
  vdl URL1 URL2 ...            links as arguments
  vdl -f links.txt             links from a text file
  vdl -q 720 -j 4 -o ~/Videos URL...
  vdl "magnet:?xt=urn:btih:..."  torrents / magnet links (needs aria2)

For the graphical app (desktop and Android) run:  python3 main.py
"""

import argparse
import os
import sys
import threading
import time

try:
    import yt_dlp
except ImportError:
    sys.exit("[!] yt-dlp is not installed. Install it with:  pip install -U yt-dlp")

# Allow running through a symlink (e.g. ~/.local/bin/vdl -> repo/vdl.py)
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import vdl_core as core  # noqa: E402

if sys.stdout.isatty():
    G, R, Y, C, B, N = "\033[92m", "\033[91m", "\033[93m", "\033[96m", "\033[1m", "\033[0m"
else:
    G = R = Y = C = B = N = ""

PRINT_LOCK = threading.Lock()
QUALITY_CHOICES = list(core.QUALITIES) + ["mp3"]      # "mp3" kept as an alias of "audio"


def say(msg):
    with PRINT_LOCK:
        print(msg, flush=True)


def read_links_interactive():
    print(f"{B}{C}Paste your video links below (one or many per line).{N}")
    print(f"{C}Press ENTER on an empty line when finished.{N}\n")
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if not line.strip():
            if lines:
                break
            continue
        lines.append(line)
    return core.extract_urls("\n".join(lines))


def ask_choice(prompt, options, default):
    opts = "/".join(options)
    while True:
        ans = input(f"{prompt} [{opts}] (default {default}): ").strip().lower()
        if not ans:
            return default
        if ans in options:
            return ans
        print(f"{R}Choose one of: {opts}{N}")


class ConsoleReporter:
    """Prints throttled progress lines for every job."""

    def __init__(self):
        self.last = {}
        self.total = 0

    def update(self, job):
        self.total = max(self.total, job.idx)
        tag = f"{C}[{job.idx}]{N}"
        if job.status == core.QUEUED:
            return
        if job.status == core.WORKING:
            now = time.time()
            if now - self.last.get(job.idx, 0) < 2:
                return
            self.last[job.idx] = now
            if not job.downloaded:
                say(f"{tag} {B}starting:{N} {job.title}")
            else:
                say(f"{tag} {Y}{job.status_text()}{N}  {job.title[:45]}")
        elif job.status == core.MERGING:
            say(f"{tag} merging video + audio...")
        elif job.status == core.DONE:
            say(f"{tag} {G}{B}DONE{N} {G}{job.status_text()}:{N} {job.title}")
        elif job.status == core.SKIPPED:
            say(f"{tag} {Y}skipped (already downloaded):{N} {job.title}")
        elif job.status == core.FAILED:
            say(f"{tag} {R}{B}FAILED:{N} {R}{job.url}\n      {job.error}{N}")
        elif job.status == core.CANCELLED:
            say(f"{tag} {Y}cancelled{N}")


def main():
    p = argparse.ArgumentParser(prog="vdl", description="Fast multi-video downloader (yt-dlp based)",
                                formatter_class=argparse.RawTextHelpFormatter,
                                epilog=f"Made by {core.AUTHOR} - {core.GITHUB_URL} - {core.LINKEDIN_URL}")
    p.add_argument("urls", nargs="*", help="video links")
    p.add_argument("-f", "--file", help="text file containing links")
    p.add_argument("-o", "--output", default=os.path.expanduser("~/Downloads/Videos"),
                   help="output folder (default ~/Downloads/Videos)")
    p.add_argument("-q", "--quality", choices=QUALITY_CHOICES, help="best | 1080 | 720 | 480 | audio")
    p.add_argument("-j", "--jobs", type=int, default=3, help="videos downloaded at the same time (default 3)")
    p.add_argument("-n", "--fragments", type=int, default=8, help="parallel chunks per video (default 8)")
    p.add_argument("-p", "--playlist", action="store_true", help="download whole playlists")
    p.add_argument("-t", "--turbo", dest="turbo", action="store_true", default=True,
                   help="split big YouTube files into 4 parallel pieces (default: on)")
    p.add_argument("--no-turbo", dest="turbo", action="store_false",
                   help="download YouTube files over a single connection")
    p.add_argument("--no-aria2", dest="aria2", action="store_false", help="never use aria2c")
    p.add_argument("--no-archive", dest="archive", action="store_false",
                   help="download again even if a video was downloaded before")
    p.add_argument("-V", "--version", action="version",
                   version=f"vdl {core.__version__} (yt-dlp {yt_dlp.version.__version__})\n"
                           f"Made by {core.AUTHOR}\nGitHub:   {core.GITHUB_URL}\n"
                           f"LinkedIn: {core.LINKEDIN_URL}\nSource:   {core.REPO_URL}")
    args = p.parse_args()

    print(f"\n{B}{G}=== VDL - Fast Video Downloader {core.__version__} ==={N}"
          f"  (yt-dlp {yt_dlp.version.__version__})")
    print(f"{C}Made by {core.AUTHOR}  |  GitHub: {core.GITHUB_URL}  |  LinkedIn: {core.LINKEDIN_URL}{N}\n")

    urls = []
    if args.file:
        with open(args.file, encoding="utf-8") as fh:
            urls += core.extract_urls(fh.read())
    urls += core.extract_urls(" ".join(args.urls))
    interactive = not urls
    if interactive:
        urls = read_links_interactive()
    if not urls:
        sys.exit(f"{R}No links found.{N}")

    if args.quality is None:
        args.quality = ask_choice("Quality", list(core.QUALITIES), "best") if interactive else "best"
    if args.quality == "mp3":
        args.quality = "audio"
    if interactive and not args.playlist:
        args.playlist = ask_choice("Download full playlists?", ["y", "n"], "n") == "y"

    if not core.FFMPEG:
        print(f"{Y}[!] ffmpeg not found: only single-file formats can be downloaded "
              f"(lower quality). Install ffmpeg for the best quality.{N}")

    reporter = ConsoleReporter()
    manager = core.DownloadManager(
        args.output, quality=args.quality, jobs=args.jobs, fragments=args.fragments,
        playlist=args.playlist, use_aria2=args.aria2, archive=args.archive, turbo=args.turbo,
        on_update=reporter.update, on_log=lambda m: say(f"{Y}{m}{N}"))

    print(f"\n{B}Links:{N} {len(urls)}   {B}Quality:{N} {core.QUALITIES[args.quality][0]}   "
          f"{B}Parallel videos:{N} {args.jobs}")
    print(f"{B}Engine:{N} {core.engine_description(args.aria2, args.fragments)}"
          + (f"  {Y}+ Turbo{N}" if args.turbo else ""))
    print(f"{B}Saving to:{N} {manager.output_dir}\n")

    update = {}
    threading.Thread(target=lambda: update.update(core.check_for_update() or {}), daemon=True).start()

    start = time.time()
    try:
        worker = manager.start(urls)
        while worker.is_alive():
            worker.join(0.3)
    except KeyboardInterrupt:
        manager.cancel()
        worker.join(15)
        print(f"\n{Y}Stopped. Run again with the same links to resume.{N}")

    jobs = manager.all_jobs
    ok = [j for j in jobs if j.status == core.DONE]
    skipped = [j for j in jobs if j.status == core.SKIPPED]
    bad = [j for j in jobs if j.status == core.FAILED]
    print(f"\n{B}=========== SUMMARY ==========={N}")
    print(f"{G}Downloaded: {len(ok)}{N}   {Y}Skipped: {len(skipped)}{N}   {R}Failed: {len(bad)}{N}   "
          f"Time: {core.human_time(time.time() - start)}")
    for j in bad:
        print(f"  {R}x{N} {j.url}\n      {j.error}")
    print(f"Files are in: {manager.output_dir}\n")
    if update:
        print(f"{G}{B}New VDL version available: v{update['version']}{N}  ->  {update['page_url']}\n")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
