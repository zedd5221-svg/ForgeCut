"""What a sentence says that can be shown: places, years, numbers, quotes, people and things. By rules, in English and Tagalog; no AI."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from ..auto.effects import COMMON
from ..auto.graphics import ORDER, Sentence
from ..auto.speech import END, plain
from ..auto.things import find_thing
from ..world import atlas
from ..world.atlas import Place

TITLES = {"president", "pres", "king", "queen", "prince", "princess", "general", "gen", "dr", "mr", "mrs", "ms", "sir", "saint", "san", "santa", "santo", "pope", "captain", "professor", "prof", "senator", "governor", "mayor", "minister", "emperor", "chief", "admiral", "datu", "lapu", "sultan", "rajah", "father", "colonel", "judge", "justice", "secretary", "ambassador", "don", "doña"}  # fmt: skip
AT = {"in", "from", "to", "near", "at", "of", "into", "toward", "towards", "around", "across", "outside", "inside", "between", "and", "through", "via", "reached", "invaded", "sa", "mula", "patungong", "hanggang", "papuntang", "ng", "city", "off", "over", "for", "against", "called", "like", "visited", "leave", "left", "entered", "colonized", "conquered", "than", "while", "with", "or", "nasa", "taga", "at"}  # fmt: skip
MEANS_ELSE = {  # places with the name of something that is said more often
    "nice", "reading", "mobile", "bath", "split", "march", "sandwich", "man", "of", "most", "best", "why", "male", "bar", "sale", "ho", "the", "a", "an", "and", "or", "is", "are", "was", "it", "he", "she", "we", "they", "i", "you", "but", "so", "no", "yes", "today", "now", "then", "this", "that", "here", "there", "one", "two", "three",
    "may", "august", "june", "july", "april", "october", "date", "corona", "victoria", "santos", "mary", "david", "lincoln", "jackson", "orange", "buffalo", "phoenix", "liberal", "same", "central", "south", "north", "east", "west", "western", "eastern", "northern", "southern", "union", "university", "college", "company", "bank", "church", "god", "sun", "earth",
    "world", "internet", "university city", "independence", "liberty", "enterprise", "commerce", "paradise", "hope", "home", "moon", "mars", "war", "peace", "young", "old", "new", "big", "large", "long", "great", "after", "before", "during", "when", "where", "how", "what", "who", "all", "every", "even", "still", "because", "its", "his", "her", "their", "our", "my", "your", "will", "can", "as", "by", "on", "for", "from", "with", "if", "let", "just",
    "ang", "sa", "ng", "mga", "si", "ito", "at", "ay", "kung", "dito", "noong", "para", "pero", "hindi", "isang", "bakit", "ano", "sino", "rizal", "aurora", "quirino", "roxas", "marcos", "quezon", "magsaysay", "laurel", "mabini", "bonifacio", "luna", "legazpi", "washington", "philadelphia museum", "male", "natal", "chief", "army", "navy", "sea", "bay", "island", "islands", "lake", "river", "center", "valley", "hill", "park", "street", "road", "beach", "point",
}  # fmt: skip
NO_PERSON = {  # a name with one of these is of a place, a group or a thing
    "war", "sea", "empire", "party", "university", "company", "world", "street", "church", "act", "treaty", "republic", "bank", "airport", "ocean", "island", "islands", "city", "bay", "river", "state", "states",
    "army", "government", "congress", "senate", "revolution", "museum", "association", "mount", "mountain", "mountains", "mt", "volcano", "lake", "cape", "port", "gulf", "strait", "desert", "forest", "valley", "park", "beach",
    "bridge", "tower", "wall", "temple", "palace", "castle", "fort", "road", "canal", "dam", "station", "prize", "award", "cup", "league", "games", "festival", "school", "college", "hospital", "institute", "council", "court",
}  # fmt: skip
PEOPLES = {  # of a country, by the word for its people or its language
    "filipino": "PHL", "filipinos": "PHL", "filipina": "PHL", "philippine": "PHL", "pilipino": "PHL", "pinoy": "PHL", "spanish": "ESP", "spaniards": "ESP", "espanyol": "ESP", "american": "USA", "americans": "USA", "amerikano": "USA", "japanese": "JPN", "hapones": "JPN", "chinese": "CHN", "british": "GBR", "french": "FRA", "german": "DEU",
    "germans": "DEU", "russian": "RUS", "russians": "RUS", "indian": "IND", "indians": "IND", "korean": "KOR", "koreans": "KOR", "mexican": "MEX", "mexicans": "MEX", "italian": "ITA", "italians": "ITA", "dutch": "NLD", "portuguese": "PRT", "vietnamese": "VNM", "indonesian": "IDN", "malaysian": "MYS", "thai": "THA", "brazilian": "BRA", "canadian": "CAN",
    "australian": "AUS", "ukrainian": "UKR", "turkish": "TUR", "egyptian": "EGY", "israeli": "ISR", "iranian": "IRN", "greek": "GRC", "swedish": "SWE", "polish": "POL", "singaporean": "SGP", "taiwanese": "TWN",
}  # fmt: skip
MONTHS = {m: n for n, names in enumerate(("january enero", "february pebrero", "march marso", "april abril", "may mayo", "june hunyo", "july hulyo", "august agosto", "september setyembre", "october oktubre", "november nobyembre", "december disyembre"), 1) for m in names.split()}
SCALES = {"thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12, "libo": 1e3, "libong": 1e3, "milyon": 1e6, "milyong": 1e6, "bilyon": 1e9, "bilyong": 1e9}
WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "hundred": 100, "half": 0.5}
UNIT = {"percent", "pesos", "dollars", "euros", "kilometers", "kilometres", "km", "miles", "meters", "metres", "feet", "years", "days", "hours", "minutes", "months", "weeks", "tons", "tonnes", "kilos", "kilograms", "degrees", "hectares", "square", "piso", "taon", "araw", "tao", "porsyento", "kilometro"}  # fmt: skip
MONEY = re.compile(r"^(?:US)?[$₱€£¥₹]\d")
LIVES = {"live", "lived", "lives", "had", "went", "came", "come", "work", "worked", "speak", "spoke", "use", "used", "left", "moved", "died", "voted", "every", "each", "per", "in", "on", "by", "to", "from"}  # "115 million people live on"
SAYS = {"said", "says", "wrote", "told", "asked", "argued", "explained", "called", "sabi", "ani", "ayon", "wika"}


@dataclass(frozen=True)
class Here:
    """A place in a sentence, and the words that name it."""

    place: Place
    first: int
    last: int
    people: bool = False  # only its people were named


@dataclass(frozen=True)
class Figure:
    """A number: how it is shown, how much it is, and of what."""

    shown: str
    value: float
    of: str
    first: int
    last: int
    unit: str = ""

    @property
    def is_share(self) -> bool:
        return self.unit in ("%", "share")


@dataclass(frozen=True)
class Year:
    shown: str  # "1898" or "1990s"
    number: int
    date: str  # "June 12, 1898", or the same as `shown`
    first: int
    last: int


@dataclass(frozen=True)
class Thing:
    shows: str
    icon: str
    first: int


@dataclass(frozen=True)
class Facts:
    places: tuple[Here, ...] = ()
    route: tuple[Place, Place] | None = None
    figures: tuple[Figure, ...] = ()
    years: tuple[Year, ...] = ()
    people: tuple[tuple[str, int], ...] = ()  # a name, and the word where it starts
    things: tuple[Thing, ...] = ()
    quote: tuple[str, str] | None = None  # what was said, and by whom
    asks: bool = False
    pairs: tuple[tuple[str, Figure], ...] = field(default=())  # numbers that belong to names or years: ("1980", 48 million)


def bare(text: str) -> str:
    return re.sub(r"^[^\w$₱€£¥₹#]+|[^\w%°²]+$", "", text)


def _capital(text: str) -> bool:
    return bare(text)[:1].isupper()


def _stops(text: str) -> bool:
    return text.rstrip("\"'”’)").endswith((",", ";", ":", *END))


def places_in(s: Sentence) -> list[Here]:
    found, n = [], 0
    known = atlas.places()
    while n < len(s):
        best = None
        for many in range(min(5, len(s) - n), 0, -1):
            words = s[n : n + many]
            if any(_stops(w.text) for w in words[:-1]):
                continue
            name = atlas.plain(re.sub(r"['’]s?$", "", " ".join(bare(w.text) for w in words)))
            place = known.get(name) or (known.get(name[4:]) if name.startswith("the ") and many > 1 else None)
            if place and _is_meant(s, n, many, name, place):
                best = Here(place, n, n + many - 1)
                break
        if best is None and (code := PEOPLES.get(plain(s[n].text))) and _capital(s[n].text):
            place = next(p for p in known.values() if p.kind == "country" and p.land == code)
            best = Here(place, n, n, True)
        if best:
            found.append(best)
            n = best.last
        n += 1
    return found


def _is_meant(s: Sentence, n: int, many: int, name: str, place: Place) -> bool:
    """Whether these words name the place, and not a person or something else."""
    text = [bare(w.text) for w in s[n : n + many]]
    if not all(t[:1].isupper() or t.lower() in ("the", "of", "and", "de", "del", "ng", "city") for t in text):
        return False
    before, after = plain(s[n - 1].text) if n else "", plain(s[n + many].text) if n + many < len(s) else ""
    if n >= 2 and s[n - 1].text.rstrip().endswith(",") and _capital(s[n - 1].text) and plain(s[n - 2].text) in AT:  # "in Kawit, Cavite"
        before = plain(s[n - 2].text)
    if name in ("us", "la", "uk", "uae", "ncr", "sf") and text[-1].replace(".", "") != name.upper():
        return False
    if before in TITLES or name in atlas.NOT_A_LAND - {"us"} and before not in AT and n:
        return False
    large = place.kind in ("country", "region", "point") and name not in MEANS_ELSE
    if name in MEANS_ELSE and not (before in AT and before not in ("and", "or", "of", "with", "for", "than", "while", "like") and many == 1 and place.kind != "city" or after in ("city", "province", "bay")):
        return False
    if large:
        return True
    touching = n > 0 and _capital(s[n - 1].text) and not _stops(s[n - 1].text) and before not in AT and before not in COMMON and not (n == 1)
    follows = n + many < len(s) and _capital(s[n + many].text) and not _stops(s[n + many - 1].text) and after not in ("city", "province", "bay", "island", "airport", "harbor", "i")
    if touching or follows:  # "Paris Hilton"
        return False
    known = place.people > 700_000 or place.land == "PHL" and (place.kind == "city" or before in AT)
    return known and (n > 0 or place.people > 1_500_000 or place.land == "PHL") or before in AT and (place.people > 60_000 or place.kind == "province")


def route_in(s: Sentence, places: Sequence[Here]) -> tuple[Place, Place] | None:
    """ "from Manila to Cebu" """
    real = [h for h in places if not h.people]
    for a, b in zip(real, real[1:]):
        between = [plain(w.text) for w in s[a.last + 1 : b.first]]
        before = plain(s[a.first - 1].text) if a.first else ""
        if a.place.name != b.place.name and len(between) <= 5 and (before in ("from", "mula", "leave", "left") and any(w in ("to", "hanggang", "for", "patungong", "papuntang", "into", "sa") for w in between) or between in (["to"], ["hanggang"], ["hanggang", "sa"])):
            return a.place, b.place
    return None


def years_in(s: Sentence) -> list[Year]:
    found = []
    for n, word in enumerate(s):
        text = bare(word.text)
        m = re.fullmatch(r"(1\d{3}|20\d\d)('?s)?", text)
        if not m or MONEY.match(text):
            continue
        after = plain(s[n + 1].text) if n + 1 < len(s) and not _stops(word.text) else ""
        before = [plain(w.text) for w in s[max(0, n - 2) : n]]
        if after in UNIT or after in SCALES or not m[2] and after and after not in COMMON and before[-1:] not in (["in"], ["since"], ["by"], ["until"], ["from"], ["noong"], ["of"], ["year"], ["early"], ["late"], ["around"], ["taong"], ["before"], ["after"]) and not any(b in MONTHS for b in before) and not re.search(r"\d,?$", s[n - 1].text if n else ""):
            continue
        first, date = n, m[1] + (m[2] or "").replace("'", "")
        for back in (1, 2):  # "June 12, 1898"
            if n >= back and (month := plain(s[n - back].text)) in MONTHS:
                first, date = n - back, " ".join(bare(w.text) + ("," if k == back - 1 and back == 2 else "") for k, w in enumerate(s[n - back : n])) + f" {m[1]}"
        found.append(Year(m[1] + ("s" if m[2] else ""), int(m[1]), date, first, n))
    return found


def figures_in(s: Sentence, years: Sequence[Year]) -> list[Figure]:
    taken, found = {n for y in years for n in range(y.first, y.last + 1)}, []
    n = 0
    while n < len(s):
        text, first = bare(s[n].text), n
        m = re.fullmatch(r"((?:US)?[$₱€£¥₹]?)(\d[\d,]*(?:\.\d+)?)(%|[kKmMbB]n?|km²?|kg|°C)?", text)
        some = [plain(w.text) for w in s[n : n + 4]]
        if len(some) >= 3 and (many := _small(some[0])) and some[1] in ("in", "of", "out") and (every := _small(some[-1] if some[1] == "out" and len(some) == 4 and some[2] == "of" else some[2] if some[1] != "of" or some[0].isdigit() else "")) and 1 <= many < every <= 100 and n not in taken:
            last = n + (3 if some[1] == "out" else 2)  # "one in four families"
            found.append(Figure(f"{many} in {every}", many / every, _noun(s, last + 1), n, last, "share"))
            n = last + 1
            continue
        if n in taken or not m:
            word = plain(s[n].text)
            if word in ("half",) and not (n and plain(s[n - 1].text) in ("a", "one", "and", "an")):
                found.append(Figure("50%", 50, _noun(s, n + 1), n, n, "%"))
            elif word in WORDS and WORDS[word] >= 2 and n + 1 < len(s) and plain(s[n + 1].text) in UNIT - {"percent", "square", "tao"}:
                found.append(Figure(f"{WORDS[word]:g}", WORDS[word], "", n, n + 1, plain(s[n + 1].text)))
                n += 1
            elif word in WORDS and WORDS[word] >= 2 and n + 1 < len(s) and plain(s[n + 1].text) in (SCALES | {"percent": 1}):
                scale = plain(s[n + 1].text)
                if scale == "percent":
                    found.append(Figure(f"{WORDS[word]:g}%", WORDS[word], _noun(s, n + 2), n, n + 1, "%"))
                else:
                    found.append(Figure(f"{WORDS[word]:g} {scale}", WORDS[word] * SCALES[scale], _noun(s, n + 2), n, n + 1))
                n += 1
            n += 1
            continue
        sign, digits, short = m.groups()
        value, shown, unit = float(digits.replace(",", "")), f"{sign}{digits}", ""
        stop = _stops(s[n].text)
        after = plain(s[n + 1].text) if n + 1 < len(s) and not stop else ""
        if short == "%" or after in ("percent", "porsyento"):
            shown, unit = f"{digits}%", "%"
            n += short != "%"
        elif short:
            shown, unit = f"{sign}{digits}{short if len(short) == 1 else ' ' + short}", short if len(short) > 1 else ""
            value *= {"k": 1e3, "m": 1e6, "b": 1e9}.get(short.lower()[0], 1) if len(short) == 1 or short.lower() == "bn" else 1
        elif after in SCALES:
            shown, value = f"{shown} {after}", value * SCALES[after]
            n += 1
        elif after in ("st", "nd", "rd", "th", "am", "pm") or before_is_date(s, n):
            n += 1
            continue
        nxt = plain(s[n + 1].text) if n + 1 < len(s) and not _stops(s[n].text) else ""
        if not unit and nxt in UNIT and nxt != "percent":
            many = 2 if nxt == "square" and n + 2 < len(s) else 1
            unit = " ".join(bare(w.text) for w in s[n + 1 : n + 1 + many])
            n += many
        found.append(Figure(shown, value, _noun(s, n + 1, money=bool(sign)) if n < len(s) and not _stops(s[n].text) else "", first, n, unit or sign))
        n += 1
    return found


def _small(word: str) -> int:
    return int(word) if word.isdigit() and len(word) <= 3 else 1 if word in ("one", "isa", "isang") else int(WORDS.get(word, 0)) if word != "half" else 0


def before_is_date(s: Sentence, n: int) -> bool:
    """ "June 12" """
    return n > 0 and plain(s[n - 1].text) in MONTHS or n + 1 < len(s) and plain(s[n + 1].text) in MONTHS and not _stops(s[n].text)


def _noun(s: Sentence, n: int, most: int = 5, money: bool = False) -> str:
    """The few words that say what is counted: "people live in Metro Manila"."""
    words = []
    for word in s[n : n + most + 2]:
        if len(words) >= most:
            break
        text = plain(word.text)
        if not words and text in ("of", "na", "ng", "mga", "the", "more", "or", "them", "sa", "kanila"):
            continue
        if any(c.isdigit() for c in text) or not words and text in COMMON | {"for", "in", "to"} and not (money and text == "for"):
            break
        if words and (text in LIVES and plain(words[0]) not in LIVES or text in ("and", "but", "while", "because", "which", "that", "who", "at", "pero", "habang", "is", "are", "was", "were", "for", "as") or text in SAYS):
            break
        words.append(bare(word.text) if _stops(word.text) else word.text.strip())
        if _stops(word.text):
            break
    if len(words) == 2 and plain(words[0]) == "for" and plain(words[1]) in ("it", "them", "this", "that"):
        return ""
    while words and (plain(words[-1]) in COMMON | {"the", "a", "an", "its", "every", "each", "to", "of", "in", "on", "over", "only"}):
        words.pop()
    return " ".join(words)


def people_in(s: Sentence, places: Sequence[Here]) -> list[tuple[str, int]]:
    """Two or more words with capital letters: "José Rizal". Or one after a title: "Dr. Cruz"."""
    taken, found, n = {k for h in places for k in range(h.first, h.last + 1)}, [], 0
    while n < len(s):
        end = n
        while end < len(s) and end not in taken and _capital(s[end].text) and not any(c.isdigit() for c in s[end].text) and (end == n or not (_stops(s[end - 1].text) and plain(s[end - 1].text) not in TITLES | {"jr", "st"})):
            end += 1
        words = [bare(w.text) for w in s[n:end]]
        start = n
        if words and n == 0 and (plain(words[0]) in COMMON or plain(words[0]) in MEANS_ELSE):  # the first word of a sentence has a capital letter anyway
            words, start = words[1:], n + 1
        while words and (plain(words[0]) in COMMON | set(MONTHS) or plain(words[0]) in ("the",)):
            words, start = words[1:], start + 1
        titled = bool(words) and plain(words[0]) in TITLES
        group = any(plain(w) in NO_PERSON for w in words)
        if 2 <= len(words) <= 4 and not group and not all(w.isupper() for w in words) and (titled or len([w for w in words if plain(w) not in TITLES]) >= 2):
            found.append((" ".join(f"{w}." if w.lower() in ("dr", "mr", "mrs", "ms", "gen", "prof", "pres", "sen", "jr", "sr") else w for w in words), start))
        n = max(end, n + 1)
    return found


def things_in(s: Sentence, places: Sequence[Here] = ()) -> list[Thing]:
    found, skip, taken = [], False, {n for h in places for n in range(h.first, h.last + 1)}
    for n, word in enumerate(s):
        if skip or n in taken:
            skip = False
            continue
        a, before = plain(word.text), plain(s[n - 1].text) if n else ""
        b = plain(s[n + 1].text) if n + 1 < len(s) and not _stops(word.text) else ""
        thing = find_thing(f"{a} {b}", sure=True) if b else None
        skip = thing is not None
        thing = thing or (find_thing(a, before) if a and a not in COMMON else None)
        if thing and not any(t.shows == thing[0] for t in found):
            found.append(Thing(thing[0], thing[1], n))
    return found


def quote_in(s: Sentence, before: Sentence | None = None) -> tuple[str, str] | None:
    """What somebody said, and who: Maria Santos said, "..." """
    text = " ".join(w.text.strip() for w in s)
    m = re.search(r"[“\"]([^”\"]{12,220})[”\"]", text)
    if not m:
        return None
    outside = (text[: m.start()] + " | " + text[m.end() :]).split()
    who = ""
    for n, word in enumerate(outside):
        if plain(word) in SAYS:
            left = [w for w in outside[max(0, n - 4) : n]]
            while left and not left[0][:1].isupper():
                left.pop(0)
            right = []
            for w in outside[n + 1 : n + 5]:
                if not w[:1].isupper():
                    break
                right.append(w)
                if _stops(w) and plain(w) not in TITLES:
                    break
            who = " ".join(left if left and plain(left[0]) not in COMMON else right)
            break
    return m[1].strip().rstrip(","), re.sub(r"[,.;:|]+$", "", who).strip()


def facts_of(s: Sentence) -> Facts:
    if not s:
        return Facts()
    places = places_in(s)
    years = years_in(s)
    figures = figures_in(s, years)
    return Facts(tuple(places), route_in(s, places), tuple(figures), tuple(years), tuple(people_in(s, places)), tuple(things_in(s, places)), quote_in(s), s[-1].text.rstrip("\"'”’)").endswith("?"), tuple(pairs_in(s, places, years, figures)))


def pairs_in(s: Sentence, places: Sequence[Here], years: Sequence[Year], figures: Sequence[Figure]) -> list[tuple[str, Figure]]:
    """Which number belongs to which year or place: the nearest one that isn't taken, in the order they are said."""
    names = [(y.first, y.last, y.shown) for y in years] if len(years) >= 2 else [(h.first, h.last, h.place.name) for h in places if not h.people]
    names = [n for k, n in enumerate(names) if n[2] not in {m[2] for m in names[:k]}]
    if len(names) < 2 or len(figures) != len(names) or len({f.unit for f in figures}) > 1:
        return []
    both = list(zip(sorted(names), sorted(figures, key=lambda f: f.first)))
    first = both[0][0][0] < both[0][1].first  # always the name first, or always the number first
    return [(name[2], figure) for name, figure in both] if all((name[0] < figure.first) == first for name, figure in both) else []


def strong_words(s: Sentence, most: int = 3) -> set[int]:
    """The words that a marker would go over: names, numbers and long words."""
    scores = []
    for n, word in enumerate(s):
        text = plain(word.text)
        if not text or text in COMMON | ORDER or len(text) < 3 and not text.isdigit():
            continue
        scores.append((0.8 * (_capital(word.text) and n > 0) + 0.9 * any(c.isdigit() for c in text) + 0.08 * min(len(text), 12) + 0.25 * word.slow - 0.3 * text.endswith("ly") + 0.01 * n, n))
    best = sorted(scores, reverse=True)[:1]
    chosen = {n for _, n in best}
    for score, n in sorted(scores, reverse=True)[1:]:
        if len(chosen) < most and score > 0.5 and (n - 1 in chosen or n + 1 in chosen):  # what stands beside it belongs to it
            chosen.add(n)
    return chosen
