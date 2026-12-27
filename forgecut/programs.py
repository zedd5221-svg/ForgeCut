"""The programs that work beside the window in the packaged app: `ForgeCutWorker.exe <name> ...`.

Without packaging, Python starts them with `-m` (see `core/process.py` `program`). Only the names in PROGRAMS can be started.
"""

import importlib
import importlib.metadata
import sys

PROGRAMS = ("forgecut.analysis.worker", "forgecut.render.worker", "forgecut.documentary.speak", "forgecut.downloader.update", "forgecut.core.selfcheck")


def main() -> int:
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    if name == "yt_dlp":
        return _yt_dlp()
    if name not in PROGRAMS:
        print("This program belongs to ForgeCut and is started by it. Open ForgeCut.exe instead.", file=sys.stderr)
        return 2
    del sys.argv[1]
    return importlib.import_module(name).main()


def _yt_dlp() -> int:
    from .downloader import update

    del sys.argv[1]
    if newer := update.newest(importlib.metadata.version("yt-dlp")):
        sys.path.insert(0, str(newer.folder))
    import yt_dlp

    return yt_dlp.main() or 0


if __name__ == "__main__":
    sys.exit(main())
