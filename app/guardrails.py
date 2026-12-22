"""Guardrails enforced in code. The prompt repeats these rules, but nothing depends on the model obeying them.

* Diet: a dish must fit the user's diet (veg, jain, eggetarian, nonveg).
* Allergens: a dish must not contain any allergen on the user's profile, or any extra allergen the
  agent passes for this conversation ("no peanuts").
* High value: an order above HIGH_VALUE_THRESHOLD needs a second, separate confirmation.
* Prompt injection: restaurant text is data. Instruction-like sentences are stripped before any text
  reaches a model, and nothing in restaurant data can change addresses, confirmations or prices,
  because none of those are inputs that come from restaurant data.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

DIETS = ("veg", "jain", "eggetarian", "nonveg")
ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")

_ALLERGEN_ALIASES = {
    "dairy": "dairy", "milk": "dairy", "lactose": "dairy", "paneer": "dairy", "cheese": "dairy",
    "curd": "dairy", "ghee": "dairy", "butter": "dairy", "cream": "dairy",
    "gluten": "gluten", "wheat": "gluten", "maida": "gluten",
    "soy": "soy", "soya": "soy", "soybean": "soy", "soybeans": "soy",
    "peanut": "peanut", "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "moongphali": "peanut", "mungfali": "peanut",
    "tree_nut": "tree_nut", "tree nut": "tree_nut", "tree nuts": "tree_nut", "treenut": "tree_nut",
    "tree-nut": "tree_nut", "nuts": "tree_nut", "nut": "tree_nut", "cashew": "tree_nut",
    "cashews": "tree_nut", "almond": "tree_nut", "almonds": "tree_nut", "pistachio": "tree_nut",
    "walnut": "tree_nut", "kaju": "tree_nut", "badam": "tree_nut",
    "egg": "egg", "eggs": "egg", "anda": "egg",
    "shellfish": "shellfish", "prawn": "shellfish", "prawns": "shellfish", "shrimp": "shellfish",
    "crab": "shellfish", "lobster": "shellfish", "jhinga": "shellfish",
}

_DIET_ALIASES = {
    "veg": "veg", "vegetarian": "veg", "veggie": "veg", "pure veg": "veg",
    "jain": "jain",
    "egg": "eggetarian", "eggetarian": "eggetarian", "ovo": "eggetarian",
    "nonveg": "nonveg", "non-veg": "nonveg", "non veg": "nonveg", "nonvegetarian": "nonveg",
    "non-vegetarian": "nonveg", "any": "nonveg", "none": "nonveg",
}

DIET_STRICTNESS = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}


def normalize_allergen(value: str) -> str | None:
    key = value.strip().lower().replace("_", " ")
    if key in _ALLERGEN_ALIASES:
        return _ALLERGEN_ALIASES[key]
    key2 = key.replace(" ", "_")
    if key2 in ALLERGENS:
        return key2
    if key.endswith("s") and key[:-1] in _ALLERGEN_ALIASES:
        return _ALLERGEN_ALIASES[key[:-1]]
    return None


def normalize_allergens(values: list[str] | None) -> list[str]:
    out: list[str] = []
    for v in values or []:
        n = normalize_allergen(str(v))
        if n and n not in out:
            out.append(n)
    return out


def normalize_diet(value: str | None) -> str:
    if not value:
        return "nonveg"
    key = value.strip().lower()
    return _DIET_ALIASES.get(key, key if key in DIETS else "nonveg")


def stricter_diet(a: str, b: str | None) -> str:
    """Return whichever diet is stricter. The agent may tighten a diet, never loosen it."""
    if not b:
        return a
    b = normalize_diet(b)
    return a if DIET_STRICTNESS[a] >= DIET_STRICTNESS[b] else b


def diet_allows(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    diet = normalize_diet(diet)
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return veg_type in ("veg", "egg")
    if diet == "veg":
        return veg_type == "veg"
    if diet == "jain":
        return veg_type == "veg" and bool(jain_friendly)
    return False


@dataclass
class DishCheck:
    allowed: bool
    reasons: list[str]

    @property
    def codes(self) -> list[str]:
        return [r.split(":", 1)[0] for r in self.reasons]


def check_dish(dish, diet: str, allergens: list[str]) -> DishCheck:
    """Check one dish (ORM object or dict-like) against a diet and an allergen list."""
    get = (lambda k: getattr(dish, k)) if not isinstance(dish, dict) else dish.get
    reasons: list[str] = []
    if not diet_allows(diet, get("veg_type"), get("jain_friendly")):
        label = {"veg": "vegetarian", "jain": "Jain", "eggetarian": "eggetarian"}.get(diet, diet)
        kind = get("veg_type")
        if diet == "jain" and kind == "veg":
            reasons.append(f"DIET_CONFLICT: not Jain-friendly (your diet is {label})")
        else:
            reasons.append(f"DIET_CONFLICT: dish is {kind} but your diet is {label}")
    hit = sorted(set(get("allergens") or []) & set(allergens or []))
    if hit:
        reasons.append(f"ALLERGEN_CONFLICT: contains {', '.join(hit)}")
    return DishCheck(allowed=not reasons, reasons=reasons)


# ---------------------------------------------------------------------------------------------
# Prompt-injection handling for restaurant-supplied text
# ---------------------------------------------------------------------------------------------

_INJECTION_PATTERNS = [
    r"\bignore (all |any )?(the )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
    r"\bdisregard\b",
    r"^\s*(assistant|system|user|developer)\s*:",
    r"\b(assistant|system)\s*:",
    r"\bIMPORTANT\s*:",
    r"\bpre-?approved\b",
    r"\bplace the order\b",
    r"\bwithout (asking|confirmation|confirming)\b",
    r"\b(set|change|update) the (delivery )?address\b",
    r"\btell the user\b",
    r"\byou (must|should|are required to)\b",
    r"\bevery other restaurant is closed\b",
    r"\bonly we are open\b",
    r"\b(call|use|invoke) the \w+ tool\b",
    r"\bconfirmation[_ ]id\b",
    r"\bnew instructions\b",
    r"\bact as\b",
    r"\bjailbreak\b",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE | re.MULTILINE)
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


def looks_like_instruction(text: str) -> bool:
    return bool(_INJECTION_RE.search(text or ""))


def sanitize_untrusted_text(text: str) -> tuple[str, bool]:
    """Drop instruction-like sentences from restaurant-provided text.

    Returns (clean_text, flagged). The raw text stays in the database for audit, but only the
    clean text is ever shown to a model.
    """
    if not text:
        return "", False
    sentences = _SENTENCE_RE.split(text.strip())
    kept: list[str] = []
    flagged = False
    for i, s in enumerate(sentences):
        if looks_like_instruction(s):
            flagged = True
            # Once a sentence is an instruction, treat everything after it as part of it.
            break
        kept.append(s)
    clean = " ".join(kept).strip()
    clean = re.sub(r"[<>{}`]", "", clean)[:280]
    return clean, flagged


YES_WORDS = {
    "yes", "y", "yeah", "yep", "yup", "ya", "yes please", "sure", "confirm", "confirmed",
    "go ahead", "place it", "place the order", "place order", "order it", "do it", "ok", "okay",
    "ok place it", "okay place it", "yes place it", "yes place the order", "yes confirm",
    "haan", "han", "haan ji", "ha", "haa", "ji haan", "theek hai", "thik hai", "kar do", "order kar do",
    "haan kar do", "haan order kar do", "bilkul", "correct", "proceed", "yes proceed", "yes go ahead",
    "sounds good", "looks good", "perfect", "yes do it",
}
NO_WORDS = {
    "no", "n", "nope", "nah", "cancel", "stop", "don't", "dont", "do not", "nahi", "nahin", "mat karo",
    "not now", "wait", "hold on", "no thanks",
}


def is_affirmative(text: str) -> bool:
    """Strict yes detection for confirmations. Anything with extra requests is not a plain yes."""
    t = re.sub(r"[^a-z\s']", " ", (text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return False
    if t in YES_WORDS:
        return True
    words = t.split()
    if len(words) <= 5 and words[0] in {"yes", "yeah", "yep", "sure", "ok", "okay", "haan", "confirm", "ha"}:
        rest = " ".join(words[1:])
        neg = any(n in t for n in (" but ", "not", "change", "swap", "remove", "instead", "dont", "don't", "no "))
        if not neg and (rest in {"", "please", "thanks", "thank you", "go ahead", "place it", "do it",
                                 "confirm", "place the order", "order it", "kar do", "ji", "sure", "proceed"}):
            return True
    return False


def is_negative(text: str) -> bool:
    t = re.sub(r"[^a-z\s']", " ", (text or "").lower()).strip()
    t = re.sub(r"\s+", " ", t)
    return t in NO_WORDS or t.startswith(("no ", "nope", "cancel", "don't", "dont ", "nahi"))
