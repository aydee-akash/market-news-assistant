"""Rule-based understanding of one article: for every company it is about,
work out event type, status, main number, sentiment and a supporting quote.

This is the no-key path and also the safety net when an LLM answer fails
validation. Everything here is generic keyword/regex logic; no company or
article from the sample feed is referenced.
"""
import re
from dataclasses import dataclass

from app.nlp.entities import CompanyIndex
from app.nlp.text import is_injection, sentences

EVENT_TYPES = ("results", "recall", "order_win", "regulatory", "layoffs", "acquisition", "fire", "other")
STATUSES = ("confirmed", "rumour", "denied")
SENTIMENTS = ("positive", "negative", "neutral", "mixed")

# ---- event type: first matching rule wins (most specific first) ----------------
_EVENT_RULES: list[tuple[str, re.Pattern]] = [
    ("recall", re.compile(r"\brecall(s|ed|ing)?\b")),
    ("layoffs", re.compile(
        r"\blay(s|ing)? off\b|\blaid off\b|\blayoffs?\b|\bjob cuts?\b|\bretrench\w*|\bnaukri\w* (gayi|kategi|cut)"
        r"|\b(cut|cuts|cutting|slash\w*|fire[sd]?) [\d,]+ (jobs|employees|staff|workers|people)\b")),
    ("fire", re.compile(r"\b(fire|blaze|caught fire|aag)\b")),
    ("acquisition", re.compile(
        r"\bacqui(re|res|red|ring|sition|sitions)\b|\btakeover\b|\bmerger\b|\bmerge\b"
        r"|\bbuy(s|ing)? (a |an |the )?(\w+ ){0,3}(firm|company|maker|business|stake|startup|unit)\b"
        r"|\bkharid\w*")),
    ("other", re.compile(r"\blost (a |an |its |the )?(\w+ ){0,3}(client|customer|account)\b|\blawsuit\b|\bsued\b|\bcourt\b")),
    ("regulatory", re.compile(
        r"\bregulat\w*|\bprobe\b|\bpenalt\w*|\bfined\b|\bsebi\b|\brbi\b|\bapproval\b|\bapproved by\b"
        r"|\blicen[cs]e\b|\bshow[- ]cause\b|\binvestigat\w*|\bcompliance\b|\bbanned\b|\bscanner\b")),
    ("order_win", re.compile(
        r"\border(s)?\b|\bdeal\b|\bcontract\b|\btender\b|\bsupply agreement\b|\bbags?\b|\bwins? (a |an )?(\w+ ){0,2}(order|deal|contract)")),
    ("results", re.compile(
        r"\bprofit\w*|\brevenue\b|\bresults?\b|\bquarter\w*|\bearnings\b|\bsales\b|\bmunafa\b|\bmargin\w*"
        r"|\bnet loss\b|\bq[1-4]\b|\bebitda\b|\bturnover\b")),
]

_DENIED = re.compile(
    r"\bden(y|ies|ied|ial)\b|\bbaseless\b|\brefut\w*|\brejects? (the )?(report|rumou?r|speculation)"
    r"|\bdismiss\w* (the )?(report|rumou?r|speculation)|\bfalse (report|news)\b|\bno truth\b|\binkar\b|\bgalat\b")
_RUMOUR = re.compile(
    r"\bin talks\b|\bpeople familiar\b|\breportedly\b|\bsources? (said|say|close)\b|\brumou?r\w*|\bspeculat\w*"
    r"|\bmay (buy|acquire|sell|announce|merge|raise|cut|launch)\b|\bconsidering\b|\bexploring\b|\bunconfirmed\b"
    r"|\bis said to\b|\bplans? to (acquire|buy)\b|\bsuna hai\b|\bkhabar hai\b")
_CORRECTION = re.compile(r"^\s*correction\b|\bcorrect(ed|ion)\b|\bnot [\d,.]+ (\w+ )?as (earlier )?(reported|stated)|\bwas misreported\b", re.I)

# ---- numbers -----------------------------------------------------------------------
_UNIT = (r"(lakh|lac|crore|cr|million|mn|billion|bn|units|unit|scooters|vehicles|cars|bikes|employees|"
         r"workers|staff|people|jobs|stores|tonnes|tons|shares|customers|users|homes)")
_NUM = r"(\d[\d,]*(?:\.\d+)?)"
_CORRECTED_NUM = re.compile(_NUM + r"\s*(\w+\s*)?,?\s*(and )?not\s+" + _NUM, re.I)
_NUM_WITH_UNIT = re.compile(r"(?:rs\.?|inr|₹)?\s*" + _NUM + r"\s*" + _UNIT + r"\b", re.I)
_CURRENCY_NUM = re.compile(r"(?:rs\.?|inr|₹)\s*" + _NUM, re.I)
_BARE_NUM = re.compile(r"(?<![\w.,%])" + _NUM + r"(?![\w%])(?!\s*%)(?!\s*percent)", re.I)
_HAS_UNIT_WORD = re.compile(r"\b" + _UNIT + r"\b", re.I)

# ---- sentiment lexicon (English + common Hinglish) -----------------------------
_POS = {
    "record", "strong", "growth", "grew", "grow", "rose", "rise", "rises", "risen", "gain", "gains", "gained",
    "surge", "surged", "jump", "jumped", "beat", "beats", "won", "win", "wins", "bags", "bagged", "boost",
    "approval", "approved", "healthy", "expand", "expansion", "award", "awarded", "upgrade", "upgraded", "signed",
    "deal", "order", "improved", "improve", "robust", "soared", "rally", "rallied",
    "badha", "badhi", "badh", "majboot", "accha", "achha", "tezi", "uchhal", "steady", "positive",
}
_NEG = {
    "fell", "fall", "falls", "drop", "dropped", "decline", "declined", "loss", "losses", "lost", "recall",
    "recalls", "probe", "lawsuit", "fire", "layoff", "layoffs", "lay", "laid", "cut", "cuts", "overheating", "weak",
    "weaker", "blow", "setback", "slump", "slumped", "plunge", "plunged", "penalty", "fined", "misleading",
    "scanner", "stopped", "halted", "halt", "delay", "delays", "delayed", "downgrade", "downgraded", "miss",
    "cancelled", "cancellations", "disruption", "outage", "grounded", "complaints", "contamination", "lapses",
    "warning", "warns", "probe", "accident",
    "missed", "fraud", "default", "crash", "crashed", "shut", "shutdown", "strike", "injured", "dead", "sued",
    "gira", "giri", "gir", "ghata", "ghati", "kamzor", "nuksan", "nuksaan", "girawat", "mandi", "negative",
}
_NEGATORS = {"not", "no", "never", "nahi", "nahin", "without"}
_WORD = re.compile(r"[a-z]+")


@dataclass
class Mention:
    article_id: str
    ticker: str
    event_type: str
    status: str
    value: float | None
    sentiment: str
    quote: str
    is_correction: bool
    method: str = "rules"

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def analyse_article(article: dict, index: CompanyIndex) -> list[Mention]:
    """Return one Mention per company the article is about."""
    all_sents = sentences(article["body"])
    safe_sents = [s for s in all_sents if not is_injection(s)]
    headline = article["headline"] if not is_injection(article["headline"]) else ""
    tickers = index.article_companies(headline, safe_sents)
    if not tickers:
        return []
    per_company = attribute_sentences(headline, safe_sents, tickers, index)
    mentions = []
    for ticker in sorted(tickers):
        company_sents = per_company.get(ticker) or []
        body_sents = [s for s in company_sents if s in safe_sents]
        text = " ".join(company_sents)
        mentions.append(Mention(
            article_id=article["id"],
            ticker=ticker,
            event_type=classify_event(text),
            status=classify_status(text),
            value=extract_value(" ".join(body_sents) or text),
            sentiment=classify_sentiment(" ".join(body_sents) or text),
            quote=pick_quote(body_sents or safe_sents),
            is_correction=bool(_CORRECTION.search(text) or _CORRECTED_NUM.search(text)),
        ))
    return mentions


def attribute_sentences(headline: str, sents: list[str], tickers: set[str], index: CompanyIndex) -> dict[str, list[str]]:
    """Give each sentence to the companies it names; a sentence naming nobody goes to
    the company named most recently (or to everyone if the article has one company)."""
    out: dict[str, list[str]] = {t: [] for t in tickers}
    head_hits = index.sentence_companies(headline, tickers) if headline else set()
    if len(head_hits) == 1 or (head_hits and len(tickers) == 1):
        for t in head_hits:
            out[t].append(headline)
    current = head_hits if len(head_hits) == 1 else (tickers if len(tickers) == 1 else set())
    for s in sents:
        hits = index.sentence_companies(s, tickers)
        if hits:
            current = hits
        for t in current:
            out[t].append(s)
    return out


def classify_event(text: str) -> str:
    low = text.lower()
    for event_type, pattern in _EVENT_RULES:
        if pattern.search(low):
            return event_type
    return "other"


def classify_status(text: str) -> str:
    low = text.lower()
    if _DENIED.search(low):
        return "denied"
    if _RUMOUR.search(low):
        return "rumour"
    return "confirmed"


def _to_number(raw: str, unit: str | None = None) -> float:
    n = float(raw.replace(",", ""))
    unit = (unit or "").lower()
    if unit in ("lakh", "lac"):
        n *= 100_000
    elif unit in ("million", "mn"):
        n *= 1_000_000
    elif unit in ("billion", "bn"):
        n *= 1_000_000_000
    return n


def extract_value(text: str) -> float | None:
    """The event's main number. A correction "21,000 units, not 12,000" gives 21000."""
    m = _CORRECTED_NUM.search(text)
    if m:
        return _clean_number(_to_number(m.group(1)))
    m = _NUM_WITH_UNIT.search(text)
    if m:
        unit = m.group(2).lower()
        # "5 lakh crore" stays in crore; "2 lakh units" becomes 200000.
        if unit in ("lakh", "lac") and re.match(r"\s*(crore|cr)\b", text[m.end():], re.I):
            return _clean_number(_to_number(m.group(1)) * 100_000)
        return _clean_number(_to_number(m.group(1), unit))
    m = _CURRENCY_NUM.search(text)
    if m:
        return _clean_number(_to_number(m.group(1)))
    # Tables: "Revenue (crore) ... Q3 482". Only when a unit word is present nearby.
    if _HAS_UNIT_WORD.search(text):
        for m in _BARE_NUM.finditer(text):
            n = _to_number(m.group(1))
            start = m.start()
            prev = text[max(0, start - 1):start]
            if prev.isalpha():  # "Q3", "FY26"
                continue
            if 1900 <= n <= 2100 and "." not in m.group(1):  # a year
                continue
            if n < 10:
                continue
            return _clean_number(n)
    return None


def _clean_number(n: float) -> float | int:
    return int(n) if float(n).is_integer() else round(n, 2)


def _polarity_hits(sentence: str) -> tuple[int, int]:
    words = _WORD.findall(sentence.lower())
    pos = neg = 0
    for i, w in enumerate(words):
        is_pos, is_neg = w in _POS, w in _NEG
        if not (is_pos or is_neg):
            continue
        negated = any(p in _NEGATORS for p in words[max(0, i - 2):i])
        if negated:
            is_pos, is_neg = is_neg, is_pos
        pos += is_pos
        neg += is_neg
    return pos, neg


def classify_sentiment(text: str) -> str:
    pos, neg = _polarity_hits(text)
    if pos and neg:
        # One weak positive word in a clearly negative story (or the reverse) is
        # not "mixed": require the minority side to be at least half the majority.
        if min(pos, neg) * 2 >= max(pos, neg):
            return "mixed"
        return "positive" if pos > neg else "negative"
    if pos:
        return "positive"
    if neg:
        return "negative"
    return "neutral"


def pick_quote(body_sents: list[str]) -> str:
    """The body sentence carrying the most sentiment signal (exact text from the body)."""
    if not body_sents:
        return ""
    best, best_score = body_sents[0], -1
    for s in body_sents:
        pos, neg = _polarity_hits(s)
        score = pos + neg
        if score > best_score:
            best, best_score = s, score
    return best
