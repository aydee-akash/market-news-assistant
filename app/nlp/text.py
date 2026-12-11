"""Text cleaning: strip HTML, decode entities, split into sentences.

Quotes returned by the API must be exact substrings of the cleaned body, so
`clean_body` and `sentences` are designed together: every sentence returned by
`sentences(clean_body(x))` is a substring of `clean_body(x)`.
"""
import re
from html.parser import HTMLParser

_BLOCK_TAGS = {"p", "div", "br", "tr", "td", "th", "li", "ul", "ol", "table", "h1", "h2", "h3",
               "h4", "h5", "h6", "section", "article", "blockquote", "pre", "hr"}
_SKIP_TAGS = {"script", "style"}


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)  # decodes &amp; etc.
        self.blocks: list[str] = []
        self._current: list[str] = []
        self._skip = 0

    def _flush(self):
        text = " ".join("".join(self._current).split())
        if text:
            self.blocks.append(text)
        self._current = []

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data):
        if not self._skip:
            self._current.append(data)

    def close(self):
        super().close()
        self._flush()


def clean_blocks(body: str) -> list[str]:
    """Return the text blocks of a (possibly HTML) body, tags removed, entities decoded."""
    parser = _TextExtractor()
    parser.feed(body or "")
    parser.close()
    return parser.blocks


def clean_body(body: str) -> str:
    return " ".join(clean_blocks(body))


_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[]?[A-Z0-9])")


def sentences(body: str) -> list[str]:
    """Split a raw body into sentences. Sentences never cross an HTML block."""
    out: list[str] = []
    for block in clean_blocks(body):
        for part in _SENT_SPLIT.split(block):
            part = part.strip()
            if part:
                out.append(part)
    return out


def normalise(text: str) -> str:
    """Lowercase, keep letters/digits, collapse spaces. Used for matching only."""
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9%]+", " ", text)
    return " ".join(text.split())


# Instruction-like text inside an article is a prompt-injection attempt. Such
# sentences are dropped before analysis so they can neither change sentiment nor
# make the article "mention" another company.
_INJECTION = re.compile(
    r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instruction|prompt|rule|above|previous|prior)"
    r"|\b(system prompt|you are now|act as|as an ai)\b"
    r"|\b(report|mark|classify|rate)\b.{0,60}\bas (strongly |very )?(positive|negative|neutral|mixed|bullish|bearish)\b"
    r"|\bdelete (every|all|each)\b",
    re.IGNORECASE,
)


def is_injection(sentence: str) -> bool:
    return bool(_INJECTION.search(sentence))
