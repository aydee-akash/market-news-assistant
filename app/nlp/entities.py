"""Find which companies an article (or a sentence) is about.

Rules (no sample data is hard-coded; everything comes from /v1/companies):
- Full company name or ticker  -> strong match.
- Alias                        -> weak match. Used only if the alias belongs to exactly
  one company AND the article reads like business news. "Nimbus clouds bring rain"
  does not match Nimbus Grid.
- An alias shared by several companies ("Zentara" for Zentara Foods and Zentara
  Finance) never decides on its own; only a full name does.
"""
import re
from dataclasses import dataclass, field

_BUSINESS_WORDS = re.compile(
    r"\b(compan(y|ies)|shares?|stock|profit|revenue|sales|results?|quarter|crore|lakh|rs|inr|"
    r"order|deal|contract|recall|acqui\w*|merger|stake|ceo|board|investors?|market|regulat\w*|"
    r"probe|plant|factory|employees|layoffs?|lay off|launch\w*|client|customers?|units|"
    r"listed|ipo|dividend|earnings|business|firm|munafa|kampani)\b",
    re.IGNORECASE,
)


@dataclass
class CompanyIndex:
    companies: list[dict]
    strong: dict[str, list[re.Pattern]] = field(default_factory=dict)  # ticker -> patterns
    weak: dict[str, list[tuple[str, re.Pattern]]] = field(default_factory=dict)  # ticker -> (alias, pattern)
    alias_owners: dict[str, set[str]] = field(default_factory=dict)  # lowercase alias -> tickers

    @classmethod
    def build(cls, companies: list[dict]) -> "CompanyIndex":
        idx = cls(companies=companies)
        for c in companies:
            for alias in c.get("aliases", []):
                idx.alias_owners.setdefault(alias.lower().strip(), set()).add(c["ticker"])
        for c in companies:
            t = c["ticker"]
            idx.strong[t] = [
                _word_re(c["name"], ignore_case=True),
                _word_re(t, ignore_case=False),  # tickers must be upper case: "KOVM"
            ]
            weak = []
            for alias in c.get("aliases", []):
                if alias.lower() == c["name"].lower():
                    continue
                # Case-sensitive: "Nimbus" the brand, not "nimbus" the cloud.
                weak.append((alias, _word_re(alias, ignore_case=False)))
            idx.weak[t] = weak
        return idx

    def strong_hits(self, text: str) -> set[str]:
        return {t for t, pats in self.strong.items() if any(p.search(text) for p in pats)}

    def weak_hits(self, text: str) -> dict[str, set[str]]:
        """ticker -> aliases found (only aliases that are not shared)."""
        out: dict[str, set[str]] = {}
        for t, pats in self.weak.items():
            for alias, p in pats:
                if p.search(text):
                    out.setdefault(t, set()).add(alias)
        return out

    def article_companies(self, headline: str, sentences: list[str]) -> set[str]:
        text = headline + " . " + " ".join(sentences)
        found = self.strong_hits(text)
        if _BUSINESS_WORDS.search(text):
            for t, aliases in self.weak_hits(text).items():
                if t in found:
                    continue
                if any(len(self.alias_owners.get(a.lower(), set())) == 1 for a in aliases):
                    found.add(t)
        return found

    def sentence_companies(self, sentence: str, candidates: set[str]) -> set[str]:
        """Companies (among the article's companies) named in one sentence."""
        hits = self.strong_hits(sentence) & candidates
        for t, aliases in self.weak_hits(sentence).items():
            if t not in candidates or t in hits:
                continue
            owners = set().union(*(self.alias_owners.get(a.lower(), set()) for a in aliases))
            # A shared alias in a sentence points to whichever owner the article is about.
            if len(owners & candidates) == 1:
                hits.add(t)
        return hits


def _word_re(phrase: str, ignore_case: bool) -> re.Pattern:
    words = [re.escape(w) for w in phrase.split()]
    body = r"\s+".join(words)
    return re.compile(rf"(?<![\w]){body}(?![\w])", re.IGNORECASE if ignore_case else 0)
