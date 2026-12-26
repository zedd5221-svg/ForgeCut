"""Things people talk about, and the emoji that shows each of them. In English and Tagalog.

The first word is the name of the thing. All words of a line mean the same, so `kape.png` is also a picture for
"coffee". Words with `~` mean something else too ("train your dog"): they only count after a small word such as "the".
"""

import re
import unicodedata
from functools import lru_cache

_THINGS = """
☕ coffee cafe espresso latte cappuccino americano barista kape kapihan coffee_shop
🍵 tea matcha tsaa green_tea
🧋 milk_tea boba bubble_tea
🥤 soda softdrink softdrinks cola coke juice smoothie shake milkshake
💧 water tubig
🥛 milk gatas
🍺 beer beers serbesa
🍷 wine alak
🍹 cocktail cocktails
🍚 rice kanin bigas sinangag
🍜 noodles noodle ramen pancit mami
🍝 pasta spaghetti
🍕 pizza
🍔 burger hamburger burgers
🍟 fries french_fries
🌭 hotdog hot_dog
🥪 sandwich
🌮 taco tacos
🍣 sushi
🍗 chicken fried_chicken manok
🍖 meat karne barbecue bbq inihaw lechon
🥩 steak beef baka
🥓 bacon
🐟 ~fish isda
🦐 shrimp hipon
🦀 crab alimango
🥚 egg eggs itlog
🍳 breakfast almusal cooking luto nagluluto magluto frying_pan kawali
🥗 salad
🥬 vegetables vegetable gulay lettuce
🥕 carrot carrots
🥔 potato potatoes patatas
🍅 tomato tomatoes kamatis
🧅 onion onions sibuyas
🧄 garlic bawang
🌶️ chili chilli sili spicy maanghang
🌽 corn mais
🍄 mushroom mushrooms
🍞 bread tinapay pandesal toast
🥐 croissant bakery panaderya
🧀 cheese keso
🧈 butter mantikilya
🧂 salt asin
🍯 honey
🍫 chocolate tsokolate
🍬 candy candies kendi
🍩 donut donuts doughnut
🍪 cookie cookies biskwit
🍰 cake keyk
🎂 birthday kaarawan birthday_cake
🍦 ice_cream sorbetes
🍿 popcorn
🍎 apple apples mansanas fruit fruits prutas
🍌 banana bananas saging
🥭 mango mangoes mangga
🍓 strawberry strawberries
🍇 grapes ubas
🍉 watermelon pakwan
🍍 pineapple pinya
🥥 coconut niyog buko
🥑 avocado abokado
🍋 lemon lemons kalamansi
🍽️ food meal meals dinner lunch restaurant pagkain tanghalian hapunan ulam karinderya
🔪 knife kutsilyo
🥄 spoon kutsara
🍲 soup sabaw sinigang adobo stew
🧊 ice yelo
🐶 dog dogs puppy puppies aso tuta
🐱 cat cats kitten kittens pusa kuting
🐦 bird birds ibon
🐔 hen rooster tandang
🐷 pig pigs baboy
🐮 cow cows
🐴 horse horses kabayo
🐐 goat goats kambing
🐰 rabbit bunny kuneho
🐹 hamster
🐭 rat rats daga
🦁 lion lions leon
🐯 tiger tigers tigre
🐻 bear_animal bears oso
🐼 panda pandas
🐵 monkey monkeys unggoy
🐘 elephant elephants elepante
🐢 turtle turtles pagong
🐍 snake snakes ahas
🐸 frog frogs palaka
🐊 crocodile buwaya
🦈 shark sharks pating
🐬 dolphin dolphins
🐳 whale whales balyena
🐙 octopus
🦋 butterfly butterflies paruparo
🐝 bee bees bubuyog
🐜 ant ants langgam
🕷️ spider spiders gagamba
🪳 cockroach ipis
🦟 mosquito mosquitoes lamok
🐾 pet pets alaga
🏖️ beach beaches dagat dalampasigan seaside
🌊 ocean waves alon karagatan
🏝️ island islands isla pulo boracay palawan siargao
🏔️ mountain mountains bundok hiking hike
🌋 volcano bulkan
🌳 tree trees puno forest gubat
🌲 woods pine_tree
🌵 cactus desert
🌱 ~plant plants halaman seedling garden gardening hardin
🌹 rose roses rosas
🌸 flower flowers bulaklak
🌻 sunflower sunflowers
🍀 lucky luck swerte
🏞️ river ilog lake lawa waterfall waterfalls talon nature kalikasan
☀️ sun sunny sunshine
🌅 sunrise sunset
🌙 moon buwan
⭐ ~star stars bituin
🌌 galaxy universe
☁️ cloud clouds ulap
🌧️ rain rainy ulan umuulan
⛈️ storm thunder kulog
⚡ lightning electricity kuryente kidlat
🌀 typhoon hurricane bagyo
🌈 rainbow bahaghari
❄️ snow winter niyebe
🔥 fire flames apoy
🌍 world earth mundo globe
🚗 car cars kotse sasakyan
🚕 taxi grab_car
🚌 bus buses
🚙 jeep jeepney jeepneys dyip
🚚 truck trucks
🏍️ motorcycle motorbike motor motorsiklo
🛵 scooter scooters
🛺 tricycle traysikel
🚲 bike bicycle bikes bisikleta cycling
🚆 ~train trains tren mrt lrt
✈️ airplane plane flight flights eroplano
🛫 airport
🚁 helicopter
🚢 ship ships barko cruise
⛵ boat boats bangka sailing
🚀 rocket rockets
⛽ gasoline gas_station gasolina
🚦 traffic_light traffic trapik
🛣️ road highway kalsada daan
🗺️ map maps mapa
🧳 luggage suitcase maleta travel traveling biyahe trip vacation bakasyon
🎒 backpack bag bags
🛂 passport visa
🏨 hotel hotels resort
⛺ camping tent
🏠 house home bahay
🏢 office opisina building gusali
🏫 school paaralan eskwela eskwelahan
🏥 hospital ospital clinic
🏪 store tindahan convenience_store
🛒 supermarket grocery groceries palengke market
🛍️ shopping mall
⛪ church simbahan
🏦 ~bank bangko
🏗️ construction
🌆 city lungsod manila skyline
🏰 castle
🛏️ bed kama bedroom kwarto
🛋️ sofa couch living_room sala
🚿 shower ligo maligo
🛁 bathtub bath
🚽 toilet bathroom banyo
🚪 door pinto
🪟 window bintana
🪑 chair upuan
💡 light_bulb bulb idea ideas ideya
🕯️ candle candles kandila
🧹 broom walis cleaning linis maglinis
🧺 laundry labada
🧼 soap sabon
🧴 sunscreen lotion shampoo sunblock skincare
🪥 toothbrush sipilyo
🪞 mirror salamin
🧸 teddy_bear toy toys laruan
🎁 gift gifts regalo ~present presents
🎈 balloon balloons lobo
🎉 party celebration celebrate handaan
🎄 christmas pasko christmas_tree
🎅 santa santa_claus
🎃 halloween pumpkin
👻 ghost ghosts multo
📱 phone phones cellphone smartphone iphone android selpon telepono cell_phone
💻 laptop laptops computer computers kompyuter macbook
🖥️ monitor desktop screen_time
⌨️ keyboard
🖱️ computer_mouse
🖨️ printer
📷 camera cameras kamera ~photo photos photography picture pictures litrato larawan
🎥 video_camera filming film movie movies pelikula sine
🎬 video videos editing vlog vlogs vlogging bidyo
📺 television tv telebisyon
🎧 headphones headset earphones earbuds
🎤 microphone mic singing kanta kumanta karaoke
🔊 speaker speakers
🎮 video_game game_console gaming gamer playstation xbox laro
🔋 battery batteries baterya
🔌 charger plug
📶 wifi internet signal
🌐 website websites web
🤖 robot robots ai chatgpt claude artificial_intelligence
🛰️ satellite
⏰ alarm_clock alarm clock orasan
⌚ smartwatch wristwatch relo
📅 calendar kalendaryo schedule deadline
📧 email emails
💬 message messages chat mensahe
📞 phone_call ~call
🔔 notification notifications bell
🔍 google search_bar
▶️ youtube
🎵 tiktok music song songs musika
📸 instagram selfie
👍 facebook thumbs_up
🎸 guitar gitara
🎹 piano
🥁 drums drum
🎻 violin
🎨 painting paint art artist canva drawing guhit
📚 books library aklatan studying mag-aral
📖 ~book libro aklat novel story_book
📰 newspaper news balita
📝 notes notebook list listahan
✏️ pencil lapis
🖊️ pen ballpen
📎 paper_clip
✂️ scissors gunting
📏 ruler
📦 package box boxes delivery parcel kahon
✉️ ~letter letters liham
🔑 ~key keys susi
🔒 password passwords padlock security kandado
🔨 hammer martilyo
🔧 wrench repair tools
🪛 screwdriver
🧰 toolbox
🪜 ladder hagdan
🧪 experiment chemistry laboratory
🔬 microscope science
🔭 telescope
🧠 brain utak mind isip
❤️ heart puso
💪 muscle muscles strength
🦷 tooth teeth ngipin dentist
👀 eyes mata
👂 ear ears tenga
👃 nose ilong
👋 wave_hand
👣 footprints
💀 skull
🩸 blood dugo
💊 medicine pill pills gamot vitamins
💉 vaccine injection bakuna
🩹 bandage wound sugat
🤒 fever sick lagnat sakit
😴 sleep sleeping sleepy tulog matulog antok
😂 laughing funny tawa nakakatawa
😭 crying iyak umiyak
😡 angry galit
😱 scary scared nakakatakot takot
😍 in_love
🤔 question questions tanong
👶 baby babies sanggol
👦 boy
👧 girl
👨‍👩‍👧 family pamilya
👫 friends friend kaibigan
👵 grandmother grandma lola
👴 grandfather grandpa lolo
👩‍🏫 teacher teachers guro
👨‍⚕️ doctor doctors doktor nurse
👮 police pulis
👨‍🍳 chef
👨‍🌾 farmer farmers magsasaka
👷 worker workers engineer
👑 king queen crown hari reyna korona
💃 dancing dancer sayaw sumayaw
💍 wedding kasal engagement
👗 dress clothes damit outfit fashion
👕 shirt tshirt t-shirt
👖 jeans pants pantalon
🧥 jacket coat
👟 shoes sneakers sapatos rubber_shoes
🩴 slippers tsinelas sandals flip_flops
🧢 cap sombrero
👒 hat hats
🕶️ sunglasses shades
👓 eyeglasses glasses
☂️ umbrella payong
👜 handbag purse
👛 wallet pitaka
💄 makeup lipstick
💎 diamond diamonds jewelry alahas
💇 haircut barber gupit
💅 nails manicure
💰 money pera cash savings ipon sweldo salary kwarta
💵 dollar dollars
🪙 coin coins barya crypto bitcoin
💳 credit_card card_payment
📈 sales profit growth kita investment stocks stock_market
📉 losses lugi
💼 business negosyo job work_bag trabaho
🧾 receipt bill bills resibo utang
🏷️ price discount presyo
🏆 trophy award champion winner panalo
🥇 gold_medal medal
🎯 goal goals target layunin
⚽ soccer football
🏀 basketball
🏐 volleyball
🎾 tennis
🏸 badminton
🥊 boxing boksing
⛳ golf
🎳 bowling
🏊 swimming swim langoy lumangoy pool
🏄 surfing surf
🏃 running jogging marathon takbo tumakbo
🏋️ gym workout exercise ehersisyo weights
🧘 yoga meditation
♟️ chess
🎲 dice board_game
🧩 puzzle puzzles
🪁 kite saranggola
🎡 ferris_wheel amusement_park
🎢 roller_coaster
🎪 circus
🎫 ticket tickets
🎓 graduation graduate college university kolehiyo diploma
🗳️ election vote eleksyon
⚖️ lawyer law batas abogado
💣 bomb
🚨 emergency alert
♻️ recycling recycle
🗑️ trash garbage basura
⚠️ warning danger delikado
🎶 melody
🕌 mosque
🧭 compass
⚓ anchor
🏕️ campsite campfire
🎣 fishing pangingisda
🌾 farm bukid palay
🥢 chopsticks
🍼 baby_bottle
🧃 juice_box
"""
BEFORE = {"a", "an", "the", "my", "your", "his", "her", "our", "their", "this", "that", "these", "those", "some", "every", "each", "one", "two", "of", "with", "by", "new", "first",
          "ang", "mga", "ng", "sa", "yung", "isang", "aking", "iyong", "ating"}  # fmt: skip


@lru_cache(maxsize=1)
def _known() -> tuple[dict[str, tuple[str, str]], frozenset[str]]:
    """Every word (or words), with the name and the emoji of its thing. And the words that also mean something else."""
    words, unsure = {}, set()
    for line in _THINGS.strip().splitlines():
        icon, *names = line.split()
        for name in names:
            text = name.lstrip("~").replace("_", " ").replace("-", "")
            words.setdefault(text, (names[0].lstrip("~").replace("_", " "), icon))
            if name.startswith("~"):
                unsure.add(text)
    return words, frozenset(unsure)


def forms(word: str) -> list[str]:
    """The word, and what it can be without an ending: "candles", "asong"."""
    done = [word]
    if word.endswith("'s"):
        done.append(word[:-2])
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        done.append(word[:-1])
    if len(word) > 4 and word.endswith("es"):
        done.append(word[:-2])
    if len(word) > 4 and word.endswith("ies"):
        done.append(word[:-3] + "y")
    if len(word) > 4 and word.endswith("ng"):
        done += [word[:-2], word[:-1]]
    return done


def find_thing(word: str, before: str = "", sure: bool = False) -> tuple[str, str] | None:
    """The name of the thing and its emoji. `word` is in small letters, and can be two words. `sure`: it is meant as a thing."""
    words, unsure = _known()
    for form in forms(word):
        if form in words:
            return words[form] if sure or form not in unsure or before in BEFORE else None
    return None


NO_NAMES = {
    "img", "image", "images", "pic", "pics", "vid", "clip", "clips", "screenshot", "screen", "shot", "final", "copy", "new", "old", "edit", "edited", "download",
    "downloads", "whatsapp", "messenger", "viber", "dsc", "dcim", "mov", "png", "jpg", "jpeg", "webp", "mp", "hd", "uhd", "the", "and", "for", "with", "from", "stock", "free",
    "background", "transparent", "sticker", "overlay", "untitled", "recording", "vertical", "horizontal", "small", "large", "big",
}  # fmt: skip


EMPTY = {"photo", "photos", "picture", "pictures", "camera", "larawan", "litrato"}  # every picture could be called like this
EMPTY_CLIP = EMPTY | {"video", "videos", "vlog", "vlogs", "vlogging", "movie", "movies", "film", "bidyo", "editing", "capcut", "tiktok", "youtube", "instagram", "facebook", "reel", "reels", "shorts", "part"}


def names_in(file_stem: str, clip: bool = False) -> frozenset[str]:
    """What a file is a picture or a `clip` of, from its name: "Bruno_at-the beach2" is for "bruno" and "beach"."""
    empty = NO_NAMES | (EMPTY_CLIP if clip else EMPTY)
    text = unicodedata.normalize("NFC", re.sub(r"([a-z])([A-Z])", r"\1 \2", file_stem)).lower()
    words = re.findall(r"[^\W\d_]+", text)
    found = {w for w in words if len(w) > 2 and w not in empty}
    for text in (*words, *(" ".join(pair) for pair in zip(words, words[1:]))):
        if text not in empty and (thing := find_thing(text, sure=True)):
            found.add(thing[0])
    return frozenset(found)
