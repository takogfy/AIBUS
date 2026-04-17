"""Security Awareness Coach"""
"""Note: This Python code was written with the help of Cursor, aligned with the project instructions."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import uuid
from datetime import datetime
from typing import Any

import requests
import streamlit as st

DEFAULT_LANGFLOW_URL = "http://localhost:7860"
DEFAULT_FLOW_ID_GENERATE = "05e61172-4e12-46b6-8828-a148becd02b1"
DEFAULT_FLOW_ID_FEEDBACK = "0337b666-dbf5-468f-8f4c-a5b5de38fb5e"

GENERATE_TWEAK_INDUSTRY_ID = "TextInput-A0zaa"
GENERATE_TWEAK_ROLE_ID = "TextInput-LRxlU"

FEEDBACK_TWEAK_INDUSTRY_ID = "TextInput-3vMyp"
FEEDBACK_TWEAK_ROLE_ID = "TextInput-XC8cf"
FEEDBACK_TWEAK_QUESTION_TEXT_ID = "TextInput-ZIIfb"
FEEDBACK_TWEAK_CORRECT_ANSWER_ID = "TextInput-UtkUo"
FEEDBACK_CHAT_INPUT_ID = "ChatInput-iZMoG"


def _secret_env(key: str, default: str = "") -> str:
    v = os.environ.get(key, "").strip()
    if v:
        return v
    try:
        return str(st.secrets.get(key, "") or "").strip()
    except Exception:
        return default or ""


def _default_langflow_api_key() -> str:
    v = os.environ.get("LANGFLOW_API_KEY", "").strip()
    if v:
        return v
    try:
        return str(st.secrets.get("LANGFLOW_API_KEY", "") or "").strip()
    except Exception:
        return ""


def _headers(api_key: str | None = None) -> dict[str, str]:
    h: dict[str, str] = {"Content-Type": "application/json"}
    key = (api_key or "").strip() or _default_langflow_api_key()
    if key:
        h["x-api-key"] = key
    return h


def _strip_markdown_code_fence(text: str) -> str:
    t = text.strip()
    if not t.startswith("```"):
        return t
    first_nl = t.find("\n")
    if first_nl == -1:
        return t
    rest = t[first_nl + 1 :]
    last_fence = rest.rfind("```")
    if last_fence == -1:
        return t
    return rest[:last_fence].strip()


def _extract_first_json_object(text: str) -> str | None:
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def _try_parse_json_from_model_output(data: Any) -> dict[str, Any] | None:
    text = _extract_text_from_run_response(data)
    if not text:
        return None
    text = _strip_markdown_code_fence(text)
    blob = _extract_first_json_object(text)
    if not blob:
        m = re.search(r"\{[\s\S]*\}", text)
        blob = m.group(0) if m else None
    if not blob:
        return None
    try:
        return json.loads(blob)
    except json.JSONDecodeError:
        return None


def _extract_text_from_run_response(data: Any) -> str | None:
    if isinstance(data, str):
        return data
    if not isinstance(data, dict):
        return None

    for path in (
        ("outputs", 0, "outputs", 0, "results", "message", "text"),
        ("outputs", 0, "outputs", 0, "results", "message", "data", "text"),
        ("outputs", 0, "outputs", 0, "artifacts", "message"),
    ):
        cur: Any = data
        try:
            for p in path:
                cur = cur[p] if isinstance(p, int) else cur.get(p)
            if isinstance(cur, str) and cur.strip():
                return cur
        except (KeyError, IndexError, TypeError):
            continue

    def walk(obj: Any) -> str | None:
        if isinstance(obj, str) and len(obj) > 20 and "{" in obj:
            return obj
        if isinstance(obj, dict):
            for k in ("text", "message", "output"):
                if k in obj and isinstance(obj[k], str):
                    return obj[k]
            for v in obj.values():
                r = walk(v)
                if r:
                    return r
        if isinstance(obj, list):
            for item in obj:
                r = walk(item)
                if r:
                    return r
        return None

    return walk(data)


def _ensure_email_header_newlines(text: str) -> str:
    if not text:
        return text
    s = text.strip()
    if "\nTO:" not in s and " TO:" in s:
        s = s.replace(" TO:", "\nTO:", 1)
    if "\nSUBJECT:" not in s and " SUBJECT:" in s:
        s = s.replace(" SUBJECT:", "\nSUBJECT:", 1)
    return s


def _parse_email_scenario(text: str) -> dict[str, str]:
    raw = text.replace("\r\n", "\n").strip()
    lines = raw.split("\n")
    out = {"from": "", "to": "", "subject": "", "body": raw, "raw": raw}
    idx_map: dict[str, int] = {"from": -1, "to": -1, "subject": -1}
    for i, line in enumerate(lines):
        s = line.strip()
        if not s:
            continue
        up = s.upper()
        if up.startswith("FROM:"):
            out["from"] = s.split(":", 1)[1].strip()
            idx_map["from"] = i
        elif up.startswith("TO:"):
            out["to"] = s.split(":", 1)[1].strip()
            idx_map["to"] = i
        elif up.startswith("SUBJECT:"):
            out["subject"] = s.split(":", 1)[1].strip()
            idx_map["subject"] = i
    if out["from"] or out["to"] or out["subject"]:
        last_h = max(idx_map["from"], idx_map["to"], idx_map["subject"])
        if last_h >= 0:
            rest = lines[last_h + 1 :]
            while rest and not rest[0].strip():
                rest = rest[1:]
            out["body"] = "\n".join(rest).strip() or out["body"]
    return out


def _display_name_from_address(addr: str) -> str:
    a = addr.strip()
    if not a:
        return "Unknown sender"
    if "<" in a and ">" in a:
        name = a.split("<", 1)[0].strip().strip('"').strip("'")
        return name or _display_name_from_address(a.split("<", 1)[1].split(">", 1)[0].strip())
    if "@" in a:
        local = a.split("@", 1)[0]
        pretty = local.replace(".", " ").replace("_", " ").replace("-", " ").strip()
        return pretty.title() if pretty else local
    return a[:56]


def _initial_for_avatar(label: str) -> str:
    for ch in label:
        if ch.isalnum():
            return ch.upper()
    return "?"


def _received_meta_line(sent_at: datetime | None = None) -> str:
    dt = sent_at or datetime.now()
    return dt.strftime("%b %d, %Y · %H:%M") + " · Standard"


_FIRST_SYNTH = ("Alex", "Jordan", "Sam", "Riley", "Casey", "Morgan", "Jamie", "Taylor", "Devon", "Avery")
_LAST_SYNTH = ("Nguyen", "Patel", "Garcia", "Kim", "Okafor", "Silva", "Chen", "Walsh", "Brooks", "Martinez")


def _domain_from_to_header(text: str) -> str | None:
    for line in text.replace("\r\n", "\n").split("\n"):
        ls = line.strip()
        if ls.upper().startswith("TO:"):
            m = re.search(r"@([\w.-]+\.[A-Za-z]{2,})", ls)
            if m:
                return m.group(1).lower()
    return None


def _fallback_mail_domain(industry: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "", industry.lower())[:18] or "org"
    return f"{slug}.mail.example"


def _synthetic_identity(
    question_id: str,
    industry: str,
    role: str,
    sent_at: datetime,
    mail_domain: str,
) -> dict[str, str]:
    seed = hashlib.md5(f"{question_id}|{industry}|{role}".encode()).hexdigest()
    n = int(seed[:12], 16)
    first = _FIRST_SYNTH[n % len(_FIRST_SYNTH)]
    last = _LAST_SYNTH[(n // 5) % len(_LAST_SYNTH)]
    local = f"{first.lower()}.{last.lower()}"
    local = re.sub(r"[^a-z0-9.]", "", local) or "employee.user"
    full_name = f"{first} {last}"
    return {
        "recipient_full_name": full_name,
        "recipient_first": first,
        "recipient_last": last,
        "recipient_local": local,
        "recipient_email": f"{local}@{mail_domain}",
        "date_long": sent_at.strftime("%B %d, %Y"),
        "date_short": sent_at.strftime("%m/%d/%Y"),
        "date_weekday": sent_at.strftime("%A, %B %d, %Y"),
    }


def _fill_placeholder_tokens(text: str, ident: dict[str, str]) -> str:
    if not text:
        return text
    t = text
    t = re.sub(r"\[Recipient Name\](@[\w.\-]+)", ident["recipient_local"] + r"\1", t, flags=re.I)
    t = re.sub(r"\[Recipient'?s Name\]", ident["recipient_full_name"], t, flags=re.I)
    t = re.sub(r"\[Recipient Name\]", ident["recipient_full_name"], t, flags=re.I)
    t = re.sub(r"\[Loan\s*Officer'?s\s+Email\s+Address\]", ident["recipient_email"], t, flags=re.I)
    t = re.sub(r"\[LoanOfficerName\]", ident["recipient_first"], t, flags=re.I)
    t = re.sub(r"\[Employee Name\]", ident["recipient_full_name"], t, flags=re.I)
    t = re.sub(r"\[User Name\]", ident["recipient_full_name"], t, flags=re.I)
    t = re.sub(r"\[Your Name\]", ident["recipient_full_name"], t, flags=re.I)
    t = re.sub(r"\[Team Member Name\]", ident["recipient_full_name"], t, flags=re.I)
    t = re.sub(r"\[Name\]", ident["recipient_first"], t, flags=re.I)
    t = re.sub(r"\[DATE OF EMAIL\]", ident["date_long"], t, flags=re.I)
    t = re.sub(r"\[Date of Email\]", ident["date_long"], t, flags=re.I)
    t = re.sub(r"\[DATE\]", ident["date_long"], t, flags=re.I)
    t = re.sub(r"\[Date\]", ident["date_short"], t, flags=re.I)
    t = re.sub(r"\[Today[^\]]*\]", ident["date_long"], t, flags=re.I)
    return t


def _clean_subject_display(subj: str) -> str:
    s = subj.strip()
    if re.match(r"(?i)^subject\s*:\s*", s):
        s = re.sub(r"(?i)^subject\s*:\s*", "", s).strip()
    return s


_LINK_STYLE = "color:#60a5fa;text-decoration:underline;word-break:break-all;"


def _is_safe_http_url(url: str) -> bool:
    u = url.strip().rstrip(").,;:\"'")
    if len(u) < 12 or len(u) > 2048:
        return False
    if not re.match(r"^https?://[^\s<>\"'{}|\\^`]+$", u, re.I):
        return False
    if re.search(r"(?i)javascript:", u[:40]):
        return False
    return True


def _md_bold_to_strong(escaped: str) -> str:
    return re.sub(
        r"\*\*([^*]{1,200})\*\*",
        lambda m: "<strong>" + m.group(1) + "</strong>",
        escaped,
    )


def _linkify_bare_https_in_escaped(escaped: str) -> str:
    def repl(m: re.Match[str]) -> str:
        u = m.group(0).rstrip(").,;:\"'")
        if not _is_safe_http_url(u):
            return m.group(0)
        he = html.escape(u, quote=True)
        return (
            f'<a href="{he}" target="_blank" rel="noopener noreferrer" '
            f'style="{_LINK_STYLE}">{he}</a>'
        )

    return re.sub(r"https?://[^\s<>]+", repl, escaped)


def _email_body_to_safe_html(body: str) -> str:
    if not body:
        return ""
    out: list[str] = []
    pos = 0
    md = re.compile(r"\[([^\]\n]{1,200})\]\((https?://[^)\s]{6,2000})\)")
    for m in md.finditer(body):
        chunk = body[pos : m.start()]
        esc = html.escape(chunk)
        esc = _md_bold_to_strong(esc)
        out.append(_linkify_bare_https_in_escaped(esc))
        label, raw_url = m.group(1), m.group(2).rstrip(").,")
        if not _is_safe_http_url(raw_url):
            out.append(html.escape(m.group(0)))
        else:
            he = html.escape(raw_url.strip(), quote=True)
            le = html.escape(label, quote=True)
            out.append(
                f'<a href="{he}" target="_blank" rel="noopener noreferrer" '
                f'style="{_LINK_STYLE}">{le}</a>'
            )
        pos = m.end()
    tail = html.escape(body[pos:])
    tail = _md_bold_to_strong(tail)
    out.append(_linkify_bare_https_in_escaped(tail))
    return "".join(out)


def _strip_training_prompt_tail(body: str) -> str:
    if not (body and body.strip()):
        return body
    b = body.rstrip()
    tail_patterns = (
        r"\n+\s*Is this\s+message\s+Phish(?:ing)?\s+or\s+Legitimate\?\s*$",
        r"\n+\s*Is this\s+(?:a\s+)?(?:message\s+)?Phish(?:ing)?\s+or\s+Legitimate\?\s*$",
        r"\n+\s*Is this\s+phishing\s+or\s+legitimate\?\s*$",
        r"\n+\s*(?:Please\s+)?(?:state|determine|decide)\s+whether\s+this\s+is\s+phish(?:ing)?\s+or\s+legitimate[^.]*\.\s*$",
    )
    original = b
    for _ in range(4):
        changed = False
        for pat in tail_patterns:
            nb = re.sub(pat, "", b, flags=re.I)
            if nb != b:
                b = nb.rstrip()
                changed = True
        if not changed:
            break
    if len(b.strip()) < 12 and len(original.strip()) >= 12:
        return original.rstrip()
    return b.rstrip()


def _sanitize_feedback_display(text: str) -> str:
    if not text or not text.strip():
        return text
    lines = text.splitlines()
    out: list[str] = []
    skip = False
    for line in lines:
        if re.match(r"(?i)^##\s*How\s+to\s+Improve\b", line.strip()):
            skip = True
            continue
        if skip and re.match(r"(?i)^##\s+\S", line):
            skip = False
        if not skip:
            out.append(line)
    return "\n".join(out).strip()


def _split_feedback_h2_sections(text: str) -> dict[str, str]:
    d: dict[str, str] = {}
    if not text or not text.strip():
        return d
    lines = text.splitlines()
    cur: str | None = None
    buf: list[str] = []
    for line in lines:
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            if cur is not None:
                d[cur] = "\n".join(buf).strip()
            cur = m.group(1).strip().lower()
            buf = []
        else:
            buf.append(line)
    if cur is not None:
        d[cur] = "\n".join(buf).strip()
    return d


def _parse_feedback_result_kv(block: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in block.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^[-*]\s*(.+?)\s*:\s*(.+)$", line)
        if not m:
            continue
        key = re.sub(r"\*+", "", m.group(1)).strip().lower()
        val = m.group(2).strip().strip("*`").strip()
        out[key] = val
    return out


def _try_render_feedback_rich(text: str) -> bool:
    sections = _split_feedback_h2_sections(text)
    if "feedback result" not in sections:
        return False
    kv = _parse_feedback_result_kv(sections["feedback result"])
    if len(kv) < 2:
        return False

    industry = kv.get("industry", "")
    role = kv.get("role", "")
    verdict_raw = kv.get("verdict", "")
    verdict_clean = re.sub(r"[\[\]]", "", verdict_raw).strip().upper()
    expected = kv.get("expected answer", "")
    your_ans = kv.get("your answer", "")

    with st.container(border=True):
        st.markdown("#### Summary")
        c1, c2, c3 = st.columns(3)
        with c1:
            st.caption("Industry")
            st.write(industry or "—")
        with c2:
            st.caption("Role")
            st.write(role or "—")
        with c3:
            st.caption("Expected label")
            st.write(expected or "—")
        if "CORRECT" in verdict_clean:
            st.success(f"**Verdict:** {verdict_clean or verdict_raw}")
        elif "INCORRECT" in verdict_clean:
            st.error(f"**Verdict:** {verdict_clean or verdict_raw}")
        else:
            st.info(f"**Verdict:** {verdict_raw or '—'}")
        st.divider()
        st.caption("Your response (as submitted)")
        st.write(your_ans or "—")

    why = sections.get("why", "").strip()
    if why:
        with st.container(border=True):
            st.markdown("#### Why")
            st.markdown(why)

    sig = sections.get("key phishing signals", "").strip()
    if sig:
        with st.container(border=True):
            st.markdown("#### Key phishing signals")
            st.markdown(sig)

    handled = {"feedback result", "why", "key phishing signals"}
    extra = [(k, v) for k, v in sections.items() if k not in handled and v.strip()]
    for title, body in extra:
        with st.expander(title.title(), expanded=False):
            st.markdown(body)

    return True


def _render_email_like_message(
    text: str,
    *,
    heading: str = "Message to review",
    body_max_height_px: int = 300,
    question_id: str = "",
    industry: str = "",
    role: str = "",
) -> None:
    sent_at = datetime.now()
    widened = _ensure_email_header_newlines(text)
    mail_domain = _domain_from_to_header(widened) or _fallback_mail_domain(industry)
    ident = _synthetic_identity(question_id, industry, role, sent_at, mail_domain)
    filled = _fill_placeholder_tokens(widened, ident)
    normalized = _ensure_email_header_newlines(filled)
    p = _parse_email_scenario(normalized)
    st.markdown(f"##### {heading}")

    from_a = p["from"]
    to_a = p["to"]
    subj = _clean_subject_display(p["subject"])
    body = _strip_training_prompt_tail(p["body"])
    has_headers = bool(from_a or to_a or subj)

    display = _display_name_from_address(from_a) if from_a else "Unknown sender"
    initial = _initial_for_avatar(display)
    meta = html.escape(_received_meta_line(sent_at))
    disp_e = html.escape(display)
    from_e = html.escape(from_a) if from_a else html.escape("(address not shown)")
    to_e = html.escape(to_a) if to_a else html.escape("(recipient not shown)")
    sub_e = html.escape(subj) if subj else html.escape("(no subject)")
    body_e = _email_body_to_safe_html(body)

    avatar = (
        f'<div style="width:40px;height:40px;border-radius:50%;background:linear-gradient(145deg,#3b82f6,#1d4ed8);'
        f'display:flex;align-items:center;justify-content:center;font-weight:700;color:#fff;font-size:1rem;">'
        f"{html.escape(initial)}</div>"
    )

    if has_headers:
        block = f"""
<div style="font-family:system-ui,-apple-system,sans-serif;font-size:0.95rem;border:1px solid rgba(128,128,128,0.28);
border-radius:10px;padding:14px 16px;background:rgba(255,255,255,0.04);">
  <div style="opacity:0.82;font-size:0.78rem;margin-bottom:10px;">{meta} · <span style="color:#f87171;">&#9679;</span> Unread</div>
  <table style="width:100%;border-collapse:collapse;"><tr>
    <td style="width:48px;vertical-align:top;padding:0 10px 0 0;">{avatar}</td>
    <td style="vertical-align:top;padding:0;">
      <div style="font-weight:600;font-size:1.02rem;">{disp_e}</div>
      <div style="opacity:0.78;font-size:0.82rem;word-break:break-all;">{from_e}</div>
    </td>
  </tr></table>
  <div style="height:1px;background:rgba(128,128,128,0.25);margin:12px 0;"></div>
  <div style="font-size:0.86rem;"><span style="opacity:0.65;">To</span> &nbsp; <span style="word-break:break-all;">{to_e}</span></div>
  <div style="margin-top:6px;font-size:0.86rem;"><span style="opacity:0.65;">Subject</span> &nbsp; <strong>{sub_e}</strong></div>
  <div style="height:1px;background:rgba(128,128,128,0.2);margin:12px 0 10px 0;"></div>
  <div style="white-space:pre-wrap;line-height:1.55;font-size:0.92rem;max-height:{body_max_height_px}px;overflow-y:auto;">{body_e}</div>
</div>
"""
    else:
        block = f"""
<div style="font-family:system-ui,-apple-system,sans-serif;font-size:0.95rem;border:1px solid rgba(128,128,128,0.28);
border-radius:10px;padding:14px 16px;background:rgba(255,255,255,0.04);">
  <div style="opacity:0.82;font-size:0.78rem;margin-bottom:10px;">{meta}</div>
  <div style="white-space:pre-wrap;line-height:1.55;font-size:0.92rem;max-height:{body_max_height_px}px;overflow-y:auto;">{body_e}</div>
</div>
"""
    st.markdown(block, unsafe_allow_html=True)


def _cp932_safe_text(s: str) -> str:
    if not s:
        return s
    for bad, good in (
        ("\u2013", "-"),
        ("\u2014", "-"),
        ("\u2012", "-"),
        ("\u2010", "-"),
        ("\u2011", "-"),
        ("\u2212", "-"),
        ("\u00a0", " "),
        ("\u2018", "'"),
        ("\u2019", "'"),
        ("\u201c", '"'),
        ("\u201d", '"'),
        ("\u2026", "..."),
        ("\u00b7", "-"),
    ):
        s = s.replace(bad, good)
    return s.encode("cp932", errors="replace").decode("cp932")


def _deep_cp932_safe(obj: Any) -> Any:
    if isinstance(obj, str):
        return _cp932_safe_text(obj)
    if isinstance(obj, dict):
        return {k: _deep_cp932_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_deep_cp932_safe(v) for v in obj]
    return obj


def run_langflow(
    base_url: str,
    flow_id: str,
    api_key: str | None,
    *,
    input_value: str = "",
    tweaks: dict[str, Any] | None = None,
    omit_input_value: bool = False,
) -> dict[str, Any]:
    """Use omit_input_value=True when sending only Chat tweaks (no top-level input_value)."""
    url = f"{base_url.rstrip('/')}/api/v1/run/{flow_id}"
    payload: dict[str, Any] = {
        "output_type": "chat",
        "input_type": "chat",
        "session_id": str(uuid.uuid4()),
    }
    if not omit_input_value:
        payload["input_value"] = _cp932_safe_text(input_value)
    if tweaks:
        payload["tweaks"] = _deep_cp932_safe(tweaks)
    payload = _deep_cp932_safe(payload)
    r = requests.post(url, json=payload, headers=_headers(api_key), timeout=120)
    r.raise_for_status()
    return r.json()


def main() -> None:
    st.set_page_config(
        page_title="Security Awareness Coach",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    if "current_question" not in st.session_state:
        st.session_state.current_question = None

    st.title("Security Awareness Coach")
    st.divider()

    with st.sidebar:
        with st.expander("Langflow URL, API key, flow & component IDs", expanded=False):
            base_url = st.text_input(
                "Langflow URL",
                value=os.environ.get("LANGFLOW_URL", DEFAULT_LANGFLOW_URL),
                help="Env: LANGFLOW_URL",
            )
            api_key = st.text_input(
                "API key",
                value=_default_langflow_api_key(),
                type="password",
                help="Env LANGFLOW_API_KEY or .streamlit/secrets.toml if empty.",
            )

            st.markdown("**Generate scenario**")
            flow_id_gen = st.text_input(
                "FLOW_ID (generate)",
                value=os.environ.get("LANGFLOW_FLOW_ID", DEFAULT_FLOW_ID_GENERATE),
            )
            gen_tweak_preset = st.selectbox(
                "Text Input node IDs (generate)",
                options=[
                    "embedded_defaults",
                    "custom",
                ],
                format_func=lambda x: {
                    "embedded_defaults": (
                        f"Embedded: industry = {GENERATE_TWEAK_INDUSTRY_ID}, "
                        f"role = {GENERATE_TWEAK_ROLE_ID}"
                    ),
                    "custom": "Custom Text Input IDs",
                }[x],
                index=0,
            )
            if gen_tweak_preset == "embedded_defaults":
                tweak_industry = GENERATE_TWEAK_INDUSTRY_ID
                tweak_role = GENERATE_TWEAK_ROLE_ID
            else:
                tweak_industry = st.text_input(
                    "Industry Text Input ID",
                    value=os.environ.get("LANGFLOW_TWEAK_INDUSTRY_KEY", GENERATE_TWEAK_INDUSTRY_ID),
                )
                tweak_role = st.text_input(
                    "Role Text Input ID",
                    value=os.environ.get("LANGFLOW_TWEAK_ROLE_KEY", GENERATE_TWEAK_ROLE_ID),
                )

            st.markdown("**Analyze & feedback**")
            fb_flow_preset = st.selectbox(
                "FLOW_ID (feedback)",
                options=["embedded_defaults", "custom"],
                format_func=lambda x: {
                    "embedded_defaults": "Embedded default (from app)",
                    "custom": "Custom FLOW_ID",
                }[x],
                index=0,
            )
            if fb_flow_preset == "embedded_defaults":
                flow_id_fb = DEFAULT_FLOW_ID_FEEDBACK
            else:
                flow_id_fb = st.text_input(
                    "FLOW_ID (feedback)",
                    value=os.environ.get("LANGFLOW_FEEDBACK_FLOW_ID", DEFAULT_FLOW_ID_FEEDBACK),
                )

            with st.expander("Feedback flow: Text Input & Chat node IDs", expanded=False):
                st.caption(
                    "Four Text Inputs + one Chat Input, passed as `tweaks`. "
                    "Correctness is judged in Langflow. Optional overrides: `LANGFLOW_TWEAK_FB_*` in secrets."
                )
                fb_tw_mode = st.selectbox(
                    "Component ID source",
                    options=["embedded_app", "manual_sidebar"],
                    format_func=lambda x: {
                        "embedded_app": "From app.py / secrets",
                        "manual_sidebar": "Type IDs below",
                    }[x],
                    index=0,
                    key="fb_tw_mode_select",
                )

                def _fb_key_embedded(const: str, env_key: str) -> str:
                    return (const.strip() or _secret_env(env_key, "")).strip()

                if fb_tw_mode == "embedded_app":
                    fb_ind = _fb_key_embedded(FEEDBACK_TWEAK_INDUSTRY_ID, "LANGFLOW_TWEAK_FB_INDUSTRY")
                    fb_role = _fb_key_embedded(FEEDBACK_TWEAK_ROLE_ID, "LANGFLOW_TWEAK_FB_ROLE")
                    fb_q = _fb_key_embedded(FEEDBACK_TWEAK_QUESTION_TEXT_ID, "LANGFLOW_TWEAK_FB_QUESTION")
                    fb_ca = _fb_key_embedded(FEEDBACK_TWEAK_CORRECT_ANSWER_ID, "LANGFLOW_TWEAK_FB_CORRECT")
                    fb_chat = _fb_key_embedded(FEEDBACK_CHAT_INPUT_ID, "LANGFLOW_TWEAK_FB_CHAT")
                    missing = [
                        n
                        for n, v in zip(
                            ("industry", "role", "question_text", "correct_answer", "chat_input"),
                            (fb_ind, fb_role, fb_q, fb_ca, fb_chat),
                        )
                        if not v
                    ]
                    if missing:
                        st.warning(
                            "Embedded mode: set IDs in **app.py** or **secrets.toml**. Missing: "
                            + ", ".join(missing)
                        )
                else:
                    fb_ind = st.text_input(
                        "industry Text Input ID",
                        value=_secret_env("LANGFLOW_TWEAK_FB_INDUSTRY"),
                        key="fb_tw_industry",
                    )
                    fb_role = st.text_input(
                        "role Text Input ID",
                        value=_secret_env("LANGFLOW_TWEAK_FB_ROLE"),
                        key="fb_tw_role",
                    )
                    fb_q = st.text_input(
                        "question_text Text Input ID",
                        value=_secret_env("LANGFLOW_TWEAK_FB_QUESTION"),
                        key="fb_tw_question",
                    )
                    fb_ca = st.text_input(
                        "correct_answer Text Input ID",
                        value=_secret_env("LANGFLOW_TWEAK_FB_CORRECT"),
                        key="fb_tw_correct",
                    )
                    fb_chat = st.text_input(
                        "Chat Input ID (learner message)",
                        value=_secret_env("LANGFLOW_TWEAK_FB_CHAT", FEEDBACK_CHAT_INPUT_ID),
                        key="fb_tw_chat",
                    )

    tab_gen, tab_ans = st.tabs(["1 · Generate scenario", "2 · Analyze & feedback"])

    with tab_gen:
        col1, col2 = st.columns(2)
        with col1:
            industry = st.text_input("Industry", value="Finance (PNCbank)")
        with col2:
            role = st.text_input("Role", value="Loan Officer")

        if st.button("Generate scenario", type="primary"):
            if not str(tweak_industry).strip() or not str(tweak_role).strip():
                st.error(
                    "Open the sidebar (☰), expand **Langflow URL, API key, flow & component IDs**, "
                    "and set both generate Text Input IDs (or switch to embedded defaults)."
                )
                return
            try:
                tweaks = {
                    tweak_industry.strip(): {"input_value": industry},
                    tweak_role.strip(): {"input_value": role},
                }
                with st.spinner("Calling Langflow…"):
                    data = run_langflow(base_url, flow_id_gen, api_key, tweaks=tweaks)
            except requests.HTTPError as e:
                st.error(f"HTTP error: {e}")
                if e.response is not None:
                    st.code(e.response.text[:4000])
                return
            except requests.RequestException as e:
                st.error(f"Request failed: {e}")
                return

            parsed = _try_parse_json_from_model_output(data)
            if not parsed or "question_text" not in parsed or "correct_answer" not in parsed:
                st.warning("Could not parse generation JSON.")
                with st.expander("Raw response"):
                    st.json(data)
                return

            st.session_state.current_question = {
                "question_id": str(uuid.uuid4()),
                "industry": _cp932_safe_text(str(industry)),
                "role": _cp932_safe_text(str(role)),
                "question_text": _cp932_safe_text(str(parsed["question_text"])),
                "correct_answer": _cp932_safe_text(str(parsed["correct_answer"])),
                "rationale_for_instructors": _cp932_safe_text(str(parsed.get("rationale_for_instructors", ""))),
            }
            st.success("Scenario stored in session. Open **2 · Analyze & feedback**.")
            st.info(f"**question_id** (session): `{st.session_state.current_question['question_id']}`")

            with st.expander("Raw parsed JSON (debug)", expanded=False):
                st.json(parsed)

            qt = _ensure_email_header_newlines(st.session_state.current_question["question_text"])
            with st.container(border=True):
                _render_email_like_message(
                    qt,
                    heading="Generated scenario (preview)",
                    body_max_height_px=280,
                    question_id=str(st.session_state.current_question["question_id"]),
                    industry=str(st.session_state.current_question["industry"]),
                    role=str(st.session_state.current_question["role"]),
                )

            with st.expander("Instructor rationale (optional)", expanded=False):
                st.markdown(st.session_state.current_question.get("rationale_for_instructors") or "—")

            with st.expander("Raw response (full JSON)", expanded=False):
                st.json(data)

    with tab_ans:
        cq = st.session_state.current_question
        if not cq:
            st.warning("Generate a scenario in **1 · Generate scenario** first, then return here.")
            return

        main_col, side_col = st.columns((5, 2), gap="large")
        with main_col:
            with st.container(border=True):
                _render_email_like_message(
                    cq["question_text"],
                    heading="Inbox",
                    body_max_height_px=280,
                    question_id=str(cq["question_id"]),
                    industry=str(cq["industry"]),
                    role=str(cq["role"]),
                )
        with side_col:
            st.markdown("##### Your context")
            st.metric("Industry", cq["industry"])
            st.metric("Role", cq["role"])
            st.caption("Internal reference")
            st.code(str(cq["question_id"]), language=None)

        st.markdown("##### Your response")
        st.caption(
            "Say whether this is **Phishing** or **Legitimate** and briefly **why** "
            "(who it claims to be, links or domains, urgency, anything that drove your decision)."
        )
        user_answer = st.text_area(
            "Your response",
            height=160,
            placeholder="Example: Phishing - the sender domain does not match our bank's official domain, and ...",
            label_visibility="collapsed",
        )

        col_a, col_b, _sp = st.columns((1.1, 1.4, 2.5))
        with col_a:
            submit = st.button("Get feedback", type="primary", use_container_width=True)
        with col_b:
            reveal = st.checkbox(
                "After submit: show official label (facilitator only)",
                value=False,
            )

        if submit:
            if not user_answer.strip():
                st.error("Please add your response before submitting.")
                return
            st.session_state.last_answer = {"submitted_answer": user_answer.strip()}
            if reveal:
                st.info(f"Official label (facilitator view): **{cq['correct_answer']}**")

            if not str(flow_id_fb).strip():
                st.warning(
                    "Open the sidebar (☰), expand **Langflow URL, API key, …**, and set a **FLOW_ID (feedback)**."
                )
                return

            need = [fb_ind, fb_role, fb_q, fb_ca, fb_chat]
            if not all(str(x).strip() for x in need):
                st.error(
                    "Open the sidebar → expand **Langflow …** → **Feedback flow: Text Input & Chat node IDs** "
                    "and fill all five component IDs (or use embedded IDs from app.py / secrets)."
                )
                return

            fb_tweaks: dict[str, Any] = {
                fb_ind.strip(): {"input_value": cq["industry"]},
                fb_role.strip(): {"input_value": cq["role"]},
                fb_q.strip(): {"input_value": cq["question_text"]},
                fb_ca.strip(): {"input_value": cq["correct_answer"]},
                fb_chat.strip(): {"input_value": user_answer.strip()},
            }
            try:
                with st.spinner("Preparing your feedback…"):
                    fb_data = run_langflow(
                        base_url,
                        flow_id_fb.strip(),
                        api_key,
                        tweaks=fb_tweaks,
                        omit_input_value=True,
                    )
            except requests.HTTPError as e:
                st.error(f"Feedback flow HTTP error: {e}")
                if e.response is not None:
                    st.code(e.response.text[:4000])
                detail = (e.response.text if e.response is not None else "") or ""
                if "cp932" in detail or "\\u2013" in detail or "codec can't encode" in detail:
                    st.warning(
                        "If this persists, the **en dash (–) or other Unicode** is likely inside your **Langflow graph** "
                        "(e.g. Prompt Template text), not only in the API payload. "
                        "Replace smart punctuation in that flow, or start Langflow with **PYTHONUTF8=1**."
                    )
                return
            except requests.RequestException as e:
                st.error(f"Feedback request failed: {e}")
                return

            fb_text = _extract_text_from_run_response(fb_data)
            if fb_text:
                fb_text = _sanitize_feedback_display(fb_text)
            st.divider()
            st.markdown("##### Feedback")
            if fb_text:
                if not _try_render_feedback_rich(fb_text):
                    with st.container(border=True):
                        st.markdown(fb_text)
            else:
                st.warning("No text in feedback response.")
                with st.expander("Raw feedback JSON"):
                    st.json(fb_data)


if __name__ == "__main__":
    main()
