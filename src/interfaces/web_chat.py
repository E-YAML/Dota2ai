"""Minimal, modern Streamlit chat interface for Dota 2 AI Assistant."""
import inspect
import os
import sys
import uuid
import httpx
import streamlit as st

# Add project root to python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

# Bridge Streamlit Cloud st.secrets into os.environ before importing src.config
try:
    for _k, _v in st.secrets.items():
        if isinstance(_v, (str, int, float, bool)) and _k not in os.environ:
            os.environ[_k] = str(_v)
except Exception:
    pass

from src.config import settings
from src.query.engine import QueryEngine


CUSTOM_CSS = """
<style>
/* Clean centered container & minimal spacing */
.block-container {
    max-width: 820px;
    padding-top: 2rem;
    padding-bottom: 3rem;
}
/* Hide default Streamlit chrome clutter */
#MainMenu {visibility: hidden;}
footer {visibility: hidden;}
header[data-testid="stHeader"] {background: transparent;}

/* Minimal header & status pill */
.dota-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding-bottom: 0.75rem;
    border-bottom: 1px solid rgba(128, 128, 128, 0.2);
    margin-bottom: 1.25rem;
}
.dota-title {
    font-size: 1.55rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    margin: 0;
}
.dota-subtitle {
    font-size: 0.88rem;
    opacity: 0.7;
    margin: 2px 0 0 0;
}
.patch-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 600;
    background: rgba(16, 185, 129, 0.14);
    color: #10b981;
    border: 1px solid rgba(16, 185, 129, 0.35);
    white-space: nowrap;
}
.patch-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #10b981;
    display: inline-block;
}
/* Starter prompt buttons */
div[data-testid="stButton"] > button {
    border-radius: 10px;
    border: 1px solid rgba(128, 128, 128, 0.25);
    text-align: left;
    font-size: 0.86rem;
    padding: 0.65rem 0.85rem;
    transition: border-color 0.15s ease, transform 0.1s ease;
}
div[data-testid="stButton"] > button:hover {
    border-color: rgba(239, 68, 68, 0.6);
    transform: translateY(-1px);
}
</style>
"""


def _get_backend_url() -> str | None:
    url = os.getenv("BACKEND_API_URL") or getattr(settings, "backend_api_url", None)
    if not url:
        return None
    cleaned = url.strip().rstrip("/")
    if not cleaned or ("localhost" in cleaned and not os.getenv("USE_BACKEND_API")):
        if os.getenv("BACKEND_API_URL"):
            return cleaned
        return None
    return cleaned


def _get_access_key() -> str | None:
    key = os.getenv("APP_ACCESS_KEY") or getattr(settings, "app_access_key", None)
    if not key or key.startswith("optional_") or key.startswith("your_"):
        return None
    return key.strip()


@st.cache_resource(show_spinner=False)
def _get_shared_engine(_version: str = "2.2") -> QueryEngine:
    """Initialize QueryEngine once per server process to eliminate cold-start lag."""
    return QueryEngine()


@st.cache_data(ttl=300, show_spinner=False)
def _get_cached_stats(backend_url: str | None) -> dict:
    """Cache DB/patch stats for 5 minutes so UI reruns don't re-query Supabase."""
    if backend_url:
        try:
            with httpx.Client(timeout=8.0) as client:
                resp = client.get(f"{backend_url}/status")
                resp.raise_for_status()
                return resp.json()
        except Exception as e:
            return {"error": str(e)}

    engine = _get_shared_engine()
    stats = engine.get_stats()
    stats["provider"] = engine.active_provider
    stats["graph_backend"] = engine.graph.__class__.__name__
    stats["ready"] = engine.is_ready()
    return stats


def _send_query(
    prompt: str,
    backend_url: str | None,
    history: list[dict] | None = None,
    session_id: str | None = None,
) -> tuple[str, str, list[str], list[str]]:
    recent_history = [
        {"role": m["role"], "content": m["content"]}
        for m in (history or [])[-6:]
        if m.get("role") and m.get("content")
    ]
    if backend_url:
        headers = {}
        access_key = st.session_state.get("user_access_key") or _get_access_key()
        if access_key:
            headers["X-API-Key"] = access_key
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(
                f"{backend_url}/chat",
                json={"question": prompt, "use_cache": True, "history": recent_history, "session_id": session_id},
                headers=headers,
            )
            resp.raise_for_status()
            data = resp.json()
            return (
                data.get("answer", ""),
                data.get("context", ""),
                data.get("graph_facts", []),
                data.get("trace", []),
            )

    engine = _get_shared_engine()
    params = inspect.signature(engine.query_with_details).parameters
    kwargs = {}
    if "history" in params:
        kwargs["history"] = recent_history
    if "session_id" in params:
        kwargs["session_id"] = session_id
    response, context, result = engine.query_with_details(prompt, **kwargs)
    graph_facts = result.graph_facts if result else []
    trace = list(getattr(engine, "last_trace", []))
    return response, context, graph_facts, trace


def _send_feedback(question: str, answer: str, rating: int, backend_url: str | None):
    if backend_url:
        headers = {}
        access_key = st.session_state.get("user_access_key") or _get_access_key()
        if access_key:
            headers["X-API-Key"] = access_key
        try:
            with httpx.Client(timeout=8.0) as client:
                client.post(
                    f"{backend_url}/feedback",
                    json={"question": question, "answer": answer, "rating": rating},
                    headers=headers,
                )
        except Exception:
            pass
    else:
        _get_shared_engine().save_feedback(question, answer, rating=rating)


def _render_sources_drawer(msg: dict):
    graph_facts = msg.get("graph_facts") or []
    trace = msg.get("trace") or []
    context = msg.get("context") or ""
    if not (graph_facts or trace or context):
        return
    with st.expander("Sources & GraphRAG reasoning", expanded=False):
        if graph_facts:
            st.markdown("**GraphRAG Facts**")
            for gf in graph_facts:
                st.markdown(f"- {gf}")
        if trace:
            st.markdown("**Pipeline Trace**")
            st.code("\n".join(trace), language=None)
        if context:
            st.markdown("**Retrieved Context**")
            st.markdown(context)


def main():
    st.set_page_config(
        page_title="Dota 2 AI Assistant",
        page_icon="⚔️",
        layout="centered",
        initial_sidebar_state="collapsed",
    )
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

    backend_url = _get_backend_url()
    stats = _get_cached_stats(backend_url)
    patch = stats.get("current_patch") or "Unknown"

    # Minimal Header with Live Patch Pill
    st.markdown(
        f"""
        <div class="dota-header">
            <div>
                <p class="dota-title">⚔️ Dota 2 AI</p>
                <p class="dota-subtitle">Grounded in live hero, item, creep, world &amp; GraphRAG mechanics</p>
            </div>
            <div class="patch-pill">
                <span class="patch-dot"></span>
                Patch {patch}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Collapsed Sidebar for Power-User Diagnostics
    with st.sidebar:
        st.subheader("System Status")
        if "error" in stats:
            st.error(f"Backend error: {stats['error']}")
        else:
            st.caption(
                f"Patch **{patch}** · DB: `{stats.get('backend', 'local')}` · "
                f"Graph: `{stats.get('graph_backend', 'local')}`"
            )
            st.write(
                f"Heroes: **{stats.get('heroes', 0)}** · Items: **{stats.get('items', 0)}** · "
                f"Abilities: **{stats.get('abilities', 0)}**"
            )
            st.write(f"Patch Notes: **{stats.get('patch_notes', 0)}** · Aliases: **{stats.get('aliases', 0)}**")
            st.caption(f"LLM: {stats.get('provider', 'Active')}")

        if backend_url and _get_access_key() is None:
            key_val = st.text_input("Access Key (if required)", type="password")
            if key_val:
                st.session_state.user_access_key = key_val
        elif not backend_url and not stats.get("ready", True):
            api_key_input = st.text_input("Set API Key", type="password")
            if api_key_input:
                _get_shared_engine().set_api_key(api_key_input)
                st.cache_data.clear()
                st.rerun()

        if st.button("Clear conversation", use_container_width=True):
            st.session_state.messages = []
            st.rerun()

    if "session_id" not in st.session_state:
        st.session_state.session_id = uuid.uuid4().hex[:12]

    if "messages" not in st.session_state:
        st.session_state.messages = []

    # Clean Welcome Grid when chat is empty
    if not st.session_state.messages:
        st.caption("Try asking:")
        starters = [
            "What happens when Axe ults Dazzle on Shallow Grave?",
            "What happens when LC purchases Aghanim's Scepter now?",
            "Does Maelstrom have Javelin as a component?",
            "When does Tormentor spawn and what does it drop?",
        ]
        col1, col2 = st.columns(2)
        for idx, q in enumerate(starters):
            with (col1 if idx % 2 == 0 else col2):
                if st.button(q, key=f"starter_{idx}", use_container_width=True):
                    st.session_state.pending_prompt = q
                    st.rerun()

    # Chat History
    for idx, msg in enumerate(st.session_state.messages):
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg["role"] == "assistant":
                _render_sources_drawer(msg)
                if msg.get("question"):
                    c1, c2, _ = st.columns([1, 1, 10])
                    with c1:
                        if st.button("👍", key=f"up_{idx}"):
                            _send_feedback(msg["question"], msg["content"], 1, backend_url)
                            st.toast("Thanks for the feedback!")
                    with c2:
                        if st.button("👎", key=f"down_{idx}"):
                            _send_feedback(msg["question"], msg["content"], -1, backend_url)
                            st.toast("Feedback logged.")

    user_input = st.chat_input("Ask anything about heroes, items, creeps, timings, or patches...")
    prompt = user_input or st.session_state.pop("pending_prompt", None)

    if prompt:
        prior_messages = list(st.session_state.messages)
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            with st.spinner("Thinking..."):
                try:
                    response, context, graph_facts, trace = _send_query(
                        prompt, backend_url, history=prior_messages, session_id=st.session_state.session_id
                    )
                    st.markdown(response)
                    assistant_msg = {
                        "role": "assistant",
                        "question": prompt,
                        "content": response,
                        "context": context,
                        "graph_facts": graph_facts,
                        "trace": trace,
                    }
                    _render_sources_drawer(assistant_msg)
                    st.session_state.messages.append(assistant_msg)
                except Exception as e:
                    error_msg = f"⚠️ Error: {e}"
                    st.error(error_msg)
                    st.session_state.messages.append({"role": "assistant", "content": error_msg})


if __name__ == "__main__":
    main()
