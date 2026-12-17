"""Conservative caption rules. Unknown fields stay empty; every suggestion has evidence."""

import re
from decimal import Decimal
from .models import Candidate, Dish

VERSION = "caption-rules-v1"
LABEL = re.compile(
    r"^(restaurant|cafe|café|eatery|address|location|cuisine)\s*:\s*(.+)$", re.I
)
PRICE = re.compile(
    r"(?P<currency>S\$|SGD\s*|US\$|USD\s*|RM\s*|MYR\s*|EUR\s*|GBP\s*|AUD\s*|JPY\s*|€|£|\$)\s*(?P<amount>\d+(?:\.\d{1,2})?)(?![\d.])"
)
CURRENCIES = {
    "S$": "SGD",
    "SGD": "SGD",
    "US$": "USD",
    "USD": "USD",
    "RM": "MYR",
    "MYR": "MYR",
    "€": "EUR",
    "EUR": "EUR",
    "£": "GBP",
    "GBP": "GBP",
    "AUD": "AUD",
    "JPY": "JPY",
}


def extract_caption(caption: str) -> list[Candidate]:
    candidates = []
    current = Candidate(id="candidate-1")
    dish_list = False
    for raw_line in caption.splitlines():
        line = raw_line.strip()
        pin = re.match(r"^📍\s*([^\d\n]{2,100})$", line)
        if pin:
            if current.restaurant:
                candidates.append(current)
                current = Candidate(id=f"candidate-{len(candidates)+1}")
            current.restaurant = pin[1].strip()
            current.evidence["restaurant"] = line
            dish_list = False
            continue
        if (
            current.restaurant
            and not current.location
            and re.match(
                r"^\d+\s+.+\b(street|st\.?|road|rd\.?|avenue|ave\.?|lane|ln\.?|drive|dr\.?|boulevard|blvd\.?)\b",
                line,
                re.I,
            )
        ):
            current.location = line[:500]
            current.evidence["location"] = line
            continue
        if re.search(
            r"(must[ -]?haves?|dishes|what we (ate|ordered)|we ordered)\s*:", line, re.I
        ):
            dish_list = True
            continue
        match = LABEL.match(line)
        if match:
            label, value = match.groups()
            field = {
                "address": "location",
                "location": "location",
                "cuisine": "cuisine",
            }.get(label.lower(), "restaurant")
            if field == "restaurant" and current.restaurant:
                candidates.append(current)
                current = Candidate(id=f"candidate-{len(candidates)+1}")
            if "CONFLICT:" in current.evidence.get(field, ""):
                continue
            if getattr(current, field) is None:
                setattr(current, field, value[:500])
                current.evidence[field] = line
            # Conflicting repeated fields remain unfilled for manual resolution.
            elif getattr(current, field) != value:
                setattr(current, field, None)
                current.evidence[field] += "\nCONFLICT: " + line
            continue
        price = PRICE.search(line)
        if price and len(list(PRICE.finditer(line))) == 1:
            name = (
                line[: price.start()]
                .removeprefix("Dish:")
                .removeprefix("dish:")
                .strip(" •–—-:()")
            )
            tail = line[price.end() :].strip(" .)")
            # Only a dish label followed by a single terminal price. Never infer prices from prose/ranges.
            if (
                name
                and len(name) <= 100
                and not tail
                and not re.search(
                    r"\b(from|starts?|under|above|below|about|around|between|off|save|discount)\b",
                    name,
                    re.I,
                )
                and len(current.dishes) < 50
                and Decimal(price["amount"]) <= 1000000
            ):
                current.dishes.append(
                    Dish(
                        name=name,
                        price=price["amount"],
                        currency=CURRENCIES.get(price["currency"].strip()),
                        evidence=line,
                    )
                )
                continue
        if (
            dish_list
            and re.match(r"^[-•]\s+", line)
            and not price
            and len(current.dishes) < 50
        ):
            name = re.sub(r"^[-•]\s+", "", line)[:300]
            if name:
                current.dishes.append(Dish(name=name, evidence=line))
        elif not line:
            dish_list = False
    candidates.append(current)
    return candidates[:30]
