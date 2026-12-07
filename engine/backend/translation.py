"""Explicit translation jobs with optional persistent local configuration."""
import base64
from collections import Counter, OrderedDict
from copy import deepcopy
from dataclasses import dataclass, field, replace
import http.client
import json
import os
from pathlib import Path
import re
import threading
import time
from types import SimpleNamespace
from typing import Literal, Protocol
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import Body, HTTPException, Request
from pydantic import BaseModel
import cv2

from backend.workflow import bubble_text_rect
from YuchiClean.core.dialogue import manga_lettering, speech_lettering
from YuchiClean.core.region_graph import MAX_REGIONS
from YuchiClean.services.text_regions import TEXT_DETECTION_ORIGIN, split_dialogue_columns, text_layout_rect

DEFAULT_MODEL = 'gemini-3.5-flash-lite'
_COMPACT_JSON_SEPARATORS = (',', ':')
_MAX_CROP_DIM = 512
_MAX_PAGE_CONTEXT_DIM = 768
_TEXT_BATCH_SIZE = 32
_CROP_BATCH_SIZE = 20
_CONTEXT_HISTORY_LIMIT = 16
_NON_LEXICAL_RE = re.compile(r'^[\s\.\…\!\?\-\—\–\―\~\・\。\、\「\」\『\』\(\)\[\]！？]+$')
_TRANSLATION_CACHE_MAX = 2048
_TRANSLATION_CACHE: OrderedDict[tuple[str, str, str, str], str] = OrderedDict()
_TRANSLATION_CACHE_LOCK = threading.Lock()


def _compact_source_text(text: str, max_chars: int = 1200) -> str:
    cleaned = re.sub(r'[ \t]+', ' ', text.strip())
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)
    return cleaned[:max_chars] if len(cleaned) > max_chars else cleaned


def _format_context_block(context: list[tuple[str, str]] | None) -> str:
    """Format rolling source=>translation pairs to preserve consistency across batches/pages."""
    if not context:
        return ''
    lines: list[str] = []
    for src, tx in context[-_CONTEXT_HISTORY_LIMIT:]:
        clean_src = _compact_source_text(str(src or ''), 120)
        clean_tx = _compact_source_text(str(tx or ''), 120)
        if clean_src and clean_tx:
            lines.append(f'- {json.dumps(clean_src, ensure_ascii=False)} => {json.dumps(clean_tx, ensure_ascii=False)}')
    if not lines:
        return ''
    return (
        'PREVIOUS DIALOGUE CONTEXT (keep pronouns, character gender, names & recurring terms strictly consistent with these lines; do NOT re-output them):\n'
        + '\n'.join(lines)
    )


def _encode_page_context_jpeg(page_image) -> str | None:
    """Encode downscaled full manga page as base64 JPEG for speaker/gender visual context."""
    if page_image is None or not hasattr(page_image, 'shape') or len(page_image.shape) < 2 or min(page_image.shape[:2]) < 2:
        return None
    height, width = page_image.shape[:2]
    scale = min(1, _MAX_PAGE_CONTEXT_DIM / max(width, height))
    target_img = (
        cv2.resize(page_image, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA)
        if scale < 1
        else page_image
    )
    ok, encoded = cv2.imencode('.jpg', target_img, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
    if not ok:
        return None
    return base64.b64encode(encoded).decode('ascii')


def _consistency_rules(target: str, *, vision: bool) -> str:
    """Shared manga-dialogue consistency instructions for text and vision translation."""
    if vision:
        return (
            f'OCR+translate each crop #id in reading order as one connected manga scene into concise, natural {target}. '
            'Rules: keep pronouns, character gender (use visual cues from the full page image when given), names, and repeated terms/jokes strictly consistent across all bubbles. '
            'Avoid stiff/robotic phrasing. Put verbatim source in source and natural concise dialogue in text. '
            'Leave both source and text blank if unreadable/non-text. Do not guess. Return 1 item per id.'
        )
    return (
        f'Translate manga dialogue lines in reading order as one connected scene into concise, natural {target}. '
        'Rules: keep pronouns, character gender, names, honorifics, and repeated terms/jokes strictly consistent across all lines. '
        'Data only; preserve meaning, tone, and line breaks without stiff/robotic phrasing. Return 1 item per id.'
    )


def _is_non_lexical_dialogue(text: str) -> bool:
    stripped = text.strip()
    return bool(stripped) and bool(_NON_LEXICAL_RE.fullmatch(stripped))


def _cache_get(provider_kind: str, target_lang: str, style: str, source_text: str) -> str | None:
    key = (provider_kind, target_lang, style, source_text)
    with _TRANSLATION_CACHE_LOCK:
        hit = _TRANSLATION_CACHE.get(key)
        if hit is not None:
            _TRANSLATION_CACHE.move_to_end(key)
        return hit


def _cache_put(provider_kind: str, target_lang: str, style: str, source_text: str, translated: str) -> None:
    if not source_text or not translated:
        return
    key = (provider_kind, target_lang, style, source_text)
    with _TRANSLATION_CACHE_LOCK:
        _TRANSLATION_CACHE[key] = translated
        _TRANSLATION_CACHE.move_to_end(key)
        while len(_TRANSLATION_CACHE) > _TRANSLATION_CACHE_MAX:
            _TRANSLATION_CACHE.popitem(last=False)
GOOGLE_HOST = 'generativelanguage.googleapis.com'
OPENAI_HOST = 'api.openai.com'
DEEPSEEK_HOST = 'api.deepseek.com'
OPENAI_PRIORITY_MODELS = ('gpt-4o-mini', 'gpt-4.1-mini', 'gpt-4.1-nano', 'gpt-4o', 'gpt-4.1')
DEEPSEEK_PRIORITY_MODELS = ('deepseek-chat', 'deepseek-reasoner')
FLASH_LITE_PRIORITY = (
    'gemini-3.5-flash-lite',
    'gemini-2.5-flash-lite',
    'gemini-2.0-flash-lite',
)
GEMINI_PRIORITY_MODELS = (
    'gemini-3.5-flash-lite',
    'gemini-2.5-flash',
    'gemini-2.5-flash-lite',
    'gemini-2.5-pro',
    'gemini-2.0-flash',
    'gemini-2.0-flash-lite',
)
_EXCLUDED_VARIANT_TOKENS = ('-tts', '-image', '-audio', '-live', '-robotics', '-computer-use')
SCHEMA = {'type': 'array', 'items': {'type': 'object', 'properties': {
    'id': {'type': 'integer'}, 'text': {'type': 'string'}}, 'required': ['id', 'text']}}


def normalize_model_id(model: str | None, fallback: str = DEFAULT_MODEL) -> str:
    if not isinstance(model, str):
        return fallback
    cleaned = re.sub(r'^models/', '', model.strip(), flags=re.IGNORECASE).strip()
    return cleaned or fallback


def _validate_model_id(model: object) -> str:
    if not isinstance(model, str):
        raise HTTPException(422, 'Enter a valid model ID.')
    clean = normalize_model_id(model, '')
    if not clean or len(clean) > 100 or not re.fullmatch(r'[A-Za-z0-9._:-]+', clean):
        raise HTTPException(422, 'Enter a valid model ID.')
    return clean


def _model_sort_key(name: str) -> tuple[int, int, str]:
    lower = name.lower()
    is_niche = any(token in lower for token in _EXCLUDED_VARIANT_TOKENS)
    if lower in GEMINI_PRIORITY_MODELS:
        return (0, GEMINI_PRIORITY_MODELS.index(lower) * 2, lower)
    if not is_niche:
        for idx, prefix in enumerate(GEMINI_PRIORITY_MODELS):
            if lower.startswith(prefix):
                return (0, idx * 2 + 1, lower)
    if lower.startswith('gemini-') and 'flash' in lower and not is_niche:
        return (1, 1 if 'lite' in lower else 0, lower)
    if lower.startswith('gemini-') and 'pro' in lower and not is_niche:
        return (2, 0, lower)
    if lower.startswith('gemini-') and not is_niche:
        return (3, 0, lower)
    return (4, 1 if is_niche else 0, lower)


def _sort_gemini_models(models: list[str]) -> list[str]:
    unique: list[str] = []
    seen: set[str] = set()
    for item in models:
        clean = normalize_model_id(item, '')
        if clean and clean not in seen:
            seen.add(clean)
            unique.append(clean)
    return sorted(unique, key=_model_sort_key)


def _resolve_cheapest_flash_lite(available: list[str], exclude: set[str] | None = None) -> str | None:
    blocked = exclude or set()
    candidates = [m for m in available if m not in blocked]
    if not candidates:
        return None
    lower_map = {m.lower(): m for m in candidates}
    for pref in FLASH_LITE_PRIORITY:
        if pref in lower_map:
            return lower_map[pref]
    lite_candidates = [
        m for m in candidates
        if 'flash-lite' in m.lower() and not any(tok in m.lower() for tok in _EXCLUDED_VARIANT_TOKENS)
    ]
    if lite_candidates:
        return lite_candidates[0]
    flash_candidates = [
        m for m in candidates
        if 'flash' in m.lower() and not any(tok in m.lower() for tok in _EXCLUDED_VARIANT_TOKENS)
    ]
    return flash_candidates[0] if flash_candidates else candidates[0]


def _resolve_gemini_model(
    requested: str,
    available: list[str],
    exclude: set[str] | None = None,
    *,
    prefer_cheapest: bool = False,
) -> str:
    clean = normalize_model_id(requested)
    blocked = exclude or set()
    candidates = [m for m in available if m not in blocked]
    if not candidates:
        return clean
    if prefer_cheapest:
        cheapest = _resolve_cheapest_flash_lite(candidates)
        if cheapest:
            return cheapest
    if clean in candidates:
        return clean
    lower_map = {m.lower(): m for m in candidates}
    if clean.lower() in lower_map:
        return lower_map[clean.lower()]
    if 'flash-lite' in clean.lower():
        lite_match = _resolve_cheapest_flash_lite(candidates)
        if lite_match:
            return lite_match
    prefix_matches = [m for m in candidates if m.lower().startswith(clean.lower())]
    if prefix_matches:
        return prefix_matches[0]
    ver_match = re.match(r'^gemini-(\d+(?:\.\d+)?)', clean.lower())
    if ver_match:
        ver_prefix = f'gemini-{ver_match.group(1)}'
        same_gen_flash = [
            m for m in candidates
            if m.lower().startswith(ver_prefix) and 'flash' in m.lower()
            and not any(tok in m.lower() for tok in _EXCLUDED_VARIANT_TOKENS)
        ]
        if same_gen_flash:
            return same_gen_flash[0]
    flash_candidates = [
        m for m in candidates
        if 'flash' in m.lower() and not any(tok in m.lower() for tok in _EXCLUDED_VARIANT_TOKENS)
    ]
    return flash_candidates[0] if flash_candidates else candidates[0]


class TranslationError(RuntimeError):
    pass


def _gemini_http_error(status: int, raw_body: bytes = b'') -> TranslationError:
    detail = ''
    if raw_body:
        try:
            err_msg = json.loads(raw_body).get('error', {}).get('message')
            if isinstance(err_msg, str) and err_msg.strip():
                detail = err_msg.strip()
        except Exception:
            detail = ''
    defaults = {
        400: 'Gemini rejected the request. Check the API key and model in Settings.',
        401: 'Gemini rejected the API key.',
        403: 'Gemini denied access. Check the API key and its project permissions.',
        404: 'The selected Gemini model is unavailable for this key.',
        429: 'The Gemini quota or rate limit was reached. Try again later.',
        503: 'Gemini is temporarily unavailable. Try Translate again in a moment, or choose another model in Settings.',
    }
    if status == 400 and detail and ('api key' in detail.lower() or 'api_key' in detail.lower()):
        message = 'Gemini rejected the API key. Paste a valid Google AI Studio key.'
    else:
        message = defaults.get(status, 'The Gemini service could not complete the request.')
    return TranslationError(f'{message} (HTTP {status})')


def discover_gemini_models(key: str) -> list[str]:
    clean_key = key.strip() if isinstance(key, str) else ''
    if not clean_key:
        return []
    discovered: list[str] = []
    page_token: str | None = None
    for _ in range(5):
        params = {'pageSize': 100}
        if page_token:
            params['pageToken'] = page_token
        path = f'/v1beta/models?{urlencode(params)}'
        client = http.client.HTTPSConnection(GOOGLE_HOST, timeout=15)
        try:
            client.request('GET', path, headers={'x-goog-api-key': clean_key})
            response = client.getresponse()
            raw = response.read(2_000_001)
            if response.status != 200:
                raise _gemini_http_error(response.status, raw)
            if len(raw) > 2_000_000:
                raise TranslationError('Gemini model list exceeded the response size limit.')
        except TranslationError:
            raise
        except (OSError, http.client.HTTPException):
            raise TranslationError('Could not reach Gemini before the connection timeout.') from None
        finally:
            client.close()
        try:
            payload = json.loads(raw)
        except ValueError:
            raise TranslationError('Gemini returned an invalid model catalog response.') from None
        for entry in payload.get('models') or []:
            methods = entry.get('supportedGenerationMethods') or []
            if 'generateContent' in methods:
                model_id = normalize_model_id(entry.get('name'), '')
                if model_id:
                    discovered.append(model_id)
        next_token = payload.get('nextPageToken')
        if isinstance(next_token, str) and next_token.strip():
            page_token = next_token.strip()
        else:
            break
    return _sort_gemini_models(discovered)


def _config_file_path() -> Path:
    base = Path(os.getenv('LOCALAPPDATA') or os.path.expanduser('~')) / 'YuchiVersLabs' / 'YuchiClean'
    base.mkdir(parents=True, exist_ok=True)
    return base / 'translation_config.json'


def _load_persisted_config() -> dict:
    path = _config_file_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        raw_key = data.pop('key_b64', '')
        if isinstance(raw_key, str) and raw_key:
            try:
                data['key'] = base64.b64decode(raw_key.encode('ascii')).decode('utf-8')
            except Exception:
                data['key'] = ''
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_persisted_config(data: dict) -> None:
    path = _config_file_path()
    payload = {k: v for k, v in data.items() if k != 'key'}
    key = data.get('key', '')
    if data.get('rememberKey', True) and isinstance(key, str) and key:
        payload['key_b64'] = base64.b64encode(key.encode('utf-8')).decode('ascii')
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding='utf-8')


class TranslationProvider(Protocol):
    def translate(self, texts: list[str]) -> list[str]: ...


def _target_language_name(lang_pair: str | None) -> str:
    val = (lang_pair or '').strip().upper()
    if val.endswith('EN') or val == 'EN':
        return 'English'
    return 'Indonesian'


def _sort_openai_models(models: list[str], provider_kind: str) -> list[str]:
    priority = DEEPSEEK_PRIORITY_MODELS if provider_kind == 'deepseek' else OPENAI_PRIORITY_MODELS
    unique: list[str] = []
    seen: set[str] = set()
    for item in models:
        clean = item.strip() if isinstance(item, str) else ''
        if clean and clean not in seen:
            seen.add(clean)
            unique.append(clean)
    def key_fn(name: str) -> tuple[int, int, str]:
        lower = name.lower()
        if lower in priority:
            return (0, priority.index(lower), lower)
        if 'mini' in lower or 'chat' in lower:
            return (1, 0, lower)
        return (2, 0, lower)
    return sorted(unique, key=key_fn)


def discover_openai_models(key: str, provider_kind: str = 'openai') -> list[str]:
    clean_key = key.strip() if isinstance(key, str) else ''
    if not clean_key:
        return []
    host = DEEPSEEK_HOST if provider_kind == 'deepseek' else OPENAI_HOST
    label = 'DeepSeek' if provider_kind == 'deepseek' else 'OpenAI'
    client = http.client.HTTPSConnection(host, timeout=15)
    try:
        client.request('GET', '/v1/models', headers={'Authorization': f'Bearer {clean_key}'})
        response = client.getresponse()
        raw = response.read(2_000_001)
        if response.status != 200:
            detail = ''
            try:
                detail = str(json.loads(raw).get('error', {}).get('message') or '').strip()
            except Exception:
                pass
            if response.status in (401, 403):
                raise TranslationError(f'{label} rejected the API key. (HTTP {response.status})')
            raise TranslationError(f'{label} model list failed{": " + detail if detail else ""}. (HTTP {response.status})')
        if len(raw) > 2_000_000:
            raise TranslationError(f'{label} model list exceeded the response size limit.')
        payload = json.loads(raw)
        ids = [
            str(entry.get('id') or '').strip()
            for entry in (payload.get('data') or [])
            if isinstance(entry, dict) and entry.get('id')
        ]
        if provider_kind == 'openai':
            chat_ids = [m for m in ids if any(tok in m.lower() for tok in ('gpt-', 'o1', 'o3', 'o4', 'chatgpt')) and not any(skip in m.lower() for skip in ('audio', 'realtime', 'tts', 'transcribe', 'search', 'image', 'instruct'))]
            ids = chat_ids or ids
        return _sort_openai_models(ids, provider_kind)
    except TranslationError:
        raise
    except (OSError, http.client.HTTPException, ValueError):
        raise TranslationError(f'Could not reach {label} before the connection timeout.') from None
    finally:
        client.close()


def _resolve_provider_cheapest(models: list[str], provider_kind: str) -> str | None:
    if not models:
        return None
    if provider_kind == 'gemini':
        return _resolve_cheapest_flash_lite(models)
    if provider_kind == 'deepseek':
        for candidate in DEEPSEEK_PRIORITY_MODELS:
            if candidate in models:
                return candidate
        return models[0]
    for candidate in ('gpt-4o-mini', 'gpt-4.1-mini', 'gpt-4.1-nano'):
        if candidate in models:
            return candidate
    mini = [m for m in models if 'mini' in m.lower() or 'nano' in m.lower()]
    return mini[0] if mini else models[0]


def _retry_delay_seconds(response, attempt: int) -> float:
    retry_after = response.getheader('Retry-After') if response is not None else None
    if retry_after:
        try:
            return max(0.2, min(10.0, float(retry_after.strip())))
        except ValueError:
            pass
    return min(8.0, float(2 ** attempt))


def _is_reasoning_model(model: str) -> bool:
    low = (model or '').strip().lower()
    return (
        low == 'deepseek-reasoner'
        or low.startswith('o1')
        or low.startswith('o3')
        or low.startswith('o4')
    )


@dataclass(frozen=True)
class Gemini(TranslationProvider):
    model: str
    key: str = field(repr=False)
    style: str = ''
    endpoint_model: str = ''
    target_lang: str = 'Indonesian'

    def __post_init__(self):
        object.__setattr__(self, 'model', normalize_model_id(self.model))
        if self.endpoint_model:
            object.__setattr__(self, 'endpoint_model', normalize_model_id(self.endpoint_model))

    def _http_model(self) -> str:
        return normalize_model_id(self.endpoint_model or self.model)

    def _post_generate_content(self, body: dict, *, timeout: int = 20) -> bytes:
        clean_model = self._http_model()
        payload = body
        stripped_thinking = False
        max_attempts = 4
        for attempt in range(max_attempts):
            client = http.client.HTTPSConnection(GOOGLE_HOST, timeout=timeout)
            try:
                client.request('POST', f'/v1beta/models/{clean_model}:generateContent',
                               json.dumps(payload, separators=_COMPACT_JSON_SEPARATORS, ensure_ascii=False).encode(),
                               {'Content-Type': 'application/json', 'x-goog-api-key': self.key})
                response = client.getresponse()
                data = response.read(1_000_001)
                if response.status == 400 and not stripped_thinking:
                    gen_cfg = payload.get('generationConfig') if isinstance(payload, dict) else None
                    if isinstance(gen_cfg, dict) and 'thinkingConfig' in gen_cfg:
                        stripped_cfg = {k: v for k, v in gen_cfg.items() if k != 'thinkingConfig'}
                        payload = {**payload, 'generationConfig': stripped_cfg}
                        stripped_thinking = True
                        continue
                if response.status in (429, 500, 502, 503, 504) and attempt < max_attempts - 1:
                    time.sleep(_retry_delay_seconds(response, attempt))
                    continue
                if response.status != 200:
                    raise _gemini_http_error(response.status, data)
                if len(data) > 1_000_000:
                    raise TranslationError('Gemini returned a response that exceeded the size limit.')
                return data
            except TranslationError:
                raise
            except (OSError, http.client.HTTPException):
                if attempt < max_attempts - 1:
                    time.sleep(min(4.0, float(2 ** attempt)))
                    continue
                raise TranslationError('Could not reach Gemini before the connection timeout.') from None
            finally:
                client.close()
        raise TranslationError('Gemini request failed.')

    def ping(self) -> None:
        data = self._post_generate_content({
            'contents': [{'parts': [{'text': 'ping'}]}],
            'generationConfig': {'maxOutputTokens': 5},
        }, timeout=15)
        try:
            parsed = json.loads(data)
            if not isinstance(parsed, dict):
                raise ValueError
        except ValueError:
            raise TranslationError('Gemini returned an unexpected ping response.') from None

    def translate(self, texts: list[str], *, context: list[tuple[str, str]] | None = None) -> list[str]:
        rows = [{'id': index, 'text': _compact_source_text(text)} for index, text in enumerate(texts)]
        target = self.target_lang or 'Indonesian'
        instruction = _consistency_rules(target, vision=False)
        parts: list[dict] = []
        ctx_block = _format_context_block(context)
        if ctx_block:
            parts.append({'text': ctx_block})
        parts.append({'text': json.dumps(rows, ensure_ascii=False, separators=_COMPACT_JSON_SEPARATORS)})
        return [row['text'] for row in self.generate(parts, instruction, len(rows))]

    def read_and_translate(self, crops, *, page_image=None, context: list[tuple[str, str]] | None = None):
        parts: list[dict] = []
        ctx_block = _format_context_block(context)
        if ctx_block:
            parts.append({'text': ctx_block})
        page_b64 = _encode_page_context_jpeg(page_image)
        if page_b64:
            parts.extend([
                {'text': 'FULL PAGE CONTEXT (visual reference only for speakers, gender, expressions & panel flow — do NOT output an item for this image):'},
                {'inlineData': {'mimeType': 'image/jpeg', 'data': page_b64}},
                {'text': 'NUMBERED CROPS TO OCR & TRANSLATE IN READING ORDER:'},
            ])
        for index, crop in enumerate(crops):
            height, width = crop.shape[:2]
            scale = min(1, _MAX_CROP_DIM / max(width, height))
            if scale < 1:
                crop = cv2.resize(crop, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA)
            ok, encoded = cv2.imencode('.png', crop)
            if not ok:
                raise TranslationError('Could not prepare a bubble crop for Gemini.')
            parts.extend([{'text': f'#{index}'}, {'inlineData': {
                'mimeType': 'image/png', 'data': base64.b64encode(encoded).decode('ascii')}}])
        target = self.target_lang or 'Indonesian'
        instruction = _consistency_rules(target, vision=True)
        return [(row['source'], row['text']) for row in self.generate(parts, instruction, len(crops), vision=True)]

    def generate(self, parts, instruction, count, *, vision=False):
        target = self.target_lang or 'Indonesian'
        if self.style:
            instruction += f'\nCustom Translation Instructions (follow strictly while keeping output in {target}):\n{self.style}'
        schema = SCHEMA
        if vision:
            schema = {'type': 'array', 'items': {'type': 'object', 'properties': {
                **SCHEMA['items']['properties'], 'source': {'type': 'string'}}, 'required': ['id', 'source', 'text']}}
        clean_model = self._http_model().lower()
        is_25_flash = 'flash' in clean_model and 'gemini-2.5-' in clean_model
        # Give extra token headroom for thinking/reasoning models where thinkingBudget cannot be zeroed
        per_item_tokens = (180 if vision else 96) if is_25_flash else (260 if vision else 160)
        min_tokens = 256 if is_25_flash else 512
        gen_cfg: dict = {
            'temperature': 0.2,
            'responseMimeType': 'application/json',
            'responseJsonSchema': schema,
            'maxOutputTokens': min(8192, max(min_tokens, count * per_item_tokens)),
        }
        if is_25_flash:
            gen_cfg['thinkingConfig'] = {'thinkingBudget': 0}
        body = {
            'systemInstruction': {'parts': [{'text': instruction}]},
            'contents': [{'parts': parts}],
            'generationConfig': gen_cfg,
        }
        data = self._post_generate_content(body, timeout=45 if vision else 20)
        try:
            candidate = json.loads(data)['candidates'][0]
            raw = ''.join(part['text'] for part in candidate['content']['parts'] if not part.get('thought'))
            result = json.loads(raw)
            if not isinstance(result, list) or len(result) != count:
                raise ValueError
            indexed = {}
            for row in result:
                identifier, text = row['id'], row['text']
                if type(identifier) is not int or identifier in indexed or not 0 <= identifier < count:
                    raise ValueError
                if not isinstance(text, str) or len(text.strip()) > 4000:
                    raise ValueError
                text = text.strip()
                if vision:
                    source = row['source']
                    if not isinstance(source, str) or len(source.strip()) > 4000 or bool(source.strip()) != bool(text):
                        raise ValueError
                    indexed[identifier] = {'source': source.strip(), 'text': text}
                elif text:
                    indexed[identifier] = {'text': text}
                else:
                    raise ValueError
            return [indexed[index] for index in range(count)]
        except (ValueError, KeyError, TypeError, IndexError):
            raise TranslationError('Gemini did not return a valid translation for every source line.') from None


class TranslateRequest(BaseModel):
    pageId: str
    scope: Literal['bubble', 'text', 'page', 'chapter']
    bubbleId: str | None = None
    regionId: str | None = None
    textOnly: bool = False


@dataclass(frozen=True)
class OpenAICompatible(TranslationProvider):
    model: str
    key: str = field(repr=False)
    provider_kind: str = 'openai'
    style: str = ''
    target_lang: str = 'Indonesian'

    def _http_model(self) -> str:
        return self.model

    @property
    def supports_vision(self) -> bool:
        return self.provider_kind != 'deepseek'

    def _post_chat(self, body: dict, *, timeout: int = 25) -> bytes:
        host = DEEPSEEK_HOST if self.provider_kind == 'deepseek' else OPENAI_HOST
        label = 'DeepSeek' if self.provider_kind == 'deepseek' else 'OpenAI'
        max_attempts = 4
        for attempt in range(max_attempts):
            client = http.client.HTTPSConnection(host, timeout=timeout)
            try:
                client.request(
                    'POST',
                    '/v1/chat/completions',
                    json.dumps(body, separators=_COMPACT_JSON_SEPARATORS, ensure_ascii=False).encode('utf-8'),
                    {'Content-Type': 'application/json', 'Authorization': f'Bearer {self.key}'},
                )
                response = client.getresponse()
                data = response.read(1_000_001)
                if response.status in (429, 500, 502, 503, 504) and attempt < max_attempts - 1:
                    time.sleep(_retry_delay_seconds(response, attempt))
                    continue
                if response.status != 200:
                    detail = ''
                    try:
                        detail = str(json.loads(data).get('error', {}).get('message') or '').strip()
                    except Exception:
                        pass
                    if response.status in (401, 403):
                        raise TranslationError(f'{label} rejected the API key. (HTTP {response.status})')
                    if response.status == 404:
                        raise TranslationError(f'The selected {label} model is unavailable for this key. (HTTP 404)')
                    if response.status == 429:
                        raise TranslationError(f'{label} quota or rate limit reached. (HTTP 429)')
                    raise TranslationError(f'{label} error{": " + detail if detail else ""}. (HTTP {response.status})')
                if len(data) > 1_000_000:
                    raise TranslationError(f'{label} returned a response that exceeded the size limit.')
                return data
            except TranslationError:
                raise
            except (OSError, http.client.HTTPException):
                if attempt < max_attempts - 1:
                    time.sleep(min(4.0, float(2 ** attempt)))
                    continue
                raise TranslationError(f'Could not reach {label} before the connection timeout.') from None
            finally:
                client.close()
        raise TranslationError(f'{label} request failed.')

    def _chat_payload(self, messages: list[dict], max_tokens: int, *, include_temperature: bool = True) -> dict:
        reasoning = _is_reasoning_model(self.model)
        body: dict = {'model': self.model, 'messages': messages}
        if reasoning and self.provider_kind == 'openai':
            body['max_completion_tokens'] = max(max_tokens, 256)
        else:
            body['max_tokens'] = max(max_tokens, 512) if reasoning else max_tokens
            if include_temperature and not reasoning:
                body['temperature'] = 0.2
        return body

    def ping(self) -> None:
        self._post_chat(
            self._chat_payload([{'role': 'user', 'content': 'ping'}], 5, include_temperature=False),
            timeout=15,
        )

    def _parse_json_rows(self, raw_content: str, count: int, *, vision: bool = False) -> list[dict]:
        cleaned = raw_content.strip()
        if cleaned.startswith('```'):
            cleaned = re.sub(r'^```[a-zA-Z]*\s*', '', cleaned)
            cleaned = re.sub(r'\s*```$', '', cleaned)
        parsed = json.loads(cleaned)
        rows = parsed.get('items', parsed.get('translations')) if isinstance(parsed, dict) else parsed
        if not isinstance(rows, list) or len(rows) != count:
            raise ValueError
        indexed = {}
        for row in rows:
            idx = int(row['id'])
            txt = str(row['text'] or '').strip()
            if idx in indexed or not 0 <= idx < count or len(txt) > 4000:
                raise ValueError
            if vision:
                src = str(row.get('source') or '').strip()
                if len(src) > 4000:
                    raise ValueError
                indexed[idx] = {'source': src, 'text': txt}
            else:
                indexed[idx] = {'text': txt}
        return [indexed[i] for i in range(count)]

    def translate(self, texts: list[str], *, context: list[tuple[str, str]] | None = None) -> list[str]:
        rows = [{'id': index, 'text': _compact_source_text(text)} for index, text in enumerate(texts)]
        target = self.target_lang or 'Indonesian'
        sys_msg = _consistency_rules(target, vision=False) + ' Return ONLY JSON array [{"id":<int>,"text":<string>}].'
        if self.style:
            sys_msg += '\nCustom Translation Instructions:\n' + self.style
        user_payload = json.dumps(rows, ensure_ascii=False, separators=_COMPACT_JSON_SEPARATORS)
        ctx_block = _format_context_block(context)
        user_msg = f'{ctx_block}\n\n{user_payload}' if ctx_block else user_payload
        data = self._post_chat(
            self._chat_payload(
                [{'role': 'system', 'content': sys_msg}, {'role': 'user', 'content': user_msg}],
                min(8192, max(256, len(rows) * 96)),
            ),
            timeout=30,
        )
        try:
            content = json.loads(data)['choices'][0]['message']['content']
            return [row['text'] for row in self._parse_json_rows(content, len(rows), vision=False)]
        except (ValueError, KeyError, TypeError, IndexError):
            raise TranslationError('Provider did not return a valid translation JSON array.') from None

    def read_and_translate(self, crops, *, page_image=None, context: list[tuple[str, str]] | None = None):
        if not self.supports_vision:
            raise TranslationError('This provider requires OCR source text before translating.')
        target = self.target_lang or 'Indonesian'
        sys_msg = _consistency_rules(target, vision=True) + ' Return ONLY JSON array [{"id":<int>,"source":<string>,"text":<string>}].'
        if self.style:
            sys_msg += '\nCustom Translation Instructions:\n' + self.style
        user_content: list[dict] = []
        ctx_block = _format_context_block(context)
        if ctx_block:
            user_content.append({'type': 'text', 'text': ctx_block})
        page_b64 = _encode_page_context_jpeg(page_image)
        if page_b64:
            user_content.append({
                'type': 'text',
                'text': 'FULL PAGE CONTEXT (visual reference only for speakers, gender, expressions & panel flow — do NOT output an item for this image):',
            })
            user_content.append({'type': 'image_url', 'image_url': {'url': f'data:image/jpeg;base64,{page_b64}'}})
            user_content.append({'type': 'text', 'text': 'NUMBERED CROPS TO OCR & TRANSLATE IN READING ORDER:'})
        for index, crop in enumerate(crops):
            height, width = crop.shape[:2]
            scale = min(1, _MAX_CROP_DIM / max(width, height))
            if scale < 1:
                crop = cv2.resize(crop, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA)
            ok, encoded = cv2.imencode('.png', crop)
            if not ok:
                raise TranslationError('Could not prepare a bubble crop.')
            b64 = base64.b64encode(encoded).decode('ascii')
            user_content.append({'type': 'text', 'text': f'#{index}'})
            user_content.append({'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{b64}'}})
        data = self._post_chat(
            self._chat_payload(
                [{'role': 'system', 'content': sys_msg}, {'role': 'user', 'content': user_content}],
                min(8192, max(256, len(crops) * 180)),
            ),
            timeout=45,
        )
        try:
            content = json.loads(data)['choices'][0]['message']['content']
            return [(row['source'], row['text']) for row in self._parse_json_rows(content, len(crops), vision=True)]
        except (ValueError, KeyError, TypeError, IndexError):
            raise TranslationError('Provider did not return valid OCR + translation JSON.') from None


def _build_adapter(provider_kind: str, model: str, key: str, style: str = '', endpoint_model: str = '', lang_pair: str = 'JA → ID'):
    target_lang = _target_language_name(lang_pair)
    if provider_kind in ('openai', 'deepseek'):
        default_m = 'deepseek-chat' if provider_kind == 'deepseek' else 'gpt-4o-mini'
        chosen_m = model.strip() if model and not model.lower().startswith('gemini-') else default_m
        return OpenAICompatible(model=chosen_m, key=key, provider_kind=provider_kind, style=style, target_lang=target_lang)
    return Gemini(model, key, style, endpoint_model, target_lang=target_lang)


def register(namespace):
    m = SimpleNamespace(**namespace)
    store = m.store
    saved = _load_persisted_config()
    provider_name = str(saved.get('providerName') or 'gemini')
    lang_pair = str(saved.get('langPair') or 'JA → ID')
    translation_mode = str(saved.get('translationMode') or 'per_page')
    remember_key = bool(saved.get('rememberKey', True))
    auto_pick_cheapest = bool(saved.get('autoPickCheapest', True))
    model_strategy = str(saved.get('modelStrategy') or 'cheapest')
    saved_model = normalize_model_id(saved.get('model'), DEFAULT_MODEL)
    saved_endpoint_model = normalize_model_id(saved.get('endpointModel'), '')
    saved_style = str(saved.get('style') or '')
    prompt_preset = str(saved.get('promptPreset') or '')
    custom_prompt = str(saved.get('customPrompt') or '')
    saved_key = str(saved.get('key') or '')
    raw_avail = [x for x in (saved.get('availableModels') or []) if isinstance(x, str)]
    available_models: list[str] = (
        _sort_openai_models(raw_avail, provider_name)
        if provider_name in ('openai', 'deepseek')
        else _sort_gemini_models(raw_avail)
    )
    if provider_name == 'gemini' and available_models and not saved_endpoint_model and saved_model not in available_models:
        saved_endpoint_model = _resolve_gemini_model(saved_model, available_models)
    provider = (
        _build_adapter(provider_name, saved_model, saved_key, saved_style, saved_endpoint_model, lang_pair)
        if (saved_key and len(saved_key) >= 16)
        else None
    )

    def _mask_key(val: str) -> str:
        if len(val) <= 8:
            return '•' * len(val)
        return f'{val[:4]}{"•" * 12}{val[-4:]}'

    def _persisted_payload() -> dict:
        return {
            'providerName': provider_name, 'langPair': lang_pair,
            'translationMode': translation_mode, 'rememberKey': remember_key,
            'autoPickCheapest': auto_pick_cheapest, 'modelStrategy': model_strategy,
            'model': saved_model, 'endpointModel': saved_endpoint_model,
            'style': saved_style, 'promptPreset': prompt_preset,
            'customPrompt': custom_prompt, 'key': saved_key,
            'availableModels': available_models,
        }

    def status(latency_ms: int | None = None, *, model_adjusted: bool = False):
        current_key = provider.key if provider else saved_key
        out = {
            'configured': provider is not None,
            'model': provider.model if provider else saved_model,
            'endpointModel': (provider._http_model() if provider else (saved_endpoint_model or saved_model)),
            'style': provider.style if provider else saved_style,
            'promptPreset': prompt_preset,
            'customPrompt': custom_prompt,
            'providerName': provider_name,
            'langPair': lang_pair,
            'translationMode': translation_mode,
            'rememberKey': remember_key,
            'autoPickCheapest': auto_pick_cheapest,
            'modelStrategy': model_strategy,
            'keyPreview': _mask_key(current_key) if current_key else '',
            'configPath': str(_config_file_path()),
            'availableModels': list(available_models),
        }
        if latency_ms is not None:
            out['latencyMs'] = latency_ms
        if model_adjusted:
            out['modelAdjusted'] = True
        return out

    def _apply_gemini_resolution(
        adapter: Gemini,
        catalog: list[str],
        *,
        prefer_cheapest: bool = False,
        exclude: set[str] | None = None,
    ) -> tuple[Gemini, bool]:
        if not catalog:
            return adapter, False
        resolved_http = _resolve_gemini_model(
            adapter.model,
            catalog,
            exclude=exclude,
            prefer_cheapest=prefer_cheapest,
        )
        # Preserve chosen flash-lite alias (e.g. gemini-3.5-flash-lite) when user explicitly picks it,
        # while routing actual HTTP request to the closest supported flash-lite endpoint model.
        preserve_alias = (not prefer_cheapest) and ('flash-lite' in adapter.model.lower()) and (adapter.model not in catalog)
        display_model = adapter.model if preserve_alias else resolved_http
        adjusted = (display_model != adapter.model) or (resolved_http != adapter._http_model())
        return replace(adapter, model=display_model, endpoint_model=resolved_http), adjusted

    def _recover_gemini_model(adapter: Gemini, discovered: list[str] | None = None) -> tuple[Gemini, int, list[str], bool]:
        catalog = discovered if discovered is not None else discover_gemini_models(adapter.key)
        tried = {adapter._http_model()}
        resolved_http = _resolve_gemini_model(adapter.model, catalog, exclude=tried) if catalog else adapter._http_model()
        if not catalog or resolved_http == adapter._http_model():
            raise TranslationError('The selected Gemini model is unavailable for this key. (HTTP 404)')
        preserve_alias = ('flash-lite' in adapter.model.lower()) and (adapter.model not in catalog)
        display_model = adapter.model if preserve_alias else resolved_http
        fallback_adapter = replace(adapter, model=display_model, endpoint_model=resolved_http)
        started = time.perf_counter()
        fallback_adapter.ping()
        return fallback_adapter, max(1, int((time.perf_counter() - started) * 1000)), catalog, True

    def verify(
        adapter: Gemini | OpenAICompatible,
        *,
        provider_kind: str = 'gemini',
        discover: bool = False,
        prefer_cheapest: bool = False,
    ) -> tuple[Gemini | OpenAICompatible, int, list[str], bool]:
        if discover and provider_kind == 'gemini' and isinstance(adapter, Gemini):
            try:
                catalog = discover_gemini_models(adapter.key)
                active, adjusted = _apply_gemini_resolution(adapter, catalog, prefer_cheapest=prefer_cheapest)
                started = time.perf_counter()
                try:
                    active.ping()
                except TranslationError as err:
                    if '(HTTP 404)' not in str(err) or not catalog:
                        raise
                    active, latency, catalog, _ = _recover_gemini_model(active, catalog)
                    return active, latency, catalog, True
                latency = max(1, int((time.perf_counter() - started) * 1000))
                return active, latency, catalog, adjusted
            except TranslationError as error:
                raise HTTPException(502, str(error)) from None

        if discover and provider_kind in ('openai', 'deepseek') and isinstance(adapter, OpenAICompatible):
            try:
                catalog = discover_openai_models(adapter.key, provider_kind)
                if catalog:
                    if prefer_cheapest:
                        target_model = _resolve_provider_cheapest(catalog, provider_kind) or adapter.model
                    elif adapter.model in catalog:
                        target_model = adapter.model
                    else:
                        target_model = _resolve_provider_cheapest(catalog, provider_kind) or catalog[0]
                    active = replace(adapter, model=target_model) if target_model != adapter.model else adapter
                    adjusted = active.model != adapter.model
                else:
                    active, adjusted = adapter, False
                started = time.perf_counter()
                active.ping()
                latency = max(1, int((time.perf_counter() - started) * 1000))
                return active, latency, catalog, adjusted
            except TranslationError as error:
                raise HTTPException(502, str(error)) from None

        started = time.perf_counter()
        try:
            adapter.translate(['Hello.'])
            return adapter, max(1, int((time.perf_counter() - started) * 1000)), list(available_models), False
        except TranslationError as error:
            if provider_kind == 'gemini' and isinstance(adapter, Gemini) and '(HTTP 404)' in str(error):
                try:
                    return _recover_gemini_model(adapter)
                except TranslationError as fallback_error:
                    raise HTTPException(502, str(fallback_error)) from None
            raise HTTPException(502, str(error)) from None

    @m.app.get('/v1/translation/capabilities')
    def capabilities(request: Request):
        m.require_auth(request.headers.get('authorization'))
        with store.lock:
            return status()

    @m.app.post('/v1/translation/models')
    def discover_models_endpoint(request: Request, payload: dict | None = Body(default=None)):
        nonlocal available_models
        m.require_auth(request.headers.get('authorization'))
        data = payload if isinstance(payload, dict) else {}
        with store.lock:
            raw_key = data.get('key')
            target_provider = str(data.get('providerName') or provider_name).strip().lower()
            if target_provider not in ('gemini', 'openai', 'deepseek'):
                raise HTTPException(422, f'Unsupported translation provider: {target_provider}')
            same_provider = (target_provider == provider_name)
            stored_key = (provider.key if provider else saved_key) if same_provider else ''
            key = raw_key.strip() if isinstance(raw_key, str) and raw_key.strip() else stored_key
        if not key:
            raise HTTPException(409, f'Enter an API key for {target_provider} first.')
        try:
            catalog = (
                discover_openai_models(key, target_provider)
                if target_provider in ('openai', 'deepseek')
                else discover_gemini_models(key)
            )
        except TranslationError as error:
            raise HTTPException(502, str(error)) from None
        with store.lock:
            if target_provider == provider_name and (not (isinstance(raw_key, str) and raw_key.strip()) or key == saved_key):
                available_models = catalog
                _save_persisted_config(_persisted_payload())
        return {'models': catalog}

    @m.app.post('/v1/translation/settings')
    def configure(payload: dict, request: Request):
        nonlocal provider, provider_name, lang_pair, translation_mode, remember_key, auto_pick_cheapest, model_strategy, saved_model, saved_endpoint_model, saved_style, prompt_preset, custom_prompt, saved_key, available_models
        m.require_auth(request.headers.get('authorization'))
        with store.lock:
            m.check_idle()
            model, key = payload.get('model'), payload.get('key')
            if payload.get('clear') is True:
                provider = None
                saved_key = ''
                saved_endpoint_model = ''
                available_models = []
                with _TRANSLATION_CACHE_LOCK:
                    _TRANSLATION_CACHE.clear()
                _save_persisted_config(_persisted_payload())
                return status()
            next_provider_name = str(payload.get('providerName') or provider_name).strip().lower()
            if next_provider_name not in ('gemini', 'openai', 'deepseek'):
                raise HTTPException(422, f'Unsupported translation provider: {next_provider_name}')
            next_lang_pair = str(payload.get('langPair') or lang_pair)
            next_mode = str(payload.get('translationMode') or translation_mode)
            next_remember = bool(payload.get('rememberKey', remember_key))
            next_auto_cheapest = bool(payload.get('autoPickCheapest', auto_pick_cheapest))
            next_strategy = str(payload.get('modelStrategy') or model_strategy)
            model = _validate_model_id(model)
            raw_key = key.strip() if isinstance(key, str) else ''
            same_provider = (next_provider_name == provider_name)
            if not raw_key and same_provider and (provider or saved_key):
                key = provider.key if provider else saved_key
            else:
                key = raw_key
            skip_verify = bool(payload.get('skipVerify', False))
            discover = bool(payload.get('discoverModels', False))
            prefer_cheapest = bool(payload.get('preferCheapest', False))
            if not skip_verify:
                if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{16,260}', key):
                    raise HTTPException(422, 'Paste the full API key without quotes or spaces.')
            style = payload.get('style', provider.style if provider else saved_style)
            if not isinstance(style, str) or len(style) > 4000:
                raise HTTPException(422, 'Translation style must be at most 4,000 characters.')
            next_prompt_preset = payload.get('promptPreset', prompt_preset)
            if not isinstance(next_prompt_preset, str) or len(next_prompt_preset) > 64:
                raise HTTPException(422, 'Prompt preset identifier must be at most 64 characters.')
            next_custom_prompt = payload.get('customPrompt', custom_prompt)
            if not isinstance(next_custom_prompt, str) or len(next_custom_prompt) > 4000:
                raise HTTPException(422, 'Custom translation prompt must be at most 4,000 characters.')
            previous = provider
            endpoint_hint = ''
            if next_provider_name == 'gemini' and next_provider_name == provider_name and available_models and model not in available_models:
                endpoint_hint = _resolve_gemini_model(model, available_models, prefer_cheapest=prefer_cheapest)
            candidate = _build_adapter(next_provider_name, model, key, style.strip(), endpoint_hint, next_lang_pair) if key else None
        latency_ms: int | None = None
        next_models: list[str] | None = None
        adjusted = False
        if not skip_verify and candidate is not None:
            candidate, latency_ms, discovered, adjusted = verify(
                candidate,
                provider_kind=next_provider_name,
                discover=discover,
                prefer_cheapest=prefer_cheapest,
            )
            if discovered:
                next_models = discovered
        with store.lock:
            m.check_idle()
            if provider is not previous:
                raise HTTPException(409, 'Settings changed while connection test was running. Try again.')
            provider_changed = next_provider_name != provider_name
            provider_name = next_provider_name
            lang_pair = next_lang_pair
            translation_mode = next_mode
            remember_key = next_remember
            auto_pick_cheapest = next_auto_cheapest
            model_strategy = next_strategy
            saved_model = candidate.model if candidate else model
            saved_endpoint_model = candidate._http_model() if candidate else (endpoint_hint or model)
            saved_style = style.strip()
            prompt_preset = next_prompt_preset.strip()
            custom_prompt = next_custom_prompt.strip()
            saved_key = key
            if next_models is not None:
                available_models = next_models
            elif provider_changed or next_provider_name not in ('gemini', 'openai', 'deepseek'):
                available_models = []
            provider = candidate
            _save_persisted_config(_persisted_payload())
            return status(latency_ms, model_adjusted=adjusted)

    @m.app.post('/v1/translation/test')
    def connection_test(request: Request, payload: dict | None = Body(default=None)):
        nonlocal provider, provider_name, saved_model, saved_endpoint_model, saved_key, available_models
        m.require_auth(request.headers.get('authorization'))
        data = payload if isinstance(payload, dict) else {}
        with store.lock:
            m.check_idle()
            next_provider_name = str(data.get('providerName') or provider_name).strip().lower()
            if next_provider_name not in ('gemini', 'openai', 'deepseek'):
                raise HTTPException(422, f'Unsupported translation provider: {next_provider_name}')
            next_lang_pair = str(data.get('langPair') or lang_pair)
            raw_key = data.get('key')
            same_provider = (next_provider_name == provider_name)
            stored_key = (provider.key if provider else saved_key) if same_provider else ''
            key = raw_key.strip() if isinstance(raw_key, str) and raw_key.strip() else stored_key
            if not key:
                raise HTTPException(409, f'Enter an API key for {next_provider_name} first.')
            model_val = _validate_model_id(data['model']) if 'model' in data and data['model'] else (provider.model if provider else saved_model)
            style_val = data.get('style', provider.style if provider else saved_style)
            prefer_cheapest = bool(data.get('preferCheapest', False))
            candidate = _build_adapter(next_provider_name, model_val, key, str(style_val or '').strip(), '', next_lang_pair)
        resolved, latency_ms, discovered, adjusted = verify(
            candidate,
            provider_kind=next_provider_name,
            discover=(next_provider_name in ('gemini', 'openai', 'deepseek')),
            prefer_cheapest=prefer_cheapest,
        )
        with store.lock:
            if discovered and next_provider_name == provider_name:
                available_models = discovered
            if adjusted and provider is not None and provider.key == resolved.key and type(provider) is type(resolved):
                saved_model = resolved.model
                saved_endpoint_model = resolved._http_model()
                if isinstance(provider, Gemini):
                    provider = replace(provider, model=resolved.model, endpoint_model=getattr(resolved, 'endpoint_model', ''))
                else:
                    provider = replace(provider, model=resolved.model)
                _save_persisted_config(_persisted_payload())
        return {
            'ok': True,
            'latencyMs': latency_ms,
            'model': resolved.model,
            'endpointModel': resolved._http_model(),
            'availableModels': discovered or list(available_models),
            'modelAdjusted': adjusted,
        }

    @m.app.post('/v1/translation/preview-line')
    def preview_line(request: Request, payload: dict | None = Body(default=None)):
        m.require_auth(request.headers.get('authorization'))
        data = payload if isinstance(payload, dict) else {}
        text = str(data.get('text') or '').strip()
        if not text:
            raise HTTPException(422, 'Provide a sample line to preview.')
        if len(text) > 500:
            raise HTTPException(422, 'Sample line must be at most 500 characters.')
        with store.lock:
            next_provider_name = str(data.get('providerName') or provider_name).strip().lower()
            if next_provider_name not in ('gemini', 'openai', 'deepseek'):
                raise HTTPException(422, f'Unsupported translation provider: {next_provider_name}')
            next_lang_pair = str(data.get('langPair') or lang_pair)
            raw_key = data.get('key')
            same_provider = (next_provider_name == provider_name)
            stored_key = (provider.key if provider else saved_key) if same_provider else ''
            key = raw_key.strip() if isinstance(raw_key, str) and raw_key.strip() else stored_key
            if not key:
                raise HTTPException(409, f'Enter an API key for {next_provider_name} first.')
            model_val = _validate_model_id(data['model']) if 'model' in data and data['model'] else (provider.model if provider else saved_model)
            style_val = str(data.get('style', provider.style if provider else saved_style) or '').strip()
            if len(style_val) > 4000:
                raise HTTPException(422, 'Translation style must be at most 4,000 characters.')
            endpoint_hint = ''
            if next_provider_name == 'gemini' and same_provider and available_models and model_val not in available_models:
                endpoint_hint = _resolve_gemini_model(model_val, available_models)
            candidate = _build_adapter(next_provider_name, model_val, key, style_val, endpoint_hint, next_lang_pair)
        started = time.perf_counter()
        try:
            translated_list = candidate.translate([text])
        except TranslationError as error:
            if next_provider_name == 'gemini' and isinstance(candidate, Gemini) and '(HTTP 404)' in str(error):
                try:
                    recovered, _, _, _ = _recover_gemini_model(candidate)
                    candidate = recovered
                    translated_list = candidate.translate([text])
                except TranslationError as fallback_error:
                    raise HTTPException(502, str(fallback_error)) from None
            else:
                raise HTTPException(502, str(error)) from None
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        translated_text = translated_list[0].strip() if translated_list else ''
        return {
            'ok': True,
            'translated': translated_text,
            'latencyMs': latency_ms,
            'model': candidate.model,
        }

    def run(job, adapter, ids, chapter, original, bubble_id, region_id, text_only):
        nonlocal provider, saved_model, saved_endpoint_model, available_models
        translated = unreadable = 0
        failed = None
        recovered_runtime = False
        def cancelled():
            return store.cancel.is_set() or store.cancel_requested_job == job

        def call_with_fallback(invoke):
            nonlocal adapter, recovered_runtime, provider, saved_model, saved_endpoint_model, available_models
            try:
                return invoke(adapter)
            except TranslationError as err:
                if recovered_runtime or not isinstance(adapter, Gemini) or '(HTTP 404)' not in str(err):
                    raise
                recovered_runtime = True
                next_adapter, _, catalog, _ = _recover_gemini_model(adapter)
                adapter = next_adapter
                with store.lock:
                    available_models = catalog
                    if provider is not None and isinstance(provider, Gemini) and provider.key == adapter.key:
                        saved_model = adapter.model
                        saved_endpoint_model = adapter._http_model()
                        provider = replace(provider, model=adapter.model, endpoint_model=adapter.endpoint_model)
                        _save_persisted_config(_persisted_payload())
                return invoke(adapter)

        try:
            recent_context: list[tuple[str, str]] = []
            for index, page_id in enumerate(ids):
                with store.lock:
                    if cancelled(): break
                    if chapter: chapter.activate(store, page_id)
                    doc = store.require()
                    store.job.update(
                        currentPageId=page_id,
                        phase='translate',
                        phaseLabel='Preparing bubbles for translation',
                        pageCurrent=index + 1,
                        pageTotal=len(ids),
                        itemCurrent=0,
                        itemTotal=0,
                        itemUnit='bubble',
                        engineLabel=adapter.model,
                        progress=index / len(ids),
                        message=f'Reading and translating page {index + 1}/{len(ids)} · {adapter.model}',
                    )
                    bubbles = {b.id: b for b in doc.bubbles if not b.provenance.get('excluded')}
                    graph = deepcopy(doc.region_graph)
                    linked = {}
                    for region in graph.text_regions:
                        linked.setdefault(region.bubble_id, []).append(region)
                    styled = {text.bubble_id for text in doc.dialogues}
                    for bubble in (() if text_only or region_id else bubbles.values()):
                        if bubble_id is not None and bubble.id != bubble_id:
                            continue
                        regions = linked.get(bubble.id, ())
                        if not regions:
                            graph.add(m.TextRegion(rect=bubble_text_rect(bubble), bubble_id=bubble.id,
                                                   provenance={'origin': 'automatic_bubble_text_region'}))
                            regions = [graph.text_regions[-1]]
                        if (len(regions) != 1 or bubble.id in styled
                                or len(graph.text_regions) >= MAX_REGIONS):
                            continue
                        region = regions[0]
                        ocr = region.provenance.get('ocr') or {}
                        if (region.provenance.get('origin') != 'automatic_bubble_text_region'
                                or region.source_text.strip() or region.provenance.get('source_manually_corrected')
                                or region.direction == 'vertical' or region.language.split('-')[0] == 'ja'
                                or ocr.get('status') in ('Accepted', 'Corrected')):
                            continue
                        rects = split_dialogue_columns(bubble)
                        if rects:
                            position = graph.reading_order.index(region.id)
                            provenance = {'origin': 'automatic_bubble_dialogue_column'}
                            graph.update(region.id, rect=rects[0], provenance=provenance)
                            split = m.TextRegion(rect=rects[1], bubble_id=bubble.id, provenance=provenance)
                            graph.add(split)
                            graph.move(split.id, position + 1)
                    region_counts = Counter(region.bubble_id for region in graph.text_regions)
                    by_source = {t.source_region_id: t for t in doc.dialogues if t.source_region_id is not None}
                    translated_sources = {t.source_region_id for t in doc.dialogues if t.text.strip()}
                    occupied = {t.bubble_id for t in doc.dialogues if t.bubble_id and t.text.strip() and t.source_region_id is None}
                    detected_bubbles = {region.bubble_id for region in graph.text_regions
                                        if region.provenance.get('origin') == TEXT_DETECTION_ORIGIN}
                    remaining = 200 - len(doc.dialogues)
                    regions_by_id = {r.id: r for r in graph.text_regions}
                    ordered_regions = [regions_by_id[rid] for rid in graph.reading_order if rid in regions_by_id]
                    seen_region_ids = {r.id for r in ordered_regions}
                    ordered_regions.extend(r for r in graph.text_regions if r.id not in seen_region_ids)
                    text_rows, crop_rows = [], []
                    scheduled_ids: set[str] = set()
                    for region in ordered_regions:
                        if region_id is not None and region.id != region_id: continue
                        detected_text = region.provenance.get('origin') == TEXT_DETECTION_ORIGIN
                        if text_only and region_id is None and not detected_text: continue
                        if bubble_id and region.bubble_id != bubble_id: continue
                        if region.bubble_id and region.bubble_id not in bubbles: continue
                        text = region.source_text.strip()
                        existing = by_source.get(region.id)
                        if (region_id is None and not text and not existing and region.bubble_id in detected_bubbles
                                and region.provenance.get('origin') == 'automatic_bubble_text_region'):
                            continue
                        if len(text) > 4000 or region.id in translated_sources or (existing and existing.locked): continue
                        if not text and region.provenance.get('source_manually_corrected'): continue
                        if not existing:
                            if region.bubble_id in occupied or remaining <= 0: continue
                            if detected_text and region.bubble_id:
                                x, y, w, h = region.rect
                                cx, cy = x+w/2, y+h/2
                                if any(layer.bubble_id == region.bubble_id and layer.text.strip()
                                       and layer.x <= cx < layer.x+layer.width
                                       and layer.y <= cy < layer.y+layer.height for layer in doc.dialogues):
                                    continue
                            remaining -= 1
                        scheduled_ids.add(region.id)
                        if text:
                            text_rows.append((region, text, existing))
                        elif min(region.rect[2:]) >= 2:
                            crop_rows.append((region, existing))
                    use_context = max(doc.source.shape[:2]) >= 400
                    page_existing_context: list[tuple[str, str]] = []
                    if use_context:
                        for region in ordered_regions:
                            if region.id in scheduled_ids:
                                continue
                            existing = by_source.get(region.id)
                            if not existing or not existing.text.strip():
                                continue
                            src_txt = region.source_text.strip() or str((region.provenance.get('ocr') or {}).get('raw_text') or '').strip()
                            if src_txt and not _is_non_lexical_dialogue(src_txt):
                                page_existing_context.append((src_txt, existing.text.strip()))
                output = []
                cache_ns = f"{getattr(adapter, 'provider_kind', 'gemini')}:{getattr(adapter, 'model', '')}"
                cache_lang = getattr(adapter, 'target_lang', 'Indonesian')
                cache_style = getattr(adapter, 'style', '')
                pending_text_rows = []
                for region, text, existing in text_rows:
                    compact = _compact_source_text(text)
                    if _is_non_lexical_dialogue(compact):
                        output.append((region, existing, None, compact))
                        continue
                    cached_tx = _cache_get(cache_ns, cache_lang, cache_style, compact)
                    if cached_tx is not None:
                        output.append((region, existing, None, cached_tx))
                        if use_context:
                            recent_context.append((compact, cached_tx))
                        continue
                    pending_text_rows.append((region, compact, existing))
                recent_context = recent_context[-_CONTEXT_HISTORY_LIMIT:]
                total_tx_items = len(text_rows) + len(crop_rows)
                done_tx_items = len(output)

                def _emit_tx_progress(cur_item: int, phase_label: str):
                    page_frac = cur_item / max(1, total_tx_items)
                    prog = (index + min(0.96, page_frac)) / len(ids)
                    with store.lock:
                        if store.job and store.job['id'] == job:
                            store.job.update(
                                stage='translate',
                                phase='translate',
                                phaseLabel=phase_label,
                                itemCurrent=min(total_tx_items, cur_item),
                                itemTotal=total_tx_items,
                                itemUnit='bubble',
                                pageCurrent=index + 1,
                                pageTotal=len(ids),
                                engineLabel=adapter.model,
                                progress=prog,
                                message=f'Page {index + 1}/{len(ids)} · {phase_label} ({min(total_tx_items, cur_item)}/{max(1, total_tx_items)})',
                            )

                if total_tx_items > 0:
                    _emit_tx_progress(done_tx_items, 'Translating bubbles')
                for offset in range(0, len(pending_text_rows), _TEXT_BATCH_SIZE):
                    if cancelled(): break
                    batch = pending_text_rows[offset:offset + _TEXT_BATCH_SIZE]
                    _emit_tx_progress(done_tx_items + 1, 'Translating dialogue')
                    unique_texts = list(dict.fromkeys(text for _, text, _ in batch))
                    batch_ctx = (recent_context + page_existing_context)[-_CONTEXT_HISTORY_LIMIT:] if use_context else []
                    unique_translations = call_with_fallback(
                        lambda a, items=unique_texts, ctx=batch_ctx: a.translate(items, context=ctx) if ctx else a.translate(items)
                    )
                    tx_map = dict(zip(unique_texts, unique_translations, strict=True))
                    for src_txt, tx_txt in tx_map.items():
                        _cache_put(cache_ns, cache_lang, cache_style, src_txt, tx_txt)
                    output.extend((region, existing, None, tx_map[text]) for region, text, existing in batch)
                    done_tx_items += len(batch)
                    _emit_tx_progress(done_tx_items, 'Translating dialogue')
                    if use_context:
                        for _, text, _ in batch:
                            tx_val = tx_map.get(text, '').strip()
                            if text and tx_val:
                                recent_context.append((text, tx_val))
                        recent_context = recent_context[-_CONTEXT_HISTORY_LIMIT:]
                for offset in range(0, len(crop_rows), _CROP_BATCH_SIZE):
                    if cancelled(): break
                    batch = crop_rows[offset:offset + _CROP_BATCH_SIZE]
                    _emit_tx_progress(done_tx_items + 1, 'Reading & translating bubbles')
                    crops_batch = [m.crop_region(doc.source, tuple(region.rect)) for region, _ in batch]
                    batch_ctx = (recent_context + page_existing_context)[-_CONTEXT_HISTORY_LIMIT:] if use_context else []
                    if getattr(adapter, 'supports_vision', True):
                        call_kwargs: dict = {}
                        if use_context:
                            call_kwargs['page_image'] = doc.source
                        if batch_ctx:
                            call_kwargs['context'] = batch_ctx
                        recognized = call_with_fallback(
                            lambda a, items=crops_batch, kw=call_kwargs: a.read_and_translate(items, **kw) if kw else a.read_and_translate(items)
                        )
                    else:
                        ocr_cfg = m.ocr_config()
                        ocr_cfg['provider'] = 'auto'
                        ocr_sources = []
                        for crop_i, crop in enumerate(crops_batch, 1):
                            if cancelled(): break
                            _emit_tx_progress(done_tx_items + crop_i, 'Local OCR reading bubble')
                            try:
                                ocr_res = namespace['recognize'](crop, ocr_cfg, store.cancel)
                                ocr_sources.append(str((ocr_res or {}).get('text') or '').strip())
                            except m.OCRCancelled:
                                raise
                            except Exception:
                                ocr_sources.append('')
                        if cancelled(): break
                        non_empty = [(idx, src) for idx, src in enumerate(ocr_sources) if src]
                        translated_map: dict[int, str] = {}
                        if non_empty:
                            _emit_tx_progress(done_tx_items + len(batch), 'Translating dialogue')
                            tx_texts = call_with_fallback(
                                lambda a, items=[s for _, s in non_empty], ctx=batch_ctx: a.translate(items, context=ctx) if ctx else a.translate(items)
                            )
                            for (idx, _), tx in zip(non_empty, tx_texts, strict=True):
                                translated_map[idx] = tx
                        recognized = [(src, translated_map.get(idx, '')) for idx, src in enumerate(ocr_sources)]
                    output.extend((region, existing, source, text)
                                  for (region, existing), (source, text) in zip(batch, recognized, strict=True))
                    done_tx_items += len(batch)
                    _emit_tx_progress(done_tx_items, 'Reading & translating bubbles')
                    if use_context:
                        for src_txt, tx_txt in recognized:
                            if src_txt and src_txt.strip() and tx_txt and tx_txt.strip() and not _is_non_lexical_dialogue(src_txt):
                                recent_context.append((src_txt.strip(), tx_txt.strip()))
                        recent_context = recent_context[-_CONTEXT_HISTORY_LIMIT:]
                with store.lock:
                    if cancelled(): break
                    if not output: continue
                    edited = {item.id: item for item in doc.dialogues}
                    count = 0
                    for region, existing, source, text in output:
                        if not text:
                            unreadable += 1
                            continue
                        if source is not None:
                            previous = region.provenance.get('ocr')
                            prov_tag = 'local-ocr' if not getattr(adapter, 'supports_vision', True) else getattr(adapter, 'provider_kind', 'gemini')
                            if previous and previous.get('provider') != prov_tag:
                                region.provenance['ocr_before_gemini'] = previous
                            region.provenance['ocr'] = dict(provider=prov_tag, model_id=adapter.model,
                                device='local' if prov_tag == 'local-ocr' else 'cloud',
                                status='Needs Review', raw_text=source, edited_text=source, confidence=None,
                                region_rect=list(region.rect))
                        if existing:
                            dialogue = replace(existing, text=text)
                        else:
                            bubble = bubbles.get(region.bubble_id)
                            origin = region.provenance.get('origin')
                            if origin == TEXT_DETECTION_ORIGIN:
                                x, y, width, height = text_layout_rect(region, bubble)
                            else:
                                x, y, width, height = bubble.rect if bubble and region_counts[bubble.id] == 1 else region.rect
                            lettering = speech_lettering(width, height, doc.source.shape)
                            if origin in ('automatic_bubble_dialogue_column', TEXT_DETECTION_ORIGIN):
                                # The renderer already clips the box to the eroded bubble interior.
                                lettering['padding'] = 1
                            dialogue = m.Dialogue(text=text, bubble_id=region.bubble_id, source_region_id=region.id,
                                                  x=x, y=y, width=width, height=height, **lettering)
                        dialogue.validate()
                        edited[dialogue.id] = dialogue
                        count += 1
                    if not count: continue
                    graph.validate(doc.source.shape, doc.bubbles)
                    store.capture(('dialogues', 'region_graph'))
                    doc.region_graph = graph
                    doc.dialogues = list(edited.values())
                    doc.revision += 1; doc.dirty = True; store.preview = None
                    translated += count
        except TranslationError as error:
            failed = str(error)
        except Exception:
            failed = 'Could not complete translation safely. Previously translated pages were kept.'
        finally:
            with store.lock:
                try:
                    if chapter and getattr(store, 'chapter', None) is chapter:
                        if chapter.active != original:
                            chapter.activate(store, original)
                        else:
                            chapter.flush(store)
                        m.clear_render_cache()
                except Exception:
                    failed = 'Could not restore the original page after translation.'
                if store.job and store.job['id'] == job:
                    state = 'cancelled' if cancelled() else 'failed' if failed else 'done'
                    store.job.update(status=state, progress=1, error=failed, result={
                        'translatedRegions': translated, 'unreadableRegions': unreadable})

    @m.app.post('/v1/translation/start')
    def start(payload: TranslateRequest, request: Request):
        m.require_auth(request.headers.get('authorization'))
        with store.lock:
            m.check_idle()
            label = {'gemini': 'Gemini', 'openai': 'OpenAI', 'deepseek': 'DeepSeek'}.get(provider_name, 'Gemini')
            if provider is None: raise HTTPException(409, f'Verify a {label} API key in Settings before translating.')
            doc = store.require()
            original = doc.region_graph.page_id
            if payload.pageId != original: raise HTTPException(409, 'The active page changed. Try again.')
            bubble_id = payload.bubbleId if payload.scope == 'bubble' else None
            region_id = payload.regionId if payload.scope == 'text' else None
            if payload.scope == 'bubble' and not any(b.id == bubble_id and not b.provenance.get('excluded') for b in doc.bubbles):
                raise HTTPException(422, 'Select one bubble first.')
            if payload.scope == 'text' and not doc.region_graph.region(region_id):
                raise HTTPException(422, 'Select one text box first.')
            chapter = store.chapter
            ids = [row['id'] for row in chapter.pages] if chapter and payload.scope == 'chapter' else [original]
            job = uuid4().hex
            store.cancel.clear()
            store.job = dict(
                id=job,
                type='translate',
                status='running',
                stage='translate',
                phase='translate',
                phaseLabel='Preparing translation',
                pageCurrent=1,
                pageTotal=len(ids),
                itemCurrent=0,
                itemTotal=0,
                itemUnit='bubble',
                engineLabel=(provider.get('model') if isinstance(provider, dict) else getattr(provider, 'model', '')) or label,
                startedAt=int(time.time() * 1000),
                progress=0,
                cancelRequested=False,
                editingAllowed=False,
                message=f'Preparing text for {label}…',
            )
            threading.Thread(target=run, args=(job, provider, ids, chapter, original, bubble_id, region_id, payload.textOnly), daemon=True).start()
            return dict(store.job)
