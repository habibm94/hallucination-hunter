"""Section A: provider, model and API key (bring your own key, session only)."""

from __future__ import annotations

import streamlit as st

from hallucination_hunter.providers import PROVIDER_MODELS, PROVIDER_STATUS, SUPPORTED_PROVIDERS


def _session_key(provider: str) -> str:
    return f"{provider}_key"


def render_provider_setup() -> tuple[str | None, str | None, str | None]:
    st.markdown(
        "<div class='hh-section-head'>"
        "<span class='hh-section-num'>A</span>"
        "<span class='hh-section-title'>Provider Setup</span>"
        "<span class='hh-section-tag'>BYOK \xb7 session-only</span>"
        "</div>",
        unsafe_allow_html=True,
    )

    if not SUPPORTED_PROVIDERS:
        st.error("No providers are registered. Check your providers package.")
        return None, None, None

    col_provider, col_model = st.columns([1, 1])

    with col_provider:
        provider = st.selectbox(
            "Provider",
            options=SUPPORTED_PROVIDERS,
            key="hh_provider_select",
            help="Choose which LLM provider to use for claim extraction and NLI.",
        )

    provider_status_raw = (
        PROVIDER_STATUS.get(provider, "available") if PROVIDER_STATUS else "available"
    )
    status_ok = str(provider_status_raw).lower() == "available"
    if not status_ok:
        st.warning(
            f"{provider} is currently unavailable (status: {provider_status_raw}). "
            "Pick a different provider above."
        )
        return provider, None, None

    available_models_dict = PROVIDER_MODELS.get(provider, {})
    model_ids = list(available_models_dict.keys())

    with col_model:
        if not model_ids:
            st.warning(f"No models registered for {provider}.")
            model = None
        else:
            model = st.selectbox(
                "Model",
                options=model_ids,
                format_func=lambda m: available_models_dict.get(m, m),
                key=f"hh_model_select_{provider}",
                help="Model used for claim extraction and NLI verification.",
            )

    apikey_widget_key = f"hh_apikey_input_{provider}"
    api_key = st.text_input(
        f"{provider} API Key",
        type="password",
        key=apikey_widget_key,
        placeholder="sk-..." if provider.lower() == "openai" else "Paste your API key",
        help=("Stored in session state only. Never written to disk. Cleared when the tab closes."),
    )

    if api_key:
        st.session_state[_session_key(provider)] = api_key
    else:
        st.session_state.pop(_session_key(provider), None)

    has_key = bool(api_key)
    if has_key and model:
        st.markdown(
            "<div class='hh-ready hh-ready-ok'>"
            "<span class='hh-ready-dot'></span>"
            f"<span>Ready \xb7 {provider} / {model}</span>"
            "</div>",
            unsafe_allow_html=True,
        )
    else:
        missing = []
        if not has_key:
            missing.append("API key")
        if not model:
            missing.append("model")
        missing_text = ", ".join(missing)
        st.markdown(
            "<div class='hh-ready hh-ready-pending'>"
            "<span class='hh-ready-dot'></span>"
            f"<span>Awaiting: {missing_text}</span>"
            "</div>",
            unsafe_allow_html=True,
        )

    return provider, model, api_key if api_key else None
