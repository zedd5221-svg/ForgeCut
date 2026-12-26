"""The colors of the code, and which letter gets which."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from zlib import crc32

from .languages import LANGUAGES

Color = str


@dataclass(frozen=True)
class Theme:
    id: str
    name: str
    text: Color
    keyword: Color
    function: Color
    names: tuple[Color, ...]  # of other things, one for each name
    string: Color
    number: Color
    comment: Color
    sign: Color
    brackets: tuple[Color, Color, Color]
    band: Color  # behind the line that is typed
    glow: Color
    haze: tuple[Color, Color]  # far behind the code


THEMES = {t.id: t for t in (
    Theme("neon", "Neon night", "#D9E2FF", "#C46BFF", "#4DB5FF", ("#FF5C7A", "#5CE1E6", "#7F9BFF"), "#FFD166", "#FF9F5A", "#A65BD6", "#7C8AB8", ("#FFC94D", "#36D6C3", "#C46BFF"), "#122046", "#7FB4FF", ("#1B3A9E", "#5A1E8C")),
    Theme("candy", "Candy", "#FFE3F3", "#FF5FB0", "#8C7BFF", ("#5CE8FF", "#FFB3D9", "#B7A0FF"), "#FFE066", "#FF8FA3", "#9A6BA8", "#C58FB8", ("#FF9DD0", "#7FE7FF", "#FFE066"), "#3A1233", "#FF8AC9", ("#8C1E63", "#3C2A9E")),
    Theme("hacker", "Green screen", "#B6FFC4", "#2BFF6A", "#9DFFB0", ("#5CF08A", "#C8FFD2", "#27D663"), "#E4FFB0", "#D2FF5C", "#2E9E55", "#4FB873", ("#E4FFB0", "#5CF08A", "#2BFF6A"), "#07301A", "#3DFF7E", ("#0B5C2A", "#0B3D3A")),
    Theme("amber", "Amber", "#FFE2B0", "#FFB02E", "#FFD27A", ("#FF8A3D", "#FFC861", "#FFE9BF"), "#FFF1C9", "#FF6B35", "#A3702A", "#C08C45", ("#FFD27A", "#FF8A3D", "#FFF1C9"), "#3A2206", "#FFB74A", ("#8C4A0B", "#5C1E0B")),
    Theme("ice", "Ice", "#E8F7FF", "#7FD8FF", "#FFFFFF", ("#A8C7FF", "#8FF0FF", "#C9DEFF"), "#B8FFF1", "#9FB4FF", "#5F87A8", "#86A9C4", ("#FFFFFF", "#8FF0FF", "#A8C7FF"), "#0E2C44", "#9BE4FF", ("#145A8C", "#1E3A8C")),
    Theme("sunset", "Sunset", "#FFE8D9", "#FF4D6D", "#FF9E4F", ("#FFC857", "#FF7FA5", "#D98CFF"), "#FFE08A", "#FF6F59", "#A85A78", "#CF8F8A", ("#FFC857", "#FF7FA5", "#D98CFF"), "#3D1426", "#FF8463", ("#9E2A2F", "#5C1E7A")),
    Theme("vapor", "Vapor", "#F2E6FF", "#FF71CE", "#01E5FF", ("#B967FF", "#FFFB96", "#05FFA1"), "#FFFB96", "#05FFA1", "#8A63C2", "#A58FD6", ("#01E5FF", "#FF71CE", "#FFFB96"), "#2A1250", "#B967FF", ("#7A1E8C", "#0B5C8C")),
    Theme("red", "Red alert", "#FFE3E3", "#FF2E3F", "#FF8080", ("#FFB3B3", "#FF5C5C", "#FFFFFF"), "#FFD0C2", "#FF9E80", "#9E3A44", "#C27A80", ("#FFFFFF", "#FF5C5C", "#FFB3B3"), "#3D0A10", "#FF4A55", ("#8C0B1A", "#3A0B4A")),
    Theme("ocean", "Deep sea", "#DDF6F3", "#2EC4B6", "#5CA8FF", ("#80FFE8", "#B8D8FF", "#48E0C0"), "#F4F1BB", "#FFA26B", "#3E8C94", "#6FA8AC", ("#F4F1BB", "#5CA8FF", "#80FFE8"), "#06303A", "#3FE0D0", ("#0B5C6B", "#0B2E7A")),
    Theme("white", "Black and white", "#FFFFFF", "#FFFFFF", "#F2F2F2", ("#D9D9D9", "#FFFFFF", "#BFBFBF"), "#E6E6E6", "#FFFFFF", "#8C8C8C", "#A6A6A6", ("#FFFFFF", "#CCCCCC", "#E6E6E6"), "#242424", "#FFFFFF", ("#3A3A3A", "#262626")),
    Theme("lime", "Lime", "#F4FFE0", "#C6FF3D", "#5CFFB8", ("#FFF36B", "#9BE8FF", "#E0FF9E"), "#FFB86B", "#FF7AC6", "#7FA33A", "#A8C26B", ("#5CFFB8", "#FFF36B", "#FF7AC6"), "#1F330A", "#C6FF3D", ("#3F7A0B", "#0B5C4A")),
    Theme("rose", "Rose gold", "#FFF0EA", "#F7A6B0", "#FFD6A5", ("#E8B4F0", "#FFC2B0", "#F6E0C8"), "#FFE8C2", "#FF9AA2", "#A87A80", "#CCA3A0", ("#FFD6A5", "#E8B4F0", "#F7A6B0"), "#3A1E26", "#FFB9A8", ("#7A2E46", "#6B4A1E")),
)}  # fmt: skip
OWN = "own"


def theme_of(id: str, color: str = "", color2: str = "", color3: str = "") -> Theme:
    """With the own colors of the user: of names, texts and commands."""
    if id != OWN:
        return THEMES.get(id, THEMES["neon"])
    return replace(THEMES["neon"], id=OWN, function=color, names=(color, _mixed(color, "#FFFFFF", 0.45)), string=color2, number=color2, keyword=color3, comment=_mixed(color3, "#000000", 0.35),
                   text=_mixed(color, "#FFFFFF", 0.8), sign=_mixed(color, "#808080", 0.6), brackets=(color2, color, color3), glow=color, band=_mixed(color, "#000000", 0.8), haze=(_mixed(color, "#000000", 0.55), _mixed(color3, "#000000", 0.6)))  # fmt: skip


def three(theme: Theme) -> tuple[str, str, str]:
    """Its colors of names, texts and commands: where the user begins with own ones."""
    return theme.function, theme.string, theme.keyword


def _mixed(a: str, b: str, much: float) -> str:
    return "#" + "".join(f"{round(int(a[n : n + 2], 16) * (1 - much) + int(b[n : n + 2], 16) * much):02X}" for n in (1, 3, 5))


TOKEN = re.compile(r"""(?P<string>"[^"]*"?|'[^']*'?)|(?P<number>\b\d[\w.]*)|(?P<word>[^\W\d][\w]*(?:-[\w-]*\w)?)|(?P<open>[(\[{])|(?P<close>[)\]}])|(?P<space>\s+)|(?P<sign>.)""", re.UNICODE)


def painted(code: str, language_id: str, theme: Theme) -> list[tuple[str, bool]]:
    """The color of each letter, and whether it leans, like a comment."""
    language = LANGUAGES.get(language_id) or LANGUAGES["typescript"]
    before = language.comment[0].strip()
    if code.lstrip().startswith(before):
        return [(theme.comment, True)] * len(code)
    done: list[tuple[str, bool]] = []
    words = {w.lower() for w in language.words} if not language.word_case else language.words
    level, dash = 0, language.case == "kebab"
    inside_tag = False
    for m in TOKEN.finditer(code):
        text, kind = m.group(), m.lastgroup
        if kind == "word" and "-" in text and not dash:  # a minus, not a name
            return _plainly(code, theme)
        rest = code[m.end() :]
        if language_id == "html":
            inside_tag = code.rfind("<", 0, m.start() + 1) > code.rfind(">", 0, m.start())
        if kind == "string":
            color = theme.string
        elif kind == "number":
            color = theme.number
        elif kind == "word":
            color = _of_word(text, code[: m.start()], rest, words, theme, language_id, language.word_case, inside_tag)
        elif kind == "open":
            color = theme.brackets[level % 3]
            level += 1
        elif kind == "close":
            level = max(0, level - 1)
            color = theme.brackets[level % 3]
        else:
            color = theme.sign
        done += [(color, False)] * len(text)
    return done


def _of_word(text: str, before: str, rest: str, words, theme: Theme, language: str, exact: bool, inside_tag: bool) -> str:
    mine = theme.names[crc32(text.lower().encode()) % len(theme.names)]
    if language == "html":
        return (theme.keyword if before.endswith(("<", "/")) else mine) if inside_tag else theme.text
    if language == "css":
        return theme.function if rest.startswith((":", "(")) and before.strip() in ("", "--") or rest.startswith("(") else mine
    if language == "terminal" and before.strip() in ("$", "$ sudo", "$ while", "$ if", "$ ./"):
        return theme.function
    if (text if exact else text.lower()) in words and (exact or text.isupper()):
        return theme.keyword
    if rest.startswith("(") or rest.startswith("!("):
        return theme.function
    return mine


def _plainly(code: str, theme: Theme) -> list[tuple[str, bool]]:
    return [(theme.sign if not c.isalnum() else theme.text, False) for c in code]


def brackets(code: str) -> list[tuple[int, int]]:
    """Which brackets belong together. Those in texts don't count."""
    waiting, found, quote = [], [], ""
    for n, c in enumerate(code):
        if quote:
            quote = "" if c == quote else quote
        elif c == '"':
            quote = c
        elif c in "([{":
            waiting.append((c, n))
        elif c in ")]}" and waiting and waiting[-1][0] == "([{"[")]}".index(c)]:
            found.append((waiting.pop()[1], n))
    return found


def names(themes: Sequence[str] = ()) -> dict[str, str]:
    return {t.id: t.name for t in THEMES.values() if not themes or t.id in themes} | {OWN: "My colors"}
