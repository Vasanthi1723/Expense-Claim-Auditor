"""The shared look of the app: styles, page headers, cards, figures and tables.

Colours and fonts are in .streamlit/config.toml. The CSS here only adds what
those settings cannot do. Never put text from a receipt into this CSS or any
HTML. Show it with plain() from shared.py instead.
"""

import streamlit as st


PRODUCT, TAGLINE = "ClaimWise", "Intelligent Expense Management"


def _logo(badge: str, mark: str, text: str, small: str = "") -> str:
    """The logo, in colours that suit the background. small is the colour of the tagline."""
    tagline = (f'<text x="51" y="35" font-family="Segoe UI, Arial, sans-serif" font-size="11" '
               f'fill="{small}">{TAGLINE}</text>') if small else ""
    return f"""
<svg xmlns="http://www.w3.org/2000/svg" width="216" height="42" viewBox="0 0 216 42"
     role="img" aria-label="{PRODUCT}">
  <rect y="1" width="40" height="40" rx="9" fill="{badge}"/>
  <path d="M12 10h16v22l-4-2.6-4 2.6-4-2.6-4 2.6z" fill="{mark}"/>
  <path d="M16 18.5l3 3 5.5-5.5" stroke="{badge}" stroke-width="2.4" fill="none"/>
  <text x="50" y="{19 if small else 28}" font-family="Segoe UI, Arial, sans-serif"
        font-size="{19 if small else 22}" font-weight="700" fill="{text}">{PRODUCT}</text>
  {tagline}
</svg>
"""


SIDEBAR_LOGO = _logo(badge="#FFFFFF", mark="#14284B", text="#FFFFFF", small="#B4C1D6")
HEADER_LOGO = _logo(badge="#14284B", mark="#FFFFFF", text="#14284B")  # Sidebar closed

CSS = """
<style>
/* Page width and spacing */
[data-testid="stMainBlockContainer"] {
    max-width: 1360px;
    padding: 5.25rem 2.5rem 3rem;
}
[data-testid="stHeader"] { background: #FFFFFF; border-bottom: 1px solid #E2E8F0; }
[data-testid="stSidebarHeader"] { height: auto; padding-top: 1rem; padding-bottom: 1rem; }
[data-testid="stSidebarLogo"] { height: 2.8rem; max-width: 100%; margin: 0; }
[data-testid="stHeaderLogo"] { height: 2.1rem; }

/* The way back: a small button, then where this page is */
.st-key-trail button { min-height: 2rem; padding: 0.15rem 0.75rem; }

/* Page header */
.st-key-page-header { margin-bottom: 0.5rem; }
.st-key-page-top { margin-bottom: 0.25rem; }
.st-key-page-header h1 { padding: 0 0 0.6rem; letter-spacing: -0.01em; }

/* Small grey text, dark enough to read easily */
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p { color: #5B6675; opacity: 1; }
[data-testid="stSidebar"] [data-testid="stCaptionContainer"],
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p { color: #B4C1D6; }

/* White cards with a thin border and a soft shadow */
[class*="st-key-card-"],
[data-testid="stExpander"] details {
    background: #FFFFFF;
}
[class*="st-key-card-"] { box-shadow: 0 1px 3px rgba(20, 40, 75, 0.06); }
[class*="st-key-card-"] hr { margin: 0.25rem 0; }

/* Boxes to type in need an outline that is easy to see */
[data-testid="stMain"] [data-baseweb="input"],
[data-testid="stMain"] [data-baseweb="textarea"],
[data-testid="stMain"] [data-testid="stNumberInputContainer"],
[data-testid="stMain"] [data-baseweb="select"] > div {
    border-color: #8491A3;
}
[data-testid="stMain"] [data-baseweb="input"]:focus-within,
[data-testid="stMain"] [data-baseweb="textarea"]:focus-within,
[data-testid="stMain"] [data-testid="stNumberInputContainer"]:focus-within,
[data-testid="stMain"] [data-baseweb="select"] > div:focus-within {
    border-color: #2563A8;
    box-shadow: 0 0 0 1px #2563A8;
}
[data-testid="stWidgetLabel"] p { font-weight: 500; }

/* Buttons */
.stButton button, .stFormSubmitButton button, .stDownloadButton button { font-weight: 500; }
button:focus-visible, a:focus-visible { outline: 2px solid #2563A8; outline-offset: 2px; }
[data-testid="stSidebar"] button:focus-visible,
[data-testid="stSidebar"] a:focus-visible { outline-color: #8FB8E8; }

/* Decisions look different from each other. The words and icons say what they do. */
.st-key-decide-approved button { background: #15803D; border-color: #15803D; color: #FFFFFF; }
.st-key-decide-approved button:hover { background: #166534; border-color: #166534; color: #FFFFFF; }
.st-key-decide-rejected button { border-color: #B42318; color: #B42318; }
.st-key-decide-rejected button:hover { background: #FDECEB; border-color: #B42318; color: #B42318; }
.st-key-decide-info_requested button { border-color: #92500A; color: #92500A; }
.st-key-decide-info_requested button:hover { background: #FEF3E2; border-color: #92500A; color: #92500A; }

/* Numbered steps */
.st-key-steps { container-type: inline-size; }
[class*="st-key-step-"] {
    height: 100%;
    padding: 0.6rem 0.9rem;
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-top: 3px solid #CBD5E1;
    border-radius: 8px;
}
[class*="st-key-step-now-"] { border-top-color: #2563A8; }
[class*="st-key-step-done-"] { border-top-color: #15803D; }
@container (max-width: 760px) {
    .st-key-steps [data-testid="stHorizontalBlock"] { flex-wrap: wrap; gap: 0.6rem; }
    .st-key-steps [data-testid="stColumn"] {
        flex: 1 1 calc(50% - 0.6rem);
        min-width: calc(50% - 0.6rem);
    }
}

/* What happened, with a line down the side */
[class*="st-key-event-"] { padding-left: 0.9rem; border-left: 2px solid #CBD5E1; }
[class*="st-key-event-"] p { overflow-wrap: anywhere; }

/* Receipt pictures keep their shape and never fill more than the screen */
[class*="st-key-preview-"] img {
    max-height: 640px;
    object-fit: contain;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
}

/* File upload */
[data-testid="stFileUploaderDropzone"] {
    background: #F8FAFC;
    border: 1.5px dashed #8491A3;
    min-height: 9rem;
    padding: 1.5rem;
}
[data-testid="stFileUploaderDropzone"]:hover { border-color: #2563A8; background: #F1F6FC; }

/* Summary figures: long amounts wrap instead of being cut off */
[class*="st-key-card-stat-"] { gap: 0.25rem; height: 100%; }
[class*="st-key-card-stat-"] [data-testid="stMetricLabel"] p { font-weight: 500; color: #5B6675; }
[class*="st-key-card-stat-"] [data-testid="stMetricValue"],
[class*="st-key-card-stat-"] [data-testid="stMetricValue"] * {
    font-size: 1.5rem;
    font-weight: 650;
    font-variant-numeric: tabular-nums;
    white-space: normal;
    overflow-wrap: anywhere;
}
[class*="st-key-card-stat-"] [data-testid="stMetricLabel"] [role="img"] { color: #2563A8; }
[class*="st-key-card-stat-green-"] [data-testid="stMetricLabel"] [role="img"] { color: #15803D; }
[class*="st-key-card-stat-orange-"] [data-testid="stMetricLabel"] [role="img"] { color: #D97706; }
[class*="st-key-card-stat-red-"] [data-testid="stMetricLabel"] [role="img"] { color: #DC2626; }

/* Figures and facts use as many columns as fit in the space they have */
.st-key-stats, .st-key-facts { container-type: inline-size; }
.st-key-stats [data-testid="stHorizontalBlock"],
.st-key-facts [data-testid="stHorizontalBlock"] { flex-wrap: wrap; }
@container (max-width: 1080px) {
    .st-key-stats [data-testid="stHorizontalBlock"]:has(> :nth-child(6)) > [data-testid="stColumn"] {
        flex: 1 1 calc(33.3% - 1rem);
        min-width: calc(33.3% - 1rem);
    }
}
@container (max-width: 820px) {
    .st-key-stats [data-testid="stColumn"],
    .st-key-facts [data-testid="stColumn"] {
        flex: 1 1 calc(33.3% - 1rem);
        min-width: calc(33.3% - 1rem);
    }
}
@container (max-width: 560px) {
    .st-key-stats [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
    .st-key-facts [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
    .st-key-stats [data-testid="stHorizontalBlock"]:has(> :nth-child(6)) > [data-testid="stColumn"] {
        flex: 1 1 calc(50% - 1rem);
        min-width: calc(50% - 1rem);
    }
}

/* Short facts about a claim: a grey label above each value */
.st-key-facts [data-testid="stVerticalBlock"] { gap: 0.15rem; }
.st-key-facts p { overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }

/* Sidebar: the account stays at the bottom */
[data-testid="stSidebarContent"] { display: flex; flex-direction: column; }
[data-testid="stSidebarUserContent"] { margin-top: auto; padding-bottom: 1.5rem; }
[data-testid="stSidebarNavSeparator"] { display: none; }
[data-testid="stSidebarNavLink"] { padding-top: 0.4rem; padding-bottom: 0.4rem; }
[data-testid="stSidebarNavLink"][aria-current="page"] { box-shadow: inset 3px 0 0 #8FB8E8; }
.st-key-account { border-top: 1px solid #3A5179; padding-top: 1rem; }
.st-key-account p { overflow-wrap: anywhere; }

/* Login page */
.st-key-login { max-width: 1040px; margin: 4vh auto 0; }
.st-key-login-brand [data-testid="stImage"] { margin-bottom: 1.5rem; }
.st-key-login-brand {
    height: 100%;
    padding: 2.5rem 2.25rem;
    border-radius: 8px;
    background: #14284B;
}
.st-key-login-brand h1 { color: #FFFFFF; padding: 0 0 0.6rem; }
.st-key-login-brand p,
.st-key-login-brand [data-testid="stCaptionContainer"] p { color: #D3DDEC; }
.st-key-login-points { margin-top: 1.5rem; }
.st-key-login-points [role="img"] { color: #8FB8E8; margin-right: 0.35rem; }

/* Tables. Each row turns into a small card when there is little room. */
[class*="st-key-card-table-"] { container-type: inline-size; padding-top: 0.25rem; padding-bottom: 0.25rem; }
[class*="st-key-tablehead-"] { padding: 0.6rem 0; }
[class*="st-key-tablehead-"] p {
    font-size: 0.8rem;
    font-weight: 600;
    color: #5B6675;
}
[class*="st-key-row-"] { padding: 0.55rem 0; border-top: 1px solid #E2E8F0; }
[class*="st-key-row-"] p { overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
[class*="st-key-row-"] button { min-height: 2rem; padding: 0.15rem 0.75rem; }
@container (max-width: 680px) {
    [class*="st-key-tablehead-"] { display: none; }
    [class*="st-key-row-"] { padding: 0.75rem 0; }
    [class*="st-key-row-"] [data-testid="stHorizontalBlock"] { flex-direction: column; gap: 0.4rem; }
    [class*="st-key-row-"] [data-testid="stColumn"] {
        display: flex;
        flex: none;
        justify-content: space-between;
        align-items: center;
        gap: 1rem;
        width: 100%;
        min-width: 100%;
    }
    [class*="st-key-row-"] [data-testid="stColumn"]::before {
        flex: none;
        font-size: 0.85rem;
        color: #5B6675;
    }
    [class*="st-key-row-"] [data-testid="stColumn"] p { text-align: right; }
    [class*="st-key-row-"] [data-testid="stColumn"] > div { align-items: flex-end; }
    [class*="st-key-card-table-"] > div:has(> [class*="st-key-tablehead-"]) + div > [class*="st-key-row-"] { border-top: none; }
}

/* Message for a list with nothing in it */
[class*="st-key-empty-"] { padding: 1.75rem 1rem; text-align: center; }
[class*="st-key-empty-"] [data-testid="stMarkdownContainer"],
[class*="st-key-empty-"] [data-testid="stCaptionContainer"] { width: 100%; text-align: center; }

/* Phones and small tablets */
@media (max-width: 900px) {
    /* Main buttons go below the text instead of being squeezed beside it */
    .st-key-page-top [data-testid="stHorizontalBlock"],
    .st-key-card-attention [data-testid="stHorizontalBlock"] { flex-wrap: wrap; }
    .st-key-page-top [data-testid="stColumn"],
    .st-key-card-attention [data-testid="stColumn"] { flex: 1 1 100%; min-width: 100%; }
    /* A receipt goes above its details, and forms use the full width */
    [class*="st-key-split-"] > [data-testid="stHorizontalBlock"],
    [class*="st-key-split-"] > div > [data-testid="stHorizontalBlock"] { flex-wrap: wrap; }
    [class*="st-key-split-"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
    [class*="st-key-split-"] > div > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
        flex: 1 1 100%;
        min-width: 100%;
    }
    /* Large enough to press with a finger */
    [data-testid="stMain"] button:not([role="tab"]) { min-height: 2.75rem; }
    [data-testid="stSidebarNavLink"] { min-height: 2.75rem; }
}
@media (max-width: 640px) {
    /* Receipt details stay two in a row, so the page is not too long */
    [class*="st-key-extracted-"] [data-testid="stHorizontalBlock"] { flex-wrap: nowrap; }
    [class*="st-key-extracted-"] [data-testid="stColumn"] { min-width: 0; flex: 1 1 50%; }
    [data-testid="stMainBlockContainer"] { padding-left: 1rem; padding-right: 1rem; }
    .st-key-login { margin-top: 0; }
    .st-key-login-brand { padding: 1.25rem; }
    .st-key-login-points { display: none; }
    [class*="st-key-card-stat-"] [data-testid="stMetricValue"],
    [class*="st-key-card-stat-"] [data-testid="stMetricValue"] * { font-size: 1.2rem; }
}
</style>
"""

# On a phone the menu covers the page, so it closes after somebody chooses a page.
# This text never changes. Never add names, receipt text or other data to it.
CLOSE_PHONE_MENU = """
<script>
if (!window.closesPhoneMenu) {
    window.closesPhoneMenu = true;
    document.addEventListener("click", (event) => {
        if (window.innerWidth > 768) return;
        if (!event.target.closest('[data-testid="stSidebarNavLink"]')) return;
        // Only an open menu: the same button would open a closed one
        const close = '[data-testid="stSidebar"][aria-expanded="true"] '
            + '[data-testid="stSidebarCollapseButton"] button';
        setTimeout(() => document.querySelector(close)?.click(), 150);
    });
}
</script>
"""


def close_phone_menu_after_choice() -> None:
    st.html(CLOSE_PHONE_MENU, unsafe_allow_javascript=True)


def apply_theme() -> None:
    """Add the name, styles and logo. Called once by app.py on every page."""
    st.set_page_config(page_title=PRODUCT, initial_sidebar_state=264)  # Width of the sidebar
    st.html(CSS)
    st.logo(SIDEBAR_LOGO, size="large", icon_image=HEADER_LOGO)


def page_header(title: str, subtitle: str) -> None:
    with st.container(key="page-header", gap="xsmall"):
        st.title(title, anchor=False)
        st.caption(subtitle)


def trail(*places: str, back: str, on_click, args: tuple = ()) -> None:
    """A button to go back, then where this page is, such as All Claims / CLM-12345678."""
    with st.container(key="trail", horizontal=True, vertical_alignment="center"):
        st.button(back, icon=":material/arrow_back:", on_click=on_click, args=args)
        st.caption(" / ".join(places))


def show_steps(names: list[str], now: int) -> None:
    """Numbered steps. The ones before now are done."""
    with st.container(key="steps"):
        for number, (column, name) in enumerate(zip(st.columns(len(names)), names), start=1):
            state = "done" if number < now else "now" if number == now else "next"
            words = {"done": "Done", "now": "Now", "next": "Next"}[state]
            with column, st.container(key=f"step-{state}-{number}", gap="xsmall"):
                st.caption(f"Step {number} · {words}")
                st.markdown(f"**{name}**")


def split(name: str, widths: list[int]) -> list:
    """Columns that go below each other on tablets and phones. Each name must be unique."""
    with st.container(key=f"split-{name}"):
        return st.columns(widths, gap="medium")


def stat_row(figures: list[tuple]) -> None:
    """Summary figures in a row. Each one has the arguments of stat_card."""
    with st.container(key="stats"):
        for column, figure in zip(st.columns(len(figures)), figures):
            with column:
                stat_card(*figure)


def page_header_with_button(title: str, subtitle: str, label: str, icon: str) -> bool:
    """A page header with the main button of the page beside it. Returns True when clicked."""
    with st.container(key="page-top"):
        left, right = st.columns([3, 1], vertical_alignment="center")
        with left:
            page_header(title, subtitle)
        return right.button(label, type="primary", icon=icon, width="stretch")


def show_facts(facts: dict[str, str]) -> None:
    """Short facts in one row. The values are markdown, so use plain() for text from people."""
    with st.container(key="facts"):
        for column, (label, value) in zip(st.columns(len(facts)), facts.items()):
            column.caption(label)
            column.markdown(value)


def card(name: str):
    """A white card. Use it as: with card("claims"): ...  Each name must be unique."""
    return st.container(border=True, key=f"card-{name}")


def stat_card(name: str, label: str, value: str | int, note: str, icon: str,
              tone: str = "blue") -> None:
    """One summary figure, with a short note. The tone colours only the icon."""
    with card(f"stat-{tone}-{name}"):
        st.metric(f"{icon} {label}", value)
        st.caption(note)


def empty_state(name: str, title: str, text: str, icon: str) -> None:
    """A friendly message for a list with nothing in it."""
    with st.container(key=f"empty-{name}", gap="xsmall", horizontal_alignment="center"):
        st.markdown(f":gray[{icon}] **{title}**")
        st.caption(text)


class Table:
    """A table whose rows can hold badges and buttons.

    columns gives each heading and its width compared with the others. Use "" as
    the heading of a column of buttons. Headings must be fixed words, never text
    from a user, because they are also used in the CSS for phones.
        table = Table("claims", {"Claim ID": 2, "Amount": 1, "": 1}, numbers=("Amount",))
        claim_id, amount, action = table.row(claim.id)
    """

    def __init__(self, name: str, columns: dict[str, float], numbers: tuple[str, ...] = ()):
        self._name, self._widths = name, list(columns.values())
        self._body = st.container(border=True, key=f"card-table-{name}", gap=None)
        rules = []
        for place, heading in enumerate(columns, start=1):
            cell = f'[data-testid="stColumn"]:nth-child({place})'
            row = f".st-key-card-table-{name} [class*=st-key-row-] {cell}"
            if heading:
                rules.append(f'@container (max-width: 680px) {{ {row}::before '
                             f'{{ content: "{heading}"; }} }}')
            if heading in numbers:
                rules.append(f".st-key-card-table-{name} {cell} p {{ text-align: right; }}")
        with self._body:
            st.html(f"<style>{' '.join(rules)}</style>")
            with st.container(key=f"tablehead-{name}"):
                for cell, heading in zip(st.columns(self._widths), columns):
                    cell.markdown(heading)

    def row(self, key: str, note: str = "") -> list:
        """Add a row and return its cells, from left to right. Each key must be unique.

        The note is a line of small text below the cells.
        """
        with self._body, st.container(key=f"row-{self._name}-{key}", gap="xsmall"):
            cells = st.columns(self._widths, vertical_alignment="center")
            if note:
                st.caption(note)
            return cells
