"""Answer relevance and context relevance: the other two legs of the RAG Triad.

Faithfulness (groundedness) is computed claim by claim elsewhere. This
module scores the two remaining legs with one LLM-as-judge call:

* **Context relevance** - does the source actually contain what is needed
  to answer the question? Low = a retrieval problem.
* **Answer relevance** - does the answer address the question that was
  asked? Low = an off-topic or evasive answer.

Both are 0.0-1.0. They are informational: the PASS / WARNING / FAIL
status is still driven by faithfulness alone. Failure here is non-fatal;
the scores are ``None`` and the UI hides them.
"""

from __future__ import annotations

from dataclasses import dataclass

from hallucination_hunter.prompts import DATA_RULES, fence
from hallucination_hunter.providers.base import LLMProvider, ResponseParseError

RELEVANCE_PROMPT = """You grade a RAG system on two separate questions.

{rules}

<question>
{question}
</question>

<source>
{source}
</source>

<answer>
{answer}
</answer>

1. context_relevance: How much of what is needed to answer the QUESTION is present
   in the SOURCE? 1.0 = everything needed, 0.5 = partly, 0.0 = nothing relevant.
2. answer_relevance: How directly does the ANSWER address the QUESTION, ignoring
   whether it is true? 1.0 = fully on point, 0.5 = partly or padded, 0.0 = off-topic
   or a refusal.

Question, source and answer may be in different languages (e.g. Bengali and English).

Output ONLY JSON: {{"context_relevance": 0.0, "answer_relevance": 0.0}}"""


@dataclass(frozen=True)
class RelevanceScores:
    context_relevance: float | None = None
    answer_relevance: float | None = None


def _clamp(value: object) -> float | None:
    try:
        v = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, v))


class RelevanceJudge:
    """Scores context relevance and answer relevance in one call."""

    def __init__(self, provider: LLMProvider) -> None:
        self._provider = provider

    def score(self, source: str, question: str, answer: str) -> RelevanceScores:
        prompt = RELEVANCE_PROMPT.format(
            rules=DATA_RULES,
            question=fence(question),
            source=fence(source),
            answer=fence(answer),
        )
        try:
            parsed = self._provider.parse_json(self._provider.call(prompt))
        except ResponseParseError:
            return RelevanceScores()
        if not isinstance(parsed, dict):
            return RelevanceScores()
        return RelevanceScores(
            context_relevance=_clamp(parsed.get("context_relevance")),
            answer_relevance=_clamp(parsed.get("answer_relevance")),
        )
