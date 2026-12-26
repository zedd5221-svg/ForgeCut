"""Writes subtitles as an ASS file, which FFmpeg draws into the finished video."""

from .layout import Block, border_of, lay_out_shown, marked_words
from .look import style_of
from .shown import Shown

HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: None
Kerning: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,40,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def write_ass(lines: list[Shown], width: int, height: int, fps: float) -> str:
    """One entry for each line of text, and one for each spoken word when the style marks it."""
    entries = []
    for shown in lines:
        block = lay_out_shown(shown, width, height)
        for start, end, spoken in _moments(shown):
            # The first frame that shows it is the one the preview shows it on too.
            a, b = _on_frame(start, fps), _on_frame(end, fps)
            if b > a:
                entries += [f"Dialogue: 0,{_time(a)},{_time(b)},Default,,0,0,0,,{text}" for text in _texts(shown, block, height, spoken)]
    return HEAD.format(width=width, height=height) + "\n".join(entries) + "\n"


def _moments(shown: Shown) -> list[tuple[float, float, int]]:
    if not style_of(shown.settings.style).marks_word:
        return [(shown.start, shown.end, -1)]
    edges = [(shown.start, -1), *((max(word.start, shown.start), number) for number, word in enumerate(shown.words))]
    return [(at, until, number) for (at, number), until in zip(edges, [*(t for t, _ in edges[1:]), shown.end]) if until > at]


def _on_frame(seconds: float, fps: float) -> float:
    """Frame n shows what happens at n / fps, so something that starts between two frames starts on the later one.
    Aim between the frames, because ASS times are rounded to 0.01 s."""
    import math

    return max(0.0, (math.ceil(seconds * fps - 1e-4) - 0.5) / fps)


def _texts(shown: Shown, block: Block, height: int, spoken: int) -> list[str]:
    settings, style = shown.settings, style_of(shown.settings.style)
    look = (
        rf"\fn{settings.font}\fs{block.face.tall:.3f}\b{int(style.bold)}\i{int(style.italic)}"
        rf"\1c{_color(settings.color)}\3c{_color(settings.outline)}\bord{border_of(settings, height):.2f}\shad0"
    )
    made, marks = [], marked_words(settings, spoken, shown.strong)
    for line in block.lines:
        middle = line.x + block.face.width(line.text) / 2
        words = []
        for number, start in zip(line.words, line.starts):
            text = _escape(line.text[start:].split(" ", 1)[0])
            words.append(rf"{{\1c{_color(settings.highlight)}}}{text}{{\1c{_color(settings.color)}}}" if number in marks else text)
        made.append(rf"{{\an5\pos({middle:.2f},{line.y + block.face.tall / 2:.2f}){look}}}" + " ".join(words))
    return made


def _escape(text: str) -> str:
    """Only letters: nothing in a subtitle can become an ASS command."""
    return text.replace("\\", "\\\u2060").replace("{", "\\{").replace("}", "\\}").replace("\n", " ")


def _color(color: str) -> str:
    return f"&H{color[5:7]}{color[3:5]}{color[1:3]}&"


def _time(seconds: float) -> str:
    hundredths = round(seconds * 100)
    return f"{hundredths // 360000}:{hundredths // 6000 % 60:02}:{hundredths // 100 % 60:02}.{hundredths % 100:02}"
