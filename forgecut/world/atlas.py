"""Where everything is: countries, provinces and cities, and how people call them."""

import json
import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

FOLDER = Path(__file__).resolve().parents[1] / "assets" / "world"
FINE = 1000  # steps in a degree, as in the files
TOP = 84.0  # degrees; the poles are endless on this kind of map


def up(lat):
    """How high a latitude is on the map, in degrees of the equator."""
    lat = np.clip(lat, -TOP, TOP)
    return np.degrees(np.log(np.tan(np.pi / 4 + np.radians(lat) / 2)))


def down(high):
    """The latitude of a height on the map."""
    return np.degrees(2 * np.arctan(np.exp(np.radians(high))) - np.pi / 2)


@dataclass(frozen=True)
class Outlines:
    """Many rings in one list of points: longitude, and height on the map."""

    points: np.ndarray  # float32, two columns
    starts: np.ndarray  # where each ring starts, and the end of the last
    owners: np.ndarray  # whose ring it is
    boxes: np.ndarray  # left, bottom, right, top of each ring
    sizes: np.ndarray  # square degrees of each ring

    def of(self, owners) -> np.ndarray:
        return np.flatnonzero(np.isin(self.owners, np.asarray(list(owners), int)))


@lru_cache(maxsize=2)
def outlines(which: str) -> Outlines:
    """`which` is "countries" or "provinces"."""
    with np.load(FOLDER / f"{which}.npz", allow_pickle=False) as file:
        steps, long, owners = file["points"], file["rings"], file["owners"]
    starts = np.concatenate([[0], np.cumsum(long)])
    points = np.empty(steps.shape, np.float64)
    whole = np.cumsum(steps.astype(np.int64), axis=0)  # each ring starts from zero again
    before = np.concatenate([np.zeros((1, 2), np.int64), whole])[starts[:-1]]
    points[:] = (whole - np.repeat(before, long, axis=0)) / FINE
    low, high = np.minimum.reduceat(points, starts[:-1]), np.maximum.reduceat(points, starts[:-1])
    x, y = points[:, 0], points[:, 1]
    then = np.arange(len(points)) + 1
    then[starts[1:] - 1] = starts[:-1]
    sizes = np.abs(np.add.reduceat(x * y[then] - x[then] * y, starts[:-1])) / 2 * np.cos(np.radians((low[:, 1] + high[:, 1]) / 2))
    points[:, 1] = up(points[:, 1])
    low[:, 1], high[:, 1] = up(low[:, 1]), up(high[:, 1])
    return Outlines(points.astype(np.float32), starts, owners, np.hstack([low, high]), sizes)


@dataclass(frozen=True)
class Place:
    name: str
    kind: str  # country, province, city, region or point
    lon: float
    lat: float
    box: tuple[float, float, float, float]  # left, bottom, right, top in degrees
    lands: tuple[int, ...] = ()  # numbers of its countries
    parts: tuple[int, ...] = ()  # numbers of its provinces
    land: str = ""  # the code of the country it is in
    people: int = 0

    @property
    def is_area(self) -> bool:
        return bool(self.lands or self.parts)


def plain(name: str) -> str:
    """Small letters without marks, to compare names."""
    name = unicodedata.normalize("NFKD", name.replace("ı", "i").replace("ø", "o").replace("ł", "l").replace("’", "'"))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]+", " ", "".join(c for c in name if not unicodedata.combining(c)).lower())).strip()


@lru_cache(maxsize=1)
def names() -> dict:
    return json.loads((FOLDER / "names.json").read_text(encoding="utf-8"))


OTHER_NAMES = {  # how people also call a country: in English and Tagalog
    "USA": "usa|us|u s|u s a|america|the states|united states|amerika|estados unidos", "GBR": "uk|u k|britain|great britain|england|united kingdom|inglatera", "KOR": "south korea|korea|timog korea|republic of korea",
    "PRK": "north korea|hilagang korea", "PHL": "philippines|the philippines|pilipinas|pinas|republic of the philippines", "CHN": "china|tsina|intsik|mainland china|people's republic of china", "JPN": "japan|hapon", "ESP": "spain|espanya",
    "RUS": "russia|rusya|russian federation", "TWN": "taiwan", "VNM": "vietnam|viet nam", "LAO": "laos", "DEU": "germany|alemanya", "FRA": "france|pransya", "ITA": "italy|italya", "NLD": "netherlands|the netherlands|holland", "ARE": "uae|united arab emirates|emirates",
    "SAU": "saudi arabia|saudi", "CZE": "czech republic|czechia", "TUR": "turkey|turkiye", "SGP": "singapore|singapur", "AUS": "australia|awstralya", "IND": "india|indiya", "IDN": "indonesia|indonesya", "MYS": "malaysia", "THA": "thailand|taylandiya", "BRN": "brunei",
    "HKG": "hong kong|hongkong", "MMR": "myanmar|burma", "COD": "congo|dr congo|democratic republic of the congo", "CIV": "ivory coast", "MKD": "macedonia|north macedonia", "SWZ": "eswatini|swaziland", "TLS": "east timor|timor leste", "VAT": "vatican|vatican city", "PSX": "palestine", "ISR": "israel",
    "SYR": "syria", "IRN": "iran", "EGY": "egypt|ehipto", "GRC": "greece|gresya", "PRT": "portugal", "MEX": "mexico|mehiko", "CAN": "canada|kanada", "BRA": "brazil|brasil", "BHS": "bahamas|the bahamas", "GMB": "gambia|the gambia", "FSM": "micronesia", "MDV": "maldives|the maldives", "CPV": "cape verde",
}  # fmt: skip
NOT_A_LAND = frozenset({"georgia", "jordan", "chad", "turkey", "jersey", "guinea", "niger", "man", "us"})  # words that often mean something else; `facts` looks closer at them

SEAS = {  # name: longitude, latitude, degrees across
    "South China Sea": (114.5, 13.5, 24), "West Philippine Sea": (117.2, 13.2, 14), "Philippine Sea": (130, 17, 28), "Sulu Sea": (120.2, 8.5, 9), "Celebes Sea": (122.5, 4, 11), "Pacific Ocean": (-160, 10, 130), "Atlantic Ocean": (-35, 25, 90), "Indian Ocean": (78, -15, 80),
    "Arctic Ocean": (0, 80, 160), "Mediterranean Sea": (18, 37, 42), "Black Sea": (35, 43.2, 16), "Red Sea": (38.5, 20, 22), "Persian Gulf": (51.5, 27, 13), "Caribbean Sea": (-75, 15, 28), "Gulf of Mexico": (-90, 25, 22), "North Sea": (3.5, 56, 14), "Baltic Sea": (19.5, 58, 18),
    "East China Sea": (125, 29, 14), "Yellow Sea": (123, 36, 12), "Sea of Japan": (135, 40, 18), "Bay of Bengal": (88, 14, 20), "Arabian Sea": (64, 14, 28), "Strait of Malacca": (100, 4, 9), "Suez Canal": (32.4, 30.5, 5), "Panama Canal": (-79.7, 9.1, 5), "Strait of Hormuz": (56.4, 26.5, 6),
    "Taiwan Strait": (119.5, 24.5, 8), "Himalayas": (84, 29, 24), "Sahara": (12, 23, 45), "Amazon": (-62, -4, 34), "Siberia": (100, 62, 90), "Scarborough Shoal": (117.76, 15.14, 8), "Spratly Islands": (114, 9.5, 11), "Benham Rise": (124.5, 16.5, 10), "Mount Everest": (86.925, 27.988, 6),
    "Mount Pinatubo": (120.35, 15.13, 4), "Mayon": (123.685, 13.257, 4), "Taal": (120.99, 14.01, 3), "Boracay": (121.925, 11.968, 4), "Siargao": (126.05, 9.86, 4), "Banaue": (121.06, 16.92, 4), "Corregidor": (120.57, 14.385, 3), "Marawi": (124.29, 8.0, 4), "Baguio": (120.593, 16.402, 4),
    "Vigan": (120.387, 17.575, 4), "Tacloban": (125.0, 11.244, 4), "Makati": (121.02, 14.555, 3), "Tondo": (120.97, 14.615, 3), "Mactan": (123.965, 10.29, 3), "Clark": (120.55, 15.18, 3), "Subic": (120.23, 14.88, 3), "Leyte Gulf": (125.4, 10.9, 5), "Bataan": (120.45, 14.65, 3.5),
}  # fmt: skip
SEAS_TOO = {"pacific": "Pacific Ocean", "the pacific": "Pacific Ocean", "atlantic": "Atlantic Ocean", "the atlantic": "Atlantic Ocean", "mediterranean": "Mediterranean Sea", "caribbean": "Caribbean Sea", "the caribbean": "Caribbean Sea", "sahara desert": "Sahara", "amazon rainforest": "Amazon", "pinatubo": "Mount Pinatubo", "mt pinatubo": "Mount Pinatubo", "mayon volcano": "Mayon", "mount mayon": "Mayon", "taal volcano": "Taal", "everest": "Mount Everest", "mt everest": "Mount Everest", "spratlys": "Spratly Islands", "strait of taiwan": "Taiwan Strait"}  # fmt: skip

_SEA_ASIA = "BRN KHM IDN LAO MYS MMR PHL SGP THA TLS VNM"
REGIONS = {  # name: the codes of its countries
    "Southeast Asia": _SEA_ASIA, "East Asia": "CHN JPN KOR PRK TWN MNG HKG", "South Asia": "IND PAK BGD LKA NPL BTN", "Central Asia": "KAZ UZB TKM KGZ TJK", "Middle East": "SAU YEM OMN ARE QAT BHR KWT IRQ IRN SYR LBN ISR PSX JOR TUR EGY",
    "Europe": "GBR IRL FRA ESP PRT DEU ITA NLD BEL LUX CHE AUT CZE POL SVK HUN SVN HRV BIH SRB MNE KOS ALB MKD GRC BGR ROU MDA UKR BLR LTU LVA EST FIN SWE NOR DNK ISL", "Eastern Europe": "POL CZE SVK HUN ROU BGR MDA UKR BLR", "Scandinavia": "NOR SWE DNK FIN",
    "Africa": "DZA AGO BEN BWA BFA BDI CMR CAF TCD COG COD CIV DJI EGY GNQ ERI ETH GAB GMB GHA GIN GNB KEN LSO LBR LBY MDG MWI MLI MRT MAR MOZ NAM NER NGA RWA SEN SLE SOM SOL ZAF SDS SDN SWZ TZA TGO TUN UGA ZMB ZWE SAH", "North Africa": "DZA EGY LBY MAR TUN SDN SAH", "West Africa": "BEN BFA CIV GMB GHA GIN GNB LBR MLI MRT NER NGA SEN SLE TGO", "East Africa": "KEN TZA UGA RWA BDI ETH SOM SOL DJI ERI",
    "Asia": "CHN JPN KOR PRK TWN MNG IND PAK BGD LKA NPL BTN KAZ UZB TKM KGZ TJK AFG IRN IRQ SAU YEM OMN ARE QAT KWT SYR LBN ISR JOR TUR HKG " + _SEA_ASIA, "North America": "USA CAN MEX", "Central America": "GTM BLZ HND SLV NIC CRI PAN", "Latin America": "MEX GTM BLZ HND SLV NIC CRI PAN COL VEN GUY SUR BRA ECU PER BOL PRY CHL ARG URY CUB DOM HTI",
    "South America": "COL VEN GUY SUR BRA ECU PER BOL PRY CHL ARG URY", "Oceania": "AUS NZL PNG FJI SLB VUT", "Balkans": "ALB BIH BGR HRV GRC KOS MNE MKD SRB SVN",
}  # fmt: skip
REGIONS_TOO = {"europa": "Europe", "aprika": "Africa", "asya": "Asia", "timog silangang asya": "Southeast Asia", "gitnang silangan": "Middle East", "the middle east": "Middle East", "the balkans": "Balkans", "south east asia": "Southeast Asia"}
_LUZON = ("Ilocos", "Cagayan Valley", "Central Luzon", "CALABARZON", "MIMAROPA", "Bicol", "Cordillera", "National Capital")
ISLANDS = {"Luzon": _LUZON, "Visayas": ("Western Visayas", "Central Visayas", "Eastern Visayas"), "Mindanao": ("Zamboanga", "Northern Mindanao", "Davao", "SOCCSKSARGEN", "Dinagat", "Autonomous Region in Muslim"), "Metro Manila": ("National Capital",), "Bicol": ("Bicol",), "Cordillera": ("Cordillera",), "Calabarzon": ("CALABARZON",), "Central Luzon": ("Central Luzon",), "Bangsamoro": ("Autonomous Region in Muslim",)}  # fmt: skip
ISLANDS_TOO = {"kalakhang maynila": "Metro Manila", "ncr": "Metro Manila", "kabisayaan": "Visayas", "the visayas": "Visayas", "barmm": "Bangsamoro", "bicol region": "Bicol", "cordilleras": "Cordillera"}
TOWNS_TOO = {"maynila": "Manila", "sugbo": "Cebu", "cebu city": "Cebu", "davao city": "Davao", "new york city": "New York", "nyc": "New York", "washington dc": "Washington, D.C.", "washington d c": "Washington, D.C.", "la": "Los Angeles", "sf": "San Francisco", "kiev": "Kyiv", "peking": "Beijing", "saigon": "Ho Chi Minh City", "bombay": "Mumbai", "quezon city": "Quezon City", "lungsod quezon": "Quezon City"}  # fmt: skip


def _box(boxes: np.ndarray, sizes: np.ndarray) -> tuple[float, float, float, float]:
    """Around what belongs together: a country without its islands on the other side of the world."""
    main = int(np.argmax(sizes))
    left, low, right, high = boxes[main]
    for n in np.argsort(-sizes):
        a, b, c, d = boxes[n]
        room = 0.45 * max(right - left, high - low, 3)
        if sizes[n] >= 0.004 * sizes[main] and a < right + room and c > left - room and b < high + room and d > low - room:
            left, low, right, high = min(left, a), min(low, b), max(right, c), max(high, d)
    return float(left), float(down(low)), float(right), float(down(high))


@lru_cache(maxsize=1)
def places() -> dict[str, Place]:
    """Every name with small letters. The better known place wins: Georgia is the country, Cebu the city."""
    known, all_of, land, part = {}, names(), outlines("countries"), outlines("provinces")
    code = {c["code"]: n for n, c in enumerate(all_of["countries"])}
    of_land = np.argsort(land.owners, kind="stable")
    edges = np.searchsorted(land.owners[of_land], np.arange(len(all_of["countries"]) + 1))
    boxes: dict[int, tuple] = {}
    for n in range(len(all_of["countries"])):
        mine = of_land[edges[n] : edges[n + 1]]
        if len(mine):
            boxes[n] = _box(land.boxes[mine], land.sizes[mine])
    boxes[code["USA"]] = (-125.0, 24.5, -66.9, 49.4)

    def add(name: str, place: Place) -> None:
        known.setdefault(plain(name), place)

    for n, c in enumerate(all_of["countries"]):
        if n in boxes:
            shown = "United States" if c["code"] == "USA" else c["name"].replace("People's Republic of China", "China")
            place = Place(shown, "country", *c["at"], boxes[n], (n,), (), c["code"], c["people"])
            for name in (c["name"], shown, *c["also"], *OTHER_NAMES.get(c["code"], "").split("|")):
                if name:
                    add(name, place)
    for name, codes in REGIONS.items():
        mine = [code[c] for c in codes.split() if code.get(c) in boxes]
        some = np.array([boxes[n] for n in mine])
        box = (float(some[:, 0].min()), float(some[:, 1].min()), float(some[:, 2].max()), float(some[:, 3].max()))
        add(name, Place(name, "region", (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, box, tuple(mine)))
    provinces = all_of["provinces"]
    in_ph = [n for n, p in enumerate(provinces) if p["land"] == "PHL"]
    order = np.argsort(part.owners, kind="stable")
    ends = np.searchsorted(part.owners[order], np.arange(len(provinces) + 1))

    def around(numbers: list[int]) -> tuple[float, float, float, float]:
        rings = np.concatenate([order[ends[n] : ends[n + 1]] for n in numbers])
        return _box(part.boxes[rings], part.sizes[rings])

    for name, regions in ISLANDS.items():
        mine = [n for n in in_ph if provinces[n]["region"].startswith(regions)]
        box = around(mine)
        add(name, Place(name, "region", (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, box, (), tuple(mine), "PHL"))
    towns = sorted(all_of["cities"], key=lambda c: -c[6] - 30_000_000 * c[7])
    split = next(n for n, c in enumerate(towns) if c[6] < 400_000 and not c[7])

    def town(c: list) -> None:
        far = 2.4 if c[6] > 1_000_000 else 1.6
        place = Place(c[0], "city", c[3], c[4], (c[3] - far, c[4] - far, c[3] + far, c[4] + far), (), (), c[5], c[6])
        for name in (c[0], c[1], *(a for a in c[2] if len(a) > 3)):
            if name:
                add(name, place)

    for c in towns[:split]:
        town(c)
    for name, (lon, lat, wide) in SEAS.items():
        add(name, Place(name, "point", lon, lat, (lon - wide / 2, lat - wide / 3, lon + wide / 2, lat + wide / 3)))
    for n, p in enumerate(provinces):
        if p["name"] and ends[n + 1] > ends[n]:
            box = around([n])
            place = Place(p["name"], "province", (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, box, (), (n,), p["land"])
            for name in (p["name"], *p["also"]):
                add(name, place)
    for c in towns[split:]:
        town(c)
    for more in (SEAS_TOO, REGIONS_TOO, ISLANDS_TOO, TOWNS_TOO):
        for name, real in more.items():
            if plain(real) in known:
                known[plain(name)] = known[plain(real)]
    known.pop("", None)
    return known


def find(name: str) -> Place | None:
    """A place by its name, or by its place on the map: "My town @ 10.3, 123.9" (first how far north, then how far east)."""
    if "@" in name:
        name, _, where = name.partition("@")
        numbers = re.findall(r"-?\d+(?:\.\d+)?", where)
        if len(numbers) >= 2 and abs(float(numbers[0])) <= TOP and abs(float(numbers[1])) <= 180:
            lat, lon = float(numbers[0]), float(numbers[1])
            return Place(name.strip() or "Here", "point", lon, lat, (lon - 1.6, lat - 1.6, lon + 1.6, lat + 1.6))
    key = plain(name)
    return places().get(key) or places().get(re.sub(r"^the ", "", key)) or places().get(re.sub(r" (?:city|province|island|islands)$", "", key))


def far_between(a: Place, b: Place) -> float:
    """Kilometers, over the ground."""
    p, q = math.radians(a.lat), math.radians(b.lat)
    turn = math.radians(b.lon - a.lon)
    return 6371 * math.acos(min(1.0, max(-1.0, math.sin(p) * math.sin(q) + math.cos(p) * math.cos(q) * math.cos(turn))))
