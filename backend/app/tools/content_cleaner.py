"""Deterministic content cleaner and budgeter for source text and HTML."""

import html
import re
from dataclasses import dataclass
from html.parser import HTMLParser


@dataclass(frozen=True)
class CleanedContent:
    """Result of cleaning and budgeting source content."""

    text: str
    original_chars: int
    cleaned_chars: int
    final_chars: int
    truncated: bool


class _HTMLTextExtractor(HTMLParser):
    """Extract plain text from HTML, stripping scripts, styles, and navigation."""

    def __init__(self) -> None:
        super().__init__()
        self.skip_tags = {
            "script",
            "style",
            "noscript",
            "svg",
            "head",
            "iframe",
            "nav",
        }
        self.in_skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower in self.skip_tags:
            self.in_skip += 1
        elif tag_lower in {
            "p",
            "div",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "li",
            "br",
            "article",
            "section",
            "tr",
        }:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in self.skip_tags:
            self.in_skip = max(0, self.in_skip - 1)
        elif tag_lower in {
            "p",
            "div",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "li",
            "article",
            "section",
            "tr",
        }:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.in_skip == 0:
            self.parts.append(data)


def clean_and_budget_content(
    content: str,
    max_chars: int = 4000,
) -> CleanedContent:
    """Deterministically clean content and enforce maximum input size.

    Strips HTML markup and scripts when present, normalizes whitespace and
    empty lines, unescapes entities, and bounds the output length at word
    boundaries.
    """
    if not content:
        return CleanedContent(
            text="",
            original_chars=0,
            cleaned_chars=0,
            final_chars=0,
            truncated=False,
        )

    original_chars = len(content)

    # Detect if content contains HTML tags
    if re.search(r"<[a-zA-Z][^>]*>", content):
        parser = _HTMLTextExtractor()
        try:
            parser.feed(content)
            extracted = "".join(parser.parts)
        except Exception:
            # Fallback: strip tags via regex if parser encounters malformed edge-case
            extracted = re.sub(r"<[^>]+>", " ", content)
    else:
        extracted = content

    # Decode HTML entities (&amp; -> &, &quot; -> ", etc.)
    unescaped = html.unescape(extracted)

    # Normalize horizontal whitespace per line and drop excessive empty lines
    lines: list[str] = []
    for line in unescaped.splitlines():
        cleaned_line = re.sub(r"[ \t\r\f\v]+", " ", line).strip()
        if cleaned_line:
            lines.append(cleaned_line)

    cleaned_text = "\n\n".join(lines)
    cleaned_chars = len(cleaned_text)

    # Apply input budget
    if cleaned_chars <= max_chars:
        return CleanedContent(
            text=cleaned_text,
            original_chars=original_chars,
            cleaned_chars=cleaned_chars,
            final_chars=cleaned_chars,
            truncated=False,
        )

    # Bounded truncation: cut at the nearest whitespace before max_chars if available
    cutoff = cleaned_text.rfind(" ", 0, max_chars)
    if cutoff > max_chars - 100 and cutoff > 0:
        bounded_text = cleaned_text[:cutoff].rstrip()
    else:
        bounded_text = cleaned_text[:max_chars].rstrip()

    return CleanedContent(
        text=bounded_text,
        original_chars=original_chars,
        cleaned_chars=cleaned_chars,
        final_chars=len(bounded_text),
        truncated=True,
    )
