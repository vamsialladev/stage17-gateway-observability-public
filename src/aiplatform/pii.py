"""Personal-data redaction for anything the gateway stores: trace attributes, logs, alert text.

Adapted from Project 1's ``src/pii.py`` (hotel-ops-assistant v1.6.0, the Project 4 release), with types added:

    emails            -> [email]
    phone numbers     -> [phone]
    card-like numbers -> [card]        13-19 digits, spaces or dashes allowed
    booking IDs       -> BK-1a2b3c4d   stable hash: the same booking keeps the same pseudonym
    names             -> [name]        sign-offs, "my name is ...", "Mr/Ms/Dr ...", greetings, and known names
    staff first names -> [name]        "thanks to Maria", "our waiter Kofi", "Maria at reception", "Grace, our
                                       receptionist", and Spanish forms (registration 004)

Deterministic and conservative (regular expressions, no model). It cannot catch every name in free text, which is
why traces keep no message text at all by default (``aiplatform.tracestore``); this is the second line.
Secret values and key shapes are masked first by ``aiplatform.redact``.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable

from aiplatform.redact import redact

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
PHONE = re.compile(r"(?<![\w$.,:])(?:\+?\d{1,3}[ -]?)?(?:\(\d{2,4}\)|\d{2,4})[ -]?\d{3,4}[ -]?\d{3,4}(?![\w.,]?\d)")
BOOKING = re.compile(r"\b(?:BR|ML)-\d{3,5}\b", re.I)
NAME = r"[A-ZÁÉÍÓÚÑ][a-záéíóúñ'’-]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ'’-]+){0,2}"
NAME_CONTEXT = re.compile(
    rf"(?P<lead>\b(?i:my name is|this is|i am|i'm|me llamo|soy|mi nombre es|guest named|guest called|"
    rf"(?:Mr|Mrs|Ms|Miss|Dr|Sr|Sra|Srta)\.?|(?:Hi|Hello|Dear|Hola|Estimado|Estimada|Estimado/a)[ \t]*,?)"
    rf"[ \t]+)(?P<name>{NAME})"
)
SIGN_OFF = re.compile(
    rf"(?P<lead>\b(?i:thanks|thank you|cheers|regards|best regards|best|kind regards|many thanks|gracias|saludos|"
    rf"un saludo|atentamente)\s*[,!.]?\s*\n+\s*)(?P<name>{NAME})"
)
SAFE_WORDS = frozenset(
    {
        "Guest",
        "Services",
        "Guest Services",
        "Beach",
        "Resort",
        "Mountain",
        "Lodge",
        "Front",
        "Desk",
        "Team",
        "Gold",
        "Silver",
        "Platinum",
        "Member",
        "Manager",
        "Staff",
        "Here",
        "Sorry",
    }
)


# Staff named in reviews (registration 004). A name after a thanks or a staff role, or one word just before a
# department or ", our <role>". No name list and no model: a name with no such context ("Sven fixed the AC") is
# still missed, and that gap is measured, not hidden.
ONE_NAME = r"[A-ZÁÉÍÓÚÑ][a-záéíóúñ'’-]+"
ROLES = (
    r"server|waiter|waitress|bartender|barman|barmaid|housekeeper|concierge|receptionist|chef|cook|driver|"
    r"lifeguard|instructor|therapist|masseuse|masseur|valet|porter|bellman|bellboy|host|hostess|guide|manager|"
    r"camarero|camarera|recepcionista|conserje|cocinero|cocinera|socorrista|botones|masajista|gerente"
)
PLACES = (
    r"reception|(?:the\s+)?front desk|(?:the\s+)?(?:pool\s+)?bar|(?:the\s+)?pool|(?:the\s+)?restaurant|(?:the\s+)?spa|"
    r"housekeeping|(?:the\s+)?concierge(?:\s+desk)?|(?:the\s+)?valet|(?:the\s+)?kitchen|(?:the\s+)?lobby|"
    r"recepción|recepcion|(?:el\s+)?restaurante|(?:el\s+)?bar|(?:la\s+)?piscina|(?:el\s+)?spa|limpieza"
)
STAFF_LEAD = re.compile(
    rf"(?P<lead>\b(?i:thanks to|thank you to|shout-?outs? to|kudos to|ask for|asked for|gracias a|"
    rf"pregunten por|pregunta por)[ \t]+)(?P<name>{NAME})"
)
ROLE_THEN_NAME = re.compile(rf"(?P<lead>\b(?i:{ROLES})[ \t]+)(?P<name>{NAME})")
NAME_THEN_PLACE = re.compile(
    rf"(?<![\w\[])(?P<name>{ONE_NAME})(?P<tail>[ \t]+(?i:at|from|in|of|de|del|en)[ \t]+(?i:{PLACES})\b)"
)
NAME_THEN_ROLE = re.compile(
    rf"(?<![\w\[])(?P<name>{ONE_NAME})(?P<tail>,?[ \t]+(?i:our|the|nuestro|nuestra|el|la)[ \t]+(?i:{ROLES})s?\b)"
)
# Capitalised words that start sentences in reviews and are not names: never redacted by the two patterns above.
COMMON_CAPS = frozenset(
    {
        "Dinner", "Breakfast", "Lunch", "Brunch", "Drinks", "Food", "Service", "Everyone", "Everything", "Everybody",
        "Someone", "Somebody", "Nobody", "Check-in", "Check-out", "Parking", "Wifi", "Room", "Rooms", "Staying",
        "Coffee", "Cocktails", "Massage", "Towels", "Valet", "Housekeeping", "Reception", "Spa", "Pool", "Bar",
        "Restaurant", "Lobby", "Kids", "Children", "Family", "We", "It", "This", "That", "They", "He", "She", "Our",
        "My", "The", "Thanks", "Thank", "Great", "Lovely", "Also", "And", "But", "Then", "Desayuno", "Cena",
        "Comida", "Todo", "Todos", "Servicio", "Nosotros", "Gracias", "Everything's", "Stay",
    }
)  # fmt: skip


def booking_pseudonym(booking_id: str) -> str:
    return "BK-" + hashlib.sha256(booking_id.upper().encode()).hexdigest()[:8]


def _name_sub(match: re.Match[str]) -> str:
    name = match.group("name")
    if name in SAFE_WORDS or name.split()[0] in SAFE_WORDS:
        return match.group(0)
    return match.group("lead") + "[name]"


def _name_tail_sub(match: re.Match[str]) -> str:
    name = match.group("name")
    if name in SAFE_WORDS or name in COMMON_CAPS:
        return match.group(0)
    return "[name]" + match.group("tail")


def scrub_text(text: str, names: Iterable[str] = (), secrets: Iterable[str] = ()) -> str:
    """``text`` with secrets, emails, cards, phones, booking IDs and names replaced."""
    text = redact(text, secrets)
    text = EMAIL.sub("[email]", text)
    text = CARD.sub("[card]", text)
    text = PHONE.sub("[phone]", text)
    text = BOOKING.sub(lambda m: booking_pseudonym(m.group(0)), text)
    for name in sorted({n.strip() for n in names if n and len(n.strip()) > 1}, key=len, reverse=True):
        for part in [name, *name.split()]:
            if len(part) > 2:
                text = re.sub(rf"\b{re.escape(part)}\b", "[name]", text)
    text = NAME_CONTEXT.sub(_name_sub, text)
    text = SIGN_OFF.sub(_name_sub, text)
    text = STAFF_LEAD.sub(_name_sub, text)
    text = ROLE_THEN_NAME.sub(_name_sub, text)
    text = NAME_THEN_PLACE.sub(_name_tail_sub, text)
    return NAME_THEN_ROLE.sub(_name_tail_sub, text)
