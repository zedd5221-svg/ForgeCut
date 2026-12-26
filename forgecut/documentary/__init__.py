"""A documentary made on this PC, without any AI service: from a video, a sound or a text."""

REASON = "Documentary"  # the reason of its layers begins with it, so they are known again
SAYS_IT = ("doc_words", "doc_quote", "doc_headline", "doc_chapter")  # what is said is on the picture, so it needs no subtitle
MAP_GROUND = {"night": "#0B2027", "blue": "#1F4E7F", "dark": "#0C0D10", "light": "#E8EAEE", "paper": "#C9B387"}  # what is behind the words on a map
INK = "#15171C"


def is_light(color: str) -> bool:
    red, green, blue = (int(color[n : n + 2], 16) for n in (1, 3, 5))
    return 0.299 * red + 0.587 * green + 0.114 * blue > 150


def ground_of(settings) -> str:
    """The color that is behind everything on a page, map or title. Empty for a layer that lies on one of these."""
    return {"doc_page": settings.color, "doc_chapter": settings.color3, "doc_map": MAP_GROUND.get(settings.skin, MAP_GROUND["night"])}.get(settings.kind, "")
