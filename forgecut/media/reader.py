"""Reading the pictures of a video file one by one, for the preview and for clips that lie over the video."""

import logging
from collections import deque
from collections.abc import Callable
from pathlib import Path

import av

log = logging.getLogger(__name__)

KEPT = 4  # pictures that stay ready after they were shown: some are asked for again
READ_ON = 1.5  # seconds; for a small jump ahead, reading on is quicker than seeking
MATRIX = {"bt709": "ITU709", "bt601": "ITU601", "bt2020": "ITU709"}  # the last one is close enough until the preview copy is there


class Reader:
    """The pictures of one file. Any moment can be asked for; going forward is the quickest."""

    def __init__(self, path: Path):
        self._file = av.open(str(path))
        self._stream = next(s for s in self._file.streams.video if not s.disposition & av.stream.Disposition.attached_pic)
        self._stream.thread_type = "AUTO"
        self._zero = (self._file.start_time or 0) / av.time_base
        self._frames = iter(())
        self._kept: deque[av.VideoFrame] = deque(maxlen=KEPT)  # the last one was read last
        self._next: av.VideoFrame | None = None

    def close(self) -> None:
        self._frames = iter(())
        self._file.close()

    def time(self, frame: av.VideoFrame) -> float:
        return (frame.time or 0.0) - self._zero

    def near(self, limit: float) -> float | None:
        """Where it is now, when it only has to read on a little."""
        if not self._kept or limit <= self.time(self._kept[0]) or (self._next and limit > self.time(self._next) + READ_ON):
            return None
        return self.time(self._kept[-1])

    def before(self, limit: float, stale: Callable[[], bool] = lambda: False) -> av.VideoFrame | None:
        """The last picture that starts before `limit`, in seconds. At the start of a file, the first one.
        None when `stale` says that nobody waits for it any more."""
        if self.near(limit) is None:
            self._seek(limit)
        while self._next is not None and self.time(self._next) < limit:
            if stale():
                self._kept.clear()
                self._next = None
                return None
            self._kept.append(self._next)
            self._next = self._read()
        return next((frame for frame in reversed(self._kept) if self.time(frame) < limit), self._kept[0] if self._kept else self._next)

    def after(self, frame: av.VideoFrame) -> av.VideoFrame | None:
        """The one that follows a picture that `before` just gave."""
        if frame is self._next:
            return None
        place = next((n for n, one in enumerate(self._kept) if one is frame), len(self._kept))
        return self._kept[place + 1] if place + 1 < len(self._kept) else self._next

    def _seek(self, limit: float) -> None:
        for early in (0.0, 2.0, 12.0, limit):  # some files land after the place that was asked for
            at = max(0.0, limit - 0.001 - early)
            self._file.seek(int((at + self._zero) / self._stream.time_base), stream=self._stream, backward=True, any_frame=False)
            self._frames = self._file.decode(self._stream)
            self._kept.clear()
            self._next = self._read()
            if at == 0 or (self._next is not None and self.time(self._next) < limit):
                return

    def _read(self) -> av.VideoFrame | None:
        while True:
            try:
                frame = next(self._frames, None)
            except av.error.EOFError:
                return None
            except av.error.InvalidDataError as e:  # a damaged part; go on after it
                log.info("Skipped damaged video: %s", e)
                continue
            if frame is None or frame.pts is not None:
                return frame
