from __future__ import annotations

import argparse
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field, asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
import os
import re
from pathlib import Path
import secrets
import threading
from time import time
from types import SimpleNamespace
from uuid import uuid4
from typing import Literal
from urllib.parse import urlsplit

import cv2
import numpy as np
from fastapi import FastAPI, Header, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, StrictBool, StrictInt
from starlette.background import BackgroundTask

from YuchiClean.core.bubble_detector import estimate_bubble
from YuchiClean.core.bubble_review import CANDIDATE_KINDS, REVIEW_DECISIONS
from YuchiClean.core.region_graph import RegionGraph, TextRegion, image_digest
from YuchiClean.core.dialogue import Dialogue, manga_lettering
from YuchiClean.core.composition import page_composition
from YuchiClean.core.ocr_result import update_source_region
from YuchiClean.core.text_cleaning import AUTO, TELEA, WHITE, NS, restore_text, selection_mask, CleanResult, synthesize_texture_block
from YuchiClean.core.manga_inpaint import restore_manga_roi, warmup_local_lama_async
from YuchiClean.services.bubble_geometry import reframe_bubble
from YuchiClean.services.manga_order import (
    _align_dialogues_order,
    expand_bubble_in_doc,
    expand_text_region_in_doc,
    merge_bubbles_in_doc,
    merge_text_regions_in_doc,
    sort_document_rtl,
    sort_items_manga_rtl,
    split_bubble_in_doc,
    split_text_region_in_doc,
)
from YuchiClean.services.cleaning_pipeline import automatic_clean_safety, execute, prepare_bubble, prepare_text_selection
from YuchiClean.services.detection import OPENCV, SHIMA, detect
from YuchiClean.services.detection_runtime import DetectionCancelled, detect_with_fallback
from YuchiClean.services.image_io import read_image, write_image
from YuchiClean.services.ocr import OCRCancelled, close_ocr, crop_region, ocr_config, recognize, source_text_digest
from YuchiClean.services.ogkalu_text import warmup_ogkalu_async
from YuchiClean.services.archive_io import ARCHIVE_CONTAINER_EXTS, extract_archive_pages
from YuchiClean.services.project_io import load_project, save_project
from YuchiClean.services.chapter import Chapter, chapter_manifest
from backend.chapter_routes import chapter_state, open_chapter, save_chapter
from backend.export_studio import StudioExportRequest, execute_studio_export
from backend.system_telemetry import get_system_telemetry, validate_disk_paths, reveal_path_in_explorer
from YuchiClean.services.yuchi_process import close_detector, detection_config, warm_detector
from YuchiClean.services.typesetting import available_fonts, render_dialogue, composite_page, dialogue_cover_rect, page_artwork, clear_render_cache, close_typesetter, TypesettingUnavailable
from YuchiClean.services.text_regions import bubble_shape_radius, compute_region_corner_radius
from YuchiClean.services.export_preflight import dialogue_export_issues, write_verified_image

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / ".cache"
CACHE.mkdir(exist_ok=True)
TOKEN = os.environ.get("YUCHI_TAURI_TOKEN") or secrets.token_urlsafe(32)
ORIGINS = {"http://tauri.localhost", "https://tauri.localhost", "tauri://localhost"}
DEV_PORT = os.environ.get("YUCHI_DEV_PORT", "")
FRONTEND_ORIGIN = os.environ.get("YUCHI_FRONTEND_ORIGIN", "")


def is_local_frontend_origin(value: str) -> bool:
    if value in {"http://tauri.localhost", "https://tauri.localhost", "tauri://localhost"}:
        return True
    try:
        url = urlsplit(value)
        return (url.scheme == "http" and url.hostname == "127.0.0.1"
                and url.port is not None and 1 <= url.port <= 65535
                and value == f"http://127.0.0.1:{url.port}")
    except ValueError:
        return False


if FRONTEND_ORIGIN:
    if not is_local_frontend_origin(FRONTEND_ORIGIN):
        raise RuntimeError("Invalid native frontend origin")
    ORIGINS.add(FRONTEND_ORIGIN)
elif DEV_PORT.isdigit() and 1 <= int(DEV_PORT) <= 65535:
    ORIGINS.add(f"http://127.0.0.1:{int(DEV_PORT)}")

app = FastAPI(title="YuchiVers local API", version="1.0", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CORSMiddleware, allow_origins=sorted(ORIGINS), allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"], expose_headers=["Content-Disposition"], allow_credentials=False)
server = None
detector_startup_cancel = threading.Event()


@dataclass
class Document:
    source: np.ndarray
    working: np.ndarray
    source_name: str
    mask: np.ndarray
    manual_mask: np.ndarray | None = None
    bubbles: list = field(default_factory=list)
    dialogues: list = field(default_factory=list)
    detection_runs: list = field(default_factory=list)
    region_graph: RegionGraph | None = None
    active_text_id: str | None = None
    project_name: str | None = None
    dirty: bool = False
    saved_path: str | None = None
    revision: int = 0
    composition: dict = field(default_factory=dict)
    text_clean_mask: np.ndarray | None = None
    healed_mask: np.ndarray | None = None

    def snapshot(self) -> dict:
        return dict(source=self.source, clean=self.working if self.revision or self.project_name else None,
                    source_name=self.source_name, mask=self.mask, manual_mask=self.manual_mask,
                    healed_mask=self.healed_mask, text_clean_mask=self.text_clean_mask,
                    bubbles=self.bubbles, dialogues=self.dialogues, detection_runs=self.detection_runs,
                    region_graph=self.region_graph, active_text_id=self.active_text_id, composition=self.composition)


HISTORY_LIMIT = 50


class Store:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.document: Document | None = None
        self.undo: deque = deque(maxlen=HISTORY_LIMIT)
        self.redo: deque = deque(maxlen=HISTORY_LIMIT)
        self.preview: dict | None = None
        self.job: dict | None = None
        self.cancel = threading.Event()
        self.cancel_requested_job: str | None = None

    def capture(self, keys=None) -> None:
        self.undo.append(self.frame(keys))
        self.redo.clear()

    def frame(self, keys=None) -> dict:
        doc = self.require()
        return {key: deepcopy(getattr(doc, key)) for key in (keys if keys is not None else ('working', 'mask', 'manual_mask', 'healed_mask', 'text_clean_mask', 'bubbles',
                'region_graph', 'dialogues', 'detection_runs', 'active_text_id', 'composition'))}

    def restore(self, frame: dict) -> None:
        doc = self.require()
        for key, value in frame.items(): setattr(doc, key, value)
        doc.revision += 1
        doc.dirty = True
        self.preview = None

    def require(self) -> Document:
        if self.document is None:
            raise HTTPException(409, "Buka gambar atau proyek dahulu.")
        return self.document


store = Store()


def require_auth(authorization: str | None = Header(default=None)) -> None:
    if not isinstance(authorization, str) or not secrets.compare_digest(authorization, f"Bearer {TOKEN}"):
        raise HTTPException(401, "Sesi lokal tidak valid.")


def encode_png(image: np.ndarray) -> bytes:
    ok, payload = cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    if not ok:
        raise HTTPException(500, "Gambar tidak dapat dikodekan.")
    return payload.tobytes()


def encode_jpeg(image: np.ndarray, quality: int = 88) -> bytes:
    ok, payload = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise HTTPException(500, "Gambar tidak dapat dikodekan.")
    return payload.tobytes()


def _bubble_container_pixels(bubble) -> int:
    seg = bubble.segmentation
    if seg is None:
        return 0
    seg_id = id(seg)
    if getattr(bubble, "_seg_count_id", None) == seg_id:
        return bubble._seg_count
    count = int(np.count_nonzero(seg))
    bubble._seg_count_id = seg_id
    bubble._seg_count = count
    return count


def _bubble_shape_radius(bubble):
    mask = bubble.segmentation if bubble.segmentation is not None else bubble.interior
    if mask is None:
        return 'rect', 0
    key = (id(mask), tuple(bubble.rect))
    if getattr(bubble, '_shape_key', None) == key:
        return bubble._shape_val
    val = bubble_shape_radius(mask, bubble.rect)
    bubble._shape_key = key
    bubble._shape_val = val
    return val


def serialize_doc_regions(doc: Document) -> tuple[list[dict], list[dict]]:
    bubble_dtos = []
    for b in doc.bubbles:
        b_shape, b_radius = _bubble_shape_radius(b)
        bubble_dtos.append({
            "id": b.id, "rect": list(b.rect), "confidence": b.confidence,
            "source": {SHIMA: "Shima V1", "yuchi_v4": "Yuchi Fine-Tuned v4", OPENCV: "OpenCV", "manual_region": "Manual bubble region"}.get(b.provenance.get("provider"), "Loaded project / detector unknown"),
            "manualRegion": b.provenance.get('manual_region') is True,
            "hasAppliedMask": b.last_applied_mask is not None or b.last_before is not None,
            "review": b.review_decision, "excluded": bool(b.provenance.get("excluded")), "kind": b.candidate_kind, "cleaning": b.cleaning_status,
            "message": b.cleaning_message, "predictionRect": b.provenance.get('native_prediction_rect'),
            "containerPixels": _bubble_container_pixels(b),
            "shape": b_shape, "cornerRadius": int(b_radius),
            "textRegions": [list(r) for r in b.text_regions],
        })
    region_dtos = [{"id": r.id, "rect": list(r.rect), "text": r.source_text,
                    "origin": r.provenance.get('origin'),
                    "shape": 'rounded' if r.provenance.get('shape') == 'rounded' else 'rect',
                    "cornerRadius": int(r.provenance.get('corner_radius', 0) or 0),
                    "sourceEdited": bool(r.source_text or r.provenance.get('source_manually_corrected')),
                    "bubbleId": r.bubble_id, "kind": r.kind, "direction": r.direction,
                    "ocr": dict(ocr) if isinstance((ocr := r.provenance.get("ocr")), dict) else ocr} for r in doc.region_graph.text_regions]
    return bubble_dtos, region_dtos


def doc_preview_meta(doc: Document) -> dict:
    bubble_dtos, region_dtos = serialize_doc_regions(doc)
    artwork = page_artwork(doc)
    working_differs = not (
        artwork is doc.source
        or (doc.revision == 0 and not getattr(doc, 'composition', None) and getattr(doc, 'text_clean_mask', None) is None
            and not any(getattr(b, 'last_applied_mask', None) is not None for b in doc.bubbles)
            and np.array_equal(artwork, doc.source))
    )
    return {
        "pageId": doc.region_graph.page_id,
        "revision": doc.revision,
        "width": int(doc.source.shape[1]),
        "height": int(doc.source.shape[0]),
        "bubbles": [b for b in bubble_dtos if not b["excluded"]],
        "textRegions": region_dtos,
        "readingOrder": list(doc.region_graph.reading_order),
        "dialogues": [asdict(text) for text in doc.dialogues],
        "workingDiffers": bool(working_differs),
    }


def public_state(*, include_thumbnails: bool = True) -> dict:
    doc = store.document
    if doc is None:
        return {"schema": 1, "document": None, "job": store.job}
    bubble_dtos, region_dtos = serialize_doc_regions(doc)
    return {"schema": 1, "document": {
        "sourceName": doc.source_name, "projectName": doc.project_name, "width": int(doc.source.shape[1]),
        "height": int(doc.source.shape[0]), "revision": doc.revision, "dirty": doc.dirty, "savedPath": doc.saved_path,
        "bubbles": bubble_dtos,
        "textRegions": region_dtos,
        "pageId": doc.region_graph.page_id, "dialogues": [asdict(text) for text in doc.dialogues], "composition": doc.composition,
        "readingOrder": list(doc.region_graph.reading_order), "detectionRuns": doc.detection_runs[-3:],
        "canUndo": bool(store.undo), "canRedo": bool(store.redo),
        "undoCount": len(store.undo), "redoCount": len(store.redo), "historyLimit": HISTORY_LIMIT,
    }, "job": store.job, "chapter": chapter_state(store, include_thumbnails=include_thumbnails)}


def check_idle(editing=False) -> None:
    if store.job and store.job["status"] in ("queued", "running") and not (editing and store.job.get("editingAllowed")):
        raise HTTPException(409, "Tunggu pekerjaan aktif selesai.")


async def bounded_upload(upload: UploadFile, limit: int) -> Path:
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".yui", ".yuchiclean", ".mangaclean", *ARCHIVE_CONTAINER_EXTS}:
        raise HTTPException(400, "Format berkas tidak didukung.")
    folder = CACHE / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid4().hex}{suffix}"
    count = 0
    try:
        with path.open("wb") as target:
            while chunk := await upload.read(1024 * 1024):
                count += len(chunk)
                if count > limit:
                    raise HTTPException(413, "Berkas terlalu besar.")
                target.write(chunk)
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


@app.get("/v1/health", dependencies=[])
def health(request: Request):
    require_auth(request.headers.get("authorization"))
    return {"ok": True, "schema": 1, "identity": "YuchiVers", "pid": os.getpid()}


@app.post("/v1/shutdown")
def shutdown(request: Request):
    require_auth(request.headers.get("authorization"))
    if server is None: raise HTTPException(409, "Server lifecycle is not managed in this process.")
    store.cancel.set()
    detector_startup_cancel.set()
    server.should_exit = True
    close_typesetter(wait=False)
    close_ocr(wait=False)
    close_detector(wait=False)
    return {"ok": True}


@app.get("/v1/state")
def state(request: Request):
    require_auth(request.headers.get("authorization"))
    with store.lock:
        return public_state()


class ValidatePathsPayload(BaseModel):
    paths: list[str]


class RevealPayload(BaseModel):
    path: str


@app.get("/v1/system/telemetry")
def telemetry_endpoint(request: Request):
    require_auth(request.headers.get("authorization"))
    return get_system_telemetry(ROOT)


@app.post("/v1/system/validate_paths")
def validate_paths_endpoint(request: Request, payload: ValidatePathsPayload):
    require_auth(request.headers.get("authorization"))
    return {"results": validate_disk_paths(payload.paths)}


@app.post("/v1/system/reveal_path")
def reveal_path_endpoint(request: Request, payload: RevealPayload):
    require_auth(request.headers.get("authorization"))
    success = reveal_path_in_explorer(payload.path)
    return {"ok": success}


@app.post("/v1/open")
async def open_file(request: Request, file: UploadFile):
    require_auth(request.headers.get("authorization"))
    discard = request.query_params.get("discard") == "true"
    with store.lock:
        check_idle()
        if store.document and (store.document.dirty or (chapter_state(store) or {}).get("dirty")) and not discard:
            raise HTTPException(409, "Perubahan belum disimpan. Konfirmasi sebelum membuka berkas lain.")
    suffix = Path(file.filename or "").suffix.lower()
    is_container = suffix in ARCHIVE_CONTAINER_EXTS
    path = await bounded_upload(file, 300_000_000 if (suffix in {".yui", ".yuchiclean", ".mangaclean"} or is_container) else 100_000_000)
    try:
        if suffix in {".yui", ".yuchiclean", ".mangaclean"} and chapter_manifest(path):
            with store.lock:
                check_idle()
                if store.document and (store.document.dirty or (chapter_state(store) or {}).get("dirty")) and not discard:
                    raise HTTPException(409, "Perubahan belum disimpan. Konfirmasi sebelum membuka berkas lain.")
                open_chapter(__import__("types").SimpleNamespace(**globals()),path);return public_state()
        if is_container:
            extracted = extract_archive_pages(path, file.filename or "")
            chapter = Chapter(CACHE, Document)
            try:
                for img_name, source in extracted:
                    graph = RegionGraph.for_legacy(source, img_name)
                    doc = Document(source=source, working=source.copy(), source_name=img_name,
                                   mask=np.zeros(source.shape[:2], np.uint8), region_graph=graph, dirty=False)
                    chapter.add(doc, raw=True)
                    chapter.cache_put(graph.page_id, doc)
                with store.lock:
                    check_idle()
                    if store.document and (store.document.dirty or (chapter_state(store) or {}).get("dirty")) and not discard:
                        raise HTTPException(409, "Perubahan belum disimpan. Konfirmasi sebelum membuka berkas lain.")
                    old_chapter = getattr(store, "chapter", None)
                    chapter.activate(store, chapter.pages[0]["id"], flush=False)
                    store.chapter = chapter
                    if old_chapter is not None and old_chapter is not chapter and hasattr(old_chapter, "close"):
                        old_chapter.close()
                    store.undo.clear(); store.redo.clear(); store.preview = None
                    clear_render_cache()
                    return public_state()
            except Exception:
                chapter.close()
                raise
        if suffix in {".yui", ".yuchiclean", ".mangaclean"}:
            data = load_project(path)
            source = data["source"]
            doc = Document(source=source, working=data["clean"] if data["clean"] is not None else source.copy(),
                           source_name=data["path"], mask=data["mask"], manual_mask=data["manual_mask"],
                           bubbles=data["bubbles"], dialogues=data["dialogues"], region_graph=data["region_graph"],
                           active_text_id=data["active_text_id"], detection_runs=data["detection_runs"], composition=data['composition'],
                           project_name=Path(file.filename or "project.yui").name,
                           healed_mask=data.get("healed_mask"), text_clean_mask=data.get("text_clean_mask"))
        else:
            source = read_image(path)
            name = Path(file.filename or "page.png").name
            doc = Document(source=source, working=source.copy(), source_name=name,
                           mask=np.zeros(source.shape[:2], np.uint8), region_graph=RegionGraph.for_legacy(source, name))
        with store.lock:
            check_idle()
            if store.document and (store.document.dirty or (chapter_state(store) or {}).get("dirty")) and not discard:
                raise HTTPException(409, "Perubahan belum disimpan. Konfirmasi sebelum membuka berkas lain.")
            old_chapter = getattr(store, "chapter", None)
            store.document = doc
            store.chapter = None
            if old_chapter is not None and hasattr(old_chapter, "close"):
                old_chapter.close()
            store.undo.clear(); store.redo.clear(); store.preview = None
            clear_render_cache()
            return public_state()
    except (ValueError, OSError, KeyError) as error:
        raise HTTPException(400, str(error)) from error
    finally:
        path.unlink(missing_ok=True)


def render_detection_mask(doc: Document) -> np.ndarray:
    """Build a binary segmentation/inpainting mask (255=foreground text/clean region, 0=bg)."""
    h, w = doc.source.shape[:2]
    combined = np.zeros((h, w), np.uint8)
    if getattr(doc, "mask", None) is not None and doc.mask.shape == (h, w):
        combined |= np.where(doc.mask > 0, 255, 0).astype(np.uint8)
    text_mask = getattr(doc, "text_clean_mask", None)
    if text_mask is not None and text_mask.shape == (h, w):
        combined |= np.where(text_mask > 0, 255, 0).astype(np.uint8)
    for bubble in doc.bubbles:
        if bubble.provenance.get("excluded"):
            continue
        bx, by, bw, bh = bubble.rect
        x0, y0 = max(0, bx), max(0, by)
        x1, y1 = min(w, bx + bw), min(h, by + bh)
        if x1 <= x0 or y1 <= y0:
            continue
        applied = getattr(bubble, "last_applied_mask", None)
        if applied is not None and applied.shape[:2] == (bh, bw):
            patch = applied[y0 - by : y1 - by, x0 - bx : x1 - bx]
            combined[y0:y1, x0:x1] |= np.where(patch > 0, 255, 0).astype(np.uint8)
        elif bubble.segmentation is not None and bubble.segmentation.shape[:2] == (bh, bw):
            seg = bubble.segmentation[y0 - by : y1 - by, x0 - bx : x1 - bx]
            crop = doc.source[y0:y1, x0:x1]
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
            ink = ((gray < 185) & (seg > 0)).astype(np.uint8) * 255
            combined[y0:y1, x0:x1] |= ink
    if not np.any(combined) and doc.region_graph and doc.region_graph.text_regions:
        gray_src = cv2.cvtColor(doc.source, cv2.COLOR_BGR2GRAY) if doc.source.ndim == 3 else doc.source
        for region in doc.region_graph.text_regions:
            rx, ry, rw, rh = region.rect
            x0, y0 = max(0, rx), max(0, ry)
            x1, y1 = min(w, rx + rw), min(h, ry + rh)
            if x1 > x0 and y1 > y0:
                combined[y0:y1, x0:x1] |= np.where(gray_src[y0:y1, x0:x1] < 185, 255, 0).astype(np.uint8)
    return combined


@app.get("/v1/image/{kind}")
def image(kind: str, request: Request, fmt: str = "png"):
    require_auth(request.headers.get("authorization"))
    use_jpeg = (fmt == "jpeg" and kind in ("original", "working"))
    media_type = "image/jpeg" if use_jpeg else "image/png"
    src_attr = "_encoded_source_jpg" if use_jpeg else "_encoded_source"
    src_key_attr = "_encoded_source_jpg_key" if use_jpeg else "_encoded_source_key"
    wrk_attr = "_encoded_working_jpg" if use_jpeg else "_encoded_working"
    wrk_key_attr = "_encoded_working_jpg_key" if use_jpeg else "_encoded_working_key"
    raw_target = None
    cache_kind = None
    cache_key = None
    with store.lock:
        doc = store.require()
        if kind == "original":
            src_key = (id(doc.source), doc.source.shape)
            if getattr(doc, src_key_attr, None) == src_key and hasattr(doc, src_attr):
                return Response(getattr(doc, src_attr), media_type=media_type, headers={"Cache-Control": "no-store"})
            raw_target = doc.source
            cache_kind = "original"
            cache_key = src_key
        elif kind == "working":
            artwork = page_artwork(doc)
            if artwork is doc.source:
                src_key = (id(doc.source), doc.source.shape)
                if getattr(doc, src_key_attr, None) == src_key and hasattr(doc, src_attr):
                    return Response(getattr(doc, src_attr), media_type=media_type, headers={"Cache-Control": "no-store"})
                raw_target = doc.source
                cache_kind = "original"
                cache_key = src_key
            else:
                cache_key = (doc.revision, id(doc.working), doc.working.shape, str(getattr(doc, "composition", None)))
                if getattr(doc, wrk_key_attr, None) == cache_key and hasattr(doc, wrk_attr):
                    return Response(getattr(doc, wrk_attr), media_type=media_type, headers={"Cache-Control": "no-store"})
                raw_target = artwork.copy() if artwork is doc.working else artwork
                cache_kind = "working"
        elif kind == "composite":
            try:
                raw_target = composite_page(doc)
            except (ValueError, TypesettingUnavailable) as error:
                raise HTTPException(422, str(error)) from error
        elif kind == "mask":
            raw_target = render_detection_mask(doc)
        elif kind == "containers":
            overlay = np.zeros((*doc.source.shape[:2], 4), np.uint8)
            for bubble in doc.bubbles:
                if bubble.segmentation is None: continue
                x, y, w, h = bubble.rect
                shape = bubble.segmentation
                local = overlay[y:y+h, x:x+w]
                local[shape > 0, :3] = (151, 208, 102)
                local[shape > 0, 3] = 26
                ring = cv2.morphologyEx(shape, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
                local[ring > 0, 3] = 180
            raw_target = overlay
        elif kind == "preview" and store.preview:
            raw_target = store.preview["mask"].copy()
        elif kind == "preview-overlay" and store.preview:
            mask = store.preview["mask"]
            overlay = np.zeros((*mask.shape, 4), np.uint8)
            overlay[:, :, :3] = (151, 208, 102)
            overlay[:, :, 3] = np.where(mask > 0, 175, 0).astype(np.uint8)
            raw_target = overlay
        else:
            raise HTTPException(404, "Aset tidak tersedia.")

    payload = encode_jpeg(raw_target) if use_jpeg else encode_png(raw_target)
    if cache_kind is not None:
        with store.lock:
            if store.document is doc:
                if cache_kind == "original" and (id(doc.source), doc.source.shape) == cache_key:
                    setattr(doc, src_attr, payload)
                    setattr(doc, src_key_attr, cache_key)
                elif cache_kind == "working" and (doc.revision, id(doc.working), doc.working.shape, str(getattr(doc, "composition", None))) == cache_key:
                    setattr(doc, wrk_attr, payload)
                    setattr(doc, wrk_key_attr, cache_key)
    return Response(payload, media_type=media_type, headers={"Cache-Control": "no-store"})


class DetectRequest(BaseModel):
    provider: str = SHIMA
    device: str = "auto"


def run_detect(job_id: str, revision: int, source: np.ndarray, working: np.ndarray, provider: str, device: str) -> None:
    with store.lock:
        if store.job and store.job["id"] == job_id: store.job.update(status="running", progress=0.1)
    try:
        def fallback(reason):
            with store.lock:
                if store.job and store.job['id'] == job_id:
                    store.job.update(message='CUDA gagal; mencoba CPU dengan pengaturan yang sama.', progress=0.35)
        def scan_progress(value, message):
            with store.lock:
                if store.job and store.job['id'] == job_id:
                    store.job.update(progress=value, message=message)
        batch = detect_with_fallback(provider, source, working, device, store.cancel, fallback, on_progress=scan_progress)
        batch.metadata.setdefault('post_nms_count', len(batch.bubbles))
        batch.metadata['displayed_count'] = len(batch.bubbles)
        with store.lock:
            if not store.job or store.job["id"] != job_id: return
            if store.job.get("cancelRequested") or store.document is None or store.document.revision != revision:
                store.job.update(status="cancelled", progress=1)
                return
            store.capture()
            doc = store.require()
            doc.bubbles = sort_items_manga_rtl(batch.bubbles, lambda b: b.rect)
            doc.mask = np.zeros(source.shape[:2], np.uint8)
            doc.manual_mask = None
            doc.detection_runs.append(batch.metadata)
            doc.revision += 1; doc.dirty = True
            store.preview = None
            store.job.update(status="done", progress=1, result={"count": len(batch.bubbles), "metadata": batch.metadata})
    except DetectionCancelled:
        with store.lock:
            if store.job and store.job['id'] == job_id: store.job.update(status='cancelled', progress=1)
    except Exception as error:
        with store.lock:
            if store.job and store.job["id"] == job_id:
                store.job.update(status="failed", progress=1, error=str(error).splitlines()[0][:500])


@app.post("/v1/detect")
def start_detect(payload: DetectRequest, request: Request):
    require_auth(request.headers.get("authorization"))
    if payload.provider not in {SHIMA, OPENCV} or payload.device not in {"auto", "cpu", "cuda:0"}:
        raise HTTPException(400, "Model atau device tidak didukung.")
    with store.lock:
        check_idle()
        doc = store.require()
        if doc.bubbles or np.any(doc.mask) or doc.region_graph.text_regions:
            raise HTTPException(409, "Scan ulang berisiko mengganti review dan mask. Buka salinan gambar baru untuk scan ulang.")
        job_id = uuid4().hex
        store.cancel.clear()
        store.job = {"id": job_id, "type": "detect", "status": "queued", "progress": 0, "cancelRequested": False}
        thread = threading.Thread(target=run_detect, args=(job_id, doc.revision, doc.source.copy(), doc.working.copy(), payload.provider, payload.device), daemon=True)
        thread.start()
        return store.job


@app.post("/v1/jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request):
    require_auth(request.headers.get("authorization"))
    job_snap = store.job
    if not job_snap or job_snap.get('id') != job_id: raise HTTPException(404, "Pekerjaan tidak ditemukan.")
    # Signal cancellation immediately without blocking behind long locked pixel operations;
    # an old cancellation cannot signal a newer job's shared event.
    store.cancel_requested_job = job_id
    store.cancel.set()
    with store.lock:
        if not store.job or store.job["id"] != job_id: raise HTTPException(404, "Pekerjaan tidak ditemukan.")
        store.job["cancelRequested"] = True
        store.cancel.set()
        return store.job


@app.websocket("/v1/progress")
async def progress(socket: WebSocket):
    protocols = [value.strip() for value in socket.headers.get("sec-websocket-protocol", "").split(",")]
    token_ok = any(secrets.compare_digest(p, TOKEN) for p in protocols)
    if socket.headers.get("origin") not in ORIGINS or not token_ok or "yuchi" not in protocols:
        await socket.close(code=1008)
        return
    await socket.accept(subprotocol="yuchi")
    import asyncio
    last_sent = object()
    idle_ticks = 0
    try:
        while not detector_startup_cancel.is_set() and not (server and server.should_exit):
            # Never block uvicorn's asyncio event loop waiting on store.lock during heavy sync work.
            acquired = store.lock.acquire(blocking=False)
            if acquired:
                try:
                    current = dict(store.job) if store.job else None
                finally:
                    store.lock.release()
            else:
                job_ref = store.job
                current = dict(job_ref) if isinstance(job_ref, dict) else None
            if current != last_sent or idle_ticks >= 12:
                await socket.send_json(current)
                last_sent = deepcopy(current)
                idle_ticks = 0
            else:
                idle_ticks += 1
            await asyncio.sleep(0.04)
    except (WebSocketDisconnect, RuntimeError, ConnectionResetError, OSError):
        pass


class ReviewRequest(BaseModel):
    decision: str
    kind: str = "Unclassified"


def bubble_by_id(identifier: str):
    doc = store.require()
    bubble = next((b for b in doc.bubbles if b.id == identifier), None)
    if bubble is None: raise HTTPException(404, "Kandidat tidak ditemukan.")
    return bubble


@app.post("/v1/bubbles/{identifier}/review")
def review(identifier: str, payload: ReviewRequest, request: Request):
    require_auth(request.headers.get("authorization"))
    if payload.decision not in REVIEW_DECISIONS or payload.kind not in CANDIDATE_KINDS:
        raise HTTPException(400, "Keputusan review tidak valid.")
    with store.lock:
        check_idle(); doc = store.require(); bubble = bubble_by_id(identifier)
        store.capture(('bubbles',))
        bubble.review_decision = payload.decision
        bubble.reviewed = payload.decision == "Accepted"
        bubble.candidate_kind = payload.kind
        doc.revision += 1; doc.dirty = True; store.preview = None
        return public_state()


class BubbleGeometryRequest(BaseModel):
    rect: tuple[StrictInt, StrictInt, StrictInt, StrictInt]


class ActivePageRequest(BaseModel):
    pageId: str


class ManualBubbleRequest(BubbleGeometryRequest, ActivePageRequest):
    pass


@app.post('/v1/bubbles/manual')
def add_manual_bubble(payload: ManualBubbleRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle()
        doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before the bubble could be added.')
        x, y, width, height = payload.rect
        if min(x, y) < 0 or min(width, height) < 8 or x + width > doc.source.shape[1] or y + height > doc.source.shape[0]:
            raise HTTPException(422, 'Keep the bubble inside the page, at least 8 × 8 pixels.')
        if len(doc.bubbles) >= 200:
            raise HTTPException(422, 'This page already has 200 bubble regions.')
        try:
            bubble = estimate_bubble(doc.source, payload.rect, manual=True)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        bubble.provenance = {'provider': 'manual_region', 'manual_region': True}
        store.capture(('bubbles',))
        doc.bubbles = [*doc.bubbles, bubble]
        doc.revision += 1; doc.dirty = True; store.preview = None
        return public_state()


@app.post('/v1/bubbles/{identifier}/delete-manual')
def delete_manual_bubble(identifier: str, payload: ActivePageRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle()
        doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before the bubble could be deleted.')
        bubble = bubble_by_id(identifier)
        if bubble.provenance.get('manual_region') is not True:
            raise HTTPException(422, 'Only manually added bubble regions can be deleted.')
        if bubble.last_applied_mask is not None or bubble.last_before is not None:
            raise HTTPException(422, 'Undo cleaning before deleting this manual bubble region.')
        bubbles = [item for item in doc.bubbles if item.id != identifier]
        graph = doc.region_graph.detached({item.id for item in bubbles})
        try:
            graph.validate(doc.source.shape, bubbles)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if any(text.locked and text.bubble_id == identifier for text in doc.dialogues):
            raise HTTPException(409, 'Unlock linked dialogue layers before deleting this region.')
        dialogues = [replace(text, bubble_id=None) if text.bubble_id == identifier else text for text in doc.dialogues]
        store.capture(('bubbles', 'region_graph', 'dialogues'))
        doc.bubbles = bubbles; doc.region_graph = graph; doc.dialogues = dialogues
        doc.revision += 1; doc.dirty = True; store.preview = None
        return public_state()

def _restore_source_rect(doc: Document, x0: int, y0: int, x1: int, y1: int) -> None:
    if x1 <= x0 or y1 <= y0:
        return
    src_patch = doc.source[y0:y1, x0:x1]
    if doc.healed_mask is not None and doc.healed_mask.shape[:2] == doc.working.shape[:2]:
        keep = doc.healed_mask[y0:y1, x0:x1] > 0
        if np.any(keep):
            dst = doc.working[y0:y1, x0:x1]
            dst[~keep] = src_patch[~keep]
            return
    doc.working[y0:y1, x0:x1] = src_patch.copy()


@app.post('/v1/bubbles/{identifier}/delete')
def delete_bubble(identifier: str, payload: ActivePageRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle()
        doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before the bubble could be deleted.')
        bubble = bubble_by_id(identifier)
        if any(text.locked and text.bubble_id == identifier for text in doc.dialogues):
            raise HTTPException(409, 'Unlock linked dialogue layers before deleting this region.')
        bubbles = [item for item in doc.bubbles if item.id != identifier]
        graph = doc.region_graph.detached({item.id for item in bubbles})
        try:
            graph.validate(doc.source.shape, bubbles)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        dialogues = [replace(text, bubble_id=None) if text.bubble_id == identifier else text for text in doc.dialogues]
        store.capture(('bubbles', 'region_graph', 'dialogues', 'working'))
        doc.bubbles = bubbles
        doc.region_graph = graph
        doc.dialogues = dialogues

        # Restore original source artwork in this bubble rect (preserving healed pixels)
        bx, by, bw, bh = bubble.rect
        H, W = doc.working.shape[:2]
        _restore_source_rect(doc, max(0, bx), max(0, by), min(W, bx + bw), min(H, by + bh))

        doc.revision += 1
        doc.dirty = True
        store.preview = None
        return public_state()


@app.post('/v1/bubbles/{identifier}/geometry')
def edit_bubble_geometry(identifier: str, payload: BubbleGeometryRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc=store.require(); bubble=bubble_by_id(identifier)
        try:
            replacement=reframe_bubble(bubble,payload.rect,doc.source.shape)
            graph=deepcopy(doc.region_graph)
            for region in graph.text_regions:
                if region.bubble_id==identifier:
                    update_source_region(graph,region.id,'rect',payload.rect)
            bubbles=[replacement if b.id==identifier else b for b in doc.bubbles]
            graph.validate(doc.source.shape,bubbles)
        except ValueError as error:raise HTTPException(422,str(error)) from error
        store.capture(('bubbles','region_graph'))
        doc.bubbles=bubbles;doc.region_graph=graph
        doc.revision+=1;doc.dirty=True;store.preview=None
        return public_state()


class BoxListRequest(ActivePageRequest):
    ids: list[str] = Field(default_factory=list, max_length=200)


class BoxSplitRequest(ActivePageRequest):
    id: str


class BoxExpandRequest(ActivePageRequest):
    paddingRatio: float = Field(default=0.15, ge=0.05, le=0.5)


class DialogueAutoFitItem(BaseModel):
    id: str
    size: int = Field(ge=8, le=144)
    minimum_size: int = Field(ge=8, le=48)


class DialogueAutoFitBatchRequest(ActivePageRequest):
    updates: list[DialogueAutoFitItem] = Field(default_factory=list, max_length=200)


@app.post('/v1/bubbles/sort-rtl')
def sort_bubbles_rtl_route(payload: ActivePageRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before sorting reading order.')
        store.capture(('bubbles', 'region_graph', 'dialogues', 'active_text_id'))
        sort_document_rtl(doc, sort_text_regions_list=True, align_dialogues=True)
        doc.revision += 1; doc.dirty = True; store.preview = None
        return public_state()


@app.post('/v1/bubbles/reorder')
def reorder_bubbles_route(payload: BoxListRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before saving reading order.')
        bubble_map = {b.id: b for b in doc.bubbles}
        if len(payload.ids) != len(bubble_map) or len(set(payload.ids)) != len(bubble_map) or set(payload.ids) != set(bubble_map):
            raise HTTPException(422, 'Reading order must contain every bubble on the page exactly once.')
        store.capture(('bubbles', 'region_graph', 'dialogues', 'active_text_id'))
        doc.bubbles = [bubble_map[bid] for bid in payload.ids]
        bubble_rank = {bid: idx for idx, bid in enumerate(payload.ids)}
        graph = deepcopy(doc.region_graph)
        if graph.text_regions:
            linked_rank = lambda r: (0, bubble_rank[r.bubble_id]) if r.bubble_id in bubble_rank else (1, 0)
            regions_sorted = sorted(graph.text_regions, key=lambda r: (*linked_rank(r), r.rect[1], -r.rect[0]))
            graph.text_regions = regions_sorted
            graph.reading_order = [r.id for r in regions_sorted]
            graph.validate(doc.source.shape, doc.bubbles)
            doc.region_graph = graph
        _align_dialogues_order(doc)
        doc.revision += 1; doc.dirty = True; store.preview = None
        return public_state()


def _rollback_snapshot(doc: Document, snapshot: dict) -> None:
    for key, value in snapshot.items():
        setattr(doc, key, value)


class PageResizeRequest(BaseModel):
    width: int = Field(ge=64, le=12000)
    height: int = Field(ge=64, le=12000)
    scope: Literal['page', 'chapter'] = 'page'


def _resize_mask_binary(mask: np.ndarray | None, width: int, height: int) -> np.ndarray | None:
    if mask is None:
        return None
    resized = cv2.resize(mask, (width, height), interpolation=cv2.INTER_NEAREST)
    return ((resized > 0).astype(np.uint8)) * 255


def _scale_rect_bounds(rect, sx: float, sy: float, max_w: int, max_h: int, min_dim: int = 8) -> tuple[int, int, int, int]:
    rx, ry, rw, rh = rect
    nx = max(0, min(max_w - min_dim, int(round(rx * sx))))
    ny = max(0, min(max_h - min_dim, int(round(ry * sy))))
    nw = max(min_dim, min(max_w - nx, int(round(rw * sx))))
    nh = max(min_dim, min(max_h - ny, int(round(rh * sy))))
    return (nx, ny, nw, nh)


def _resize_document_in_place(doc: Document, target_w: int, target_h: int) -> bool:
    old_h, old_w = doc.source.shape[:2]
    if target_w == old_w and target_h == old_h:
        return False
    sx = target_w / old_w
    sy = target_h / old_h
    s_font = (sx + sy) * 0.5
    interp = cv2.INTER_AREA if (target_w * target_h < old_w * old_h) else cv2.INTER_CUBIC

    doc.source = cv2.resize(doc.source, (target_w, target_h), interpolation=interp)
    doc.working = cv2.resize(doc.working, (target_w, target_h), interpolation=interp)
    for attr in ('_encoded_source', '_encoded_source_id', '_encoded_source_key', '_encoded_source_sha_key', '_encoded_working', '_encoded_working_key'):
        doc.__dict__.pop(attr, None)
    doc.mask = _resize_mask_binary(doc.mask, target_w, target_h)
    doc.manual_mask = _resize_mask_binary(doc.manual_mask, target_w, target_h)
    doc.text_clean_mask = _resize_mask_binary(doc.text_clean_mask, target_w, target_h)
    doc.healed_mask = _resize_mask_binary(doc.healed_mask, target_w, target_h)

    scaled_bubbles = []
    for bubble in doc.bubbles:
        b = deepcopy(bubble)
        nx, ny, nw, nh = _scale_rect_bounds(b.rect, sx, sy, target_w, target_h, min_dim=8)
        b.rect = (nx, ny, nw, nh)
        b.__dict__.pop('contours', None)
        b.interior = _resize_mask_binary(b.interior, nw, nh)
        b.text = _resize_mask_binary(b.text, nw, nh)
        b.segmentation = _resize_mask_binary(b.segmentation, nw, nh)
        if b.last_applied_mask is not None:
            lh, lw = b.last_applied_mask.shape[:2]
            if (lh, lw) == (old_h, old_w):
                b.last_applied_mask = _resize_mask_binary(b.last_applied_mask, target_w, target_h)
            else:
                b.last_applied_mask = _resize_mask_binary(b.last_applied_mask, nw, nh)
        b.last_before = None
        if isinstance(b.provenance, dict) and 'geometry_basis_v1' in b.provenance:
            b.provenance = {k: v for k, v in b.provenance.items() if k != 'geometry_basis_v1'}
        clamped_regions = []
        for r in (b.text_regions or ()):
            srx, sry, srw, srh = _scale_rect_bounds(r, sx, sy, target_w, target_h, min_dim=1)
            cx0 = max(nx, min(nx + nw - 1, srx))
            cy0 = max(ny, min(ny + nh - 1, sry))
            cx1 = max(cx0 + 1, min(nx + nw, srx + srw))
            cy1 = max(cy0 + 1, min(ny + nh, sry + srh))
            clamped_regions.append((cx0, cy0, cx1 - cx0, cy1 - cy0))
        b.text_regions = tuple(clamped_regions)
        scaled_bubbles.append(b)
    doc.bubbles = scaled_bubbles

    if doc.region_graph is not None:
        graph = deepcopy(doc.region_graph)
        graph.source_sha256 = image_digest(doc.source)
        for region in graph.text_regions:
            scaled_r = _scale_rect_bounds(region.rect, sx, sy, target_w, target_h, min_dim=4)
            region.rect = scaled_r
            if isinstance(region.provenance, dict):
                prov = {k: v for k, v in region.provenance.items() if k not in ('layout_rect', 'detected_rect', 'contour')}
                if isinstance(prov.get('corner_radius'), (int, float)):
                    prov['corner_radius'] = max(0, int(round(prov['corner_radius'] * min(sx, sy))))
                if isinstance(prov.get('ocr'), dict):
                    prov['ocr'] = dict(prov['ocr'], region_rect=list(scaled_r))
                region.provenance = prov
        graph.validate(doc.source.shape, doc.bubbles)
        doc.region_graph = graph

    scaled_dialogues = []
    for item in doc.dialogues:
        dw = max(1.0, min(float(target_w), round(item.width * sx, 2)))
        dh = max(1.0, min(float(target_h), round(item.height * sy, 2)))
        dx = max(0.0, min(float(target_w - dw), round(item.x * sx, 2)))
        dy = max(0.0, min(float(target_h - dh), round(item.y * sy, 2)))
        d = replace(
            item,
            x=dx,
            y=dy,
            width=dw,
            height=dh,
            size=max(8, min(144, int(round(item.size * s_font)))),
            minimum_size=max(8, min(48, int(round(item.minimum_size * s_font)))),
            padding=max(0, min(512, int(round(item.padding * s_font)))),
        )
        d.validate()
        scaled_dialogues.append(d)
    doc.dialogues = scaled_dialogues
    doc.revision += 1
    doc.dirty = True
    return True


@app.post('/v1/page/resize')
def resize_page_route(payload: PageResizeRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True)
        doc = store.require()
        chapter = getattr(store, 'chapter', None)
        if payload.scope == 'chapter' and chapter and len(chapter.pages) > 1:
            original_id = doc.region_graph.page_id
            try:
                chapter.flush(store)
                for page_meta in chapter.pages:
                    chapter.activate(store, page_meta['id'])
                    target_doc = store.require()
                    store.capture(('source', 'working', 'mask', 'manual_mask', 'healed_mask', 'text_clean_mask', 'bubbles', 'region_graph', 'dialogues'))
                    _resize_document_in_place(target_doc, payload.width, payload.height)
                    page_meta.update(width=payload.width, height=payload.height)
                    chapter.flush(store)
            finally:
                if chapter.active != original_id:
                    chapter.activate(store, original_id)
                clear_render_cache()
            store.preview = None
            return public_state()

        store.capture(('source', 'working', 'mask', 'manual_mask', 'healed_mask', 'text_clean_mask', 'bubbles', 'region_graph', 'dialogues'))
        _resize_document_in_place(doc, payload.width, payload.height)
        if chapter and chapter.active == doc.region_graph.page_id:
            chapter.row(chapter.active).update(width=payload.width, height=payload.height)
            chapter.flush(store)
        store.preview = None
        clear_render_cache()
        return public_state()


@app.post('/v1/bubbles/merge')
def merge_bubbles_route(payload: BoxListRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(); doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before merging bubbles.')
        snapshot = store.frame(('bubbles', 'region_graph', 'dialogues', 'mask', 'working', 'active_text_id'))
        try:
            merged_id = merge_bubbles_in_doc(doc, payload.ids)
        except PermissionError as error:
            _rollback_snapshot(doc, snapshot)
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            _rollback_snapshot(doc, snapshot)
            raise HTTPException(422, str(error)) from error
        store.undo.append(snapshot); store.redo.clear()
        doc.revision += 1; doc.dirty = True; store.preview = None
        return dict(public_state(), mergedId=merged_id)


@app.post('/v1/bubbles/split')
def split_bubble_route(payload: BoxSplitRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(); doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before splitting bubble.')
        bubble = bubble_by_id(payload.id)
        snapshot = store.frame(('bubbles', 'region_graph', 'dialogues', 'mask', 'working', 'active_text_id'))
        try:
            id1, id2, focus_id = split_bubble_in_doc(doc, bubble)
        except PermissionError as error:
            _rollback_snapshot(doc, snapshot)
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            _rollback_snapshot(doc, snapshot)
            raise HTTPException(422, str(error)) from error
        store.undo.append(snapshot); store.redo.clear()
        doc.revision += 1; doc.dirty = True; store.preview = None
        return dict(public_state(), splitIds=[id1, id2], focusId=focus_id)


@app.post('/v1/bubbles/{identifier}/expand')
def expand_bubble_route(identifier: str, payload: BoxExpandRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before expanding bubble.')
        bubble = bubble_by_id(identifier)
        snapshot = store.frame(('bubbles', 'region_graph', 'dialogues'))
        try:
            new_rect, _ = expand_bubble_in_doc(doc, bubble, payload.paddingRatio)
        except ValueError as error:
            _rollback_snapshot(doc, snapshot)
            raise HTTPException(422, str(error)) from error
        store.undo.append(snapshot); store.redo.clear()
        doc.revision += 1; doc.dirty = True; store.preview = None
        return dict(public_state(), rect=list(new_rect))


@app.post('/v1/text-regions/sort-rtl')
def sort_text_regions_rtl_route(payload: ActivePageRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before sorting text reading order.')
        store.capture(('bubbles', 'region_graph', 'dialogues', 'active_text_id'))
        sort_document_rtl(doc, sort_text_regions_list=True, align_dialogues=True)
        doc.revision += 1; doc.dirty = True; store.preview = None
        return public_state()


@app.post('/v1/text-regions/merge')
def merge_text_regions_route(payload: BoxListRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before merging text regions.')
        snapshot = store.frame(('region_graph', 'dialogues', 'active_text_id'))
        try:
            merged_id = merge_text_regions_in_doc(doc, payload.ids)
        except PermissionError as error:
            _rollback_snapshot(doc, snapshot)
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            _rollback_snapshot(doc, snapshot)
            raise HTTPException(422, str(error)) from error
        store.undo.append(snapshot); store.redo.clear()
        doc.revision += 1; doc.dirty = True; store.preview = None
        return dict(public_state(), mergedId=merged_id)


@app.post('/v1/text-regions/split')
def split_text_region_route(payload: BoxSplitRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before splitting text region.')
        region = doc.region_graph.region(payload.id)
        if region is None:
            raise HTTPException(404, 'Text region not found.')
        snapshot = store.frame(('region_graph', 'dialogues', 'active_text_id'))
        try:
            id1, id2, focus_id = split_text_region_in_doc(doc, region)
        except PermissionError as error:
            _rollback_snapshot(doc, snapshot)
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            _rollback_snapshot(doc, snapshot)
            raise HTTPException(422, str(error)) from error
        store.undo.append(snapshot); store.redo.clear()
        doc.revision += 1; doc.dirty = True; store.preview = None
        return dict(public_state(), splitIds=[id1, id2], focusId=focus_id)


@app.post('/v1/text-regions/{identifier}/expand')
def expand_text_region_route(identifier: str, payload: BoxExpandRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before expanding text region.')
        region = doc.region_graph.region(identifier)
        if region is None:
            raise HTTPException(404, 'Text region not found.')
        snapshot = store.frame(('region_graph', 'dialogues'))
        try:
            new_rect = expand_text_region_in_doc(doc, region, payload.paddingRatio)
        except ValueError as error:
            _rollback_snapshot(doc, snapshot)
            raise HTTPException(422, str(error)) from error
        store.undo.append(snapshot); store.redo.clear()
        doc.revision += 1; doc.dirty = True; store.preview = None
        return dict(public_state(), rect=list(new_rect))


@app.post('/v1/dialogues/auto-fit-batch')
def auto_fit_batch_route(payload: DialogueAutoFitBatchRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before applying auto-fit font sizes.')
        update_map = {item.id: item for item in payload.updates}
        changed = False
        updated_dialogues = []
        for d in doc.dialogues:
            item = update_map.get(d.id)
            if item is not None and not d.locked and d.auto_fit:
                next_min = min(item.minimum_size, item.size)
                if d.size != item.size or d.minimum_size != next_min:
                    nd = replace(d, size=item.size, minimum_size=next_min)
                    nd.validate()
                    updated_dialogues.append(nd)
                    changed = True
                    continue
            updated_dialogues.append(d)
        if changed:
            doc.dialogues = updated_dialogues
            doc.revision += 1; doc.dirty = True; store.preview = None
        return public_state()


class ManualRequest(BaseModel):
    rect: tuple[int, int, int, int]


def prepare_preview(mask: np.ndarray, safe: np.ndarray, analysis: dict, bubble_id: str | None, proposal=None, *, healing=False) -> dict:
    doc = store.require()
    if doc.composition.get('artwork_locked'): raise HTTPException(409, 'Unlock the working artwork to clean or heal it.')
    if not healing and not np.any(mask): raise HTTPException(422, "Mask kosong; perbaiki area pilihan.")
    token = uuid4().hex
    store.preview = {"id": token, "revision": doc.revision, "mask": mask, "safe": safe,
                     "analysis": analysis, "bubbleId": bubble_id, "proposal": proposal, "healing": healing,
                     "bubbleIds": [bubble_id] if bubble_id else [], "proposals": [proposal] if proposal is not None else []}
    return {"id": token, "revision": doc.revision, "maskPixels": int(np.count_nonzero(mask)),
            "analysis": analysis, "bubbleId": bubble_id}


class HealingRequest(ActivePageRequest):
    rect: tuple[StrictInt, StrictInt, StrictInt, StrictInt] | None = None
    bubbleId: str | None = None


@app.post('/v1/healing/preview')
def prepare_healing(payload: HealingRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle()
        doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed before the healing mask could be prepared.')
        if (payload.rect is None) == (payload.bubbleId is None):
            raise HTTPException(422, 'Choose a bubble or draw one explicit healing area.')
        bubble = bubble_by_id(payload.bubbleId) if payload.bubbleId is not None else None
        x, y, width, height = bubble.rect if bubble else payload.rect
        if min(x, y) < 0 or min(width, height) < 8 or x + width > doc.source.shape[1] or y + height > doc.source.shape[0]:
            raise HTTPException(422, 'Keep the healing area inside the page, at least 8 × 8 pixels.')
        safe = np.zeros_like(doc.mask)
        if bubble:
            if bubble.provenance.get('excluded'):
                raise HTTPException(422, 'Select a bubble that is not excluded.')
            shape = bubble.segmentation if bubble.segmentation is not None else bubble.interior
            protected = cv2.erode(shape, np.ones((5, 5), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)
            safe[y:y + height, x:x + width] = protected & bubble.interior
            if not np.any(safe):
                raise HTTPException(422, 'This bubble has no safe interior. Draw a smaller explicit healing area.')
        else:
            safe[y:y + height, x:x + width] = 255
        mask = np.zeros_like(safe)
        analysis = {'strategy': 'manual healing strokes', 'warnings': [], 'semantic_verification': False}
        return prepare_preview(mask, safe, analysis, payload.bubbleId, healing=True)


def _rasterize_stroke(height: int, width: int, points: list[tuple[int, int]], radius: int) -> np.ndarray:
    if any(not (0 <= x < width and 0 <= y < height) for x, y in points):
        raise HTTPException(422, 'Brush berada di luar koordinat native.')
    stroke = np.zeros((height, width), np.uint8)
    for point in points:
        cv2.circle(stroke, point, radius, 255, -1)
    for a, b in zip(points, points[1:]):
        cv2.line(stroke, a, b, 255, radius * 2 + 1)
    return stroke


def _roi_bounds(mask: np.ndarray, padding: int) -> tuple[int, int, int, int]:
    ys, xs = np.where(mask > 0)
    h, w = mask.shape[:2]
    x0 = max(0, int(xs.min()) - padding)
    y0 = max(0, int(ys.min()) - padding)
    x1 = min(w, int(xs.max()) + 1 + padding)
    y1 = min(h, int(ys.max()) + 1 + padding)
    return x0, y0, x1, y1


def _healing_context_bounds(mask: np.ndarray, min_pad: int, target_window: int = 512) -> tuple[int, int, int, int]:
    ys, xs = np.where(mask > 0)
    h, w = mask.shape[:2]
    mx0, mx1 = int(xs.min()), int(xs.max()) + 1
    my0, my1 = int(ys.min()), int(ys.max()) + 1
    win_w = min(w, max(target_window, (mx1 - mx0) + min_pad * 2))
    win_h = min(h, max(target_window, (my1 - my0) + min_pad * 2))
    cx = (mx0 + mx1) // 2
    cy = (my0 + my1) // 2
    rx0 = max(0, min(w - win_w, cx - win_w // 2))
    ry0 = max(0, min(h - win_h, cy - win_h // 2))
    return rx0, ry0, rx0 + win_w, ry0 + win_h


class MaskEditRequest(BaseModel):
    previewId: str
    mode: str
    radius: int = Field(default=5, ge=1, le=120)
    points: list[tuple[int, int]] = Field(min_length=1, max_length=2000)


@app.post('/v1/preview/edit')
def edit_preview(payload: MaskEditRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    if payload.mode not in {'add', 'erase'}: raise HTTPException(422, 'Mode brush tidak valid.')
    with store.lock:
        check_idle(editing=True); doc = store.require(); preview = store.preview
        if preview is None or payload.previewId != preview['id'] or preview['revision'] != doc.revision:
            raise HTTPException(409, 'Preview mask sudah tidak berlaku.')
        if preview.get('textRegionId') and payload.mode == 'add':
            raise HTTPException(422, 'A text-only cleaning mask can be reduced, but cannot be expanded. Adjust the text box for a new mask.')
        height, width = doc.source.shape[:2]
        stroke = _rasterize_stroke(height, width, payload.points, payload.radius)
        clipped = int(np.count_nonzero(stroke & (255-preview['safe'])))
        stroke &= preview['safe']
        mask = preview['mask'].copy()
        mask[stroke > 0] = 255 if payload.mode == 'add' else 0
        preview['mask'] = mask
        preview['analysis'] = dict(preview['analysis'], manually_edited=True, clipped_brush_pixels=clipped,
                                   mask_pixels=int(np.count_nonzero(mask)), semantic_verification=False)
        preview['analysis']['warnings'] = list(dict.fromkeys([*preview['analysis'].get('warnings', []),
                                            'Manual text-mask edit; inspect the cleaned result.']))
        if preview['proposal'] is not None:
            preview['proposal'] = deepcopy(preview['proposal'])
            preview['proposal'].mask = mask.copy()
            preview['proposal'].analysis = dict(preview['analysis'])
        edited_proposals = []
        for proposal in preview['proposals']:
            proposal = deepcopy(proposal)
            proposal.mask = mask & proposal.safe
            proposal.analysis = dict(preview['analysis'])
            edited_proposals.append(proposal)
        preview['proposals'] = edited_proposals
        return {'id': preview['id'], 'revision': doc.revision, 'maskPixels': int(np.count_nonzero(mask)),
                'analysis': preview['analysis'], 'bubbleId': preview['bubbleId'], 'textRegionId': preview.get('textRegionId')}


@app.post("/v1/bubbles/{identifier}/preview")
def preview_bubble(identifier: str, request: Request):
    require_auth(request.headers.get("authorization"))
    with store.lock:
        check_idle(editing=True); doc = store.require(); bubble = bubble_by_id(identifier)
        try:
            proposal = prepare_bubble(doc.working, bubble, doc.mask, doc.manual_mask)
            safety = automatic_clean_safety(doc.working, proposal, doc.manual_mask)
            return prepare_preview(proposal.mask, proposal.safe, dict(proposal.analysis, safety=safety), identifier, proposal)
        except ValueError as error: raise HTTPException(422, str(error)) from error


class BatchPreviewRequest(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)


@app.post('/v1/bubbles/preview')
def preview_batch(payload: BatchPreviewRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if len(set(payload.ids)) != len(payload.ids): raise HTTPException(422, 'ID kandidat duplikat.')
        bubbles = [bubble_by_id(identifier) for identifier in payload.ids]
        try: proposals = [prepare_bubble(doc.working, b, doc.mask, doc.manual_mask) for b in bubbles]
        except ValueError as error: raise HTTPException(422, str(error)) from error
        if any(not np.any(p.mask) for p in proposals): raise HTTPException(422, 'Salah satu kandidat tidak memiliki text-mask; periksa satu per satu.')
        mask = np.zeros_like(doc.mask); safe = np.zeros_like(doc.mask); warnings = []
        for proposal in proposals:
            mask |= proposal.mask; safe |= proposal.safe
            warnings.extend(proposal.analysis.get('warnings', []))
        result = prepare_preview(mask, safe, {'strategy': 'selected accepted candidates', 'warnings': warnings,
                                 'candidate_count': len(bubbles), 'semantic_verification': False}, None)
        store.preview['bubbleIds'] = list(payload.ids); store.preview['proposals'] = proposals
        return result


@app.post("/v1/manual/preview")
def preview_manual(payload: ManualRequest, request: Request):
    require_auth(request.headers.get("authorization"))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        try:
            selection = selection_mask(doc.working, payload.rect)
        except ValueError as error: raise HTTPException(422, str(error)) from error
        x, y, w, h = selection.rect
        mask = np.zeros(doc.source.shape[:2], np.uint8)
        mask[y:y+h, x:x+w] = selection.mask
        safe = np.zeros_like(mask); safe[y:y+h, x:x+w] = 255
        return prepare_preview(mask, safe,
                               {"strategy": "manual text selection", "warnings": [], "semantic_verification": False}, None)


@app.post('/v1/text-regions/{identifier}/preview')
def preview_text_region(identifier: str, payload: ActivePageRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True)
        doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, 'The selected text belongs to a different page.')
        region = doc.region_graph.region(identifier)
        if region is None:
            raise HTTPException(404, 'Text region not found.')
        bubble = bubble_by_id(region.bubble_id) if region.bubble_id else None
        try:
            mask, safe = prepare_text_selection(
                doc.working, region.rect, bubble,
                corner_radius=region.provenance.get('corner_radius'),
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        result = prepare_preview(mask, safe, {'strategy': 'selected text glyphs', 'warnings': [],
                                              'semantic_verification': False}, None)
        store.preview['textRegionId'] = identifier
        return dict(result, textRegionId=identifier)


class CleanRequest(BaseModel):
    previewId: str
    method: str = AUTO
    radius: float = Field(default=3, ge=1, le=12)
    dilation: int = Field(default=0, ge=0, le=24)
    contextPadding: int = Field(default=64, ge=16, le=128)


def apply_clean(payload: CleanRequest, check_cancel=None):
    """Commit a validated mask under store.lock; shared by explicit and queued cleaning."""
    if payload.method not in {AUTO, TELEA, WHITE, NS}: raise HTTPException(400, "Metode cleaning tidak valid.")
    doc = store.require(); preview = store.preview
    if doc.composition.get('artwork_locked'): raise HTTPException(409, 'Unlock the working artwork to clean or heal it.')
    if preview is None or preview["id"] != payload.previewId or preview["revision"] != doc.revision:
        raise HTTPException(409, "Pratinjau sudah tidak berlaku. Siapkan ulang mask.")
    bubbles = [bubble_by_id(identifier) for identifier in preview['bubbleIds']]
    healing = preview.get('healing', False)
    text_only = bool(preview.get('textRegionId'))
    mask = preview["mask"].copy(); before = doc.working.copy()
    if payload.dilation > 0 and np.any(mask):
        k = payload.dilation * 2 + 1
        mask = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
        if preview.get('safe') is not None:
            mask &= preview['safe']
    roi_used = None
    try:
        if healing and not bubbles and not preview['proposals'] and np.any(mask):
            rx0, ry0, rx1, ry1 = _roi_bounds(mask, payload.contextPadding)
            roi_used = [rx0, ry0, rx1 - rx0, ry1 - ry0]
            safe_roi = preview['safe'][ry0:ry1, rx0:rx1] if preview.get('safe') is not None else None
            res_roi, checks = execute(before[ry0:ry1, rx0:rx1], mask[ry0:ry1, rx0:rx1],
                                      payload.method, payload.radius, safe_roi, [], restore_text)
            composited = before.copy()
            composited[ry0:ry1, rx0:rx1] = res_roi.image
            result = SimpleNamespace(
                image=composited, method=res_roi.method, masked_pixels=res_roi.masked_pixels,
                changed_pixels=res_roi.changed_pixels, outside_changed_pixels=res_roi.outside_changed_pixels,
            )
        else:
            result, checks = execute(before, mask, payload.method, payload.radius,
                                     preview['safe'] if bubbles or healing or text_only else None,
                                     preview['proposals'], restore_text)
    except ValueError as error: raise HTTPException(422, str(error)) from error
    if result.changed_pixels == 0: raise HTTPException(422, "Tidak ada piksel berubah.")
    if check_cancel is not None: check_cancel()
    if healing:
        store.capture(('working', 'mask', 'healed_mask', 'bubbles') if bubbles else ('working', 'mask', 'healed_mask'))
    elif text_only:
        store.capture(('working', 'mask', 'text_clean_mask', 'bubbles') if bubbles else ('working', 'mask', 'text_clean_mask'))
    else:
        store.capture()
    doc.working = result.image
    doc.mask[mask > 0] = 0
    if healing:
        if doc.healed_mask is None or doc.healed_mask.shape != mask.shape:
            doc.healed_mask = np.zeros_like(mask)
        doc.healed_mask[mask > 0] = 255
    if text_only:
        if doc.text_clean_mask is None or doc.text_clean_mask.shape != mask.shape:
            doc.text_clean_mask = np.zeros_like(mask)
        doc.text_clean_mask[mask > 0] = 255
    for bubble in bubbles:
        x, y, w, h = bubble.rect
        bubble.last_applied_mask = mask[y:y+h, x:x+w].copy()
        bubble.last_before = before[y:y+h, x:x+w].copy()
        check = checks.get(bubble.id, {"status": "Needs Result Review", "warnings": ["Periksa hasil secara visual."]})
        bubble.cleaning_status = check["status"]
        bubble.cleaning_message = " ".join(check.get("warnings", []))
        bubble.provenance = dict(bubble.provenance, result_assessment=check, mask_approved=False,
                                 last_mask_edit=dict(preview['analysis']) if preview['analysis'].get('manually_edited') else None)
    doc.revision += 1; doc.dirty = True; store.preview = None
    return {"state": public_state(), "result": {"method": result.method, "maskedPixels": result.masked_pixels,
            "changedPixels": result.changed_pixels, "outsideChangedPixels": result.outside_changed_pixels,
            "checks": checks, "roi": roi_used}}


@app.post("/v1/clean/confirm")
def clean(payload: CleanRequest, request: Request):
    require_auth(request.headers.get("authorization"))
    with store.lock:
        check_idle(editing=True)
        return apply_clean(payload)


class DirectHealingRequest(ActivePageRequest):
    mode: Literal['paint', 'restore', 'touchup']
    radius: int = Field(default=12, ge=1, le=120)
    points: list[tuple[int, int]] = Field(min_length=1, max_length=2000)
    color: tuple[int, int, int] = (255, 255, 255)
    protectBorder: bool = True
    autoSample: bool = True


def _bubble_safe_touchup_mask(doc, stroke: np.ndarray, start_pt: tuple[int, int]) -> tuple[np.ndarray, np.ndarray | None]:
    """Clip touch-up stroke to bubble interior (bridging glyph notches) so black bubble walls stay intact."""
    height, width = stroke.shape[:2]
    sx, sy = int(start_pt[0]), int(start_pt[1])
    ys, xs = np.where(stroke > 0)
    if ys.size == 0:
        return stroke, None
    s_x0, s_y0, s_x1, s_y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    # Closing only fills inward glyph concavities (like 'T' or ',' touching the wall) without inflating convex bubble edges
    k_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21))
    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    safe_union = np.zeros((height, width), np.uint8)
    started_in_bubble = False
    for bubble in doc.bubbles:
        bx, by, bw, bh = bubble.rect
        if s_x1 <= bx or s_x0 >= bx + bw or s_y1 <= by or s_y0 >= by + bh:
            continue
        seg = getattr(bubble, 'segmentation', None)
        if seg is None or seg.shape != (bh, bw) or not np.any(seg):
            seg = getattr(bubble, 'interior', None)
        if seg is None or seg.shape != (bh, bw) or not np.any(seg):
            continue
        closed = cv2.morphologyEx(seg, cv2.MORPH_CLOSE, k_close)
        # Check a small neighborhood around start_pt so clicking directly on a glyph near the wall still activates border protection
        lx, ly = sx - bx, sy - by
        if -4 <= lx < bw + 4 and -4 <= ly < bh + 4:
            ny0, ny1 = max(0, ly - 4), min(bh, ly + 5)
            nx0, nx1 = max(0, lx - 4), min(bw, lx + 5)
            if ny0 < ny1 and nx0 < nx1 and np.any(closed[ny0:ny1, nx0:nx1] > 0):
                started_in_bubble = True
        inner = cv2.erode(closed, k3, borderType=cv2.BORDER_CONSTANT, borderValue=0)
        safe_union[by:by + bh, bx:bx + bw] |= inner
    if started_in_bubble:
        clipped = stroke & safe_union
        if np.any(clipped):
            return clipped, safe_union
    return stroke, None


@app.post("/v1/healing/direct")
def healing_direct(payload: DirectHealingRequest, request: Request):
    """Apply instant pure color paint, bubble-safe touch-up erase, or restore raw original pixels."""
    require_auth(request.headers.get("authorization"))
    with store.lock:
        check_idle(editing=True)
        doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, "Page changed before the brush stroke could be applied.")
        if doc.composition.get("artwork_locked"):
            raise HTTPException(409, "Unlock the working artwork to paint or restore pixels.")
        height, width = doc.source.shape[:2]
        stroke = _rasterize_stroke(height, width, payload.points, payload.radius)
        if not np.any(stroke):
            raise HTTPException(422, "Brush stroke did not affect any pixels.")
        store.capture(('working', 'healed_mask'))
        if payload.mode == 'restore':
            doc.working[stroke > 0] = doc.source[stroke > 0]
            if doc.healed_mask is not None and doc.healed_mask.shape == stroke.shape:
                doc.healed_mask[stroke > 0] = 0
            affected = int(np.count_nonzero(stroke))
        elif payload.mode == 'touchup':
            effective = stroke
            safe_wall_mask = None
            if payload.protectBorder:
                effective, safe_wall_mask = _bubble_safe_touchup_mask(doc, stroke, payload.points[0])
            rx0, ry0, rx1, ry1 = _roi_bounds(effective, max(14, payload.radius + 8))
            roi_mask = effective[ry0:ry1, rx0:rx1]
            roi_work = doc.working[ry0:ry1, rx0:rx1]
            fill_bgr = tuple(int(max(0, min(255, c))) for c in reversed(payload.color))
            if payload.autoSample:
                k11 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
                ring = (cv2.dilate(roi_mask, k11) > 0) & (roi_mask == 0)
                if safe_wall_mask is not None:
                    ring_safe = ring & (safe_wall_mask[ry0:ry1, rx0:rx1] > 0)
                    if np.count_nonzero(ring_safe) >= 12:
                        ring = ring_safe
                samples = roi_work[ring]
                if samples.size > 0:
                    lum = (0.114 * samples[:, 0] + 0.587 * samples[:, 1] + 0.299 * samples[:, 2]) if roi_work.ndim == 3 else samples.astype(np.float32)
                    med_lum = float(np.median(lum))
                    if med_lum < 90.0:
                        sel = samples[lum <= float(np.percentile(lum, 55))]
                    else:
                        sel = samples[lum >= float(np.percentile(lum, 45))]
                    if sel.size > 0:
                        if roi_work.ndim == 3:
                            fill_bgr = tuple(int(round(float(v))) for v in np.median(sel, axis=0))
                        else:
                            v = int(round(float(np.median(sel))))
                            fill_bgr = (v, v, v)
            alpha = cv2.GaussianBlur((roi_mask > 0).astype(np.float32), (3, 3), 0.65)
            core = cv2.erode(roi_mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))) > 0
            alpha[core] = 1.0
            if safe_wall_mask is not None:
                alpha[safe_wall_mask[ry0:ry1, rx0:rx1] == 0] = 0.0
            if roi_work.ndim == 3:
                fill_arr = np.array(fill_bgr, dtype=np.float32).reshape(1, 1, 3)
                blended = roi_work.astype(np.float32) * (1.0 - alpha[..., None]) + fill_arr * alpha[..., None]
                doc.working[ry0:ry1, rx0:rx1] = np.clip(np.rint(blended), 0, 255).astype(np.uint8)
            else:
                blended = roi_work.astype(np.float32) * (1.0 - alpha) + float(fill_bgr[0]) * alpha
                doc.working[ry0:ry1, rx0:rx1] = np.clip(np.rint(blended), 0, 255).astype(np.uint8)
            if doc.healed_mask is None or doc.healed_mask.shape != effective.shape:
                doc.healed_mask = np.zeros((height, width), np.uint8)
            doc.healed_mask[effective > 0] = 255
            affected = int(np.count_nonzero(effective))
        else:
            r, g, b = [max(0, min(255, int(c))) for c in payload.color]
            doc.working[stroke > 0] = (b, g, r)
            if doc.healed_mask is None or doc.healed_mask.shape != stroke.shape:
                doc.healed_mask = np.zeros((height, width), np.uint8)
            doc.healed_mask[stroke > 0] = 255
            affected = int(np.count_nonzero(stroke))
        doc.revision += 1
        doc.dirty = True
        store.preview = None
        return {"state": public_state(), "changedPixels": affected}


class HealingStrokeItem(BaseModel):
    points: list[tuple[int, int]] = Field(min_length=1, max_length=2000)
    radius: int = Field(default=20, ge=1, le=120)
    mode: Literal['add', 'erase'] = 'add'


class RoiHealRequest(ActivePageRequest):
    rect: tuple[StrictInt, StrictInt, StrictInt, StrictInt] | None = None
    points: list[tuple[int, int]] | None = Field(default=None, max_length=2000)
    strokes: list[HealingStrokeItem] | None = Field(default=None, max_length=200)
    radius: int = Field(default=12, ge=1, le=120)
    dilation: int = Field(default=2, ge=0, le=24)
    contextPadding: int = Field(default=64, ge=16, le=128)
    method: str = AUTO
    engine: Literal['auto', 'local', 'ai', 'opencv'] = 'auto'


@app.post("/v1/healing/warmup")
def healing_warmup(request: Request):
    require_auth(request.headers.get("authorization"))
    return {"ok": True, "warming": warmup_local_lama_async()}


@app.post("/v1/healing/roi")
def healing_roi(payload: RoiHealRequest, request: Request):
    """Smart bounding-box ROI crop healing on stroke release, multi-stroke batch, or rectangle draw."""
    require_auth(request.headers.get("authorization"))
    if payload.method not in {AUTO, TELEA, WHITE, NS}:
        raise HTTPException(400, "Metode cleaning tidak valid.")
    with store.lock:
        check_idle(editing=True)
        doc = store.require()
        if payload.pageId != doc.region_graph.page_id:
            raise HTTPException(409, "Page changed before healing could run.")
        if doc.composition.get("artwork_locked"):
            raise HTTPException(409, "Unlock the working artwork to heal it.")
        start_revision = doc.revision
        height, width = doc.source.shape[:2]
        erase_mask = None
        if payload.strokes:
            mask = np.zeros((height, width), np.uint8)
            erase_mask = np.zeros((height, width), np.uint8)
            for st in payload.strokes:
                stroke_mask = _rasterize_stroke(height, width, st.points, st.radius)
                if st.mode == 'erase':
                    mask[stroke_mask > 0] = 0
                    erase_mask |= stroke_mask
                else:
                    mask |= stroke_mask
                    erase_mask[stroke_mask > 0] = 0
        elif payload.points:
            mask = _rasterize_stroke(height, width, payload.points, payload.radius)
        elif payload.rect:
            x, y, rw, rh = payload.rect
            if min(x, y) < 0 or min(rw, rh) < 4 or x + rw > width or y + rh > height:
                raise HTTPException(422, "Keep healing rectangle inside page bounds.")
            mask = np.zeros((height, width), np.uint8)
            mask[y:y + rh, x:x + rw] = 255
        else:
            raise HTTPException(422, "Provide brush points or a repair rectangle.")
        if not np.any(mask):
            raise HTTPException(422, "Empty healing mask.")
        snap_pad = max(12, payload.dilation + 8)
        sx0, sy0, sx1, sy1 = _roi_bounds(mask, snap_pad)
        local_mask = mask[sy0:sy1, sx0:sx1]
        if payload.dilation > 0:
            k = payload.dilation * 2 + 1
            local_mask = cv2.dilate(local_mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
        if (payload.strokes or payload.points) and np.any(local_mask):
            work_roi = doc.working[sy0:sy1, sx0:sx1]
            work_gray = cv2.cvtColor(work_roi, cv2.COLOR_BGR2GRAY) if work_roi.ndim == 3 else work_roi
            outer_ring = (cv2.dilate(local_mask, np.ones((9, 9), np.uint8)) > 0) & (local_mask == 0)
            if np.any((work_gray < 100) & (local_mask > 0)) and np.any(outer_ring) and float(np.median(work_gray[outer_ring])) >= 180.0:
                snapped = outer_ring & (work_gray < 100)
                if np.any(snapped):
                    local_mask = cv2.bitwise_or(local_mask, cv2.dilate(snapped.astype(np.uint8) * 255, np.ones((3, 3), np.uint8)))
        if erase_mask is not None:
            local_mask[erase_mask[sy0:sy1, sx0:sx1] > 0] = 0
        mask[sy0:sy1, sx0:sx1] = local_mask
        if not np.any(mask):
            raise HTTPException(422, "Empty healing mask.")
        if payload.engine in ('auto', 'local', 'ai') and payload.method != TELEA:
            rx0, ry0, rx1, ry1 = _healing_context_bounds(mask, payload.contextPadding, target_window=512)
        else:
            rx0, ry0, rx1, ry1 = _roi_bounds(mask, payload.contextPadding)
        roi_img = doc.working[ry0:ry1, rx0:rx1].copy()
        roi_mask = mask[ry0:ry1, rx0:rx1].copy()
        engine = payload.engine
        method = payload.method

    try:
        res = restore_manga_roi(roi_img, roi_mask, engine=engine, method=method, radius=2.5)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if res.changed_pixels == 0:
        raise HTTPException(422, "Tidak ada piksel berubah.")

    with store.lock:
        check_idle(editing=True)
        if store.document is not doc or doc.revision != start_revision or doc.region_graph.page_id != payload.pageId:
            raise HTTPException(409, "Page changed while healing was running.")
        store.capture(('working', 'healed_mask'))
        doc.working[ry0:ry1, rx0:rx1] = res.image
        if doc.healed_mask is None:
            doc.healed_mask = np.zeros((height, width), np.uint8)
        doc.healed_mask[ry0:ry1, rx0:rx1][roi_mask > 0] = 255
        doc.revision += 1
        doc.dirty = True
        store.preview = None
        return {
            "state": public_state(),
            "result": {
                "method": res.method,
                "reason": res.decision_reason,
                "changedPixels": res.changed_pixels,
                "roi": [rx0, ry0, rx1 - rx0, ry1 - ry0],
            },
        }


@app.post("/v1/undo")
def undo(request: Request):
    require_auth(request.headers.get("authorization"))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if not store.undo: raise HTTPException(409, "Tidak ada perubahan untuk di-undo.")
        frame = store.undo.pop()
        store.redo.append(store.frame(frame.keys()))
        store.restore(frame)
        return dict(public_state(), imagesChanged='working' in frame or 'composition' in frame or 'source' in frame, sourceChanged='source' in frame)


@app.post("/v1/redo")
def redo(request: Request):
    require_auth(request.headers.get("authorization"))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if not store.redo: raise HTTPException(409, "Tidak ada perubahan untuk di-redo.")
        frame = store.redo.pop()
        store.undo.append(store.frame(frame.keys()))
        store.restore(frame)
        return dict(public_state(), imagesChanged='working' in frame or 'composition' in frame or 'source' in frame, sourceChanged='source' in frame)


def validated_dialogue(values, doc, existing=None):
    allowed = set(Dialogue.__dataclass_fields__) - {'id', 'locked'}
    if set(values) - allowed:
        raise ValueError('Unknown typography properties.')
    text = replace(existing, **values) if existing else Dialogue(**values)
    text.validate()
    if min(text.x, text.y) < 0 or text.x + text.width > doc.source.shape[1] or text.y + text.height > doc.source.shape[0]:
        raise ValueError('Dialogue must be inside the native page.')
    if text.minimum_size > text.size:
        raise ValueError('Minimum font size cannot exceed preferred size.')
    if text.bubble_id is not None and not any(b.id == text.bubble_id for b in doc.bubbles):
        raise ValueError('Dialogue references a missing bubble.')
    if text.source_region_id is not None and doc.region_graph.region(text.source_region_id) is None:
        raise ValueError('Dialogue references a missing source TextRegion.')
    return text


@app.get('/v1/typography/fonts')
def typography_fonts(request: Request):
    require_auth(request.headers.get('authorization'))
    try: return available_fonts()
    except TypesettingUnavailable as error: raise HTTPException(503, str(error)) from error


@app.post('/v1/typography/preview')
def typography_preview(payload: dict, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        doc = store.require()
        if payload.get('pageId') != doc.region_graph.page_id:
            raise HTTPException(409, 'Page changed; discard the old typography preview.')
        try:
            values = payload.get('dialogue', {})
            if not isinstance(values, dict): raise ValueError('Dialogue preview must be an object.')
            # Public dialogue snapshots can include the lock. Raster preview never mutates it.
            text = validated_dialogue({key: value for key, value in values.items() if key != 'locked'}, doc)
            preset = manga_lettering(text.width, text.height, doc.source.shape, text.style) if payload.get('preset') == 'manga' else None
            if preset is not None:
                text = validated_dialogue(preset, doc, text)
            bubbles = list(doc.bubbles)
            overlay = doc.composition.get('text_mode') == 'overlay'
            cover = dialogue_cover_rect(doc, text)
        except (ValueError, TypeError) as error: raise HTTPException(422, str(error)) from error
    try:
        result = render_dialogue(text, bubbles, cover, overlay=True) if overlay else render_dialogue(text, bubbles)
        return {**result, 'presetPatch': preset} if preset is not None else result
    except (ValueError, TypesettingUnavailable) as error: raise HTTPException(422, str(error)) from error


@app.post('/v1/dialogues')
def add_dialogue(payload: dict, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if len(doc.dialogues) >= 200: raise HTTPException(422, 'At most 200 editable text layers are supported.')
        try: text = validated_dialogue(payload, doc)
        except (ValueError, TypeError) as error: raise HTTPException(422, str(error)) from error
        store.capture(('dialogues', 'active_text_id'))
        doc.dialogues.append(text); doc.active_text_id = text.id
        doc.revision += 1; doc.dirty = True
        return public_state()


@app.post('/v1/dialogues/{identifier}/delete')
def delete_dialogue(identifier: str, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        target = next((text for text in doc.dialogues if text.id == identifier), None)
        if target is None: raise HTTPException(404, 'Dialogue not found.')
        if target.locked: raise HTTPException(409, 'Unlock this dialogue layer before deleting it.')
        store.capture(('dialogues', 'active_text_id'))
        doc.dialogues = [text for text in doc.dialogues if text.id != identifier]
        if doc.active_text_id == identifier: doc.active_text_id = None
        doc.revision += 1; doc.dirty = True
        return public_state()

@app.post('/v1/text-regions/{identifier}/delete')
def delete_text_region(identifier: str, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True)
        doc = store.require()
        target = next((tr for tr in doc.region_graph.text_regions if tr.id == identifier), None)
        if target is None:
            raise HTTPException(404, 'Text region not found.')
        if any(d.source_region_id == identifier and d.locked for d in doc.dialogues):
            raise HTTPException(409, 'Unlock linked dialogue layers before deleting this text region.')
        store.capture(('region_graph', 'dialogues', 'working', 'text_clean_mask'))
        graph = deepcopy(doc.region_graph)
        graph.remove(identifier)
        doc.region_graph = graph
        doc.dialogues = [
            replace(d, source_region_id=None) if d.source_region_id == identifier else d
            for d in doc.dialogues
        ]

        # Restore original artwork with a small safety margin (eraser/dilation may extend slightly past rect)
        x, y, w, h = target.rect
        H, W = doc.working.shape[:2]
        pad = 4
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
        if x1 > x0 and y1 > y0:
            protect = np.zeros((y1 - y0, x1 - x0), dtype=bool)
            if doc.healed_mask is not None and doc.healed_mask.shape[:2] == (H, W):
                protect |= doc.healed_mask[y0:y1, x0:x1] > 0
            for surviving in graph.text_regions:
                sx, sy, sw, sh = surviving.rect
                ox0, oy0 = max(x0, sx), max(y0, sy)
                ox1, oy1 = min(x1, sx + sw), min(y1, sy + sh)
                if ox1 > ox0 and oy1 > oy0:
                    protect[oy0 - y0:oy1 - y0, ox0 - x0:ox1 - x0] = True
            for bubble in doc.bubbles:
                if bubble.provenance.get('excluded'):
                    continue
                if bubble.last_applied_mask is None and getattr(bubble, 'cleaning_status', '') != 'Cleaned':
                    continue
                bx, by, bw, bh = bubble.rect
                ox0, oy0 = max(x0, bx), max(y0, by)
                ox1, oy1 = min(x1, bx + bw), min(y1, by + bh)
                if ox1 > ox0 and oy1 > oy0:
                    protect[oy0 - y0:oy1 - y0, ox0 - x0:ox1 - x0] = True
            dst = doc.working[y0:y1, x0:x1]
            src_patch = doc.source[y0:y1, x0:x1]
            dst[~protect] = src_patch[~protect]
            if doc.text_clean_mask is not None and doc.text_clean_mask.shape[:2] == (H, W):
                doc.text_clean_mask[y0:y1, x0:x1][~protect] = 0
            store.preview = None

        doc.revision += 1
        doc.dirty = True
        return public_state()


@app.post('/v1/dialogues/{identifier}')
def edit_dialogue(identifier: str, payload: dict, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        original = next((text for text in doc.dialogues if text.id == identifier), None)
        if original is None: raise HTTPException(404, 'Dialogue not found.')
        if original.locked: raise HTTPException(409, 'Unlock this dialogue layer before editing it.')
        if not payload: raise HTTPException(422, 'Choose typography properties to edit.')
        try: text = validated_dialogue(payload, doc, original)
        except (ValueError, TypeError) as error: raise HTTPException(422, str(error)) from error
        if asdict(text) == asdict(original): return public_state()
        store.capture(('dialogues', 'active_text_id'))
        doc.dialogues[doc.dialogues.index(original)] = text; doc.active_text_id = text.id
        doc.revision += 1; doc.dirty = True
        return public_state()


class CompositionRequest(ActivePageRequest):
    settings: dict


@app.post('/v1/composition')
def edit_composition(payload: CompositionRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True)
        doc = store.require()
        if payload.pageId != doc.region_graph.page_id: raise HTTPException(409, 'The active page changed.')
        try: next_settings = page_composition({**doc.composition, **payload.settings})
        except ValueError as error: raise HTTPException(422, str(error)) from error
        pixels_changed = any(next_settings.get(key) != doc.composition.get(key) for key in ('artwork', 'brightness', 'contrast', 'text_mode'))
        adjustments_changed = any(next_settings.get(key) != doc.composition.get(key) for key in ('brightness', 'contrast'))
        if adjustments_changed and doc.composition.get('artwork_locked') and next_settings.get('artwork_locked'):
            raise HTTPException(409, 'Unlock the working artwork before adjusting it.')
        if next_settings != doc.composition:
            store.capture(('composition',))
            doc.composition = next_settings
            doc.revision += 1; doc.dirty = True; store.preview = None
        return dict(public_state(), imagesChanged=pixels_changed)


class LayerRequest(ActivePageRequest):
    locked: StrictBool | None = None
    visible: StrictBool | None = None
    move: Literal['up', 'down'] | None = None


@app.post('/v1/layers/{identifier}')
def edit_layer(identifier: str, payload: LayerRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True)
        doc = store.require()
        if payload.pageId != doc.region_graph.page_id: raise HTTPException(409, 'The active page changed.')
        index = next((index for index, text in enumerate(doc.dialogues) if text.id == identifier), None)
        if index is None: raise HTTPException(404, 'Dialogue not found.')
        current = doc.dialogues[index]
        changes = payload.model_dump(exclude_none=True, include={'locked', 'visible'})
        updated = replace(current, **changes)
        destination = index
        if payload.move:
            if updated.locked: raise HTTPException(409, 'Unlock this dialogue layer before moving it.')
            destination = min(len(doc.dialogues)-1, max(0, index + (1 if payload.move == 'up' else -1)))
        if updated != current or destination != index:
            store.capture(('dialogues',))
            doc.dialogues.pop(index)
            doc.dialogues.insert(destination, updated)
            doc.revision += 1; doc.dirty = True; store.preview = None
        return public_state()


class TextRequest(BaseModel):
    rect: tuple[int, int, int, int]
    text: str = Field(max_length=20000)
    bubbleId: str | None = None


@app.post("/v1/text-regions")
def add_text(payload: TextRequest, request: Request):
    require_auth(request.headers.get("authorization"))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        try:
            graph = deepcopy(doc.region_graph)
            region = TextRegion(rect=payload.rect, source_text=payload.text, bubble_id=payload.bubbleId)
            graph.add(region)
            graph.validate(doc.source.shape, doc.bubbles)
            store.capture(('region_graph', 'active_text_id'))
            doc.region_graph = graph
            doc.revision += 1; doc.dirty = True
            return public_state()
        except ValueError as error:
            raise HTTPException(422, str(error)) from error


class TextCorrection(BaseModel):
    text: str | None = Field(default=None, max_length=20000)
    rect: tuple[StrictInt, StrictInt, StrictInt, StrictInt] | None = None
    direction: Literal['unspecified', 'ltr', 'rtl', 'vertical'] | None = None


@app.post('/v1/text-regions/{identifier}')
def correct_text(identifier: str, payload: TextCorrection, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require()
        if doc.region_graph.region(identifier) is None: raise HTTPException(404, 'TextRegion tidak ditemukan.')
        if payload.text is None and payload.rect is None and payload.direction is None:
            raise HTTPException(422, 'Pilih transkripsi, batas crop, atau arah baca untuk diedit.')
        graph = deepcopy(doc.region_graph)
        try:
            if payload.text is not None:
                update_source_region(graph, identifier, 'source_text', payload.text)
                graph.region(identifier).provenance['source_manually_corrected']=True
            if payload.rect is not None:
                update_source_region(graph, identifier, 'rect', payload.rect)
                target_region = graph.region(identifier)
                if target_region is not None:
                    prov = {k: v for k, v in (target_region.provenance or {}).items() if k != 'contour'}
                    linked_b = bubble_by_id(target_region.bubble_id) if target_region.bubble_id else None
                    shape, cr = compute_region_corner_radius(doc.source, payload.rect, linked_b)
                    prov['shape'] = shape
                    prov['corner_radius'] = int(cr)
                    target_region.provenance = prov
            if payload.direction is not None: update_source_region(graph, identifier, 'direction', payload.direction)
            graph.validate(doc.source.shape, doc.bubbles)
        except ValueError as error: raise HTTPException(422, str(error)) from error
        store.capture(('region_graph', 'active_text_id')); doc.region_graph = graph
        doc.revision += 1; doc.dirty = True
        return public_state()


class ReadingOrderRequest(BaseModel):
    ids: list[str] = Field(max_length=200)


@app.post('/v1/reading-order')
def reorder_text(payload: ReadingOrderRequest, request: Request):
    require_auth(request.headers.get('authorization'))
    with store.lock:
        check_idle(editing=True); doc = store.require(); graph = deepcopy(doc.region_graph)
        graph.reading_order = list(payload.ids)
        try: graph.validate(doc.source.shape, doc.bubbles)
        except ValueError as error: raise HTTPException(422, str(error)) from error
        store.capture(('region_graph', 'active_text_id')); doc.region_graph = graph
        doc.revision += 1; doc.dirty = True
        return public_state()


class OCRRequest(BaseModel):
    device: str = "cpu"
    language: Literal['auto', 'ja', 'en'] = 'auto'


def run_ocr(job_id: str, revision: int, identifier: str, rect: tuple[int, int, int, int],
            crop: np.ndarray, previous_text: str, device: str, language: str = 'auto') -> None:
    with store.lock:
        if store.job and store.job["id"] == job_id: store.job.update(status="running", progress=0.1)
    try:
        close_detector()
        config = ocr_config()
        config["device"] = device
        config['provider'] = {'auto':'auto','en':'windows_ocr','ja':'manga_ocr'}[language]
        def ocr_progress(stage):
            with store.lock:
                if store.job and store.job['id'] == job_id: store.job['message'] = stage
        result = recognize(crop, config, store.cancel, on_progress=ocr_progress)
        with store.lock:
            if not store.job or store.job["id"] != job_id: return
            if store.cancel.is_set() or store.document is None or store.document.revision != revision:
                store.job.update(status="cancelled", progress=1)
                return
            doc = store.require()
            graph = deepcopy(doc.region_graph)
            region = graph.region(identifier)
            if region is None or tuple(region.rect) != rect:
                store.job.update(status="cancelled", progress=1)
                return
            data = dict(result)
            raw = data.pop("text")
            proposal = dict(data, status="Needs Review", raw_text=raw, edited_text=raw,
                            region_rect=list(rect), source_text_at_request_sha256=source_text_digest(previous_text),
                            source_crop_sha256=sha256(crop.tobytes()).hexdigest(),
                            recognized_at=datetime.now(timezone.utc).isoformat(), requested_direction=region.direction)
            region.provenance = dict(region.provenance, ocr=proposal)
            graph.validate(doc.source.shape, doc.bubbles)
            store.capture(('region_graph', 'active_text_id'))
            doc.region_graph = graph
            doc.revision += 1; doc.dirty = True
            store.job.update(status="done", progress=1, result={"regionId": identifier})
    except OCRCancelled:
        with store.lock:
            if store.job and store.job["id"] == job_id: store.job.update(status="cancelled", progress=1)
    except Exception as error:
        with store.lock:
            if store.job and store.job["id"] == job_id:
                store.job.update(status="failed", progress=1, error=str(error).splitlines()[0][:500])


@app.post("/v1/text-regions/{identifier}/ocr")
def start_ocr(identifier: str, payload: OCRRequest, request: Request):
    require_auth(request.headers.get("authorization"))
    if payload.device not in {"cpu", "cuda"}: raise HTTPException(400, "Device OCR tidak valid.")
    if payload.language == 'en' and payload.device != 'cpu': raise HTTPException(400, 'English Windows OCR uses CPU.')
    with store.lock:
        check_idle(); doc = store.require()
        region = doc.region_graph.region(identifier)
        if region is None: raise HTTPException(404, "TextRegion tidak ditemukan.")
        try: crop = crop_region(doc.source, tuple(region.rect))
        except ValueError as error: raise HTTPException(422, str(error)) from error
        job_id = uuid4().hex
        store.cancel = threading.Event()
        store.job = {"id": job_id, "type": "ocr", "status": "queued", "progress": 0, "cancelRequested": False}
        threading.Thread(target=run_ocr, args=(job_id, doc.revision, identifier, tuple(region.rect), crop,
                                              region.source_text, payload.device, payload.language), daemon=True).start()
        return store.job


@app.post('/v1/bubbles/{identifier}/ocr')
def start_bubble_ocr(identifier: str, payload: OCRRequest, request: Request):
    """Reuse detected native text regions; keep original pixels and review decisions intact."""
    require_auth(request.headers.get('authorization'))
    if payload.device not in {'cpu','cuda'} or (payload.language=='en' and payload.device!='cpu'):
        raise HTTPException(400,'Device OCR tidak valid.')
    with store.lock:
        check_idle();doc=store.require();bubble=next((b for b in doc.bubbles if b.id==identifier),None)
        if bubble is None:raise HTTPException(404,'Bubble tidak ditemukan.')
        linked=[r for r in doc.region_graph.text_regions if r.bubble_id==identifier]
        if len(linked)>1:raise HTTPException(409,'Pilih TextRegion yang ingin dikenali; bubble ini memiliki beberapa region.')
        if linked:region=linked[0]
        else:
            x,y,w,h=bubble.rect
            regions=[r for r in bubble.text_regions if r[2]>0 and r[3]>0 and r[0]>=x and r[1]>=y and r[0]+r[2]<=x+w and r[1]+r[3]<=y+h]
            if regions:
                left=min(r[0] for r in regions);top=min(r[1] for r in regions)
                right=max(r[0]+r[2] for r in regions);bottom=max(r[1]+r[3] for r in regions)
                margin=max(4,round(min(w,h)*.08))
                left=max(x,left-margin);top=max(y,top-margin);right=min(x+w,right+margin);bottom=min(y+h,bottom+margin)
                rect=(left,top,right-left,bottom-top)
            else:rect=tuple(bubble.rect)
            region=TextRegion(rect=rect,source_text='',bubble_id=identifier,
                provenance=dict(origin='automatic_bubble_text_region',crop_method='detected_text_union' if regions else 'bubble_roi_fallback',requires_review=True))
            graph=deepcopy(doc.region_graph);graph.add(region)
            try:graph.validate(doc.source.shape,doc.bubbles);crop_region(doc.source,rect)
            except ValueError as error:raise HTTPException(422,str(error)) from error
            store.capture(('region_graph','active_text_id'));doc.region_graph=graph;doc.revision+=1;doc.dirty=True
        job=start_ocr(region.id,payload,request)
        return dict(job,regionId=region.id)


class OCRDecision(BaseModel):
    decision: str
    editedText: str = Field(default="", max_length=4000)
    replaceExisting: bool = False


@app.post("/v1/text-regions/{identifier}/ocr-review")
def review_ocr(identifier: str, payload: OCRDecision, request: Request):
    require_auth(request.headers.get("authorization"))
    if payload.decision not in {"Accepted", "Rejected"}: raise HTTPException(400, "Keputusan OCR tidak valid.")
    with store.lock:
        check_idle(); doc = store.require(); region = doc.region_graph.region(identifier)
        if region is None: raise HTTPException(404, "TextRegion tidak ditemukan.")
        proposal = region.provenance.get("ocr")
        if not proposal or proposal["status"] != "Needs Review" or tuple(proposal["region_rect"]) != tuple(region.rect):
            raise HTTPException(409, "Proposal OCR sudah tidak berlaku.")
        if payload.decision == "Accepted" and not payload.editedText.strip():
            raise HTTPException(422, "Teks OCR kosong; koreksi atau tolak proposal.")
        if payload.decision == 'Accepted' and region.source_text and region.source_text != payload.editedText and not payload.replaceExisting:
            raise HTTPException(409, 'Konfirmasi penggantian transkripsi yang sudah tersimpan.')
        store.capture(('region_graph', 'active_text_id'))
        proposal = dict(proposal, status=payload.decision, edited_text=payload.editedText)
        region.provenance = dict(region.provenance, ocr=proposal)
        if payload.decision == "Accepted":
            region.source_text = payload.editedText
            region.language = 'en' if proposal.get('language') == 'en' else 'ja'
            region.provenance["source_origin"] = "ocr_accepted"
        doc.region_graph.validate(doc.source.shape, doc.bubbles)
        doc.revision += 1; doc.dirty = True
        return public_state()


def require_export_ready(doc):
    issues = dialogue_export_issues(doc)
    if issues:
        raise HTTPException(422, dict(code='typesetting_preflight',
            message='Ekspor diblokir: perbaiki Dialogue berikut. Save Project tetap tersedia.',
            pageName=doc.source_name, pageId=doc.region_graph.page_id, pageNumber=1,
            revision=doc.revision, issues=issues))


@app.post("/v1/save/{kind}")
def persist(kind: str, request: Request):
    """Create a verified output copy within this application's own workspace."""
    require_auth(request.headers.get("authorization"))
    if kind not in {"project", "png", "jpeg"}:
        raise HTTPException(404, "Format penyimpanan tidak didukung.")
    with store.lock:
        check_idle(); doc = store.require()
        if kind == 'project' and getattr(store,'chapter',None) and len(store.chapter.pages)>1:
            return save_chapter(__import__("types").SimpleNamespace(**globals()))
        if kind != 'project': require_export_ready(doc)
        linked_yui = getattr(doc, "yui_path", None) if kind == "project" else None
        if linked_yui is not None and Path(linked_yui).parent.is_dir():
            path = Path(linked_yui)
        else:
            folder = ROOT / "outputs" / ("projects" if kind == "project" else "exports")
            folder.mkdir(parents=True, exist_ok=True)
            if not folder.resolve().is_relative_to(ROOT.resolve()):
                raise HTTPException(500, "Direktori output berada di luar workspace Tauri.")
            stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(doc.source_name).stem).strip("-")[:70] or "page"
            extension = {"project": ".yui", "png": ".png", "jpeg": ".jpg"}[kind]
            path = folder / f"{stem}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid4().hex[:8]}{extension}"
        try:
            if kind == "project":
                save_project(path, deepcopy(doc.snapshot()))
                loaded = load_project(path)
                working = loaded["clean"] if loaded["clean"] is not None else loaded["source"]
                if not (np.array_equal(loaded["source"], doc.source) and np.array_equal(working, doc.working)
                        and np.array_equal(loaded["mask"], doc.mask)
                        and loaded["region_graph"].to_dict() == doc.region_graph.to_dict()
                        and [asdict(text) for text in loaded['dialogues']] == [asdict(text) for text in doc.dialogues]
                        and loaded['composition'] == doc.composition
                        and [b.id for b in loaded["bubbles"]] == [b.id for b in doc.bubbles]
                        and [b.review_decision for b in loaded["bubbles"]] == [b.review_decision for b in doc.bubbles]):
                    raise ValueError("Verifikasi round-trip project gagal.")
            else:
                rendered = composite_page(doc)
                digest, byte_count = write_verified_image(path, rendered)
            if kind == 'project':
                with path.open("rb+") as persisted:
                    os.fsync(persisted.fileno())
                digest = sha256(path.read_bytes()).hexdigest()
                byte_count = path.stat().st_size
        except (OSError, ValueError, KeyError, TypesettingUnavailable) as error:
            raise HTTPException(500, f"Berkas belum terverifikasi tersimpan: {error}") from error
        if kind == "project":
            doc.saved_path = str(path)
            doc.project_name = path.name
            doc.dirty = False
        return {"path": str(path), "sha256": digest, "bytes": byte_count,
                "revision": doc.revision, "verified": True, "state": public_state()}


@app.get("/v1/export/default-dir")
def export_default_dir(request: Request):
    require_auth(request.headers.get("authorization"))
    default_dir = (ROOT / "outputs" / "exports").resolve()
    return {"directory": str(default_dir)}


@app.post("/v1/export/studio")
def export_studio(payload: StudioExportRequest, request: Request):
    require_auth(request.headers.get("authorization"))
    with store.lock:
        check_idle()
        try:
            return execute_studio_export(store, ROOT, payload)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except (OSError, TypesettingUnavailable) as error:
            raise HTTPException(422, f"Export failed: {error}") from error


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535: parser.error("Invalid port")
    import uvicorn
    global server
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port, access_log=False))
    def _delayed_warm() -> None:
        from time import sleep
        if not detector_startup_cancel.is_set():
            threading.Thread(target=warm_detector, args=(detector_startup_cancel,), daemon=True).start()
        sleep(0.3)
        if not detector_startup_cancel.is_set():
            warmup_ogkalu_async()
        sleep(0.5)
        if not detector_startup_cancel.is_set():
            from YuchiClean.core.manga_inpaint import warmup_local_lama_async
            warmup_local_lama_async()

    threading.Thread(target=_delayed_warm, daemon=True).start()
    if os.name == "nt" and os.environ.get("YUCHI_PARENT_PID", "").isdigit():
        def _stop_owned_runtime() -> None:
            detector_startup_cancel.set(); store.cancel.set()
            if server is not None: server.should_exit = True
            close_typesetter(wait=False); close_ocr(wait=False); close_detector(wait=False)
        def _watch_parent(pid: int, expected_ctime: int | None) -> None:
            import ctypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            h = k32.OpenProcess(0x00101000, False, pid)
            if not h:
                if expected_ctime is not None: _stop_owned_runtime()
                return
            try:
                ctime, etime, ktime, utime = ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64()
                if not k32.GetProcessTimes(h, ctypes.byref(ctime), ctypes.byref(etime), ctypes.byref(ktime), ctypes.byref(utime)):
                    return
                if expected_ctime is not None and ctime.value != expected_ctime:
                    _stop_owned_runtime()
                    return
                self_ctime = ctypes.c_uint64()
                if k32.GetProcessTimes(k32.GetCurrentProcess(), ctypes.byref(self_ctime), ctypes.byref(etime), ctypes.byref(ktime), ctypes.byref(utime)) and ctime.value > self_ctime.value:
                    _stop_owned_runtime()
                    return
                while not detector_startup_cancel.is_set():
                    if k32.WaitForSingleObject(h, 500) != 0x00000102:
                        _stop_owned_runtime()
                        return
            finally: k32.CloseHandle(h)
        raw_ctime = os.environ.get("YUCHI_PARENT_CREATION_FILETIME", "")
        exp_ctime = int(raw_ctime) if raw_ctime.isdigit() else None
        threading.Thread(target=_watch_parent, args=(int(os.environ["YUCHI_PARENT_PID"]), exp_ctime), daemon=True).start()
    try: server.run()
    finally:
        detector_startup_cancel.set()
        store.cancel.set()
        close_ocr()
        close_typesetter()
        close_detector()


from backend.chapter_routes import register as register_chapter_routes
register_chapter_routes(globals())
from backend.workflow import register as register_workflow
register_workflow(globals())
from backend.translation import register as register_translation
register_translation(globals())
from backend.manual_bridge import register as register_manual_bridge
register_manual_bridge(globals())


@app.get("/v1/export/{kind}")
def export(kind: str, request: Request):
    require_auth(request.headers.get("authorization"))
    with store.lock:
        check_idle(); doc = store.require()
        folder = CACHE / "exports"; folder.mkdir(exist_ok=True)
        if kind == "project":
            name = Path(doc.source_name).stem + ".yui"
            path = folder / f"{uuid4().hex}.yui"
            try: save_project(path, deepcopy(doc.snapshot()))
            except ValueError as error: raise HTTPException(422, str(error)) from error
            # Browser downloads cannot prove the user actually saved the file.
            media = "application/octet-stream"
        elif kind in {"png", "jpeg"}:
            require_export_ready(doc)
            extension = ".png" if kind == "png" else ".jpg"
            name = Path(doc.source_name).stem + "-clean" + extension
            path = folder / f"{uuid4().hex}{extension}"
            try: write_verified_image(path, composite_page(doc))
            except (OSError, ValueError, TypesettingUnavailable) as error: raise HTTPException(422, str(error)) from error
            media = "image/png" if kind == "png" else "image/jpeg"
        else: raise HTTPException(404, "Format ekspor tidak didukung.")
        return FileResponse(path, media_type=media, filename=name, background=BackgroundTask(path.unlink, missing_ok=True))


if __name__ == "__main__":
    main()
