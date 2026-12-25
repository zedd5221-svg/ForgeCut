"""The FFmpeg commands that make the picture of the edit.

The video is made in small groups of clips. Each group gives exactly the number of frames
the plan asks for, as plain pictures, and one encoder joins them all. So there are never
seams, and hundreds of cuts don't open hundreds of files at once.
"""

from dataclasses import dataclass
from pathlib import Path

from ..plan.schema import Format
from ..plan.timing import Arrangement, frames_of, source_time
from ..project.model import MediaItem

MOST_PARTS = 16  # clips in one group
CLOSE = 8.0  # seconds; reading on over a gap this small is quicker than opening the file again
MARGIN = 0.6  # read a little more around a clip, to have the frame that is on screen when it starts


@dataclass(frozen=True)
class Part:
    item: MediaItem
    first: float  # the moment of the source in the first frame
    end: float
    speed: float
    frames: int
    black: bool = False


def parts_of(arrangement: Arrangement, media: dict[str, MediaItem], fps: float) -> list[Part]:
    firsts = frames_of(arrangement, fps)
    hidden = arrangement.plan.tracks.video.hidden
    return [
        Part(media[clip.edit.media_id], source_time(clip, a, fps), clip.edit.end, clip.settings.speed, b - a, hidden or media[clip.edit.media_id].kind == "audio")
        for clip, a, b in zip(arrangement.clips, firsts, firsts[1:])
        if b > a
    ]


def groups(parts: list[Part]) -> list[list[Part]]:
    return [parts[at : at + MOST_PARTS] for at in range(0, len(parts), MOST_PARTS)]


def fitted(item: MediaItem, shape: Format) -> tuple[int, int]:
    """The size of the picture inside the finished video. The rest is black."""
    if not item.width or not item.height:
        return shape.width, shape.height
    scale = min(shape.width / item.width, shape.height / item.height)
    return min(shape.width, max(2, round(item.width * scale / 2) * 2)), min(shape.height, max(2, round(item.height * scale / 2) * 2))


def group_args(parts: list[Part], shape: Format) -> list[str | Path]:
    """Pictures of the finished size, one after another, on the standard output."""
    inputs, graph, names = [], [], []
    for run in _runs(parts):
        if run[0].black:  # sound alone, or the video track is hidden
            for part in run:
                names.append(f"p{len(names)}")
                graph.append(f"color=black:s={shape.width}x{shape.height}:r={shape.fps:.6f},trim=end_frame={part.frames},{_COLORS}[{names[-1]}]")
            continue
        zero = max(0.0, run[0].first - MARGIN)
        number = len(inputs)
        inputs.append(["-ss", f"{zero:.6f}", "-t", f"{run[-1].end - zero + MARGIN:.6f}", "-i", run[0].item.path])
        cuts = [f"s{number}_{n}" for n in range(len(run))]
        graph.append(f"[{number}:V:0]split={len(run)}" + "".join(f"[{c}]" for c in cuts))
        for part, name in zip(run, cuts):
            names.append(f"p{len(names)}")
            graph.append(f"[{name}]{part_filters(part, part.first - zero, shape)}[{names[-1]}]")
    graph.append("".join(f"[{n}]" for n in names) + f"concat=n={len(names)}:v=1:a=0[out]")
    flat = [a for one in inputs for a in one]
    return ["-v", "error", *flat, "-filter_complex", ";".join(graph), "-map", "[out]", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:1"]


_COLORS = "setsar=1,format=yuv420p,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"


def part_filters(part: Part, at: float, shape: Format) -> str:
    """`at` is the moment of the first frame, in seconds of what is read. "fps" then shows in every frame
    the last picture that starts before half a frame after it, just like the preview."""
    width, height = fitted(part.item, shape)
    return ",".join([
        f"trim=start={max(0, at - MARGIN):.6f}:end={at + part.end - part.first + MARGIN:.6f}",
        f"setpts=(PTS-{at:.6f}/TB)/{part.speed:g}",
        f"fps={shape.fps:.6f}:start_time=0",
        "tpad=stop=-1:stop_mode=clone",  # the picture can end before the sound
        f"trim=end_frame={part.frames}",
        picture_filters(part.item, width, height),
        f"pad={shape.width}:{shape.height}:(ow-iw)/2:(oh-ih)/2",
        _COLORS,
    ])  # fmt: skip


def picture_filters(item: MediaItem, width: int, height: int) -> str:
    """Resize, and turn the colors of HDR phone videos into normal ones."""
    if item.hdr:
        return (
            f"scale={width}:{height}:flags=bicubic,zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,"
            "tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
        )
    return f"scale={width}:{height}:flags=lanczos:in_color_matrix={item.colors}:out_color_matrix=bt709:out_range=tv"


def _runs(parts: list[Part]) -> list[list[Part]]:
    """Clips that follow each other in the same file are read in one go."""
    runs: list[list[Part]] = []
    for part in parts:
        last = runs[-1][-1] if runs else None
        if last and last.item.id == part.item.id and -0.1 <= part.first - last.end <= CLOSE:
            runs[-1].append(part)
        else:
            runs.append([part])
    return runs
