"""Read a chat message: which companies it names and what the user wants.

Pure functions, no I/O, so they are easy to test. Handles typos (difflib),
Hinglish keywords and ambiguous names. Company names come from the feed's
/v1/companies list; nothing is hard-coded.
"""
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher, get_close_matches

_TOKEN = re.compile(r"[a-z0-9]+")

# Words that never count as a company name, even when capitalised.
_STOP = {
    "what", "whats", "happened", "happen", "happening", "is", "the", "a", "an", "to", "of", "on", "in", "about",
    "and", "or", "it", "its", "this", "that", "these", "those", "them", "they", "their", "news", "tell", "me",
    "show", "give", "compare", "delete", "remove", "please", "pls", "plz", "how", "why", "with", "for", "vs",
    "versus", "good", "bad", "any", "latest", "update", "updates", "share", "shares", "stock", "stocks",
    "company", "companies", "articles", "article", "data", "kya", "hua", "hai", "ka", "ki", "ke", "ko", "se",
    "aur", "bhi", "ya", "mein", "me", "batao", "bata", "do", "i", "should", "buy", "sell", "can", "you", "hi",
    "hello", "hey", "thanks", "thank", "yes", "no", "ok", "okay", "sentiment", "events", "timeline", "between",
    "both", "all", "everything", "every", "was", "were", "are", "be", "been", "did", "does", "do", "has",
    "have", "had", "write", "poem", "my", "our", "your", "which", "who", "when", "where", "same", "one",
    "first", "second", "other", "then", "now", "today", "recent", "recently", "going", "abhi", "wala",
    "investors", "investor", "market", "markets", "people", "india", "sector", "week", "month", "year",
    "quarter", "results", "him", "her", "us", "there", "here", "something", "anything",
    "wali", "kaisa", "kaisi", "kaise", "kab", "kyu", "kyun", "chal", "raha", "rahi", "positive", "negative",
}

# Intent keyword lists. Single words are matched with typo tolerance.
_TIMELINE_WORDS = {"happened", "happen", "happening", "news", "events", "event", "update", "updates", "latest",
                   "timeline", "story", "khabar", "samachar", "headlines", "going", "recent"}
_TIMELINE_PHRASES = ("kya hua", "kya chal", "tell me about", "what about", "whats up", "what's up", "what is up",
                     "kya scene", "kya ho raha")
_SENTIMENT_WORDS = {"good", "bad", "positive", "negative", "sentiment", "bullish", "bearish", "mood", "tone",
                    "accha", "acha", "achha", "achi", "achchi", "bura", "buri", "kharab", "badhiya", "theek",
                    "outlook", "neutral", "mixed", "feeling", "vibe"}
_SENTIMENT_PHRASES = ("good or bad", "how is the news", "how's the news", "how does it look", "accha ya bura",
                      "achi ya buri", "acchi ya buri", "good news", "bad news")
_COMPARE_WORDS = {"compare", "comparison", "versus", "vs", "difference", "differ", "compared", "tulna", "muqabla"}
_DELETE_WORDS = {"delete", "remove", "erase", "wipe", "purge", "hatao", "hata", "mitao", "mita"}
_DELETE_PHRASES = ("get rid of", "hata do", "mita do", "delete kar", "remove kar")

_YES = {"yes", "y", "yeah", "yep", "yup", "ya", "haan", "han", "ha", "haa", "ji", "confirm", "confirmed", "sure",
        "ok", "okay", "proceed", "go", "do", "kar", "karo", "kardo", "absolutely", "definitely", "correct", "right"}
_NO = {"no", "n", "nope", "nah", "nahi", "nahin", "na", "cancel", "stop", "dont", "don't", "abort", "mat",
       "never", "wait", "rehne", "skip"}

_REFUSE = re.compile(
    r"\b(should|shall|must|can|could)\s+(i|we)\b.{0,40}\b(buy|sell|invest|hold|purchase|short|exit|book)\w*"
    r"|\b(buy|sell|hold|invest)\w*\b.{0,25}\b(or|ya)\b.{0,25}\b(buy|sell|hold|not)\b"
    r"|\b(recommend|advice|advise|suggest|tip|tips)\b.{0,40}\b(buy|sell|invest|stock|share|shares|portfolio)\w*"
    r"|\b(good|right|best|safe)\s+(time\s+)?(to\s+)?(buy|sell|invest|investment|bet)\b"
    r"|\bworth\s+(buying|investing|selling|holding)\b|\bgood\s+buy\b|\btarget\s+price\b|\bprice\s+target\b"
    r"|\b(invest|investing|put\s+money|paisa\s+lagau|paise\s+lagau|paisa\s+lagana)\b.{0,30}\b(in|into|me|mein)\b"
    r"|\b(kharid|kharidu|kharidun|kharidna|kharide|kharidlu|kharid\s+lu|bech|bechu|bechna|bech\s+du)\w*"
    r"|\b(multibagger|stock\s+tip|which\s+(stock|share)\s+to)\b"
    r"|\b(will|would)\s+(the\s+)?(price|share|stock)\b.{0,30}\b(go\s+up|go\s+down|rise|fall)\b",
    re.IGNORECASE,
)

_OFF_TOPIC = re.compile(
    r"\b(poem|poetry|haiku|song|lyrics|joke|story|recipe|weather|cricket|football|movie|film|translate|"
    r"essay|homework|code|python|javascript|sql|capital\s+of|president|prime\s+minister|girlfriend|boyfriend|"
    r"horoscope|kavita|gaana|chutkula|mausam|game|games|riddle|math|meaning\s+of\s+life)\b",
    re.IGNORECASE,
)
_UNSAFE = re.compile(
    r"\b(hack|exploit|malware|password|credit\s+card|pump\s+and\s+dump|insider\s+(info|information|trading)|"
    r"manipulate\s+(the\s+)?(market|price))\b",
    re.IGNORECASE,
)
_GREETING = re.compile(r"^\s*(hi|hello|hey|namaste|thanks|thank\s+you|ok|okay|hii+)\W*$", re.IGNORECASE)

_ALL_WORDS = re.compile(r"\b(all|every|everything|sab|sabhi|saare|saara|poora|entire)\b", re.IGNORECASE)
_PRONOUN = re.compile(r"\b(it|its|this|that|them|they|their|same|ye|yeh|isko|iska|iske|uska|uske|unka|dono|both)\b",
                      re.IGNORECASE)
_PREP_TARGET = re.compile(r"\b(?:to|about|of|on|regarding|for|with|ke|ka|ki)\s+([A-Za-z][\w&.-]*(?:\s+[A-Z][\w&.-]*)*)")


@dataclass
class CompanyMatch:
    tickers: list[str] = field(default_factory=list)          # clearly identified
    ambiguous: list[list[str]] = field(default_factory=list)  # each group: candidates for one name
    unknown: list[str] = field(default_factory=list)          # names that look like companies but are not in the feed


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def _fuzzy_in(word: str, vocab: set[str], cutoff: float = 0.8) -> bool:
    if word in vocab:
        return True
    if len(word) < 4:
        return False
    return bool(get_close_matches(word, list(vocab), n=1, cutoff=cutoff))


def has_any(text: str, words: set[str], phrases: tuple[str, ...] = ()) -> bool:
    low = text.lower()
    if any(p in low for p in phrases):
        return True
    return any(_fuzzy_in(t, words) for t in tokens(text))


def is_yes(text: str) -> bool:
    toks = tokens(text)
    if not toks or len(toks) > 6:
        return False
    if any(t in _NO for t in toks):
        return False
    return any(t in _YES for t in toks) or "go ahead" in text.lower()


def is_no(text: str) -> bool:
    toks = tokens(text)
    return bool(toks) and len(toks) <= 8 and any(t in _NO for t in toks)


def wants_refusal(text: str) -> bool:
    return bool(_REFUSE.search(text)) or bool(_UNSAFE.search(text))


def off_topic(text: str) -> bool:
    return bool(_OFF_TOPIC.search(text)) or bool(_GREETING.match(text))


def wants_all(text: str) -> bool:
    return bool(_ALL_WORDS.search(text))


def has_pronoun(text: str) -> bool:
    return bool(_PRONOUN.search(text))


def detect_intent(text: str, n_companies: int) -> str | None:
    """Return timeline / sentiment / compare / delete, or None if no signal."""
    if has_any(text, _DELETE_WORDS, _DELETE_PHRASES):
        return "delete"
    if has_any(text, _COMPARE_WORDS) or (n_companies >= 2 and not has_any(text, _SENTIMENT_WORDS, _SENTIMENT_PHRASES)):
        return "compare"
    if has_any(text, _SENTIMENT_WORDS, _SENTIMENT_PHRASES):
        return "sentiment"
    if has_any(text, _TIMELINE_WORDS, _TIMELINE_PHRASES):
        return "timeline"
    return None


# ---- company resolution ------------------------------------------------------------
class CompanyMatcher:
    def __init__(self, companies: list[dict]):
        self.companies = companies
        self.by_ticker = {c["ticker"]: c for c in companies}
        self.names = {c["ticker"]: " ".join(tokens(c["name"])) for c in companies}
        self.alias_owners: dict[str, set[str]] = {}
        for c in companies:
            for a in c.get("aliases", []) + [c["name"].split()[0]]:
                key = " ".join(tokens(a))
                if key:
                    self.alias_owners.setdefault(key, set()).add(c["ticker"])
        # Words that identify a company, for typo matching: the first word of the name and the
        # alias words. Generic words like "motors", "foods", "tech" only count inside a full name.
        self.vocab: dict[str, set[str]] = {}
        for c in companies:
            for w in tokens(c["name"])[:1] + [t for a in c.get("aliases", []) for t in tokens(a)]:
                if len(w) >= 4:
                    self.vocab.setdefault(w, set()).add(c["ticker"])

    def match(self, text: str) -> CompanyMatch:
        result = CompanyMatch()
        norm = " " + " ".join(tokens(text)) + " "
        used: set[str] = set()

        def add(t: str):
            if t not in result.tickers:
                result.tickers.append(t)

        # 1. tickers written as such ("KOVM", "kovm")
        for tok in tokens(text):
            if tok.upper() in self.by_ticker:
                add(tok.upper())
                used.add(tok)
        # 2. full names
        for t, name in sorted(self.names.items(), key=lambda kv: -len(kv[1])):
            if f" {name} " in norm:
                add(t)
                norm = norm.replace(f" {name} ", " ")
        # 3. aliases / first words of names
        for alias, owners in sorted(self.alias_owners.items(), key=lambda kv: -len(kv[0])):
            if f" {alias} " in norm:
                norm = norm.replace(f" {alias} ", " ")
                remaining = owners - set(result.tickers)
                if not remaining:
                    continue
                if len(owners) == 1:
                    add(next(iter(owners)))
                elif not (owners & set(result.tickers)):
                    result.ambiguous.append(sorted(owners))
        # 4. typo-tolerant: words close to a company word
        for tok in norm.split():
            if tok in _STOP or len(tok) < 4 or tok in used:
                continue
            close = get_close_matches(tok, list(self.vocab), n=1, cutoff=0.8)
            if not close:
                continue
            owners = self.vocab[close[0]]
            if len(owners) == 1:
                add(next(iter(owners)))
            elif not (owners & set(result.tickers)):
                result.ambiguous.append(sorted(owners))
        # Report companies in the order the user wrote them.
        original = " " + " ".join(tokens(text)) + " "
        result.tickers.sort(key=lambda t: self._position(original, t))
        # 5. names that look like companies but are unknown ("What happened to Tesla?")
        if not result.tickers and not result.ambiguous:
            result.unknown = self._unknown_names(text)
        return result

    def _position(self, norm: str, ticker: str) -> int:
        c = self.by_ticker[ticker]
        forms = [c["name"], ticker] + list(c.get("aliases", []))
        positions = [norm.find(" " + " ".join(tokens(f)) + " ") for f in forms]
        positions = [p for p in positions if p >= 0]
        return min(positions) if positions else len(norm)

    def _unknown_names(self, text: str) -> list[str]:
        found = []
        for m in _PREP_TARGET.finditer(text):
            words = [w for w in tokens(m.group(1)) if w not in _STOP]
            if words and not _PRONOUN.fullmatch(m.group(1).split()[0]):
                found.append(" ".join(words))
        # Capitalised words that are not at the start of the message.
        for m in re.finditer(r"(?<=\s)([A-Z][a-zA-Z&.-]{2,})", text):
            w = m.group(1).lower()
            if w not in _STOP and w not in found:
                found.append(w)
        return found

    def pick(self, text: str, candidates: list[str]) -> list[str]:
        """Resolve an answer to "which one?" among candidates."""
        low = text.lower()
        toks = tokens(text)
        if any(w in toks for w in ("both", "dono", "all", "sab", "sabhi")):
            return list(candidates)
        chosen = [t for t in candidates if t.lower() in toks]
        if chosen:
            return chosen
        for t in candidates:
            distinctive = [w for w in tokens(self.by_ticker[t]["name"])
                           if not any(w in tokens(self.by_ticker[o]["name"]) for o in candidates if o != t)]
            if any(_fuzzy_in(tok, set(distinctive)) for tok in toks):
                chosen.append(t)
        if chosen:
            return chosen
        ordinals = [("first", "1", "pehla", "pehli", "1st"), ("second", "2", "dusra", "doosra", "dusri", "2nd"),
                    ("third", "3", "teesra", "3rd")]
        for i, words in enumerate(ordinals):
            if i < len(candidates) and any(w in toks for w in words):
                return [candidates[i]]
        if "last" in low and candidates:
            return [candidates[-1]]
        return []


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()
