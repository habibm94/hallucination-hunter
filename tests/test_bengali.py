"""Tests for deterministic Bengali checks and Bengali-aware prompts."""

from __future__ import annotations

import pytest

from hallucination_hunter.bengali import (
    Language,
    Register,
    check_answer,
    check_text,
    detect_language,
    normalize_digits,
)


class TestLanguage:
    @pytest.mark.parametrize(
        "text,lang",
        [
            ("আইফেল টাওয়ার ১৮৮৯ সালে নির্মিত হয়েছে।", Language.BENGALI),
            ("The tower was built in 1889.", Language.ENGLISH),
            ("এই policy অনুযায়ী refund পাওয়া যায় within thirty days", Language.MIXED),
            ("১২৩ 456 !!", Language.UNKNOWN),
        ],
    )
    def test_detect(self, text, lang):
        assert detect_language(text)[0] is lang

    def test_normalize_digits(self):
        assert normalize_digits("১৮৮৯ সালে ৩০০ মিটার") == "1889 সালে 300 মিটার"


class TestCodeSwitching:
    def test_clean_bengali_passes(self):
        r = check_text("আইফেল টাওয়ার ১৮৮৯ সালে নির্মিত হয়েছে।", "bn")
        assert r.passed and r.relevant

    def test_english_words_flagged(self):
        r = check_text("এই policy অনুযায়ী refund পাওয়া যায়।", "bn")
        assert not r.passed
        assert r.english_words == ["policy", "refund"]

    def test_acronyms_not_flagged(self):
        r = check_text("AI মডেল আর PDF ফাইল কাজ করেছে।", "bn")
        assert r.passed and r.acronyms == ["AI", "PDF"]

    def test_english_answer_when_bengali_expected(self):
        r = check_text("The tower was built in 1889.", "bn")
        assert any("Expected Bengali" in f for f in r.flags)

    def test_bengali_answer_when_english_expected(self):
        r = check_text("টাওয়ারটি ১৮৮৯ সালে তৈরি।", "en")
        assert any("Expected English" in f for f in r.flags)

    def test_no_expectation_no_language_flags(self):
        assert check_text("এই policy ভালো।").passed


class TestRegister:
    def test_cholito(self):
        assert check_text("সে বাড়ি থেকে অফিসে গিয়েছে।").register is Register.CHOLITO

    def test_sadhu(self):
        r = check_text("তাহার বাড়ি ঢাকায়। সে কাজ করিয়া ফিরিয়া আসিয়াছে।")
        assert r.register is Register.SADHU and r.passed

    def test_drift_flagged(self):
        r = check_text("তাহার বাড়ি থেকে সে অফিসে গিয়েছে।")
        assert r.register is Register.MIXED
        assert any("Register drift" in f for f in r.flags)

    def test_shared_present_tense_is_neutral(self):
        # করে is valid in both registers and must not trigger drift
        r = check_text("সে প্রতিদিন কাজ করে এবং বাড়ি ফিরিয়া আসে।")
        assert r.register is Register.SADHU and r.passed


class TestNumerals:
    def test_mixed_digits_flagged(self):
        r = check_text("মোট ৩০ দিন এবং 2 বার।")
        assert any("Mixed numerals" in f for f in r.flags)

    def test_single_style_ok(self):
        assert check_text("মোট ৩০ দিন এবং ২ বার।").passed


class TestAutoExpectation:
    SRC_BN = "আইফেল টাওয়ার ১৮৮৯ সালে নির্মিত হয়।"

    def test_bengali_source_enforces_bengali(self):
        r = check_answer("টাওয়ারটি খুব tall", "auto", self.SRC_BN)
        assert r.expected is Language.BENGALI and not r.passed

    def test_cross_lingual_english_answer_allowed(self):
        r = check_answer("It was built in 1889.", "auto", self.SRC_BN)
        assert r.expected is None and r.passed

    def test_english_source_no_enforcement(self):
        r = check_answer("It was built in 1889.", None, "The tower was built in 1889.")
        assert r.passed and not r.relevant

    def test_to_dict_serialisable(self):
        import json

        d = check_answer("এই policy", "bn").to_dict()
        assert json.loads(json.dumps(d, ensure_ascii=False))["passed"] is False


class TestPrompts:
    def test_extraction_preserves_language(self):
        from hallucination_hunter.extraction import EXTRACTION_PROMPT

        assert "Never translate" in EXTRACTION_PROMPT

    def test_verification_cross_lingual(self):
        from hallucination_hunter.verification import VERIFICATION_PROMPT

        assert "১৮৮৯ = 1889" in VERIFICATION_PROMPT
        assert "VERBATIM" in VERIFICATION_PROMPT
        VERIFICATION_PROMPT.format(rules="r", source="s", claim="c")  # braces still valid

    def test_taxonomy_prompt_formats(self):
        from hallucination_hunter.taxonomy import CLASSIFIER_PROMPT_TEMPLATE

        assert "০-৯" in CLASSIFIER_PROMPT_TEMPLATE


class TestProviderEnvKey:
    @pytest.mark.parametrize(
        "provider,var",
        [
            ("gemini", "GEMINI_API_KEY"),
            ("openai", "OPENAI_API_KEY"),
            ("anthropic", "ANTHROPIC_API_KEY"),
            ("grok", "XAI_API_KEY"),
            ("groq", "GROQ_API_KEY"),
            ("OpenAI ", "OPENAI_API_KEY"),
        ],
    )
    def test_mapping(self, provider, var):
        from hallucination_hunter.pipeline import provider_env_key

        assert provider_env_key(provider) == var

    def test_uses_provider_specific_env(self, monkeypatch):
        import hallucination_hunter.pipeline as p

        seen = {}
        monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
        monkeypatch.setenv("GEMINI_API_KEY", "gem-key")
        monkeypatch.setattr(
            p, "create_provider", lambda prov, key, model: seen.setdefault("k", key) or object()
        )
        p.HallucinationHunter(provider="openai", model="gpt-4o-mini")
        assert seen["k"] == "sk-openai"
