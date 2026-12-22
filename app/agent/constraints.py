"""Deterministic reading of a user message: constraints to enforce in code, edit intents, and whether the
request is too vague to act on. Used by both agent modes; the LLM never has to remember a constraint."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..guardrails import normalize_allergen

NUM_WORDS = {
    "one": 1, "a": 1, "an": 1, "single": 1, "two": 2, "couple": 2, "pair": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15,
    "twenty": 20, "dozen": 12, "double": 2, "do": 2, "teen": 3, "char": 4, "paanch": 5,
}

CUISINES = {
    "south indian": "South Indian", "north indian": "North Indian", "chinese": "Chinese", "biryani": "Biryani",
    "street food": "Street Food", "chaat": "Street Food", "healthy": "Healthy", "salad": "Healthy",
    "seafood": "Seafood", "sea food": "Seafood", "dessert": "Desserts", "desserts": "Desserts", "sweet": "Desserts",
    "sweets": "Desserts", "meetha": "Desserts", "mithai": "Desserts",
}
MEAL_WORDS = {"breakfast", "lunch", "dinner", "snack", "snacks", "meal", "food", "khana", "brunch", "supper"}
SPICY_WORDS = {"spicy", "spicey", "hot", "teekha", "tikha", "teekhi", "fiery", "chatpata"}
MILD_WORDS = {"mild", "light", "less spicy", "not spicy", "non spicy", "non-spicy", "bland", "halka", "kam teekha"}
ORDER_VERBS = {"order", "get", "want", "need", "send", "bring", "chahiye", "mangwa", "mangao", "khilao"}


@dataclass
class Parsed:
    text: str
    allergens: list[str] = field(default_factory=list)
    diet: str | None = None
    max_price: int | None = None
    max_eta: int | None = None
    quantity: int | None = None
    spicy: bool = False
    mild: bool = False
    cuisine: str | None = None
    meal: str | None = None
    restaurant_name: str | None = None
    edit: str | None = None  # set_qty | swap | remove | add_more | cheaper
    edit_target: str | None = None
    edit_qty: int | None = None
    wants_usual: bool = False
    wants_track: bool = False
    wants_cancel: bool = False
    wants_cart: bool = False
    greeting: bool = False
    hinglish: bool = False
    fast: bool = False
    cheap: bool = False

    @property
    def has_constraint(self) -> bool:
        return bool(self.allergens or self.diet or self.max_price or self.max_eta or self.spicy or self.mild
                    or self.cheap or self.fast)


def _num(token: str) -> int | None:
    token = token.lower()
    if token.isdigit():
        return int(token)
    return NUM_WORDS.get(token)


_ALLERGY_PATTERNS = [
    r"\ballergic to ([a-z ,&\-]+?)(?:[.,;!]|$| and i| but| so)",
    r"\b([a-z\-]+) allergy\b",
    r"\b(?:no|without|avoid|zero|minus|skip|not|nothing with|free from|can't have|cannot have|cant have)\s+([a-z\-]+(?: nuts?)?)",
    r"\b([a-z\-]+)[ -]free\b",
    r"\b([a-z\-]+) (?:nahi|nahin|mat)\b",
]


def extract_allergens(text: str) -> list[str]:
    t = text.lower()
    found: list[str] = []
    for pat in _ALLERGY_PATTERNS:
        for m in re.finditer(pat, t):
            chunk = m.group(1)
            for part in re.split(r",|&|\band\b|\bor\b", chunk):
                part = part.strip()
                if not part:
                    continue
                # "no nuts" is ambiguous; treat it as both peanut and tree nut (the safe reading).
                if part in {"nut", "nuts"}:
                    for a in ("peanut", "tree_nut"):
                        if a not in found:
                            found.append(a)
                    continue
                for cand in (part, part.split()[-1], part.split()[0]):
                    a = normalize_allergen(cand)
                    if a:
                        if a not in found:
                            found.append(a)
                        break
    return found


def strip_negated(text: str) -> str:
    """Remove phrases that name things to avoid ("no peanuts", "allergic to soy") so they are not read as
    the dish the user wants."""
    t = text.lower()
    for pat in _ALLERGY_PATTERNS:
        t = re.sub(pat, " ", t)
    return t


def extract_diet(text: str) -> str | None:
    t = " " + text.lower() + " "
    if re.search(r"\bnon[\s-]?veg(etarian)?\b", t):
        return None
    if re.search(r"\bjain\b", t):
        return "jain"
    if re.search(r"\beggetarian\b", t):
        return "eggetarian"
    if re.search(r"\b(i am|i'm|im|we are|we're|am)\s+(a\s+)?(pure\s+)?veg(etarian|gie)?\b", t) or \
            re.search(r"\b(pure veg|vegetarian|veggie)\b", t):
        return "veg"
    return None


def extract_price(text: str) -> int | None:
    t = text.lower().replace(",", "")
    pats = [
        r"(?:under|below|within|less than|upto|up to|max(?:imum)?|budget(?: of| is)?|not more than|no more than|<)\s*(?:rs\.?|inr|₹)?\s*(\d{2,6})(?!\s*(?:min|mins|minutes|m\b))",
        r"(?:rs\.?|inr|₹)\s*(\d{2,6})",
        r"(\d{2,6})\s*(?:rs|rupees|inr|₹|bucks)\b",
        r"(\d{2,6})\s*(?:ke andar|tak|se kam)",
    ]
    for p in pats:
        m = re.search(p, t)
        if m:
            return int(m.group(1))
    return None


def extract_eta(text: str) -> int | None:
    m = re.search(r"(?:in|within|under|less than|by|before)\s*(\d{1,3})\s*(?:min|mins|minutes|m)\b", text.lower())
    if m:
        return int(m.group(1))
    m = re.search(r"(\d{1,3})\s*(?:min|mins|minutes)\s*(?:mein|me|ke andar)", text.lower())
    if m:
        return int(m.group(1))
    if re.search(r"\b(an|one|1) hour\b", text.lower()):
        return 60
    return None


def extract_quantity(text: str) -> int | None:
    t = text.lower()
    m = re.search(r"\bfor (\w+)(?: people| persons| of us)?\b", t)
    if m and _num(m.group(1)) and m.group(1) not in {"a", "an", "do"}:
        return _num(m.group(1))
    m = re.search(r"\b(\d{1,2}|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|dozen|couple of)\s+(?!min|minutes|mins|rs|rupees)([a-z]+)", t)
    if m:
        n = _num(m.group(1).replace(" of", ""))
        if n and n <= 50:
            return n
    return None


def parse(text: str, known_restaurants: list[str] | None = None) -> Parsed:
    t = (text or "").strip()
    tl = t.lower()
    p = Parsed(text=t)
    p.allergens = extract_allergens(tl)
    p.diet = extract_diet(tl)
    p.max_price = extract_price(tl)
    p.max_eta = extract_eta(tl)
    words = set(re.findall(r"[a-z']+", tl))
    p.spicy = bool(words & SPICY_WORDS) and not re.search(r"\b(less|not|non|kam)\s+(spicy|teekha|hot)", tl)
    p.mild = any(re.search(rf"\b{re.escape(w)}\b", tl) for w in MILD_WORDS)
    if p.mild:
        p.spicy = False
    for k, v in CUISINES.items():
        if re.search(rf"\b{k}\b", tl):
            p.cuisine = v
            break
    for w in MEAL_WORDS:
        if re.search(rf"\b{w}\b", tl):
            p.meal = w
            break
    p.fast = bool(re.search(r"\b(fast|quick|quickly|asap|jaldi|hurry)\b", tl))
    p.cheap = bool(re.search(r"\b(cheap|cheapest|affordable|sasta|cheaper)\b", tl))
    p.hinglish = bool(words & {"chahiye", "mangwa", "mangao", "kar", "karo", "do", "teekha", "khana", "haan",
                               "nahi", "kuch", "bhai", "yaar", "mujhe", "hai", "acha", "accha", "tak"})

    m = re.search(r"\bfrom ([a-z0-9' ]+?)(?:,|\.|$| whatever| anything| please| and )", tl)
    if m and not re.search(r"\bfrom (my|the) usual\b", tl):
        p.restaurant_name = m.group(1).strip()

    # edits
    m = re.search(r"\bmake (?:it|that|them|this) (\w+)\b", tl)
    if m and _num(m.group(1)):
        p.edit, p.edit_qty = "set_qty", _num(m.group(1))
    m = re.search(r"\b(?:swap|replace|change|switch) (?:the |my )?([a-z ]+?)(?: for| with| to)\b", tl)
    if m:
        p.edit, p.edit_target = "swap", m.group(1).strip()
    m = re.search(r"\b(?:remove|delete|drop|take out|hatao|hata do) (?:the |my )?([a-z ]+)", tl)
    if m and p.edit is None:
        p.edit, p.edit_target = "remove", m.group(1).strip()
    if re.search(r"\b(one more|another one|add another|ek aur)\b", tl) and p.edit is None:
        p.edit = "add_more"
    if re.search(r"\b(something else|other option|cheaper|less spicy|milder)\b", tl) and p.edit is None and \
            not p.cuisine:
        p.edit = "alternative"

    p.wants_usual = bool(re.search(r"\b(usual|same as last time|repeat (my )?(last )?order|reorder|order again)\b", tl))
    p.wants_track = bool(re.search(r"\b(track|where is|where's|status|kab aayega|kahan hai|how long)\b", tl))
    p.wants_cancel = bool(re.search(r"\bcancel\b", tl)) and bool(re.search(r"\border\b", tl) or len(tl.split()) <= 3)
    p.wants_cart = bool(re.search(r"\b(show|view|what'?s in) (my )?cart\b", tl))
    p.greeting = tl in {"hi", "hello", "hey", "hii", "namaste", "hola", "yo"} or tl.startswith(("hi ", "hello ", "hey "))
    p.quantity = extract_quantity(tl) if p.edit is None else None
    return p


VAGUE_PHRASES = {
    "something nice", "something good", "anything", "surprise me", "i'm hungry", "im hungry", "i am hungry",
    "hungry", "order food", "get me food", "order something", "something", "food", "kuch bhi", "kuch accha",
    "something tasty", "feed me", "what should i eat", "suggest something",
}


def is_vague(p: Parsed, has_food_term: bool) -> bool:
    """True when the message gives nothing to search on: no dish, cuisine, restaurant or constraint."""
    if p.wants_usual or p.wants_track or p.wants_cancel or p.wants_cart or p.edit:
        return False
    if has_food_term or p.cuisine or p.restaurant_name:
        return False
    if p.spicy or p.mild or p.diet or p.allergens or p.max_price or p.max_eta:
        return False
    return True
