# lambda_function.py
import os, json, re, base64, boto3
from urllib.parse import parse_qs, urlparse
from typing import Any, Dict, List, Optional, Tuple
from botocore.config import Config
from botocore.exceptions import ClientError

# ========= env =========
REGION              = os.getenv("REGION", "us-east-1")
MODEL_ARN           = os.getenv("MODEL_ARN")
NUM_RESULTS_DEFAULT = int(os.getenv("NUMBER_OF_RESULTS", "20"))
SEARCH_TYPE_DEFAULT = os.getenv("OVERRIDE_SEARCH_TYPE", "SEMANTIC")
BRAND               = os.getenv("BRAND_NAME", "HAL")
USE_CASE            = os.getenv("USE_CASE_TITLE", "AskAnswer")
SN_INSTANCE         = os.getenv("SN_INSTANCE", "princessrd")
CORS_ORIGIN         = os.getenv("CORS_ORIGIN", "*")
DEBUG_RAW           = (os.getenv("DEBUG_RAW", "false").lower() == "true")

# Role-based KB IDs (no default KB)
CUSTOMERS_KB_ID     = os.getenv("CUSTOMERS_KB_ID")
RESERVATION_KB_ID   = os.getenv("RESERVATION_KB_ID")
ONESOURCE_KB_ID     = os.getenv("ONESOURCE_KB_ID")

# Generation defaults
DEFAULT_TEMPERATURE = float(os.getenv("DEFAULT_TEMPERATURE", "0.6"))
DEFAULT_TOPP        = float(os.getenv("DEFAULT_TOPP", "0.9"))
DEFAULT_MAX_TOKENS  = int(os.getenv("DEFAULT_MAX_TOKENS", "900"))

# URL behavior — env flag currently unused but kept for future
DISABLE_URL_FALLBACK = (os.getenv("DISABLE_URL_FALLBACK", "false").lower() == "true")
URL_FIELD_NAME = os.getenv("URL_FIELD_NAME", "sn_url")
ALT_URL_KEYS = [k.strip() for k in os.getenv("ALT_URL_KEYS", "").split(",") if k.strip()]
INLINE_URLS = (os.getenv("INLINE_URLS", "true").lower() == "true")

# Numbered superscript inline citations like <sup>**[[1]](URL)**</sup>
INLINE_SUPERSCRIPT = (os.getenv("INLINE_SUPERSCRIPT", "false").lower() == "true")

# How much HTML to scan when extracting a KB id from source HTML
HTML_READ_BYTES = int(os.getenv("HTML_READ_BYTES", str(256 * 1024)))

# Optional verified mapping KBB… -> KB… (ground truth provided by you)
try:
    KB_REWRITE = json.loads(os.getenv("KB_REWRITE_JSON", "{}"))
except Exception:
    KB_REWRITE = {}

# Default prompt
PROMPT_TMPL = os.getenv(
    "PROMPT_TEMPLATE",
    """You are a grounded question-answering agent.

USER QUESTION:
{query}

Notes:
- Use ONLY information retrieved by the Knowledge Base.
- Do not invent facts. If the results do not contain enough information, say so.
- Do not include inline citations.
- Provide information only related to Enterprise Knowledge Base.
- Do not create citation url if the information is not realted to Enterprise Knowledge Base.

(Answer concisely; the system will append "## Sources" with URLs from metadata.)"""
)

client = boto3.client(
    "bedrock-agent-runtime",
    region_name=REGION,
    config=Config(connect_timeout=5, read_timeout=25, retries={"max_attempts": 3, "mode": "standard"}),
)
s3 = boto3.client("s3", region_name=REGION)

# ========= helpers =========
def _first(d: Dict, *paths, default=None):
    for p in paths:
        cur = d
        ok = True
        for k in p:
            if isinstance(cur, dict) and k in cur:
                cur = cur[k]
            else:
                ok = False
                break
        if ok:
            return cur
    return default


def _get_meta_field(md: Dict, key: str) -> Optional[str]:
    if key in md and isinstance(md[key], (str, int, float)):
        return str(md[key])
    val = _first(md, ("metadataAttributes", key, "value", "stringValue")) \
          or _first(md, ("metadataAttributes", key, "value", "numberValue"))
    return str(val) if val is not None else None


def _build_sn_url_from_kb(kb_number: str) -> str:
    return f"https://{SN_INSTANCE}.service-now.com/answers_hal_shoreside?sysparm_article={kb_number}&id=kb_article_view"


# ===== Permissive validation + canonicalization =====
KB_RE  = re.compile(r"^KB\d+$", re.IGNORECASE)
KBB_RE = re.compile(r"^KBB\d+$", re.IGNORECASE)


def _is_valid_sn_kb_url(url: Optional[str], kb_number: Optional[str]) -> bool:
    """Accept any ServiceNow path on the right instance as long as sysparm_article=KB#### exists."""
    if not url or not isinstance(url, str):
        return False
    expected_host = f"{SN_INSTANCE}.service-now.com"
    try:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.netloc != expected_host:
            return False
        qs = parse_qs(parsed.query)
        got = (qs.get("sysparm_article", [""])[0] or "").upper()
        if kb_number:
            return got == kb_number.upper()
        return bool(KB_RE.match(got))
    except Exception:
        return False


def _canonicalize_sn_url(url: str) -> Optional[str]:
    """Normalize any valid SN URL to canonical answers_hal_shoreside URL."""
    try:
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        kb = (qs.get("sysparm_article", [""])[0] or "").upper()
        if not KB_RE.match(kb):
            return None
        return _build_sn_url_from_kb(kb)
    except Exception:
        return None


# -------- KB extraction from S3 key path (safe fallback) --------
KB_IN_KEY_RE = re.compile(r"(KB\d+)", re.IGNORECASE)


def _parse_s3_uri(uri: str) -> Tuple[str, str]:
    if not uri.startswith("s3://"):
        raise ValueError("not an s3:// uri")
    without = uri[len("s3://"):]
    bucket, _, key = without.partition("/")
    if not bucket or not key:
        raise ValueError("bad s3 uri")
    return bucket, key


def _kb_from_s3_key(key: str) -> Optional[str]:
    m = KB_IN_KEY_RE.search(key or "")
    return m.group(1).upper() if m else None


# Accept id param as optional in HTML page (some pages omit it)
KB_URL_RE   = re.compile(
    r"https://[a-z0-9.-]+/answers_hal_shoreside\?[^ \t\r\n]*\bsysparm_article=(KB\d+)\b[^ \t\r\n]*",
    re.IGNORECASE,
)
KB_TOKEN_RE = re.compile(r"\b(KB\d+)\b", re.IGNORECASE)


def _scan_html_for_kb(s3_uri: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """
    Read up to HTML_READ_BYTES from the HTML and try to extract a canonical KB id or URL.
    Returns (kb_number, kb_url). Only KB (not KBB) is accepted. Never throws.
    """
    if not s3_uri:
        return None, None
    try:
        bkt, key = _parse_s3_uri(s3_uri)
    except Exception:
        return None, None

    try:
        obj = s3.get_object(Bucket=bkt, Key=key, Range=f"bytes=0-{max(0, HTML_READ_BYTES-1)}")
        body = obj.get("Body")
        data = body.read().decode("utf-8", "ignore") if body else ""
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        if code in ("InvalidRange", "416"):
            try:
                obj = s3.get_object(Bucket=bkt, Key=key)
                body = obj.get("Body")
                data = body.read(HTML_READ_BYTES).decode("utf-8", "ignore") if body else ""
            except Exception:
                return None, None
        else:
            return None, None
    except Exception:
        return None, None

    if not data:
        return None, None

    m = KB_URL_RE.search(data)
    if m:
        kb = m.group(1).upper()
        return kb, _build_sn_url_from_kb(kb)

    m = KB_TOKEN_RE.search(data)
    if m:
        kb = m.group(1).upper()
        return kb, _build_sn_url_from_kb(kb)

    return None, None


def _rewrite_to_kb(number: Optional[str], url: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """
    If we have KBB and a verified mapping in KB_REWRITE, rewrite to KB and rebuild URL.
    """
    candidate = None
    if number and KBB_RE.match(str(number)):
        candidate = str(number).upper()
    elif url:
        try:
            qs = parse_qs(urlparse(url).query)
            art = (qs.get("sysparm_article", [""])[0] or "").upper()
            if KBB_RE.match(art):
                candidate = art
        except Exception:
            pass
    if not candidate:
        return number, url
    kb = KB_REWRITE.get(candidate)
    if kb and KB_RE.match(kb.upper()):
        kb = kb.upper()
        return kb, _build_sn_url_from_kb(kb)
    return number, url


def _get_kb_number(md: Dict) -> Optional[str]:
    """
    Prefer metadataAttributes.{filterable|number}.value.stringValue, then flat metadata.number.
    As a last resort, extract KB#### from html_key.
    """
    # filterable.number
    ma_num_filterable = _first(md, ("metadataAttributes", "filterable", "number"))
    if isinstance(ma_num_filterable, dict):
        v = _first(ma_num_filterable, ("value", "stringValue"))
        if isinstance(v, str) and KB_RE.match(v):
            return v.upper()

    # metadataAttributes.number
    ma_num = _first(md, ("metadataAttributes", "number", "value", "stringValue"))
    if isinstance(ma_num, str) and KB_RE.match(ma_num):
        return ma_num.upper()

    # flat number
    flat_num = md.get("number")
    if isinstance(flat_num, str) and KB_RE.match(flat_num):
        return flat_num.upper()

    # fallback: html_key
    html_key = md.get("html_key") or _get_meta_field(md, "html_key")
    if isinstance(html_key, str):
        m = re.search(r"(KB\d+)", html_key, re.IGNORECASE)
        if m:
            return m.group(1).upper()

    return None


def _get_url_from_metadata(md: Dict) -> Optional[str]:
    """
    Return the first URL we can find in metadata.
    Looks in:
      - configured top-level keys (e.g., 'sn_url')
      - metadataAttributes.nonFilterable / metadataAttributes.filterable / metadataAttributes.attributes
      - nested {value:{stringValue|numberValue}} shapes (one extra nesting level)
    """
    # 1) Direct hits by configured key(s)
    for k in [URL_FIELD_NAME] + ALT_URL_KEYS:
        u = _get_meta_field(md, k)
        if isinstance(u, str) and u.startswith("http"):
            return u

    # 2) Probe structured buckets under metadataAttributes
    attrs = md.get("metadataAttributes") or {}
    buckets: List[Dict[str, Any]] = []
    if isinstance(attrs, dict):
        for sub in ("nonFilterable", "filterable", "attributes"):
            v = attrs.get(sub)
            if isinstance(v, dict):
                buckets.append(v)
        if not buckets:
            buckets = [attrs]  # sometimes values live directly under metadataAttributes

    def _val_to_url(val) -> Optional[str]:
        if isinstance(val, str) and val.startswith("http"):
            return val
        if isinstance(val, dict):
            s = _first(val, ("value", "stringValue")) or _first(val, ("value", "numberValue"))
            if isinstance(s, str) and s.startswith("http"):
                return s
        return None

    for b in buckets:
        for v in b.values():
            u = _val_to_url(v)
            if u:
                return u
            if isinstance(v, dict):
                for vv in v.values():
                    uu = _val_to_url(vv)
                    if uu:
                        return uu

    # 3) Tiny depth-limited fallback walk
    def _find_url(obj, depth=0):
        if depth > 3:
            return None
        if isinstance(obj, str) and obj.startswith("http"):
            return obj
        if isinstance(obj, dict):
            for vv in obj.values():
                r = _find_url(vv, depth + 1)
                if r:
                    return r
        if isinstance(obj, list):
            for vv in obj:
                r = _find_url(vv, depth + 1)
                if r:
                    return r
        return None

    return _find_url(attrs)


def _extract_ref_info(ref: Dict) -> Dict[str, Any]:
    """
    Build {number, url, score} for a retrieved reference.
    Only return a URL if we can prove a KB id (KB####).
    Never throws.
    """
    md = ref.get("metadata") or {}
    url = _get_url_from_metadata(md)

    score = ref.get("score") or ref.get("relevanceScore")
    try:
        score = float(score) if score is not None else None
    except Exception:
        score = None

    # 1) If metadata already has a ServiceNow URL, try to normalize it first
    try:
        if url:
            canon = _canonicalize_sn_url(url)
            if canon and _is_valid_sn_kb_url(canon, None):
                kb_qs = parse_qs(urlparse(canon).query).get("sysparm_article", [""])[0].upper()
                return {"number": kb_qs, "url": canon, "score": score}
            # fallback: accept the original if already valid
            if _is_valid_sn_kb_url(url, None):
                kb_qs = parse_qs(urlparse(url).query).get("sysparm_article", [""])[0].upper()
                if KB_RE.match(kb_qs):
                    return {"number": kb_qs, "url": url, "score": score}
    except Exception:
        pass

    # 2) If metadata provides a KB#### number, build a canonical URL from it
    try:
        kb_from_meta = _get_kb_number(md)
        if kb_from_meta and KB_RE.match(kb_from_meta):
            kb_url = _build_sn_url_from_kb(kb_from_meta)
            if _is_valid_sn_kb_url(kb_url, kb_from_meta):
                return {"number": kb_from_meta, "url": kb_url, "score": score}
    except Exception:
        pass

    # 3) Otherwise, inspect the S3 HTML; if not found, derive KB#### from S3 key path
    try:
        loc_uri = (
            _first(ref, ("location", "s3Location", "uri"))
            or ref.get("location", {}).get("s3Uri")
            or _get_meta_field(md, "x-amz-bedrock-kb-source-uri")
        )
        if isinstance(loc_uri, str) and loc_uri.startswith("s3://"):
            # 3a) HTML scan for embedded URL/token
            kb_from_html, url_from_html = _scan_html_for_kb(loc_uri)
            if kb_from_html and url_from_html:
                return {"number": kb_from_html, "url": url_from_html, "score": score}

            # 3b) Fallback: parse KB#### from S3 key path
            bkt, key = _parse_s3_uri(loc_uri)
            kb_from_key = _kb_from_s3_key(key)
            if kb_from_key and KB_RE.match(kb_from_key):
                kb_url = _build_sn_url_from_kb(kb_from_key)
                if _is_valid_sn_kb_url(kb_url, kb_from_key):
                    return {"number": kb_from_key, "url": kb_url, "score": score}
    except Exception:
        pass

    # 4) Optional last resort: explicit verified KBB -> KB mapping.
    try:
        num_raw = _get_meta_field(md, "number")
        number, mapped_url = _rewrite_to_kb(num_raw, url)
        if number and mapped_url and _is_valid_sn_kb_url(mapped_url, number):
            return {"number": number, "url": mapped_url, "score": score}
    except Exception:
        pass

    # 5) No proven KB URL
    return {"number": None, "url": None, "score": score}


def _dedupe_refs(refs: List[Dict]) -> List[Dict[str, Any]]:
    best: Dict[str, Dict[str, Any]] = {}
    for r in refs:
        n, u, s = r.get("number"), r.get("url"), r.get("score")
        if not u:  # only keep proven KB URLs
            continue
        key = (n or u)
        prev = best.get(key)
        if prev is None or (s is not None and (prev.get("score") is None or s > prev["score"])):
            best[key] = {"number": n, "url": u, "score": s}
    return sorted(best.values(), key=lambda x: (-(x["score"] or 0.0), x.get("number") or x.get("url")))


def _corsify(body: Dict, status: int = 200) -> Dict:
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": CORS_ORIGIN,
            "Access-Control-Allow-Headers": "Content-Type, Authorization",
            "Access-Control-Allow-Methods": "POST, OPTIONS",
        },
        "body": json.dumps(body),
    }


def _parse_body(event) -> Dict[str, Any]:
    if isinstance(event, dict) and "body" not in event:
        return event
    raw = event.get("body", "")
    if not isinstance(raw, str):
        return raw if isinstance(raw, dict) else {}
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(raw).decode("utf-8", "ignore")
        except Exception:
            return {}
    s = raw.strip()
    if not s:
        return {}
    try:
        return json.loads(s)
    except Exception:
        try:
            qs = parse_qs(s)
            return {k: (v[0] if isinstance(v, list) and v else v) for k, v in qs.items()}
        except Exception:
            return {}


def _try_rag(kwargs: Dict[str, Any], search_type: str):
    try:
        return client.retrieve_and_generate(**kwargs)
    except Exception as e:
        msg = str(e)
        if ("HYBRID search type is not supported" in msg) and (search_type == "HYBRID"):
            kwargs_retry = dict(kwargs)
            cfg = kwargs_retry["retrieveAndGenerateConfiguration"]["knowledgeBaseConfiguration"]
            cfg["retrievalConfiguration"]["vectorSearchConfiguration"]["overrideSearchType"] = "SEMANTIC"
            return client.retrieve_and_generate(**kwargs_retry)
        raise


# ===========================
# UPDATED: pick ALL URLs (not just one)
# ===========================
def _pick_all_urls_from_refs(refs: List[Dict[str, Any]]) -> List[str]:
    """
    Return all provable URLs from retrievedReferences (deduped, best-score first).
    """
    try:
        extracted: List[Dict[str, Any]] = []
        for r in refs or []:
            try:
                extracted.append(_extract_ref_info(r))
            except Exception:
                pass
        chunks = _dedupe_refs(extracted)
        return [c["url"] for c in chunks if c.get("url")]
    except Exception:
        return []


# ===========================
# UPDATED: paragraph-aware placement when span is missing/invalid
# ===========================
def _find_part_end_index(answer_text: str, part_text: Optional[str]) -> Optional[int]:
    if not answer_text or not part_text or not isinstance(part_text, str):
        return None
    needle = part_text.strip()
    if not needle:
        return None

    idx = answer_text.rfind(needle)
    if idx != -1:
        return idx + len(needle)

    # whitespace-normalized fallback
    def _norm(s: str) -> str:
        return re.sub(r"\s+", " ", s.strip())

    norm_answer = _norm(answer_text)
    norm_needle = _norm(needle)
    if not norm_needle:
        return None

    idx2 = norm_answer.rfind(norm_needle)
    if idx2 == -1:
        return None

    # approximate mapping back to original text using a short hint
    hint = needle[:40].strip()
    if not hint:
        return None
    idx3 = answer_text.rfind(hint)
    if idx3 == -1:
        return None
    return idx3 + len(hint)


def _move_to_paragraph_end(answer_text: str, pos: int) -> int:
    if not isinstance(pos, int):
        return len(answer_text)
    pos = max(0, min(pos, len(answer_text)))
    if pos >= len(answer_text):
        return len(answer_text)

    rest = answer_text[pos:]
    blank = rest.find("\n\n")
    if blank != -1:
        return pos + blank  # end of paragraph, before blank line
    return len(answer_text)


# Robust inline injection with paragraph placement when spans invalid
def _inject_inline_sources(answer_text: str, citations: List[Dict[str, Any]], superscript: bool = False) -> str:
    if not answer_text or not citations:
        return answer_text

    url_index: Dict[str, int] = {}
    next_idx = 1

    # pos -> list of tokens
    insert_map: Dict[int, List[str]] = {}

    for cit in citations:
        grp = cit.get("generatedResponsePart", {}).get("textResponsePart", {})
        span = grp.get("span") or {}
        start = span.get("start")
        end = span.get("end")
        refs = cit.get("retrievedReferences") or []

        urls = _pick_all_urls_from_refs(refs)
        if not urls:
            continue

        tokens: List[str] = []
        for url in urls:
            if url not in url_index:
                url_index[url] = next_idx
                next_idx += 1
            idx = url_index[url]
            if superscript:
                tokens.append(f'<sup>**[[{idx}]]({url} " ")**</sup>')
            else:
                tokens.append(f" (Source: {url})")

        token = "".join(tokens)

        insert_pos: Optional[int] = None

        # 1) Use span if valid
        if isinstance(start, int) and isinstance(end, int) and 0 <= start <= end <= len(answer_text):
            insert_pos = end
        else:
            # 2) Fallback: locate the cited text inside answer_text and use end of that
            part_text = grp.get("text")
            part_end = _find_part_end_index(answer_text, part_text)
            if part_end is not None:
                insert_pos = part_end

        # 3) Last resort: end of answer (previous behavior)
        if insert_pos is None:
            insert_pos = len(answer_text)

        # Move to paragraph end to match your desired UX
        insert_pos = _move_to_paragraph_end(answer_text, insert_pos)

        insert_map.setdefault(insert_pos, []).append(token)

    if not insert_map:
        return answer_text

    # Insert from back to front
    out = answer_text
    for pos in sorted(insert_map.keys(), reverse=True):
        combined = "".join(insert_map[pos])
        out = out[:pos] + combined + out[pos:]
    return out


# Collect URLs from both span citations and top-level references
def _collect_urls_from_response(resp: Dict[str, Any]) -> List[str]:
    raw_cites: List[Dict[str, Any]] = []

    for cit in (resp.get("citations") or []):
        for ref in (cit.get("retrievedReferences") or []):
            try:
                raw_cites.append(_extract_ref_info(ref))
            except Exception:
                pass

    for ref in (resp.get("retrievedReferences") or []):
        try:
            raw_cites.append(_extract_ref_info(ref))
        except Exception:
            pass

    chunks = _dedupe_refs(raw_cites)
    urls: List[str] = []
    for c in chunks:
        u = c.get("url")
        if u and u not in urls:
            urls.append(u)
    return urls


# Role -> KB mapping
ROLE_TO_KB_ENV: Dict[str, Optional[str]] = {
    "customers":   CUSTOMERS_KB_ID,
    "reservation": RESERVATION_KB_ID,
    "onesource":   ONESOURCE_KB_ID,
}


def _resolve_kb_id(user_role: Optional[str]) -> Optional[str]:
    """
    Decide which KB to use based on userRole from the request.
    No default KB: userRole must map to a configured KB ID.
    """
    if not user_role or not isinstance(user_role, str):
        return None
    return ROLE_TO_KB_ENV.get(user_role.strip().lower())


# ========= main =========
def lambda_handler(event, context):
    if isinstance(event, dict) and event.get("httpMethod") == "OPTIONS":
        return _corsify({"ok": True})

    try:
        body = _parse_body(event)
        query = (body.get("query") or body.get("inputText") or "").strip()
        if not query:
            return _corsify({"error": "Missing 'query' or 'inputText'."}, 400)

        # Resolve KB based on userRole
        user_role_raw = body.get("userRole") or body.get("role") or body.get("user_role")
        user_role = user_role_raw.strip().lower() if isinstance(user_role_raw, str) else None
        kb_id = _resolve_kb_id(user_role)

        session_id   = body.get("sessionId") or ""
        model_arn    = body.get("modelArn") or MODEL_ARN
        num_results  = max(1, min(int(body.get("numberOfResults") or NUM_RESULTS_DEFAULT), 35))
        search_type  = (body.get("overrideSearchType") or SEARCH_TYPE_DEFAULT or "SEMANTIC").strip().upper()
        if search_type in ("VECTOR", "KEYWORD", "FULLTEXT"):
            search_type = "SEMANTIC"
        if search_type not in ("SEMANTIC", "HYBRID"):
            search_type = "SEMANTIC"

        brand        = body.get("brandName") or BRAND
        use_case     = body.get("useCaseTitle") or USE_CASE
        prompt_tmpl  = body.get("promptTemplate") or PROMPT_TMPL

        temperature = float(body.get("temperature", DEFAULT_TEMPERATURE))
        top_p       = float(body.get("topP", DEFAULT_TOPP))
        max_tokens  = int(body.get("maxTokens", DEFAULT_MAX_TOKENS))

        # Enforce: role must map to a KB, and model ARN must be set
        if not kb_id:
            return _corsify(
                {
                    "error": "Invalid or missing userRole. Must be one of: customers, reservation, onesource.",
                    "details": {
                        "receivedUserRole": user_role_raw,
                        "allowedRoles": list(ROLE_TO_KB_ENV.keys()),
                    },
                },
                400,
            )

        if not model_arn:
            return _corsify({"error": "MODEL_ARN must be set."}, 500)

        prompt = prompt_tmpl.format(
            brand=brand,
            use_case=use_case,
            query=query,
            sn_instance=SN_INSTANCE,
        )

        rag_cfg = {
            "type": "KNOWLEDGE_BASE",
            "knowledgeBaseConfiguration": {
                "knowledgeBaseId": kb_id,
                "modelArn": model_arn,
                "generationConfiguration": {
                    "inferenceConfig": {
                        "textInferenceConfig": {
                            "maxTokens": max_tokens,
                            "temperature": temperature,
                            "topP": top_p,
                        }
                    }
                },
                "retrievalConfiguration": {
                    "vectorSearchConfiguration": {
                        "numberOfResults": num_results,
                        "overrideSearchType": search_type,
                    }
                },
            },
        }

        kwargs: Dict[str, Any] = {
            "input": {"text": prompt},
            "retrieveAndGenerateConfiguration": rag_cfg,
        }
        if session_id:
            kwargs["sessionConfiguration"] = {"sessionId": session_id}

        resp = _try_rag(kwargs, search_type)

        answer_text = _first(resp, ("output", "text"), default="").strip()

        citations_list = resp.get("citations") or []
        # Try inline links (superscripts or plain). If spans are missing, we place at paragraph end.
        if citations_list:
            try:
                if INLINE_SUPERSCRIPT:
                    answer_text = _inject_inline_sources(answer_text, citations_list, superscript=True)
                elif INLINE_URLS:
                    answer_text = _inject_inline_sources(answer_text, citations_list, superscript=False)
            except Exception:
                pass

        # Always collect provable URLs, even without spans
        urls = _collect_urls_from_response(resp)

        # Also build chunks for clients that want structured refs (when not suppressing)
        raw_cites: List[Dict[str, Any]] = []
        for cit in citations_list:
            for ref in (cit.get("retrievedReferences") or []):
                try:
                    raw_cites.append(_extract_ref_info(ref))
                except Exception:
                    pass
        for ref in (resp.get("retrievedReferences") or []):
            try:
                raw_cites.append(_extract_ref_info(ref))
            except Exception:
                pass
        chunks = _dedupe_refs(raw_cites)

        # Build final answer
        final_answer = answer_text if answer_text else "No exact answer found in the provided results."

        # Guaranteed sources fallback
        if urls:
            if INLINE_SUPERSCRIPT:
                if not citations_list:  # no spans → no inline tokens injected
                    final_answer += "\n\n## Sources\n" + "\n".join(urls)
            else:
                # Also covers INLINE_URLS=False
                final_answer += "\n\n## Sources\n" + "\n".join(urls)
        else:
            final_answer += "\n\n*Note: No provable source URLs were available from retrieved references.*"

        out: Dict[str, Any] = {
            "answer": final_answer,
            "chunks": ([] if INLINE_SUPERSCRIPT else chunks),
        }
        if DEBUG_RAW:
            out["raw"] = resp
            out["debug"] = {
                "has_citations": bool(citations_list),
                "num_urls": len(urls),
                "inline_superscript": INLINE_SUPERSCRIPT,
            }
        return _corsify(out)

    except Exception as e:
        # Fail safe with structured error
        return _corsify({"error": f"{type(e).__name__}: {str(e)}"}, 500)
