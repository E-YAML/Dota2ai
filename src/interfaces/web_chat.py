"""Streamlit chat interface for Dota 2 AI Assistant.

Supports two modes:
1. Thin-client mode (when BACKEND_API_URL is set): calls FastAPI backend over HTTP
   so Streamlit Community Cloud stays lightweight with minimal RAM.
2. Direct local mode (default): runs QueryEngine in-process.
"""
import os
import sys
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


def _get_backend_url() -> str | None:
    url = os.getenv("BACKEND_API_URL") or getattr(settings, "backend_api_url", None)
    if not url:
        return None
    cleaned = url.strip().rstrip("/")
    if not cleaned or "localhost" in cleaned and not os.getenv("USE_BACKEND_API"):
        # Only use localhost API automatically if explicitly requested via BACKEND_API_URL env var
        if os.getenv("BACKEND_API_URL"):
            return cleaned
        return None
    return cleaned


def _get_access_key() -> str | None:
    key = os.getenv("APP_ACCESS_KEY") or getattr(settings, "app_access_key", None)
    if not key or key.startswith("optional_") or key.startswith("your_"):
        return None
    return key.strip()


def init_engine():
    """Initialize local QueryEngine when not running in thin-client API mode."""
    if _get_backend_url():
        st.session_state.api_mode = True
        st.session_state.engine_ready = True
        return

    st.session_state.api_mode = False
    if "engine" not in st.session_state:
        try:
            st.session_state.engine = QueryEngine()
            st.session_state.engine_ready = True
        except Exception as e:
            st.session_state.engine = None
            st.session_state.engine_ready = False
            st.session_state.engine_error = str(e)


def _fetch_api_status(backend_url: str) -> dict:
    try:
        with httpx.Client(timeout=8.0) as client:
            resp = client.get(f"{backend_url}/status")
            resp.raise_for_status()
            return resp.json()
    except Exception as e:
        return {"error": str(e)}


def _send_query(prompt: str) -> tuple[str, str, list[str], list[str]]:
    backend_url = _get_backend_url()
    if backend_url:
        headers = {}
        access_key = st.session_state.get("user_access_key") or _get_access_key()
        if access_key:
            headers["X-API-Key"] = access_key
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(
                f"{backend_url}/chat",
                json={"question": prompt, "use_cache": True},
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

    engine: QueryEngine = st.session_state.engine
    response, context, result = engine.query_with_details(prompt)
    graph_facts = result.graph_facts if result else []
    trace = list(getattr(engine, "last_trace", []))
    return response, context, graph_facts, trace


def _send_feedback(question: str, answer: str, rating: int):
    backend_url = _get_backend_url()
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
    elif st.session_state.get("engine"):
        st.session_state.engine.save_feedback(question, answer, rating=rating)


def main():
    st.set_page_config(
        page_title="Dota 2 AI Assistant",
        page_icon="⚔️",
        layout="centered",
    )

    st.title("⚔️ Dota 2 AI Assistant")
    st.caption("Always up-to-date with the latest patch")

    init_engine()
    backend_url = _get_backend_url()

    # Sidebar
    with st.sidebar:
        st.header("📊 Status")

        if backend_url:
            stats = _fetch_api_status(backend_url)
            if "error" in stats:
                st.error(f"Backend unreachable: {stats['error']}")
            else:
                st.success(f"**Current Patch:** {stats.get('current_patch', 'Unknown')}")
                st.caption(f"Backend: {stats.get('backend', 'api')} | Graph: {stats.get('graph_backend', 'local')}")
                st.write(f"Heroes: {stats.get('heroes', 0)} | Items: {stats.get('items', 0)}")
                st.write(f"Abilities: {stats.get('abilities', 0)} | Patches: {stats.get('patch_notes', 0)}")
                st.success(f"✅ **AI Engine:** {stats.get('provider', 'Active')}")

            if _get_access_key() is None:
                key_val = st.text_input("🔑 Access Key (if required)", type="password")
                if key_val:
                    st.session_state.user_access_key = key_val
        elif st.session_state.get("engine_ready"):
            engine: QueryEngine = st.session_state.engine
            stats = engine.get_stats()
            patch = stats.get("current_patch", "Unknown")
            st.success(f"**Current Patch:** {patch}")
            st.caption(f"Backend: {stats.get('backend', 'sqlite')} | Graph: {engine.graph.__class__.__name__}")
            st.write(f"Heroes: {stats.get('heroes', 0)}")
            st.write(f"Items: {stats.get('items', 0)}")
            st.write(f"Abilities: {stats.get('abilities', 0)}")
            st.write(f"Patch Notes: {stats.get('patch_notes', 0)}")

            if not engine.is_ready():
                st.warning("⚠️ No valid LLM API key configured.")
                api_key_input = st.text_input(
                    "🔑 Set API Key",
                    type="password",
                    help="Enter your Groq, OpenRouter, or Gemini API key",
                )
                if api_key_input:
                    engine.set_api_key(api_key_input)
                    st.success("API key set!")
                    st.rerun()
            else:
                st.success(f"✅ **AI Engine Active:**\n{engine.active_provider}")
        else:
            st.error("Engine not initialized")

        st.divider()
        st.subheader("💡 Example Questions")
        examples = [
            "What does Axe's Culling Blade do?",
            "Does Culling Blade kill through Shallow Grave?",
            "What happens when lc purchases agahnim now?",
            "What happened to facets?",
            "What changed in the latest patch?",
        ]
        for ex in examples:
            if st.button(ex, use_container_width=True):
                st.session_state.current_input = ex

    # Main chat area
    if not st.session_state.get("engine_ready", False):
        st.error(
            f"Failed to initialize Query Engine.\n\n"
            f"Error: {st.session_state.get('engine_error', 'Unknown error')}\n\n"
            f"Make sure you have run `python run_ingestion.py` and set your `.env` file."
        )
        return

    if "messages" not in st.session_state:
        st.session_state.messages = []

    # Display chat history
    for idx, msg in enumerate(st.session_state.messages):
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg["role"] == "assistant" and (msg.get("graph_facts") or msg.get("trace") or msg.get("context")):
                with st.expander("🔍 Why the AI knows this (GraphRAG & Context)"):
                    if msg.get("graph_facts"):
                        st.markdown("**GraphRAG Facts:**")
                        for gf in msg["graph_facts"]:
                            st.markdown(f"- {gf}")
                    if msg.get("trace"):
                        st.markdown("**Pipeline Trace:**")
                        st.code("\n".join(msg["trace"]))
                    if msg.get("context"):
                        st.markdown("**Full Grounding Context:**")
                        st.markdown(msg["context"])
            if msg["role"] == "assistant" and msg.get("question"):
                col1, col2, _ = st.columns([1, 1, 8])
                with col1:
                    if st.button("👍", key=f"up_{idx}"):
                        _send_feedback(msg["question"], msg["content"], 1)
                        st.toast("Thanks for the feedback!")
                with col2:
                    if st.button("👎", key=f"down_{idx}"):
                        _send_feedback(msg["question"], msg["content"], -1)
                        st.toast("Feedback logged for review.")

    # Chat input
    user_input = st.chat_input("Ask about Dota 2 mechanics, heroes, items...")
    prompt = user_input or st.session_state.pop("current_input", None)

    if prompt:
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            with st.spinner("Searching knowledge base..."):
                try:
                    response, context, graph_facts, trace = _send_query(prompt)
                    st.markdown(response)
                    if graph_facts or trace or context:
                        with st.expander("🔍 Why the AI knows this (GraphRAG & Context)"):
                            if graph_facts:
                                st.markdown("**GraphRAG Facts:**")
                                for gf in graph_facts:
                                    st.markdown(f"- {gf}")
                            if trace:
                                st.markdown("**Pipeline Trace:**")
                                st.code("\n".join(trace))
                            if context:
                                st.markdown("**Full Grounding Context:**")
                                st.markdown(context)
                    st.session_state.messages.append({
                        "role": "assistant",
                        "question": prompt,
                        "content": response,
                        "context": context,
                        "graph_facts": graph_facts,
                        "trace": trace,
                    })
                except Exception as e:
                    error_msg = f"⚠️ Error: {e}"
                    st.error(error_msg)
                    st.session_state.messages.append({"role": "assistant", "content": error_msg})


if __name__ == "__main__":
    main()
