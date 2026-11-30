"""Custom theme for Hallucination Hunter.

The stylesheet lives in ``ui/styles.css`` so it can be edited, linted and
diffed as CSS. Design tokens (colours, radius, fonts) are CSS variables at
the top of that file.

    Background #0E1117 · Card #1E1E1E · Accent #00D9FF
    PASS #00C853 · WARNING #FFD600 · FAIL #FF3D00
    Fonts: Inter, Noto Sans Bengali, JetBrains Mono
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import streamlit as st

_CSS_PATH = Path(__file__).with_name("styles.css")


@lru_cache(maxsize=1)
def _css() -> str:
    return f"<style>\n{_CSS_PATH.read_text(encoding='utf-8')}</style>"


def load_custom_css() -> None:
    """Inject the stylesheet. Call once per page render, after ``st.set_page_config()``."""
    st.markdown(_css(), unsafe_allow_html=True)
