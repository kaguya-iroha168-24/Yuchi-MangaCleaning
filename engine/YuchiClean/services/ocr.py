"""Modular local OCR boundary. Never imports Torch or downloads a model in the GUI."""
from pathlib import Path
from hashlib import sha256
import json,os,re,subprocess,tempfile,time,unicodedata
import atexit
from contextlib import contextmanager
from threading import RLock,Thread,Timer
from typing import Protocol
from uuid import uuid4

import cv2
import numpy as np

from YuchiClean.services.ppocr_v4_en import close_ppocr_v4_en, recognize_ppocr_v4_en

ROOT=Path(__file__).resolve().parents[3]
RUNTIME_IDLE_SECONDS=300
_runtime_lock=RLock()
_runtimes={}


class OCRCancelled(RuntimeError):
    pass


class OCRUnavailable(RuntimeError):
    pass


class OCRProvider(Protocol):
    def recognize(self,crop,config,cancel): ...


def _resolve_portable_path(raw: str, env_var: str, relative_fallbacks: tuple[Path, ...] = ()) -> str:
    env_val = os.environ.get(env_var, '').strip()
    if env_val:
        p = Path(env_val)
        return str(p if p.is_absolute() else (ROOT / p))
    if raw:
        p = Path(raw)
        candidate = p if p.is_absolute() else (ROOT / p)
        if candidate.exists():
            return str(candidate)
    for fb in relative_fallbacks:
        if fb.exists():
            return str(fb)
    return raw


def ocr_config():
    cfg_path = ROOT / 'resources/configs/ocr.json'
    if not cfg_path.is_file():
        cfg_path = ROOT / 'configs/ocr.json'
    cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
    cfg['python'] = _resolve_portable_path(
        cfg.get('python', ''),
        'YUCHI_OCR_PYTHON',
        (ROOT.parent / 'python/python.exe', ROOT / '.venv-ocr/Scripts/python.exe', ROOT / '.venv-standalone/Scripts/python.exe'),
    )
    cfg['model_directory'] = _resolve_portable_path(
        cfg.get('model_directory', ''),
        'YUCHI_OCR_MODEL_DIR',
        (ROOT / 'resources/models/manga-ocr-base', ROOT / 'resources/models/MangaOCR/manga-ocr-base', ROOT / 'models/manga-ocr-base'),
    )
    cfg['ppocr_model_directory'] = _resolve_portable_path(
        cfg.get('ppocr_model_directory', ''),
        'YUCHI_PPOCR_MODEL_DIR',
        (ROOT / 'resources/models/ppocr_v4_en', ROOT / 'models/ppocr_v4_en'),
    )
    return cfg


def is_dark_bubble(gray: np.ndarray) -> bool:
    """Detect dark bubbles (light text on dark background) before border cleaning & padding."""
    if gray.size == 0:
        return False
    h, w = gray.shape[:2]
    ring = max(1, min(3, min(h, w) // 8))
    border_pixels = np.concatenate([
        gray[:ring, :].ravel(),
        gray[-ring:, :].ravel(),
        gray[:, :ring].ravel(),
        gray[:, -ring:].ravel(),
    ])
    border_median = float(np.median(border_pixels))
    overall_median = float(np.median(gray))
    p92 = float(np.percentile(gray, 92))
    p10 = float(np.percentile(gray, 10))
    dark_ratio = float(np.mean(gray < 110))
    has_light_ink = p92 >= 155.0 and (p92 - p10) >= 65.0
    if not has_light_ink:
        return False
    return (border_median < 100.0 and overall_median < 110.0) or dark_ratio >= 0.60


def clean_bubble_border_safe(bgr: np.ndarray) -> np.ndarray:
    """Whiten border-connected bubble frame arcs without clipping compact letters touching the box edge."""
    h, w = bgr.shape[:2]
    if h < 12 or w < 12:
        return bgr.copy()
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    dark = (gray < 155).astype(np.uint8)
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(dark, connectivity=8)
    if num_labels <= 1:
        return bgr.copy()

    remove_mask = np.zeros((h, w), dtype=np.uint8)
    max_dim = float(max(h, w))

    for label in range(1, num_labels):
        x = int(stats[label, cv2.CC_STAT_LEFT])
        y = int(stats[label, cv2.CC_STAT_TOP])
        cw = int(stats[label, cv2.CC_STAT_WIDTH])
        ch = int(stats[label, cv2.CC_STAT_HEIGHT])
        area = int(stats[label, cv2.CC_STAT_AREA])

        touches_border = (x == 0) or (y == 0) or (x + cw >= w) or (y + ch >= h)
        if not touches_border:
            continue

        # 1) Long perimeter frame spanning >= 62% of crop width or height
        spans_side = (cw >= 0.62 * w) or (ch >= 0.62 * h)
        # 2) Thin 1-3px sliced border sliver flush against the crop edge (never a real letter)
        thin_edge_sliver = (
            (cw <= 3 and ch >= 10 and (x == 0 or x + cw >= w))
            or (ch <= 3 and cw >= 10 and (y == 0 or y + ch >= h))
        )
        # 3) Curved bubble corner arc hugging the edge: large span but hollow bounding box
        fill_ratio = area / float(max(1, cw * ch))
        corner_arc = (
            max(cw, ch) >= 0.42 * max_dim
            and fill_ratio < 0.34
            and ((x == 0 and y == 0) or (x + cw >= w and y == 0) or (x == 0 and y + ch >= h) or (x + cw >= w and y + ch >= h))
        )

        if spans_side or thin_edge_sliver or corner_arc:
            remove_mask[labels == label] = 255

    if not np.any(remove_mask):
        return bgr.copy()

    # Softly include 1px anti-aliased fringe of removed frame pixels only
    out = bgr.copy()
    fringe = cv2.dilate(remove_mask, np.ones((3, 3), dtype=np.uint8), iterations=1)
    whiten = (remove_mask > 0) | ((fringe > 0) & (gray < 215) & (gray >= 155))
    out[whiten] = (255, 255, 255)
    return out


def preprocess_ocr_crop(
    crop: np.ndarray,
    *,
    pad: int = 14,
    min_short_side: int = 64,
    clean_border: bool = True,
) -> tuple[np.ndarray, dict]:
    """Auto-invert dark bubbles, safely clean border frames, upscale tiny crops, and add white padding."""
    work = crop.copy()
    if work.ndim == 2:
        work = cv2.cvtColor(work, cv2.COLOR_GRAY2BGR)
    elif work.shape[2] == 4:
        work = cv2.cvtColor(work, cv2.COLOR_BGRA2BGR)

    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
    inverted = is_dark_bubble(gray)
    if inverted:
        work = 255 - work

    if clean_border:
        work = clean_bubble_border_safe(work)

    h, w = work.shape[:2]
    scale = 1.0
    if min(h, w) < min_short_side or max(h, w) < 160:
        scale = min(2.0, 2000.0 / float(max(1, max(h, w))))
        if scale > 1.05:
            work = cv2.resize(
                work,
                (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                interpolation=cv2.INTER_CUBIC,
            )

    if pad > 0:
        work = cv2.copyMakeBorder(work, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(255, 255, 255))

    return work, {'inverted': inverted, 'scale': round(scale, 2), 'pad': pad}


def normalize_ocr_text(text: str) -> str:
    """Normalize line-break hyphenations and fullwidth ellipsis/punctuation for clean Latin/English OCR output."""
    if not text:
        return ''
    cleaned = text.replace('\r\n', '\n').replace('\r', '\n').strip()
    # Rejoin broken words across line breaks (e.g. "CIVILI-\nZATION" -> "CIVILIZATION")
    cleaned = re.sub(r'([A-Za-z]{2,})-\s*\n\s*([A-Za-z]{2,})', r'\1\2', cleaned)
    # Collapse remaining line breaks into spaces for dialogue flow
    lines = [line.strip() for line in cleaned.split('\n') if line.strip()]
    joined = ' '.join(lines)
    # Normalize fullwidth ellipsis dots when text has no Japanese/CJK characters
    has_cjk = bool(re.search(r'[\u3040-\u30ff\u3400-\u9fff]', joined))
    if not has_cjk:
        joined = joined.replace('．', '.').replace('…', '...').replace('’', "'").replace('‘', "'").replace('“', '"').replace('”', '"')
        joined = re.sub(r'\s+([.,!?;:])', r'\1', joined)
    joined = re.sub(r'\s{2,}', ' ', joined).strip()
    return joined


def crop_region(source,rect):
    if len(rect)!=4 or any(type(v)is not int for v in rect):
        raise ValueError('OCR requires native integer coordinates.')
    x,y,w,h=rect
    if min(x,y)<0 or min(w,h)<2 or x+w>source.shape[1]or y+h>source.shape[0]:
        raise ValueError('OCR region is empty, too small, or outside the native image.')
    return source[y:y+h,x:x+w].copy()


def source_text_digest(text):
    return sha256(text.encode('utf-8')).hexdigest()


def stop_process(process):
    if process.poll()is not None:return
    if os.name=='nt':
        # The Windows venv launcher owns a child interpreter. Stop only this
        # request's owned process tree, never other Python/editor processes.
        subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW,timeout=10)
    else:process.kill()
    process.wait(timeout=10)


class _Runtime:
    """Keep each OCR host alive only for a short burst of requests."""
    def __init__(self,command,key,env,log_path,serve_flag):
        self.key=key;self.log_path=log_path;self.timer=None
        self.log=log_path.open('w',encoding='utf-8')
        try:
            self.process=subprocess.Popen([*command,serve_flag],cwd=ROOT,env=env,stdin=subprocess.PIPE,
                stdout=self.log,stderr=subprocess.STDOUT,text=True,encoding='utf-8',
                creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt'else 0)
        except BaseException:self.log.close();raise
    def close(self,graceful=False):
        if self.timer:self.timer.cancel()
        try:
            if graceful and self.process.poll()is None:
                try:self.process.stdin.close();self.process.wait(timeout=1)
                except (OSError,ValueError,subprocess.TimeoutExpired):pass
            stop_process(self.process)
        finally:
            if self.process.stdin and not self.process.stdin.closed:self.process.stdin.close()
            self.log.close()


def close_ocr(wait=True):
    if not wait:
        Thread(target=close_ocr,daemon=True).start();return
    close_ppocr_v4_en()
    with _runtime_lock:
        for serve_flag in tuple(_runtimes):
            _runtimes.pop(serve_flag).close()


@contextmanager
def _request_process(command,request,config,env,log_path,serve_flag,script):
    with _runtime_lock:
        key=(tuple(command),config['device'],config.get('model_directory'),script.stat().st_mtime_ns)
        runtime=_runtimes.get(serve_flag)
        fresh=runtime is None or runtime.key!=key or runtime.process.poll()is not None
        if fresh:
            if runtime is not None:_runtimes.pop(serve_flag).close()
            runtime=_Runtime(command,key,env,log_path,serve_flag)
            _runtimes[serve_flag]=runtime
        if runtime.timer:runtime.timer.cancel();runtime.timer=None
        try:
            offset=0 if fresh else runtime.log_path.stat().st_size
            runtime.process.stdin.write(str(request)+'\n');runtime.process.stdin.flush()
            yield runtime.process,runtime.log_path,offset
        except BaseException:
            _runtimes.pop(serve_flag).close();raise
        else:
            def expire():
                with _runtime_lock:
                    if _runtimes.get(serve_flag) is runtime and runtime.timer is timer:
                        _runtimes.pop(serve_flag).close(graceful=True)
            timer=Timer(RUNTIME_IDLE_SECONDS,expire);runtime.timer=timer;timer.daemon=True;timer.start()


atexit.register(close_ocr)


class MangaOCRProvider:
    script=ROOT/'scripts/ocr_inference.py'
    serve_flag='--serve'

    def command(self,config):
        python=Path(config['python']);model=Path(config['model_directory'])
        if not python.is_file():raise OCRUnavailable('OCR environment is missing. Manual transcription is still available.')
        if not(model/'LOCAL_MANIFEST.json').is_file():raise OCRUnavailable('Local Manga OCR model is missing. No automatic download was attempted.')
        return [str(python),'-B',str(self.script)]

    def recognize(self,crop,config,cancel,on_progress=None):
        command=self.command(config)
        if config['device']not in('cpu','cuda'):raise ValueError('Choose CPU or CUDA for OCR.')
        cache=ROOT/'.cache/ocr';cache.mkdir(exist_ok=True,parents=True)
        env=os.environ.copy()
        for key,name in {'TEMP':'tmp','TMP':'tmp','HF_HOME':'huggingface','MPLCONFIGDIR':'mpl','TORCH_HOME':'torch',
            'XDG_CACHE_HOME':'cache','CUDA_CACHE_PATH':'cuda','TRITON_CACHE_DIR':'triton','TORCHINDUCTOR_CACHE_DIR':'inductor'}.items():
            folder=cache/name;folder.mkdir(exist_ok=True);env[key]=str(folder)
        env.update(PYTHONDONTWRITEBYTECODE='1',PYTHONPATH='',PYTHONHOME='',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',PYTHONIOENCODING='utf-8',TOKENIZERS_PARALLELISM='false')
        with tempfile.TemporaryDirectory(prefix='request-',dir=cache)as temp:
            folder=Path(temp);image=folder/'crop.png';result=folder/'result.json';request=folder/'request.json'
            ok,encoded=cv2.imencode('.png',crop)
            if not ok:raise ValueError('Could not encode the selected source region.')
            image.write_bytes(encoded.tobytes())
            request.write_text(json.dumps(dict(config,input=str(image),output=str(result))),encoding='utf-8')
            logs=cache/'logs';logs.mkdir(exist_ok=True)
            log_path=logs/(uuid4().hex+'.log')
            with _request_process(command,request,config,env,log_path,self.serve_flag,self.script)as(process,log_path,log_offset):
                end=time.monotonic()+config['timeout_seconds']
                last_stage=None;next_log=0
                while True:
                    if cancel.is_set():raise OCRCancelled('OCR cancelled. Existing source transcription is unchanged.')
                    if time.monotonic()>end:raise OCRUnavailable('OCR timed out during '+(last_stage or 'worker execution; last stage unavailable')+'. Source transcription is unchanged; retry or transcribe manually.')
                    if result.is_file():
                        try:
                            response=json.loads(result.read_text(encoding='utf-8'))
                            break
                        except PermissionError:
                            # Windows can briefly expose the renamed file before it can be opened.
                            pass
                    elif process.poll() is not None:
                        raise OCRUnavailable('OCR worker failed: '+log_path.read_text(encoding='utf-8',errors='replace')[-5000:])
                    if time.monotonic()>=next_log:
                        next_log=time.monotonic()+.3
                        with log_path.open(encoding='utf-8',errors='replace')as log:log.seek(log_offset);lines=log.read().splitlines()
                        stages=[line.removeprefix('OCR stage: ') for line in lines if line.startswith('OCR stage: ')]
                        if stages and stages[-1]!=last_stage:
                            last_stage=stages[-1]
                            if on_progress:on_progress(last_stage)
                    time.sleep(.03)
                if cancel.is_set():raise OCRCancelled('OCR cancelled. Existing source transcription is unchanged.')
                if not response.get('ok'):raise OCRUnavailable(response.get('error','OCR failed.')+'\n'+response.get('traceback',''))
                return dict(response['result'],log_path=str(log_path))


class PPOCRv4EnglishProvider:
    """In-process PP-OCRv4 English (det + rec) via ONNX Runtime."""

    def recognize(self, crop, config, cancel, on_progress=None):
        if cancel.is_set():
            raise OCRCancelled('OCR cancelled before PP-OCRv4 English recognition.')
        model_dir = Path(config.get('ppocr_model_directory') or (ROOT / 'resources/models/ppocr_v4_en'))
        if not (model_dir / 'ch_PP-OCRv4_det_infer.onnx').is_file() or not (model_dir / 'en_PP-OCRv4_rec_infer.onnx').is_file():
            raise OCRUnavailable('PP-OCRv4 English ONNX models are not installed.')
        if on_progress:
            on_progress('Recognizing English text offline (PP-OCRv4 ONNX)...')
        prepared, prep_meta = preprocess_ocr_crop(crop, pad=14, min_short_side=64, clean_border=True)
        if cancel.is_set():
            raise OCRCancelled('OCR cancelled during preprocessing.')
        raw_res = recognize_ppocr_v4_en(prepared, model_dir)
        normalized = normalize_ocr_text(raw_res.get('text', ''))
        return dict(
            raw_res,
            text=normalized,
            raw_text=raw_res.get('text', ''),
            source_crop_size=[crop.shape[1], crop.shape[0]],
            preprocess=prep_meta,
        )


class WindowsOCRProvider(MangaOCRProvider):
    script=ROOT/'scripts/windows_ocr.ps1'
    serve_flag='-Serve'

    def command(self,config):
        if os.name!='nt':raise OCRUnavailable('English Windows OCR is unavailable on this platform.')
        if config['device']!='cpu':raise ValueError('English Windows OCR uses CPU.')
        python=Path(os.environ.get('WINDIR',r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
        if not python.is_file():raise OCRUnavailable('Windows OCR host is unavailable. No installation was attempted.')
        return [str(python),'-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(self.script)]

    def recognize(self,crop,config,cancel,on_progress=None):
        started=time.monotonic()
        prepared_clean, prep_meta = preprocess_ocr_crop(crop, pad=14, min_short_side=64, clean_border=True)
        # Scale recognition copies only; keep within Windows OcrEngine.MaxImageDimension (2600px).
        max_dim=max(prepared_clean.shape[:2])
        if max_dim>2500:
            scale=2500.0/max_dim
            prepared=cv2.resize(prepared_clean,(max(1,int(round(prepared_clean.shape[1]*scale))),max(1,int(round(prepared_clean.shape[0]*scale)))),interpolation=cv2.INTER_AREA)
        else:
            scale=max(1,min(3,2000//max(1,max_dim)))
            prepared=cv2.resize(prepared_clean,None,fx=scale,fy=scale,interpolation=cv2.INTER_CUBIC) if scale>1 else prepared_clean
        config=dict(config,timeout_seconds=min(config['timeout_seconds'],30))
        if on_progress:on_progress('preparing English crop; Windows OCR CPU')
        result=super().recognize(prepared,config,cancel,on_progress)
        normalized = normalize_ocr_text(result.get('text', ''))
        return dict(result,text=normalized,source_crop_size=[crop.shape[1],crop.shape[0]],recognition_scale=scale,preprocess=prep_meta,request_duration_s=time.monotonic()-started)


class AutoOCRProvider:
    """Sequential local routing; unknown confidence always requires human review."""
    def recognize(self,crop,config,cancel,on_progress=None):
        started=time.monotonic();light={};error=None
        def progress(_stage):
            if on_progress:on_progress('Recognizing source text offline…')
        if on_progress:on_progress('Preparing automatic text recognition…')
        light_engine='ppocr_v4_en'
        try:
            light=PPOCRv4EnglishProvider().recognize(crop,dict(config,device='cpu'),cancel,progress)
        except OCRUnavailable:
            light_engine='windows_ocr'
            try:
                light=WindowsOCRProvider().recognize(crop,dict(config,device='cpu'),cancel,progress)
            except OCRUnavailable as failure:
                err_lines=str(failure).splitlines()
                error=(err_lines[0] if err_lines else str(failure))[:500]
        if cancel.is_set():raise OCRCancelled('OCR cancelled before language fallback.')
        # Routing heuristic: accept plausible Latin English or clean punctuation/ellipsis without falling back to Manga OCR.
        probe=unicodedata.normalize('NFKC',light.get('text','')).strip()
        letters=sum(c.isalpha() for c in probe)
        latin=sum(c.isascii() and c.isalpha() for c in probe)
        pure_punct = bool(probe) and bool(re.fullmatch(r'(?:\.{2,}|…+|[!?]{1,3})', probe)) and (light.get('confidence') is None or float(light.get('confidence') or 0) >= 0.50)
        readable=(bool(re.search(r'[A-Za-z]{2,}',probe)) and letters>=2 and latin/max(1,letters)>=.8) or pure_punct
        routing=dict(mode='auto',requires_review=True,lightweight_engine=light_engine,lightweight_text=light.get('text',''),
                     lightweight_error=error,reason='plausible_latin_proposal' if readable else 'empty_or_ambiguous_lightweight_proposal')
        if readable:result=light
        else:
            remaining=config['timeout_seconds']-(time.monotonic()-started)
            if remaining<=0:raise OCRUnavailable('Automatic OCR timed out before fallback. Source transcription is unchanged.')
            result=MangaOCRProvider().recognize(crop,dict(config,timeout_seconds=remaining),cancel,progress)
        if cancel.is_set():raise OCRCancelled('OCR cancelled. Source transcription is unchanged.')
        return dict(result,routing=routing,request_duration_s=time.monotonic()-started)


PROVIDERS={'manga_ocr':MangaOCRProvider,'ppocr_v4_en':PPOCRv4EnglishProvider,'windows_ocr':WindowsOCRProvider,'auto':AutoOCRProvider}


def recognize(crop,config,cancel,on_progress=None):
    if cancel.is_set():raise OCRCancelled('OCR cancelled before starting.')
    gray=cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY)
    if int(gray.max())-int(gray.min())<2:
        raise OCRUnavailable('Selected source area is nearly uniform. Adjust the text region or transcribe manually.')
    if config['provider']not in PROVIDERS:raise OCRUnavailable('Unsupported OCR provider. Manual transcription remains available.')
    return PROVIDERS[config['provider']]().recognize(crop,config,cancel,on_progress)
