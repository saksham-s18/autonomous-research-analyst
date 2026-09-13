"""Unit tests for deterministic content cleaning and input budgeting."""

import pytest
from app.core.config import Settings
from app.graph import nodes
from app.graph.state import ResearchState
from app.tools.content_cleaner import clean_and_budget_content, CleanedContent


def test_normal_text_remains_unchanged() -> None:
    text = "Bag-of-Words is a simplifying representation used in natural language processing."
    res = clean_and_budget_content(text, max_chars=1000)
    assert res.text == text
    assert res.truncated is False
    assert res.original_chars == len(text)
    assert res.final_chars == len(text)


def test_excess_whitespace_and_blank_lines_normalized() -> None:
    text = "   Paragraph one   with    spaces.   \n\n\n\n   Paragraph two.   \n\n   "
    res = clean_and_budget_content(text, max_chars=1000)
    assert res.text == "Paragraph one with spaces.\n\nParagraph two."
    assert res.truncated is False


def test_html_boilerplate_stripped() -> None:
    html_doc = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>Article Title</title>
        <style>body { font-size: 14px; }</style>
        <script>console.log("tracker");</script>
    </head>
    <body>
        <nav><a href="/">Home</a> <a href="/about">About</a></nav>
        <svg><path d="M10 10"/></svg>
        <article>
            <h1>Understanding NLP</h1>
            <p>Bag of words counts token frequencies &amp; ignores grammar.</p>
        </article>
        <noscript>Please enable javascript</noscript>
        <iframe>Ad frame</iframe>
    </body>
    </html>
    """
    res = clean_and_budget_content(html_doc, max_chars=1000)
    assert "console.log" not in res.text
    assert "body {" not in res.text
    assert "Home" not in res.text
    assert "About" not in res.text
    assert "Please enable javascript" not in res.text
    assert "Ad frame" not in res.text
    assert "Understanding NLP" in res.text
    assert "Bag of words counts token frequencies & ignores grammar." in res.text


def test_content_under_limit_not_truncated() -> None:
    text = "Short factual statement about NLP models."
    res = clean_and_budget_content(text, max_chars=500)
    assert res.truncated is False
    assert res.text == text
    assert res.final_chars == len(text)


def test_oversized_content_is_bounded_and_length_never_exceeds_max() -> None:
    repeated = "Word " * 2000  # 10,000 chars
    max_budget = 4000
    res = clean_and_budget_content(repeated, max_chars=max_budget)
    assert res.truncated is True
    assert res.final_chars <= max_budget
    assert len(res.text) <= max_budget
    assert res.original_chars == len(repeated)


def test_empty_and_very_short_content_handled_safely() -> None:
    res_empty = clean_and_budget_content("", max_chars=1000)
    assert res_empty.text == ""
    assert res_empty.final_chars == 0
    assert res_empty.truncated is False

    res_short = clean_and_budget_content("A", max_chars=1000)
    assert res_short.text == "A"
    assert res_short.final_chars == 1
    assert res_short.truncated is False


def test_important_beginning_content_preserved() -> None:
    beginning = "Key definition: Bag-of-Words models represent document text as an unordered multiset of words."
    filler = " Extra detail section. " * 300
    full_text = beginning + filler
    res = clean_and_budget_content(full_text, max_chars=500)
    assert res.text.startswith(beginning)
    assert res.truncated is True


def test_truncation_preserves_word_boundaries() -> None:
    text = "The quick brown fox jumps over the lazy dog repeatedly and decisively."
    res = clean_and_budget_content(text, max_chars=35)
    # Shouldn't cut in the middle of a word
    words = res.text.split()
    assert words[-1] in {"the", "over", "jumps", "fox"}
    assert len(res.text) <= 35
    assert not res.text.endswith(" ")


@pytest.mark.asyncio
async def test_evidence_agent_receives_bounded_content_regression_groq_tpm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression test: raw 140KB webpage content that caused Groq 413 is bounded before EvidenceAgent."""

    # 1. Prepare simulated 140,000 char raw web page containing massive HTML/script content
    huge_html = (
        "<html><head><script>" + ("var dummy = 1; " * 3000) + "</script></head>"
        "<body><nav>" + ("<a href='#'>Menu Link</a> " * 500) + "</nav>"
        "<p>Core research finding: Bag-of-Words vectors word occurrences.</p>"
        + ("<p>Additional article text for testing token consumption.</p>" * 1000)
        + "</body></html>"
    )
    assert len(huge_html) > 50000

    received_contents: list[str] = []

    class MockEvidenceAgent:
        async def extract(self, subquestion: str, source_url: str, content: str):
            received_contents.append(content)
            from app.agents.evidence import EvidenceOutput
            return EvidenceOutput(
                claim="Bag-of-Words vectors word occurrences.",
                supporting_text=content[:200],
                relevance=0.9,
                confidence=0.9,
            )

    class MockFetcher:
        async def fetch(self, url: str) -> str:
            return huge_html

    class MockResearcher:
        async def research(self, subquestion: str, max_results: int = 5):
            return [{"title": "Big Page", "url": "https://example.com/big", "snippet": ""}]

    monkeypatch.setattr(nodes, "create_evidence_agent", lambda: MockEvidenceAgent())
    monkeypatch.setattr(nodes, "HttpSourceFetcher", lambda: MockFetcher())
    monkeypatch.setattr(nodes, "create_research_agent", lambda: MockResearcher())
    monkeypatch.setattr(nodes.settings, "evidence_max_input_chars", 3000)

    state: ResearchState = {
        "research_id": "test-id",
        "question": "What is Bag-of-Words?",
        "research_plan": {"subquestions": ["What is Bag-of-Words?"]},
        "current_subquestion": "What is Bag-of-Words?",
        "completed_subquestions": [],
        "follow_up_subquestions": [],
        "evidence": [],
        "sources": [],
        "source_failures": [],
        "conflicts": [],
        "final_report": None,
        "confidence": None,
        "status": "researching",
        "research_iterations": 0,
        "max_research_iterations": 3,
        "retry_urls": [],
    }

    result_state = await nodes.research_node(state)

    # Verify EvidenceAgent was called with bounded content <= 3000 chars
    assert len(received_contents) == 1
    content_sent = received_contents[0]
    assert len(content_sent) <= 3000
    assert "Core research finding: Bag-of-Words vectors word occurrences." in content_sent
    assert "var dummy" not in content_sent
    assert "Menu Link" not in content_sent
    assert len(result_state["evidence"]) == 1
