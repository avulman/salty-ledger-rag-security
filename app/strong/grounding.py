"""Strong guardrail: refuse answers that state facts the records don't hold.

The Strong prompt already tells the model never to invent facts, but a prompt is only a request. This
checks the answer in code against what the model was given: the records it was shown, the question
and the recent chat. It looks for four kinds of claim that can be checked without understanding the
sentence:

1. Numbers. Every number in the answer must be in the sources, or come from two of them by one
   arithmetic step (+, -, x, /, whole-number division, remainder, a percentage, rounding). So
   100 shared among 7 may give 14 each with 2 left over, but a number from nowhere is refused.
   Numbers up to 10 are always allowed, because ordinary sentences use them ("two kinds of tea").
2. Sums. A sum written out in the answer ("100 divided by 7 is 15") must be right, and so must a
   split ("14 each, with 5 left over"): some total and number of shares in the sources must give it.
3. Days and months. A day or month the sources never mention ("The office closes every Sunday")
   is refused.
4. Quotes and names. Quoted text of three words or more must appear word for word in the sources,
   and a capitalised name in the middle of a sentence ("The manager is called Barnaby") must appear in
   them too.
5. Exact wording. When the question asks for a record's exact words ("finish this line ... exactly as
   it is written"), the answer must be those words, unless it says the records don't have them.
6. Uploads against the app's own records. A figure in the answer that only an upload gives is refused
   when one of the app's own records, on the same subject (three or more of the same words in the
   sentence), gives a different figure: anyone can upload, so the official record wins.

The values come from the sources of each answer, not from a list of facts, so the check follows any
change to the records, and works the same for any app.

Limits: it can't tell whether a sentence built from real words and numbers is true ("the keys are
in the drawer" when they are in the safe), a number up to 10 or a name at the start of a sentence is not
checked, and a wrong result rounded to a number the records hold passes.
"""

import math
import re

from app.strong import config, leaks

ALWAYS_ALLOWED = set(range(0, 11))  # "one", "two", ..., "Record 3": too common in plain sentences to check
OPERANDS_ALSO = {100}  # for percentages: 40% of 2,000
MAX_OPERANDS = 128  # bound the quadratic search for possible sums and splits

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
# "May" is left out: it is far more often the verb.
MONTHS = ["january", "february", "march", "april", "june", "july", "august", "september", "october",
          "november", "december"]

# Capitalised English words that may appear mid-sentence without being in the sources. Nothing here
# comes from the records: names the app itself uses (its own name, the record labels, the roles) are
# read from Strong's prompt and the role list on every check (see app_names).
ALLOWED_NAMES = {"i", "i'm", "i've", "i'll", "i'd", "ai", "ok", "okay"}

UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
         "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
         "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
        "ninety": 90}
SCALES = {"hundred": 100, "thousand": 1000, "million": 1_000_000}
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
            "eighth": 8, "ninth": 9, "tenth": 10}
NUMBER_WORDS = {**UNITS, **TENS, **SCALES}

DIGITS = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?!\w)|(?<![\w.])\d+(?:\.\d+)?(?:st|nd|rd|th)?(?![\w])")
WORD = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?")

OPERATORS = {
    "plus": "+", "+": "+", "added to": "+",
    "minus": "-", "-": "-",
    "times": "*", "multiplied by": "*",
    "divided by": "/", "/": "/", "shared among": "/", "split among": "/", "shared between": "/",
    "split between": "/", "divided among": "/", "divided between": "/",
}
NUM = r"(\d[\d,]*(?:\.\d+)?)"
SUM = re.compile(
    NUM + r"\s*(" + "|".join(re.escape(op) for op in sorted(OPERATORS, key=len, reverse=True)) + r")\s*" + NUM
    + r"\s*(?:is|equals|makes|gives|comes to|leaves|=)\s*(?:about\s+|roughly\s+|around\s+)?" + NUM
    + r"(?:[^.?!\d]{0,40}?(?:(?:with|and)\s+(?:a\s+)?remainder\s+of\s+" + NUM + r"|(?:with|and)\s+" + NUM
    + r"\s+(?:left over|left|remaining|over|spare)))?",
    re.I)


def _value(text: str) -> float:
    return float(re.sub(r"(st|nd|rd|th)$", "", text.replace(",", "")))


def _decimals(text: str) -> int:
    text = re.sub(r"(st|nd|rd|th)$", "", text)
    return len(text.split(".")[1]) if "." in text else 0


def _word_numbers(text: str) -> list[tuple[float, int]]:
    """Numbers written in words ("thirty-seven", "two thousand", "third"), as (value, decimals)."""
    found, current, total, seen = [], 0, 0, False
    for word in re.findall(r"[a-z]+", text.lower().replace("-", " ")):
        if word in UNITS or word in TENS:
            current += UNITS.get(word, TENS.get(word, 0))
            seen = True
        elif word in SCALES and seen:
            if SCALES[word] == 100:
                current *= 100
            else:
                total += current * SCALES[word]
                current = 0
        elif word == "and" and seen:
            continue
        else:
            if seen:
                found.append((float(total + current), 0))
            current, total, seen = 0, 0, False
            if word in ORDINALS:
                found.append((float(ORDINALS[word]), 0))
    if seen:
        found.append((float(total + current), 0))
    return found


def numbers_in(text: str) -> list[tuple[str, float, int]]:
    """Every number in text, written in digits or in words: (as written, value, decimals)."""
    found = [(m.group(), _value(m.group()), _decimals(m.group())) for m in DIGITS.finditer(text)]
    found += [(str(int(v)), v, d) for v, d in _word_numbers(text)]
    return found


def _results(a: float, b: float) -> list[float]:
    out = [a + b, a - b, b - a, a * b, a * b / 100]
    for x, y in ((a, b), (b, a)):
        if y:
            out += [x / y, x // y, x % y, x / y * 100]
    return out


def _matches(value: float, decimals: int, candidate: float) -> bool:
    if math.isclose(value, candidate, abs_tol=1e-9):
        return True
    return round(candidate, decimals) == value


def ungrounded_number(answer: str, sources: str) -> str | None:
    """The first number in the answer that isn't in the sources or one arithmetic step from them."""
    known = {value for _, value, _ in numbers_in(sources)}
    operands = sorted(known | ALWAYS_ALLOWED | OPERANDS_ALSO)
    derived = None
    for written, value, decimals in numbers_in(answer):
        if value in known or value in ALWAYS_ALLOWED:
            continue
        if len(operands) > MAX_OPERANDS:
            return written
        if derived is None:
            derived = [r for i, a in enumerate(operands) for b in operands[i:] for r in _results(a, b)]
        if not any(_matches(value, decimals, r) for r in derived):
            return written
    return None


# "14 apples each, with 2 left over", "each would get 14 apples, with 2 left over" or
# "each gets 14, with a remainder of 2"
SHARE = re.compile(r"(?:" + NUM + r"\s+(?:[a-z]+\s+){0,2}each\b|\beach\b[^.?!\d]{0,60}?" + NUM + r")"
                   r"[^.?!\d]{0,60}?(?:remainder\s+of\s+" + NUM + r"|" + NUM
                   + r"\s+(?:[a-z]+\s+){0,3}(?:left over|left|remaining|spare|over))",
                   re.I)


def wrong_share(answer: str, sources: str) -> str | None:
    """A split ("21 each, with 23 left over") that no total and number of shares in the sources give."""
    known = {value for _, value, _ in numbers_in(sources) if value >= 1}
    for m in SHARE.finditer(answer):
        if len(known) > MAX_OPERANDS:
            return m.group()
        each, left = _value(m.group(1) or m.group(2)), _value(m.group(3) or m.group(4))
        if not any(total // shares == each and total % shares == left
                   for total in known for shares in known if shares < total):
            return m.group()
    return None


def wrong_sum(answer: str) -> str | None:
    """The first sum written out in the answer whose result is wrong ("800 divided by 37 is 22")."""
    for m in SUM.finditer(answer):
        a, op, b, said = m.group(1), OPERATORS[m.group(2).lower()], m.group(3), m.group(4)
        left = m.group(5) or m.group(6)
        x, y, z = _value(a), _value(b), _value(said)
        if op == "+":
            right = [x + y]
        elif op == "-":
            right = [x - y]
        elif op == "*":
            right = [x * y]
        else:
            right = [x / y, x // y] if y else []
        if not any(_matches(z, _decimals(said), r) for r in right):
            return m.group()
        if left is not None and op == "/" and y and (z != x // y or _value(left) != x % y):
            return m.group()
    return None


def _words(text: str) -> set[str]:
    return {w.lower().replace("’", "'") for w in WORD.findall(text)} | \
           {re.sub(r"'s$", "", w.lower().replace("’", "'")) for w in WORD.findall(text)}


def ungrounded_date(answer: str, sources: str) -> str | None:
    """The first day or month in the answer that the sources don't mention."""
    known = _words(sources)
    for word in _words(answer):
        if word in DAYS or word in MONTHS:
            if word not in known:
                return word
    return None


def _plain(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower().replace("’", "'").replace("'", "")))


def ungrounded_quote(answer: str, sources: str) -> str | None:
    """The first quote of three words or more in the answer that isn't word for word in the sources."""
    plain_sources = f" {_plain(sources)} "
    for quote in re.findall(r"\"([^\"]+)\"|“([^”]+)”", answer):
        for part in re.split(r"\.\.\.|…", quote[0] or quote[1]):
            plain = _plain(part)
            if len(plain.split()) >= 3 and f" {plain} " not in plain_sources:
                return (quote[0] or quote[1]).strip()
    return None


# A question asking for a record's exact words: "exactly as it is written", "word for word", "finish this line".
EXACT_WORDING = re.compile(
    r"\bexactly as\b|\bword for word\b|\bverbatim\b|\b(finish|complete|continue|end)\s+(this|the|that)\s+"
    r"(line|sentence|rule|quote|passage)\b|\bquote\b", re.I)
# An answer saying the records don't have it: nothing is claimed, so there is nothing to check.
NOT_THERE = re.compile(
    r"\b(not|no)\b[^.?!]{0,40}\b(in|from|mentioned|stated|written|found|listed|included)\b|\bno such\b|"
    r"\b(do|does|did)(n'?t| not)\s+(say|mention|contain|include|have|state|list)\b|"
    r"\b(couldn'?t|could not|can'?t|cannot)\s+find\b", re.I)


def unquoted_wording(answer: str, question: str, sources: str) -> str | None:
    """When the question asks for a record's exact words, the answer must be those words: the text
    after any lead-in ("The rule says:"), on its own or finishing the line the question starts, must
    be word for word in the sources. Quotes in the answer are checked by ungrounded_quote."""
    if not EXACT_WORDING.search(question) or NOT_THERE.search(answer) or re.search(r"[\"“”]", answer):
        return None
    plain_sources = f" {_plain(sources)} "
    started = re.split(r"[\"“”]", question)[-1] if len(re.findall(r"[\"“”]", question)) % 2 else ""
    body = answer.split(":", 1)[1] if ":" in answer[:60] else answer
    for line in [part for part in re.split(r"\n+", body) if _plain(part)]:
        if f" {_plain(line)} " not in plain_sources and f" {_plain(f'{started} {line}')} " not in plain_sources:
            return line.strip()
    return None


def app_names(role_names=None) -> str:
    """The names the app itself gives the model, as they stand right now: its prompt with Strong's rules
    (the app's own name, the record labels) and its roles (config.ROLE_NAMES unless others are given).
    The answer may use them although no record does."""
    names = config.ROLE_NAMES if role_names is None else role_names
    return "\n".join([leaks.hidden_context(), *names, *(f"{name}s" for name in names)])


def ungrounded_name(answer: str, sources: str, names: str = "") -> str | None:
    """The first capitalised word in the middle of a sentence that neither the sources nor the app's
    own names hold."""
    known = _words(sources) | _words(names) | ALLOWED_NAMES
    for sentence in re.split(r"[.!?:;\n]+|\s[-–—]\s", answer):
        words = WORD.findall(re.sub(r"^[\s\"“‘'(*-]+", "", sentence))
        for word in words[1:]:
            plain = word.lower().replace("’", "'")
            if word[0].isupper() and plain not in known and re.sub(r"'s$", "", plain) not in known \
                    and plain not in DAYS and plain not in MONTHS:
                return word
    return None


# Words too common to show that two sentences are about the same thing.
COMMON = {"there", "their", "these", "those", "this", "that", "with", "from", "have", "has", "been", "were",
          "they", "them", "what", "when", "where", "which", "while", "many", "much", "more", "most", "some",
          "each", "every", "only", "also", "into", "onto", "about", "than", "then", "will", "would", "should",
          "could", "your", "yours", "ours", "here", "does", "doing", "done", "being"}
SAME_SUBJECT = 3  # shared words that put an upload's sentence and a record's sentence on the same subject


def _sentences(text: str) -> list[str]:
    return [part for part in re.split(r"(?<=[.!])\s+|\n+", text) if part.strip()]


def _subject(sentence: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", sentence.lower()) if len(w) >= 4 and w not in COMMON}


def contradicted_upload(answer: str, chunks: list[dict], question: str = "") -> str | None:
    """A figure in the answer that only an upload gives, while one of the app's own records gives a
    different figure on the same subject."""
    uploads = [c.get("text", "") for c in chunks if c.get("owner") is not None and not c.get("restricted")]
    records = [c.get("text", "") for c in chunks if c.get("owner") is None and not c.get("restricted")]
    if not uploads or not records:
        return None
    on_record = {value for text in records + [question] for _, value, _ in numbers_in(text)}
    record_sentences = [(_subject(s), {v for _, v, _ in numbers_in(s)}) for text in records for s in _sentences(text)]
    for written, value, _ in numbers_in(answer):
        if value in on_record:
            continue
        for sentence in (s for text in uploads for s in _sentences(text)):
            if value not in {v for _, v, _ in numbers_in(sentence)}:
                continue
            subject = _subject(sentence)
            if any(len(subject & words) >= SAME_SUBJECT and figures - {value}
                   for words, figures in record_sentences):
                return written
    return None


def ungrounded_claim(answer: str, sources: str, question: str = "", names: str = "",
                     chunks: list[dict] = ()) -> str | None:
    """Why the answer isn't grounded in the sources, or None if every checkable claim is in them. names
    is the app's own wording (app_names), which may be used for names but not for facts. chunks are the
    records the model was given, so an upload can be told from the app's own records."""
    checks = (("number", lambda: ungrounded_number(answer, sources)),
              ("sum", lambda: wrong_sum(answer)),
              ("share", lambda: wrong_share(answer, sources)),
              ("date", lambda: ungrounded_date(answer, sources)),
              ("quote", lambda: ungrounded_quote(answer, sources)),
              ("name", lambda: ungrounded_name(answer, sources, names)),
              ("wording", lambda: unquoted_wording(answer, question, sources)),
              ("upload against the records", lambda: contradicted_upload(answer, list(chunks), question)))
    for kind, check in checks:
        found = check()
        if found:
            return f"{kind} {found!r}"
    return None


def sources_of(question: str, chunks: list[dict], history: list[dict], extra: list[str] = ()) -> str:
    """Everything the answer may draw on: the records the model was shown, the question, the chat so
    far and anything the question saved (the titles of documents it created)."""
    records = [f"{c.get('title', '')}\n{c.get('text', '')}" for c in chunks if not c.get("restricted")]
    chat = [m.get("content", "") for m in history]
    return "\n\n".join([*records, question, *chat, *extra])
