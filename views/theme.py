"""The shared look of the app: styles, page headers and cards.

Colours and fonts are in .streamlit/config.toml. The CSS here only adds what
those settings cannot do. Never put text from a receipt into this CSS or any
HTML. Show it with plain() from shared.py instead.
"""

import streamlit as st

LOGO = """
<svg xmlns="http://www.w3.org/2000/svg" width="190" height="32" viewBox="0 0 190 32">
  <rect width="32" height="32" rx="8" fill="#4F46E5"/>
  <path d="M10 7h12v18l-3-2-3 2-3-2-3 2z" fill="#FFFFFF"/>
  <path d="M13 13.5l2.2 2.2 4-4" stroke="#4F46E5" stroke-width="2" fill="none"/>
  <text x="42" y="21.5" font-family="Segoe UI, Arial, sans-serif" font-size="16"
        font-weight="700" fill="#0F172A">Expense Auditor</text>
</svg>
"""

CSS = """
<style>
/* Page width and spacing */
[data-testid="stMainBlockContainer"] {
    max-width: 1120px;
    padding-top: 3.5rem;
    padding-bottom: 3rem;
}

/* White cards with a soft shadow */
[class*="st-key-card-"],
[data-testid="stExpander"] details {
    background: #FFFFFF;
}
[class*="st-key-card-"] {
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04), 0 4px 12px rgba(15, 23, 42, 0.05);
}

[class*="st-key-card-"] hr { margin: 0.25rem 0; }

/* Summary cards: let long amounts wrap instead of being cut off */
[class*="st-key-card-stat-"] [data-testid="stMetricValue"],
[class*="st-key-card-stat-"] [data-testid="stMetricValue"] * {
    font-size: 1.5rem;
    font-weight: 700;
    white-space: normal;
    overflow-wrap: anywhere;
}

/* Phones and small tablets */
@media (max-width: 900px) {
    /* Summary cards sit two in a row */
    .st-key-stats [data-testid="stHorizontalBlock"] { flex-wrap: wrap; }
    .st-key-stats [data-testid="stColumn"] {
        flex: 1 1 calc(50% - 1rem);
        min-width: calc(50% - 1rem);
    }
}
@media (max-width: 640px) {
    [data-testid="stMainBlockContainer"] { padding-left: 1rem; padding-right: 1rem; }
    [class*="st-key-card-stat-"] [data-testid="stMetricValue"],
    [class*="st-key-card-stat-"] [data-testid="stMetricValue"] * { font-size: 1.2rem; }
}
</style>
"""


def apply_theme() -> None:
    """Add the styles and logo. Called once by app.py on every page."""
    st.html(CSS)
    st.logo(LOGO, size="large")


def page_header(title: str, subtitle: str) -> None:
    st.title(title)
    st.caption(subtitle)


def card(name: str):
    """A white card. Use it as: with card("claims"): ...  Each name must be unique."""
    return st.container(border=True, key=f"card-{name}")


def stat_card(name: str, label: str, value: str | int, note: str, icon: str) -> None:
    """One summary figure, with a short note that explains it."""
    with card(f"stat-{name}"):
        st.metric(f"{icon} {label}", value)
        st.caption(note)
