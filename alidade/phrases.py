from __future__ import annotations

import itertools
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import recipes
from .actions import Action, family, available_engines
from .config import Config
from .recipes import step
from .kinds import ALIAS, Format, format_of


@dataclass(frozen=True)
class Intent:
    kind: str
    value: object = None
    place_name: int = 0


@dataclass(frozen=True)
class Reading:
    steps: list[dict]
    is_extra: list[str]


_NAMES = {
    "word": "docx", "excel": "xlsx", "powerpoint": "pptx", "power point": "pptx", "texto plano": "txt", "pagina web": "html",
    "markdown": "md", "jpeg": "jpg", "vector": "svg", "vectorial": "svg", "icono": "ico", "iphone": "", "autocad": "dwg",
    "base de datos": "sqlite", "libro electronico": "epub", "ebook": "epub", "subtitles": "srt", "google earth": "kml", "tif": "tiff",
    "plain text": "txt", "text": "txt", "web page": "html", "database": "sqlite", "e-book": "epub", "subtitles": "srt", "icon": "ico",
}
_VERBS: tuple[tuple[str, str], ...] = (
    ("searchable", r"(?:make it )?searchable(?: pdf)?"
     r"|(?:que se pueda )?busca(?:ble|r)(?: (?:en|dentro))?"),
    ("img-scan", r"(?:clean |like a |as a )?scan(?:ned|ner)?(?! (?:the )?qr)|(?:no|without|remove)(?: the)? shadows?"
     r"|(?:como )?(?:un )?esc[ao]ne\w*|(?:sin|quit\w+) (?:las? )?sombras?"),
    ("clean", r"(?:no|without|remove|strip|delete|clear|clean)(?: the| all)? (?:traces?|metadata|exif|gps|location|hidden data)"
     r"|(?:sin|quit\w+|borr\w+|elimin\w+) (?:el |la |los |las )?(?:rastro|metadatos?|datos ocultos|exif|gps|ubicacion)"),
    ("img-gray", r"(?:in |to )?(?:gr[ae]y ?scale|gr[ae]y|black (?:and|&) white)"
     r"|(?:en |a )?(?:escala de )?gris(?:es)?|(?:en |a )?blanco y negro"),
    ("ocr", r"(?:read|extract|get|recogni[sz]e) (?:the |its )?text"
     r"|(?:leer?|sac\w+|extra\w+|reconoc\w+) (?:el |su )?texto|ocr"),
    ("background", r"(?:no|without|remove|delete|erase)(?: the)? background|(?:with )?(?:a )?transparent background"
     r"|(?:sin|quit\w+|borr\w+|elimin\w+) (?:el )?fondo|(?:con )?fondo transparente"),
    ("upscale", r"(?:upscale|enlarge|bigger|larger)(?: it| them)?(?: (?:x ?[24]|[24] ?x|[24] times|twice))?|(?:improve|enhance)(?: the)? (?:quality|resolution|sharpness)|sharper"
     r"|(?:ampli\w+|agrand\w+|(?:mas )?grande)(?: (?:x ?[24]|[24] ?x|[24] veces|al doble))?|mejor\w+ (?:la )?(?:calidad|resolucion|nitidez)"),
    ("transcribe", r"(?:speech|voice|audio) to text"
     r"|transcri\w+|(?:pas\w+ )?(?:de )?(?:audio|voz) a texto"),
    ("img-favicon", r"favicon"), ("img-sticker", r"sticker|pegatina"), ("img-collage", r"mosaic"
     r"|collage|mosaico"),
    ("img-gif", r"animated gif"
     r"|gif animado"), ("img-lithophane", r"lithophane"
     r"|litofania"), ("img-relief", r"(?:3d )?relief"
     r"|relieve(?: 3d)?"),
    ("img-palette", r"(?:color )?palette|colors"
     r"|paleta(?: de colores)?|colores"), ("img-ascii", r"ascii"), ("img-contactsheet", r"contact sheet"
     r"|hoja de (?:fotos|contactos)"),
    ("img-qr", r"(?:read|scan)(?: the)? qr(?: code)?"
     r"|leer (?:el )?qr"), ("txt-qr", r"qr code"
     r"|(?:codigo )?qr"),
    ("merge", r"(?:merge|join|combine)(?: (?:it|them|all|everything))*(?: (?:in|into|as) (?:one|a single)(?: file)?)?|(?:in |into |as )?(?:one|a single)(?= pdf)"
     r"|(?:un[ei]\w*|junt\w+|combin\w+|fusion\w+)(?: todo\w*)?(?: en (?:uno|un solo (?:archivo)?))?|(?:en )?un solo(?= pdf)"),
    ("pdf-split", r"(?:split|separate)(?: (?:it|by|into|in|the|pages?))*|one (?:pdf )?per page"
     r"|(?:divid\w+|separ\w+)(?: (?:las |por |en )?paginas)?|una? (?:pdf )?por pagina"),
    ("pdf-images", r"(?:extract|get|pull out)(?: the| its| all)? (?:photos|images|pictures)"
     r"|(?:sac\w+|extra\w+) (?:las |sus )?(?:fotos|imagenes)"), ("pdf-dark", r"dark(?: mode| background)?|black background"
     r"|(?:modo |fondo )?(?:oscuro|negro)"),
    ("pdf-flat", r"(?:as |into )(?:pictures|photos|images) only|(?:can't|cannot|can ?not|not|no)(?: be)? (?:copy|copied|copyable|editable|edited)(?: text)?|rasteri[sz]\w*"
     r"|(?:que )?no se pueda (?:copiar|editar)|(?:sin|no) (?:copiar|editar)|rasteriz\w+"),
    ("pdf-long", r"long image"
     r"|imagen larga"),
    ("vid-mute", r"(?:no|without|remove)(?: the)? (?:sound|audio)|mute\w*"
     r"|(?:sin|quit\w+) (?:el )?(?:sonido|audio|volumen)|mud[oa]|silenci(?:ar|a|ado)"),
    ("vid-stabilize", r"stabili[sz]\w*|(?:no|without) shak\w+"
     r"|estabiliz\w+|sin (?:temblor|vibracion)(?:es)?"), ("vid-vertical", r"for (?:tiktok|reels|shorts|stories)"
     r"|vertical|para (?:tiktok|reels|shorts|stories)|9:16"),
    ("vid-boomerang", r"boomerang"), ("vid-contactsheet", r"frames"
     r"|fotogramas"), ("vid-script", r"slides|notes"
     r"|(?:diapositivas|apuntes)"),
    ("aud-silences", r"(?:no|without|remove|cut)(?: the)? (?:silences?|pauses?)"
     r"|(?:sin|quit\w+|cort\w+) (?:los |las )?(?:silencios|pausas)"),
    ("aud-normalize", r"(?:raise|level|boost)(?: the)? volume"
     r"|normaliz\w+|(?:sub\w+|igual\w+|nivel\w+) (?:el )?volumen"), ("aud-ringtone", r"(?:iphone )?ringtone"
     r"|tono(?: de llamada| de iphone)?"),
    ("aud-nightcore", r"nightcore"), ("aud-slowed", r"slowed"), ("aud-audiogram", r"audiogram|waveform"
     r"|audiograma|onda"), ("aud-spectrum", r"spectrogram"
     r"|espectrograma"),
    ("txt-voice", r"audiobook|read (?:it )?(?:aloud|out loud)"
     r"|audiolibro|(?:leer?|leel\w+) en voz alta"), ("pln-measure", r"measur\w+|quantit\w+|met(?:er|re)s"
     r"|med(?:ir|iciones?|idas)|cubica\w+|metros"),
    ("zip7", r"(?:in |to |as )7z"
     r"|(?:en )?7z"), ("zip", r"compress\w*(?: it| them)? (?:in|into|to|as) (?:a )?zip|(?:in |into |to |as )(?:a )?zip"
     r"|(?:en )?(?:un )?zip|comprim\w+ en (?:un )?zip|empaquet\w+"),
    ("light", r"(?:make it )?(?:smaller|lighter)(?! than)|compress\w*|shrink\w*|reduce(?: the)? (?:file )?(?:size|weight)|optimi[sz]\w*"
     r"|(?:mas )?(?:liger[oa]|pequen[oa]|livian[oa])s?|(?:que )?(?:pese|ocupe)n? (?:poco|menos)(?! de)|comprim\w+|optimiz\w+|reduc\w+(?: el)? (?:peso|tamano)"),
)
_BEGINNINGS = (
    "searchable", "clean scan", "without shadows", "no traces", "without metadata", "remove the location", "in grayscale", "black and white", "read the text",
    "no background", "without background", "remove the background", "transparent background", "upscale it twice", "bigger", "larger", "sharper",
    "improve the quality", "transcribe", "speech to text", "favicon", "sticker", "collage", "animated gif", "lithophane", "relief", "palette", "ascii",
    "contact sheet", "read the qr code", "merge them into one", "join them", "combine them", "split by pages", "one per page", "extract the images",
    "dark mode", "as pictures only", "long image", "no sound", "without sound", "mute", "stabilize", "for tiktok", "vertical", "boomerang", "slides",
    "no silences", "remove the silences", "raise the volume", "ringtone", "nightcore", "slowed", "audiogram", "spectrogram", "audiobook", "measure",
    "compress it", "smaller", "lighter", "shrink", "optimize", "for discord", "for whatsapp", "for email", "slow motion", "slower", "faster", "twice as fast",
    "rotate to the right", "quality 80", "in 4k",
    "que se pueda buscar", "sin sombras", "sin rastro", "sin metadatos", "en blanco y negro", "sacar el texto", "sin fondo", "quita el fondo", "mas grande",
    "mejorar la calidad", "transcribir", "unir en uno", "juntar todo", "dividir por paginas", "sin sonido", "sin silencios", "camara lenta", "mas rapido",
    "comprimir", "mas ligero", "para whatsapp", "para correo", "calidad 80",
)
_UNITS = ("kb", "mb", "megas", "gb", "gigas", "kbps", "px", "pixels", "pixeles", "degrees", "grados", "%")
_EMPTY_ONES = set(
    "the an and of to in into with for on it its them this that these those make makes turn change convert converted put set save keep "
    "give get want i my please then first also every everything file files photo photos image images picture pictures document documents "
    "drawing drawings format quality size width height side wide tall maximum at by from as be is under only just so can you resize "
    "lower less than more not up "
    "a al y e o de del el la los las lo le un una unos unas en con para por que pon ponlo ponla ponlos pasa pasar pasalo pasala "
    "convierte convertir conviertelo conviertela haz hacer hazlo dejalo dejala deja luego despues primero ademas tambien quiero me "
    "se todo todos todas esto este esta estos estas archivo archivos foto fotos imagen imagenes video videos audio audios documento "
    "formato calidad maximo como mas menos tamano ancho lado sea sean guarda guardar mi mis su sus tipo version reduce reducir baja "
    "bajar cambia cambiar pesar pese pesen ocupe solo tenga plano planos".split()
)


def _plan(text: str) -> str:
    without = "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", without).strip()


def _number(text: str) -> float:
    return float(text.replace(",", "."))


def _parse_phrase(text: str) -> tuple[list[Intent], str]:
    remainder = f" {_plan(text)} "
    located: list[Intent] = []

    def consume(pattern: str, create) -> None:
        nonlocal remainder

        def take_away(m: re.Match) -> str:
            new_one = create(m)
            if new_one is None:
                return m[0]
            located.append(new_one)
            return " " * len(m[0])

        remainder = re.sub(pattern, take_away, remainder)

    consume(r"(?<![\w.,])(?:que )?(?:pes\w+ |ocup\w+ )?(?:(?:menos|maximo|max|hasta|como mucho|under|below|(?:less|smaller) than|at most|up to|maximum)(?: de| of)? )?(\d+(?:[.,]\d+)?) ?(kb|k|mb|megas?|gb|gigas?)(?!\w)",
          lambda m: Intent("weight", round(_number(m[1]) * {"k": 1e3, "m": 1e6, "g": 1e9}[m[2][0]]), m.start()))
    consume(r"(?<!\w)(?:para|por|en|for|to|on|by|via) (discord|whatsapp|correo|email|gmail)(?!\w)",
          lambda m: Intent("weight", {"discord": 20, "whatsapp": 16}.get(m[1], 25) * 1_000_000, m.start()))
    consume(r"(?<!\w)(?:a |de )?calidad (?:de |al )?(\d{1,3}) ?%?|(?<!\w)(\d{1,3}) ?% de calidad"
          r"|(?<!\w)(?:at )?quality (?:of |at |to )?(\d{1,3}) ?%?|(?<!\w)(?:at )?(\d{1,3}) ?%? quality(?!\w)",
          lambda m: Intent("quality", max(10, min(100, int(next(filter(None, m.groups()))))), m.start()))
    consume(r"(?<![\w.,])(\d{2,3}) ?kbps(?!\w)", lambda m: Intent("kbps", max(16, min(320, int(m[1]))), m.start()))
    consume(r"(?<![\w.,])(?:a |en |in |to |at )?4k(?!\w)", lambda m: Intent("side", 2160, m.start()))
    consume(r"(?<![\w.,])(?:a |en |de |to |at |in )?(\d{3,5}) ?(?:px|pixels|pixeles|p)?(?: de (?:ancho|alto|lado)| wide| tall| high)?(?!\w|[.,:]\d| ?(?:grados|degrees|°))",
          lambda m: Intent("side", int(m[1]), m.start()) if 100 <= int(m[1]) <= 20000 else None)
    upscale = next(p for i, p in _VERBS if i == "upscale")
    consume(rf"(?<!\w)(?:{upscale})(?!\w)", lambda m: Intent("upscale", 4 if "4" in m[0] else 2, m.start()))
    consume(r"(?<!\w)(?:(?:velocidad|a|acelera\w*|al?|at|speed(?: up)?(?: to)?) )?(?:x ?(\d(?:[.,]\d+)?)|(\d(?:[.,]\d+)?) ?x)(?!\w)",
          lambda m: Intent("velocity", _number(m[1] or m[2]), m.start()))
    consume(r"(?<!\w)(?:al |el )?doble(?: de (?:velocidad|rapido))?(?!\w)|(?<!\w)(?:mas rapido|aceler\w+)(?!\w)"
          r"|(?<!\w)(?:(?:at )?double (?:the )?speed|twice as fast|faster|speed (?:it )?up)(?!\w)", lambda m: Intent("velocity", 2.0, m.start()))
    consume(r"(?<!\w)(?:a )?camara lenta(?!\w)|(?<!\w)mas lento(?!\w)|(?<!\w)(?:(?:in )?slow motion|slower|slow (?:it )?down)(?!\w)", lambda m: Intent("velocity", 0.5, m.start()))
    consume(r"(?<!\w)(?:gir|rotat)\w+(?: it| them)?(?: (?:a la |to the )?(izquierda|derecha|left|right)| (?:by )?(\d+)(?: ?grados| ?degrees|°)?)?(?!\w)",
          lambda m: Intent("rotate", 270 if m[1] in ("izquierda", "left") else int(m[2]) % 360 if m[2] else 90, m.start()))
    for identifier, pattern in _VERBS:
        consume(rf"(?<!\w)(?:{pattern})(?!\w)", lambda m, i=identifier: Intent(i, None, m.start()))
    names = {f.value: f.value for f in Format} | {a: Format(f).value for a, f in ALIAS.items()} | _NAMES
    names.pop("raw", None)
    which_ones = "|".join(sorted((re.escape(n) for n in names if len(n) > 1), key=len, reverse=True))
    consume(rf"(?<!\w)(?:(?:en|a|como|in|to|into|as) (?:un |una |a |an )?)?\.?({which_ones})(?!\w)",
          lambda m: Intent("fmt", names[m[1]], m.start()) if names[m[1]] else None)
    return located, remainder


def _left_over(remainder: str) -> list[str]:
    return [p for p in re.findall(r"[^\W_]+", remainder) if p not in _EMPTY_ONES and not re.match(r"(?:met|pon|haz|dej|pas|guard|conv[ie]+rt)\w*$", p)]


@lru_cache(1)
def _openings() -> tuple[str, ...]:
    names = {f.value for f in Format} | set(ALIAS) | set(_NAMES)
    joined = (f"{link} {n}" for n in names for link in ("as", "as a", "as an", "to", "in", "into", "en", "a", "como"))
    return (*_BEGINNINGS, *names, *joined, *_EMPTY_ONES)


def _may_go_on(end: str) -> bool:
    if number := re.fullmatch(r"\d+(?:[.,]\d*)? ?([a-z%]*)", end):
        return any(unit.startswith(number[1]) and unit != number[1] for unit in _UNITS)
    return end in _EMPTY_ONES or any(opening.startswith(end) and opening != end for opening in _openings())


def understood_so_far(text: str) -> str | None:
    words = _plan(text).split()
    for cut in range(len(words) - 1, max(-1, len(words) - 6), -1):
        before = " ".join(words[:cut])
        if _may_go_on(" ".join(words[cut:])) and not _left_over(_parse_phrase(before)[1]):
            return before
    return None


def _step(i: Intent, paths: list[Path], settings: dict[str, object]) -> dict | None:
    what = family(paths[0])
    v = i.value
    if i.kind == "weight":
        readable = f"{v / 1e6:g} MB" if v >= 1e6 else f"{v / 1e3:g} KB"
        return {"image": step("img-size", readable, max_bytes=v), "video": step("vid-size", readable, megabytes=v / 1e6),
                "pdf": step("pdf-compress", readable, max_bytes=v)}.get(what)
    if i.kind == "light":
        return {"image": step("webp", "Light", quality=72), "video": step("vid-height", "720p", elevation=720),
                "pdf": step("pdf-compress", "Medium", dpi=130, quality=65)}.get(what, step("zip"))
    if i.kind == "side":
        return {"image": step("img-side", f"{v} px", max_side=v), "video": step("vid-height", f"{v}p", elevation=v)}.get(what)
    if i.kind == "velocity":
        if what not in ("video", "audio") or not 0.25 <= v <= 4:
            return None
        return step("vid-speed" if what == "video" else "aud-speed", f"×{v:g}", factor=v)
    if i.kind == "rotate":
        return step("pdf-rotate", f"{v}°", degrees=v) if what == "pdf" and v in (90, 180, 270) else None
    if i.kind == "merge":
        return {"image": step("img-pdf"), "pdf": step("pdf-merge"), "audio": step("aud-merge")}.get(what)
    if i.kind == "ocr":
        return {"image": step("img-ocr"), "pdf": step("pdf-ocr")}.get(what)
    if i.kind == "searchable":
        return step("pdf-searchable") if what == "pdf" else step("img-scan") if what == "image" else None
    if i.kind == "img-scan":
        return step("img-scan") if what == "image" else step("pdf-searchable") if what == "pdf" else None
    if i.kind == "clean":
        return {"image": step("img-clean"), "pdf": step("pdf-clean")}.get(what)
    if i.kind == "background":
        return step("img-background") if what == "image" else None
    if i.kind == "upscale":
        return step("img-upscale", f"×{v}", factor=v) if what == "image" else None
    if i.kind == "transcribe":
        return {"audio": step("aud-transcribe"), "video": step("vid-transcribe")}.get(what)
    if i.kind == "zip7":
        return step("zip", "7Z", "7z")
    if i.kind == "fmt":
        target = Format(v)
        if target == Format.PDF and what == "image":
            return step("img-pdf")
        if target == Format.SRT and what in ("video", "audio"):
            return step("vid-transcribe" if what == "video" else "aud-transcribe", "Subtitles", "srt")
        options, label = {}, ""
        if "quality" in settings and what == "image":
            options, label = {"quality": settings["quality"]}, f"quality {settings['quality']}"
        elif "kbps" in settings:
            options, label = {"kbps": settings["kbps"]}, f"{settings['kbps']} kbps"
        return step(target.value, label, **options)
    return step(i.kind)


def _span(i: Intent) -> int:
    return {"zip": 3, "zip7": 3, "weight": 2, "light": 1}.get(i.kind, 0)


def read(text: str, paths: list[Path], config: Config, available_ones: set[str] | None = None) -> Reading | None:
    intents, remainder = _parse_phrase(text)
    settings = {i.kind: i.value for i in intents if i.kind in ("quality", "kbps")}
    unique_ones: dict[tuple, Intent] = {}
    for i in sorted((i for i in intents if i.kind not in settings), key=lambda i: (_span(i), i.place_name)):
        unique_ones.setdefault((i.kind, i.value), i)
    listing = list(unique_ones.values())
    if any(i.kind == "merge" for i in listing) and any(i.value == "pdf" for i in listing):
        listing = [i for i in listing if i.value != "pdf"]
    if any(i.kind == "weight" for i in listing):
        listing = [i for i in listing if i.kind != "light"]
    if settings and not any(i.kind == "fmt" for i in listing):
        own = format_of(paths[0])
        if own is not None:
            listing.insert(0, Intent("fmt", own.value))
    if not listing or len(listing) > 6:
        return None
    available_ones = available_engines(config) if available_ones is None else available_ones
    is_extra = _left_over(remainder)
    samples = recipes._one_of_each(paths)
    for order in itertools.permutations(listing):
        steps, is_ok = [], True
        for i in order:
            current_ones = samples if not steps else _after_that(steps, samples, config, available_ones)
            new_item = _step(i, current_ones, settings) if current_ones else None
            if new_item is None or recipes.preview_it([*steps, new_item], samples, config, available_ones) is None:
                is_ok = False
                break
            steps.append(new_item)
        if is_ok:
            return Reading(steps, is_extra)
    return None


def _after_that(steps: list[dict], paths: list[Path], config: Config, available_ones: set[str]) -> list[Path]:
    return recipes.simulate(steps, paths, config, available_ones)[1]


def as_action(text: str, paths: list[Path], config: Config, available_ones: set[str] | None = None) -> Action | None:
    available_ones = available_engines(config) if available_ones is None else available_ones
    reading = read(text, paths, config, available_ones)
    if reading is None or reading.is_extra:
        return None
    recipe = {"id": "phrase", "name": "Do this", "steps": reading.steps}
    return recipes.as_action(recipe, paths, config, available_ones)


def unfinished(text: str, paths: list[Path], config: Config, available_ones: set[str] | None = None) -> Action | None:
    if (before := understood_so_far(text)) is None:
        return None
    action = as_action(before, paths, config, available_ones) if before else None
    return Action("typing", "Keep typing", f"{action.detail} → …" if action else "", "recipe", "", icon="\ue765")
