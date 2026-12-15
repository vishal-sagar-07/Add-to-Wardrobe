"""Decide whether a garment is a top ("upper"), a bottom ("lower") or a full outfit ("overall").

Three witnesses, cheapest first:

1. the title      "Denim Shirt Dress" -> overall
2. the store link "/kurta-sets/..."   -> overall
3. the photo      (asked only when the words are missing, vague or disagree)

Each gives a category with a strength from 0 to 1. The user's own choice never
passes through here, so it can't be overruled.
"""
import re
from dataclasses import asdict, dataclass
from typing import Callable, Literal
from urllib.parse import unquote, urlsplit

Category = Literal["upper", "lower", "overall"]

# Nouns that name a garment. The LAST one in a title wins: "midi skirt" is a skirt.
NOUNS = {
    "overall": (
        r"dress|dresses|gowns?|jump ?suits?|play ?suits?|rompers?|dungarees?|overalls|sarees?|saris?|lehengas?|"
        r"anarkalis?|kurtas?|kurtis?|kaftans?|sherwanis?|abayas?|burqas?|track ?suits?|swim ?suits?|co ?ords?|"
        r"night ?dress(?:es)?|night ?gowns?|night(?:y|ies)|night ?suits?|sundress(?:es)?|pinafores?|bodycons?|jumpers? dress|onesies?|"
        r"pant ?suits?|skirt suits?"
    ),
    "lower": (
        r"jeans?|pants?|trousers?|skirts?|shorts|palazzos?|leggings?|jeggings?|joggers?|chinos?|culottes?|"
        r"shararas?|ghararas?|salwars?|churidars?|patialas?|dhotis?|lungis?|track ?pants?|sweat ?pants?|tights|"
        r"capris?|bermudas?|skorts?|pyjamas?|pajamas?|bottoms?|bottom ?wear|slacks"
    ),
    "upper": (
        r"shirts?|t ?shirts?|tees?|tops?|blouses?|sweaters?|sweat ?shirts?|hoodies?|jackets?|blazers?|coats?|"
        r"cardigans?|pullovers?|jumpers?|tunics?|camisoles?|camis?|vests?|waistcoats?|polos?|bodysuits?|corsets?|"
        r"shrugs?|shackets?|bralettes?|bras?|overshirts?|henleys?|top ?wear|kimonos?|ponchos?"
    ),
}
PATTERN = re.compile("|".join(rf"(?P<{cat}>\b(?:{words})\b)" for cat, words in NOUNS.items()))

# Words that only hint at a type. Used when no real garment noun is present.
VAGUE = (("lower", r"\b(?:short|cargos?|denims?)\b"), ("overall", r"\b(?:maxi|midi|suits?|sets?|ethnic wear|outfits?)\b"))

# Garment words that describe something else.
NOISE = re.compile(
    r"\b(?:short|long|half|full|cap|puff(?:ed)?|bell|flutter|three quarter|3 4(?:th)?|quarter) sleeved?s?\b|"
    r"\bshort (?:length|fit)\b|\b(?:sets?|packs?|combos?) of \d+\b|\b\d+ (?:pack|pcs?|pieces?)\b|\btop ?stitch\w*|"
    r"\b(?:coat|shirt|polo|blazer|jacket) (?:collar|neck|style|sleeves?)\b|\b(?:crew|polo) neck\b|\bover ?all print\w*|"
    r"\b(?:inner|attached|built in|under|safety) shorts?\b|\b(?:blouse|dress) (?:piece|material)\b|\bjeans? style\b|"
    r"\bskirt(?:ed)? (?:hem|style)\b|\btop (?:rated|quality|seller|brand)\b|\bbottom (?:hem|length)\b"
)

# Two nouns that together name one garment.
COMPOUNDS = (
    ("overall", r"\b(?:t ?shirt|shirt|sweater|sweat ?shirt|hoodie|jumper|blazer|polo|skirt|slip|tank|top|jacket|coat|"
                r"wrap|cami|corset|pinafore|tunic|kurta|shorts?) dress(?:es)?\b"),
    ("overall", r"\b(?:jump|play|night|track|boiler|pant|skirt|swim) ?suits?\b"),
    ("upper", r"\bdress shirts?\b|\b(?:saree|sari|lehenga) blouses?\b|\b(?:night|pyjama|pajama|suit|kurta) (?:shirt|top|jacket)s?\b|"
              r"\bshort (?:kurta|kurti)s?\b|\b(?:bikini|co ?ord|tankini) tops?\b|\bdungaree shirts?\b"),
    ("lower", r"\bdress (?:pant|trouser)s?\b|\b(?:suit|night|kurta|track|co ?ord) (?:pant|trouser|bottom|short)s?\b|\bshirt shorts\b"),
)

_TOPS = r"(?:kurtas?|kurtis?|suits?|anarkalis?|tops?|t ?shirts?|shirts?|tunics?|blouses?|cholis?|hoodies?|sweat ?shirts?|" \
        r"sweaters?|cardigans?|jackets?|blazers?|bralettes?|corsets?|vests?|waistcoats?|camis?|crop)"
_BOTTOMS = r"(?:pants?|trousers?|palazzos?|shararas?|ghararas?|skirts?|churidars?|salwars?|pyjamas?|pajamas?|" \
           r"leggings?|shorts|jeans|joggers?|dhotis?|culottes?|lehengas?|bottoms?)"
SETS = re.compile(
    rf"\bco ?ords?\b|\bcoord(?:inate)?s?\b|\btwo piece\b|\b2 ?(?:piece|pc) (?:set|outfit|dress)\b|"
    rf"\b(?:{_TOPS}|{_BOTTOMS}|night|track|lounge|loungewear|sleep|nightwear|ethnic|co ordinate) ?(?:wear )?sets?\b(?! of \d)|"
    rf"\b{_TOPS}\b.*\b(?:with|and)\b.*\b(?:{_BOTTOMS}|dupattas?)\b|"
    rf"\b{_BOTTOMS}\b.*\b(?:with|and)\b.*\b{_TOPS}\b|"
    r"\bsalwar (?:suit|kameez)\b|\blehenga choli\b|\b(?:kurta|kurti) (?:pyjama|pajama|pant|palazzo|churidar|sharara)s?\b"
)


@dataclass(frozen=True)
class Detection:
    category: Category
    confidence: float
    source: str   # "title", "link", "photo", "hint" or "default"
    reason: str

    @property
    def sure(self) -> bool:
        return self.confidence >= 0.7

    def as_dict(self) -> dict:
        return {**asdict(self), "sure": self.sure}


def _clean(text: str) -> str:
    text = re.sub(r"['’]s\b", "", unquote(text).lower())
    text = re.sub(r"\s*[&+]\s*", " and ", text)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text)).strip()


def read_text(text: str) -> tuple[Category, float] | None:
    """Category named by some words, with how strongly they say so."""
    text = re.sub(r"\s+", " ", NOISE.sub(" ", _clean(text))).strip()
    compound = [(m.end(), cat) for cat, words in COMPOUNDS for m in re.finditer(words, text)]
    if SETS.search(text):
        # "Co-ord top" or "night suit pyjama" is one half of a set, sold alone.
        alone = compound and max(compound)[1] != "overall" and max(compound)[0] == len(text)
        if not alone:
            return "overall", 0.95
    # "Jeans with belt", "top for women": the garment is named before these words.
    head = re.split(r"\b(?:with|for|by|in|from)\b", text)[0]
    for part in (head, text):
        named = [(m.end(), cat) for cat, words in COMPOUNDS for m in re.finditer(words, part)]
        nouns = [(m.end(), m.lastgroup) for m in PATTERN.finditer(part)]
        if not nouns and not named:
            continue
        end, category = max(nouns or [(0, None)])
        if named and max(named)[0] >= end:
            return max(named)[1], 0.95
        # Several kinds of garment in one title, and no known compound: less certain.
        return category, 0.9 if len({c for _, c in nouns}) == 1 else 0.6
    for category, words in VAGUE:
        if re.search(words, text):
            return category, 0.4
    return None


def read_link(url: str) -> tuple[Category, float] | None:
    """Store links often name the section first (/kurta-sets/...) and the product after it."""
    segments = [s for s in urlsplit(url).path.split("/") if re.search(r"[a-z]{3}", s.lower())]
    votes = []
    for segment in segments:
        guess = read_text(segment)
        if guess:
            section = len(_clean(segment).split()) <= 3
            votes.append((guess[1] * (1.0 if section else 0.85), guess[0]))
    if not votes:
        return None
    strength, category = max(votes)
    return category, strength


def detect(title: str, url: str = "", hint: str | None = None,
           look: Callable[[], dict | None] | None = None) -> Detection:
    """Best guess for a garment. `look` examines the photo and is only called if needed."""
    words = {"title": read_text(title), "link": read_link(url)}
    votes = {source: guess for source, guess in words.items() if guess}
    agreed = len({category for category, _ in votes.values()}) == 1
    strongest = max(votes.items(), key=lambda v: v[1][1], default=None)
    if strongest and agreed and strongest[1][1] >= 0.8:
        source, (category, strength) = strongest
        return Detection(category, round(strength, 2), source, f"named in the {source}")

    photo = (look() if look else None) or {}
    if photo.get("category"):
        votes["photo"] = (photo["category"], float(photo["confidence"]))
    if votes:
        totals: dict[str, float] = {}
        for category, strength in votes.values():
            totals[category] = totals.get(category, 0) + strength
        category = max(totals, key=totals.get)
        source = max((s for s in votes if votes[s][0] == category), key=lambda s: votes[s][1])
        # Witnesses that disagree take confidence away from the winner.
        confidence = min(totals[category], 0.97) * totals[category] / sum(totals.values())
        reason = photo["reason"] if source == "photo" else f"named in the {source}"
        return Detection(category, round(confidence, 2), source, reason)
    if hint in NOUNS:
        return Detection(hint, 0.3, "hint", "suggested by the page")
    return Detection("upper", 0.0, "default", "nothing in the title, link or photo says what this is")
