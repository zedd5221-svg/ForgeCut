"""Stands in for yt-dlp in tests: prints the same kind of lines, without internet.
What it does depends on the end of the link."""

import json
import subprocess
import sys
import time
from pathlib import Path

kind, url = sys.argv[1], sys.argv[2]
if "private" in url:
    sys.exit("ERROR: [youtube] abc: Private video. Sign in if you've been granted access to this video")
if kind == "info":
    formats = [
        {"format_id": "v", "width": 1080, "height": 1920, "vcodec": "avc1", "acodec": "none"},
        {"format_id": "a", "vcodec": "none", "acodec": "mp4a"},
    ]
    print(json.dumps({"_type": "video", "id": "x", "title": "Beach ñ trip", "duration": 65, "extractor_key": "TikTok", "channel": "Ana", "formats": formats}))
    sys.exit()

size = 10**15 if "huge" in url else 1000
print(f'FC|size|{size}|["v", "a"]')
Path("half.mp4.part").write_text("x")
print("FC|part|v|500|800|2048", flush=True)
if "once" in url and not (marker := Path(sys.argv[3])).exists():
    marker.touch()
    sys.exit("ERROR: Unable to download: Connection reset by peer")
if "slow" in url:
    helper = subprocess.Popen([sys.executable, "-c", "import time; f = open('helper.part', 'w'); time.sleep(60)"])
    Path(sys.argv[3]).write_text(str(helper.pid))
    time.sleep(60)
Path("half.mp4.part").rename("Beach ñ trip.mp4")
print("FC|part|a|200|200|NA")
print("FC|finishing", flush=True)
