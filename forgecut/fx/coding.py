"""The coding edit as an effect: a code editor that types the words of a song. See `coding/`."""

from ..coding.camera import STYLES
from ..coding.themes import names
from .kinds import effect

BACKS = {"black": "Nothing", "haze": "Colored haze", "dust": "Floating lights", "grid": "Lines on the page", "rain": "Falling letters"}
MINE = ("skin", ("own",))


@effect("coding", "Coding edit", "graphic", "A code editor types your words, and the camera follows them", long=6.0,
        text=("If you stay\nI will never\nturn the music down", "What is typed, line by line"), font=("Cascadia Code", "Font"), skin=("neon", "Colors", names()), way=("follow", "Camera", STYLES), shape=("haze", "Behind the code", BACKS),
        color=("#4DB5FF", "Names"), color2=("#FFD166", "Texts"), color3=("#C46BFF", "Commands"),
        size=(0.5, "How close"), amount=(0.6, "Camera angles"), angle=(0.0, "Leaning"), strength=(0.55, "Glow"), speed=(0.5, "Feels the beat"), blur=(0.5, "Blur at the edges"), x=(1.0, "Dark behind it"),
        only={"color": MINE, "color2": MINE, "color3": MINE}, words="lyrics song kinetic typography code programming typing editor developer music video text beat")  # fmt: skip
def coding(p, s, n):
    from ..coding.draw import moment  # it needs Qt, and the list of effects doesn't

    return moment(p, s, n.at, n.left, n.song)
