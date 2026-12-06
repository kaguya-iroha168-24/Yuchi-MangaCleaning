"""Disk-backed chapter; only the current page/history is decoded in the editor.

Chapter v1 embeds existing single-page v3 packages. No pickle or archive path
extraction is used. Old single-page readers/writers remain unchanged.
"""
from collections import OrderedDict
from pathlib import Path
from uuid import uuid4
from copy import copy
import atexit
import base64
import hashlib
import json
import os
import re
import shutil
import threading
import weakref
import zipfile
import zlib
import cv2
from .project_io import save_project, load_project

_MAX_DOC_CACHE = 48
_DISK_HISTORY_LIMIT = 10
_OPEN_CHAPTER_DIRS: set[Path] = set()


def _cleanup_open_chapters():
    for folder in list(_OPEN_CHAPTER_DIRS):
        try:
            shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass
    _OPEN_CHAPTER_DIRS.clear()


atexit.register(_cleanup_open_chapters)


def _read_bounded_zip_entry(archive, entry, limit):
    chunks = []
    total = 0
    with archive.open(entry) as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError('Project asset exceeds the bounded size limit.')
            chunks.append(chunk)
    return b''.join(chunks)


def _copy_bounded_zip_entry(archive, entry, destination, limit, total_so_far, total_limit):
    written = 0
    with archive.open(entry) as source, destination.open('wb') as output:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            written += len(chunk)
            if written > limit or total_so_far + written > total_limit:
                raise ValueError('Chapter exceeds bounded loading limit.')
            output.write(chunk)
    return written


def natural_key(name):
    return [(1,int(part)) if part.isdigit() else (0,part.casefold()) for part in re.split(r'(\d+)',name)]


def chapter_manifest(path):
    try:
        if not zipfile.is_zipfile(path):
            return None
        with zipfile.ZipFile(path) as archive:
            entry = archive.getinfo('manifest.json')
            raw = _read_bounded_zip_entry(archive, entry, 2_000_000)
            manifest = json.loads(raw)
            return manifest if isinstance(manifest, dict) and manifest.get('format') == 'MangaCleanChapter' else None
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError, RuntimeError, NotImplementedError, zlib.error, OSError):
        return None


class Chapter:
    def __init__(self, cache, document_type):
        self.id=uuid4().hex;self.folder=Path(cache)/('chapter-'+self.id)
        self.folder.mkdir(parents=True,exist_ok=False)
        _OPEN_CHAPTER_DIRS.add(self.folder)
        self.pages=[];self.active=None;self.document_type=document_type;self.saved_path=None
        self._persisted_stamp=None
        self._doc_cache=OrderedDict()
        self._mem_history={}
        self._dirty_disk=set()
        self._bg_flush_timer=None
        self._io_lock=threading.Lock()

    def cache_get(self, identifier):
        cache = getattr(self, '_doc_cache', None)
        if not isinstance(cache, OrderedDict):
            cache = OrderedDict(cache or {})
            self._doc_cache = cache
        doc = cache.get(identifier)
        if doc is not None:
            cache.move_to_end(identifier)
        return doc

    def cache_put(self, identifier, doc):
        cache = getattr(self, '_doc_cache', None)
        if not isinstance(cache, OrderedDict):
            cache = OrderedDict(cache or {})
            self._doc_cache = cache
        cache[identifier] = doc
        cache.move_to_end(identifier)
        attempts = len(cache)
        while len(cache) > _MAX_DOC_CACHE and attempts > 0:
            attempts -= 1
            evict_id, evict_doc = cache.popitem(last=False)
            if evict_id == self.active or evict_id in self._dirty_disk:
                if evict_id in self._dirty_disk and evict_id != self.active:
                    try:
                        self._flush_cached_page(evict_id, evict_doc)
                        self._mem_history.pop(evict_id, None)
                        continue
                    except Exception:
                        cache[evict_id] = evict_doc
                        break
                cache[evict_id] = evict_doc
                continue
            self._mem_history.pop(evict_id, None)

    def close(self):
        timer = getattr(self, '_bg_flush_timer', None)
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass
            self._bg_flush_timer = None
        io_lock = getattr(self, '_io_lock', None)
        if io_lock is not None:
            with io_lock:
                self._cleanup_resources()
        else:
            self._cleanup_resources()

    def _cleanup_resources(self):
        cache = getattr(self, '_doc_cache', None)
        if isinstance(cache, dict):
            cache.clear()
        self._mem_history.clear()
        self._dirty_disk.clear()
        folder = getattr(self, 'folder', None)
        if folder is not None:
            _OPEN_CHAPTER_DIRS.discard(folder)
            try:
                shutil.rmtree(folder, ignore_errors=True)
            except OSError:
                pass

    def row(self, identifier):
        return next(p for p in self.pages if p['id']==identifier)

    def add(self, doc, *, raw=False):
        if len(self.pages)>=200:raise ValueError('A chapter supports at most 200 pages.')
        identifier=doc.region_graph.page_id
        if any(p['id']==identifier for p in self.pages):
            doc.region_graph.page_id=identifier=uuid4().hex
        page=self._page(doc)
        save_project(self.folder/(identifier+'.mangaclean'),dict(doc.snapshot(),clean=None if raw else doc.working,document=doc),fast_raster=raw)
        self.pages.append(page)
        return identifier

    @staticmethod
    def _doc_statuses(doc) -> tuple[bool, bool]:
        cleaned = (
            any(getattr(b, 'last_applied_mask', None) is not None or getattr(b, 'cleaning_status', '') == 'Cleaned' for b in doc.bubbles)
            or getattr(doc, 'text_clean_mask', None) is not None
            or any(r.provenance.get('origin') == 'automatic_text_detection' for r in doc.region_graph.text_regions)
        )
        translated = any(isinstance(getattr(d, 'text', None), str) and d.text.strip() != '' for d in doc.dialogues)
        return cleaned, translated

    @staticmethod
    def _page(doc):
        height,width=doc.source.shape[:2]
        thumb=cv2.resize(doc.source,(max(1,round(width*min(160/width,200/height))),max(1,round(height*min(160/width,200/height)))))
        ok,png=cv2.imencode('.png',thumb,[cv2.IMWRITE_PNG_COMPRESSION,1])
        if not ok:raise ValueError('Thumbnail encoding failed.')
        cleaned, translated = Chapter._doc_statuses(doc)
        return dict(id=doc.region_graph.page_id,name=Path(doc.source_name).name,width=width,height=height,
                  dirty=bool(doc.dirty),revision=doc.revision,bubbles=len(doc.bubbles),cleaned=cleaned,translated=translated,
                  savedPath=None,thumbnail=base64.b64encode(png).decode('ascii'),undo=[],redo=[])

    def _stamp(self, store):
        # All committed content edits increment revision. History may change
        # independently (capture before a failed edit), so track its identities too.
        doc=store.require()
        return (self.active,id(doc),doc.revision,doc.source_name,doc.active_text_id,
                tuple(id(frame) for frame in store.undo),tuple(id(frame) for frame in store.redo))

    def _persist_history_frames(self, identifier, base_snap, undo_frames, redo_frames, raster_cache):
        """Persist up to _DISK_HISTORY_LIMIT most recent undo/redo snapshots and prune stale files."""
        histories = {}
        for key, frames in (('undo', undo_frames), ('redo', redo_frames)):
            persisted = list(frames[-_DISK_HISTORY_LIMIT:]) if frames else []
            histories[key] = [''] * len(persisted)
            snapshot = copy(base_snap)
            # Partial undo frames must be composed backwards. Combining an old
            # graph with today's later dialogue could otherwise break its IDs.
            for index in range(len(persisted) - 1, -1, -1):
                frame = persisted[index]
                snapshot.update({('clean' if name == 'working' else name): value for name, value in frame.items()})
                name = f'{identifier}-{key}-{index}.mangaclean'
                save_project(self.folder / name, snapshot, overwrite=True, fast_raster=True, raster_cache=raster_cache)
                histories[key][index] = name
            # Remove stale history files left over when undo/redo stack shrinks
            prefix = f'{identifier}-{key}-'
            for stale in self.folder.glob(f'{prefix}*.mangaclean'):
                stem = stale.stem
                suffix = stem[len(prefix):] if stem.startswith(prefix) else ''
                if suffix.isdigit() and int(suffix) >= len(persisted):
                    try:
                        stale.unlink()
                    except OSError:
                        pass
        return histories

    def _flush_cached_page(self, identifier, doc):
        if identifier not in self._dirty_disk:
            return
        if not self.folder.is_dir():
            self._dirty_disk.discard(identifier)
            return
        page = next((p for p in self.pages if p['id'] == identifier), None)
        if page is None:
            self._dirty_disk.discard(identifier)
            return
        io_lock = getattr(self, '_io_lock', None)
        with (io_lock if io_lock is not None else threading.Lock()):
            cleaned, translated = Chapter._doc_statuses(doc)
            page.update(dirty=doc.dirty, revision=doc.revision, bubbles=len(doc.bubbles), cleaned=cleaned, translated=translated, savedPath=doc.saved_path)
            raster_cache = {}
            base_snap = dict(doc.snapshot(), clean=doc.working, document=doc)
            save_project(self.folder / (identifier + '.mangaclean'), base_snap, overwrite=True, fast_raster=True, raster_cache=raster_cache)
            hist = self._mem_history.get(identifier)
            if hist is not None:
                undo_frames, redo_frames = hist
                page.update(self._persist_history_frames(identifier, base_snap, undo_frames, redo_frames, raster_cache))
            self._dirty_disk.discard(identifier)

    def _snapshot_for_bg_flush(self, identifier, doc):
        """Capture lightweight immutable references/copies under store.lock so disk encoding runs lock-free."""
        base_snap = dict(doc.snapshot(), clean=doc.working.copy(), document=doc)
        hist = self._mem_history.get(identifier)
        hist_copy = (list(hist[0]), list(hist[1])) if hist is not None else None
        cleaned, translated = Chapter._doc_statuses(doc)
        meta = dict(
            dirty=doc.dirty, revision=doc.revision, bubbles=len(doc.bubbles),
            cleaned=cleaned, translated=translated, savedPath=doc.saved_path,
        )
        return (identifier, doc.revision, meta, base_snap, hist_copy)

    def _write_bg_snapshot(self, snap_tuple):
        """Encode and persist one snapshot to disk WITHOUT holding store.lock."""
        identifier, snap_rev, meta, base_snap, hist_copy = snap_tuple
        if not self.folder.is_dir():
            return identifier, snap_rev, meta, None
        io_lock = getattr(self, '_io_lock', None)
        with (io_lock if io_lock is not None else threading.Lock()):
            if not self.folder.is_dir():
                return identifier, snap_rev, meta, None
            raster_cache = {}
            save_project(self.folder / (identifier + '.mangaclean'), base_snap, overwrite=True, fast_raster=True, raster_cache=raster_cache)
            histories = None
            if hist_copy is not None:
                undo_frames, redo_frames = hist_copy
                histories = self._persist_history_frames(identifier, base_snap, undo_frames, redo_frames, raster_cache)
            return identifier, snap_rev, meta, histories

    def flush_pending(self):
        for identifier in list(self._dirty_disk):
            if identifier == self.active:
                continue
            doc = self._doc_cache.get(identifier)
            if doc is not None:
                self._flush_cached_page(identifier, doc)
            else:
                self._dirty_disk.discard(identifier)

    def schedule_background_flush(self, store):
        if not self._dirty_disk:
            return
        prev = getattr(self, '_bg_flush_timer', None)
        if prev is not None:
            try:
                prev.cancel()
            except Exception:
                pass

        def _bg():
            try:
                while True:
                    snap_tuple = None
                    with store.lock:
                        if getattr(store, 'chapter', None) is not self:
                            return
                        if store.job and store.job.get('status') in ('queued', 'running'):
                            return
                        for identifier in list(self._dirty_disk):
                            if identifier == self.active:
                                continue
                            doc = self._doc_cache.get(identifier)
                            if doc is None:
                                self._dirty_disk.discard(identifier)
                                continue
                            snap_tuple = self._snapshot_for_bg_flush(identifier, doc)
                            break
                    if snap_tuple is None:
                        return
                    # Disk PNG encoding + zip write happens completely OUTSIDE store.lock!
                    identifier, snap_rev, meta, histories = self._write_bg_snapshot(snap_tuple)
                    with store.lock:
                        if getattr(store, 'chapter', None) is not self:
                            return
                        doc_now = self._doc_cache.get(identifier)
                        page = next((p for p in self.pages if p['id'] == identifier), None)
                        if doc_now is not None and doc_now.revision == snap_rev and identifier != self.active:
                            if page is not None:
                                page.update(meta)
                                if histories is not None:
                                    page.update(histories)
                            self._dirty_disk.discard(identifier)
                        else:
                            # Page became active or was edited during write; stop and let a later flush handle it.
                            return
            except Exception:
                pass

        timer = threading.Timer(1.2, _bg)
        timer.daemon = True
        self._bg_flush_timer = timer
        timer.start()

    def flush(self, store):
        self.flush_pending()
        if self.active is None:return
        doc=store.require();page=self.row(self.active)
        if doc.region_graph.page_id!=self.active:raise ValueError('Active page identity mismatch.')
        cleaned, translated = Chapter._doc_statuses(doc)
        page.update(dirty=doc.dirty,revision=doc.revision,bubbles=len(doc.bubbles),cleaned=cleaned,translated=translated,savedPath=doc.saved_path)
        stamp=self._stamp(store)
        files=[self.active+'.mangaclean',*page['undo'],*page['redo']]
        if self.active not in self._dirty_disk and stamp==self._persisted_stamp and all((self.folder/name).is_file() for name in files):return
        # A failed write must remain retryable; never mark partial work persisted.
        self._persisted_stamp=None
        io_lock = getattr(self, '_io_lock', None)
        with (io_lock if io_lock is not None else threading.Lock()):
            raster_cache={}
            base_snap=dict(doc.snapshot(),clean=doc.working,document=doc)
            save_project(self.folder/(self.active+'.mangaclean'),base_snap,overwrite=True,fast_raster=True,raster_cache=raster_cache)
            histories=self._persist_history_frames(self.active,base_snap,list(store.undo),list(store.redo),raster_cache)
            page.update(histories)
            self._dirty_disk.discard(self.active)
            self._mem_history[self.active] = (list(store.undo), list(store.redo))
            self._persisted_stamp=stamp

    def decode(self, identifier):
        cached = self.cache_get(identifier)
        if cached is not None: return cached
        page=self.row(identifier)
        io_lock = getattr(self, '_io_lock', None)
        with (io_lock if io_lock is not None else threading.Lock()):
            data=load_project(self.folder/(identifier+'.mangaclean'))
        if data['region_graph'].page_id!=identifier:raise ValueError('Page package identity mismatch.')
        source=data['source']
        doc = self.document_type(source=source,working=data['clean'] if data['clean'] is not None else source.copy(),
            source_name=page['name'],mask=data['mask'],manual_mask=data['manual_mask'],bubbles=data['bubbles'],
            dialogues=data['dialogues'],region_graph=data['region_graph'],active_text_id=data['active_text_id'],
            detection_runs=data['detection_runs'],dirty=page['dirty'],revision=page['revision'],saved_path=page.get('savedPath'),
            composition=data['composition'],healed_mask=data.get('healed_mask'),text_clean_mask=data.get('text_clean_mask'))
        self.cache_put(identifier, doc)
        return doc

    def activate(self, store, identifier, flush=True, defer_flush=False):
        self.row(identifier)
        if identifier==self.active and store.document is not None:return
        if flush:
            if defer_flush and self.active is not None and store.document is not None:
                prev_doc = store.document
                prev_id = self.active
                prev_row = self.row(prev_id)
                cleaned, translated = Chapter._doc_statuses(prev_doc)
                prev_row.update(dirty=prev_doc.dirty, revision=prev_doc.revision, bubbles=len(prev_doc.bubbles), cleaned=cleaned, translated=translated, savedPath=prev_doc.saved_path)
                self._mem_history[prev_id] = (list(store.undo), list(store.redo))
                if self._stamp(store) != self._persisted_stamp:
                    self._dirty_disk.add(prev_id)
                self.cache_put(prev_id, prev_doc)
            else:
                self.flush(store)
        if store.document is not None and self.active is not None:
            self.cache_put(self.active, store.document)
        doc=self.cache_get(identifier) or self.decode(identifier)
        self.cache_put(identifier, doc)
        mem_hist = self._mem_history.get(identifier)
        if mem_hist is not None:
            histories = {'undo': list(mem_hist[0]), 'redo': list(mem_hist[1])}
        else:
            histories={}
            for key in ('undo','redo'):
                histories[key]=[]
                for name in self.row(identifier)[key]:
                    data=load_project(self.folder/name)
                    histories[key].append(dict(source=data['source'],working=data['clean'] if data['clean'] is not None else data['source'],
                        mask=data['mask'],manual_mask=data['manual_mask'],healed_mask=data.get('healed_mask'),
                        text_clean_mask=data.get('text_clean_mask'),bubbles=data['bubbles'],dialogues=data['dialogues'],
                        region_graph=data['region_graph'],active_text_id=data['active_text_id'],detection_runs=data['detection_runs'],
                        composition=data['composition']))
        store.document=doc;self.active=identifier;store.preview=None
        for key,frames in histories.items():
            getattr(store,key).clear();getattr(store,key).extend(frames)
        self._persisted_stamp=None if identifier in self._dirty_disk else self._stamp(store)

    def remove(self, store, identifier):
        idx = next((i for i, p in enumerate(self.pages) if p['id'] == identifier), None)
        if idx is None:
            raise ValueError('Page not found.')
        if len(self.pages) <= 1:
            raise ValueError('Minimal harus ada 1 halaman tersisa.')
        deleting_active = (self.active == identifier)
        if not deleting_active:
            self.flush(store)
        removed = self.pages.pop(idx)
        cache = getattr(self, '_doc_cache', None)
        if isinstance(cache, dict):
            cache.pop(identifier, None)
        self._mem_history.pop(identifier, None)
        self._dirty_disk.discard(identifier)
        for fname in [identifier + '.mangaclean', *removed.get('undo', ()), *removed.get('redo', ())]:
            try:
                (self.folder / fname).unlink(missing_ok=True)
            except OSError:
                pass
        if deleting_active:
            next_id = self.pages[min(idx, len(self.pages) - 1)]['id']
            self.active = None
            self.activate(store, next_id, flush=False)
        self._persisted_stamp = None
        if store.document is not None:
            store.document.dirty = True

    def reorder(self, store, ids: list[str]) -> None:
        existing_ids = {p['id'] for p in self.pages}
        if len(ids) != len(self.pages) or len(set(ids)) != len(ids) or set(ids) != existing_ids:
            raise ValueError('Urutan halaman tidak valid.')
        self.flush(store)
        by_id = {p['id']: p for p in self.pages}
        self.pages = [by_id[pid] for pid in ids]
        self._persisted_stamp = None
        if store.document is not None:
            store.document.dirty = True

    def remove_many(self, store, ids: list[str]) -> None:
        targets = list(dict.fromkeys(ids))
        if not targets:
            raise ValueError('Pilih minimal 1 halaman untuk dihapus.')
        existing_ids = {p['id'] for p in self.pages}
        if any(pid not in existing_ids for pid in targets):
            raise ValueError('Page not found.')
        target_set = set(targets)
        if len(self.pages) - len(target_set) < 1:
            raise ValueError('Minimal harus ada 1 halaman tersisa.')
        deleting_active = (self.active in target_set)
        if not deleting_active:
            self.flush(store)
        first_idx = min(i for i, p in enumerate(self.pages) if p['id'] in target_set)
        removed_rows = [p for p in self.pages if p['id'] in target_set]
        self.pages = [p for p in self.pages if p['id'] not in target_set]
        cache = getattr(self, '_doc_cache', None)
        for removed in removed_rows:
            pid = removed['id']
            if isinstance(cache, dict):
                cache.pop(pid, None)
            self._mem_history.pop(pid, None)
            self._dirty_disk.discard(pid)
            for fname in [pid + '.mangaclean', *removed.get('undo', ()), *removed.get('redo', ())]:
                try:
                    (self.folder / fname).unlink(missing_ok=True)
                except OSError:
                    pass
        if deleting_active:
            next_id = self.pages[min(first_idx, len(self.pages) - 1)]['id']
            self.active = None
            self.activate(store, next_id, flush=False)
        self._persisted_stamp = None
        if store.document is not None:
            store.document.dirty = True

    def summary(self, store, *, include_thumbnails: bool = True):
        pages=[]
        skip_keys = {'undo', 'redo', 'savedPath'} if include_thumbnails else {'undo', 'redo', 'savedPath', 'thumbnail'}
        for page in self.pages:
            item={k:v for k,v in page.items() if k not in skip_keys}
            item['saved']=bool(page.get('savedPath') and Path(page['savedPath']).is_file())
            if page['id']==self.active:
                cleaned, translated = Chapter._doc_statuses(store.document)
                item.update(dirty=store.document.dirty,revision=store.document.revision,bubbles=len(store.document.bubbles),cleaned=cleaned,translated=translated,saved=bool(store.document.saved_path and Path(store.document.saved_path).is_file()))
            pages.append(item)
        return dict(id=self.id,activePageId=self.active,pages=pages,dirty=any(p['dirty'] for p in pages),savedPath=self.saved_path)

    def save(self, store, path):
        self.flush(store);path=Path(path)
        if path.exists():raise FileExistsError('Choose a new chapter filename.')
        entries=[]
        temporary=path.with_name(path.name+'.'+uuid4().hex+'.tmp')
        try:
            with zipfile.ZipFile(temporary,'w',zipfile.ZIP_STORED) as archive:
                for page in self.pages:
                    source=self.folder/(page['id']+'.mangaclean');name='pages/'+source.name
                    with source.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
                    archive.write(source,name);entries.append(dict(id=page['id'],name=page['name'],entry=name,sha256=digest))
                archive.writestr('manifest.json',json.dumps(dict(format='MangaCleanChapter',version=1,id=self.id,active=self.active,pages=entries)))
            with zipfile.ZipFile(temporary) as archive:
                for page in entries:
                    with archive.open(page['entry']) as stream:
                        if hashlib.file_digest(stream,'sha256').hexdigest()!=page['sha256']:raise ValueError('Chapter verification failed.')
            with temporary.open('rb+') as stream:os.fsync(stream.fileno())
            try:
                os.link(temporary,path)
            except OSError:
                if path.exists():raise FileExistsError('Choose a new chapter filename.')
                os.replace(temporary,path)
        finally:
            if temporary.exists():temporary.unlink()
        self.saved_path=str(path)
        for page in self.pages:page.update(dirty=False,savedPath=str(path))
        store.document.dirty=False;store.document.saved_path=str(path)
        cache = getattr(self, '_doc_cache', None)
        if isinstance(cache, dict):
            for cached_doc in cache.values():
                cached_doc.dirty = False
                cached_doc.saved_path = str(path)

    @classmethod
    def load(cls,path,cache,document_type):
        manifest=chapter_manifest(path)
        if not manifest or manifest.get('version')!=1:raise ValueError('Unsupported chapter project.')
        chapter_id = manifest.get('id')
        if not isinstance(chapter_id, str) or not 1 <= len(chapter_id) <= 64 or not re.fullmatch(r'[A-Za-z0-9_-]+', chapter_id):
            raise ValueError('Invalid chapter identifier.')
        pages=manifest.get('pages',[])
        if not isinstance(pages, list) or not 1<=len(pages)<=200:raise ValueError('Invalid chapter size.')
        ids=[page.get('id','') if isinstance(page, dict) else '' for page in pages]
        if len(set(ids))!=len(ids) or any(not re.fullmatch('[a-f0-9]{32}',p) for p in ids):raise ValueError('Invalid page IDs.')
        if manifest.get('active') not in ids:raise ValueError('Invalid active page.')
        chapter=cls(cache,document_type)
        try:
            with zipfile.ZipFile(path) as archive:
                total=0
                for page in pages:
                    expected='pages/'+page['id']+'.mangaclean'
                    if page.get('entry')!=expected:raise ValueError('Invalid page entry.')
                    entry=archive.getinfo(expected)
                    temporary=chapter.folder/(page['id']+'.incoming')
                    written=_copy_bounded_zip_entry(archive, entry, temporary, 300_000_000, total, 2_000_000_000)
                    total+=written
                    with temporary.open('rb') as stream:
                        if hashlib.file_digest(stream,'sha256').hexdigest()!=page.get('sha256'):raise ValueError('Page checksum mismatch.')
                    data=load_project(temporary)
                    if data['region_graph'].page_id!=page['id']:raise ValueError('Page identity mismatch.')
                    doc=document_type(source=data['source'],working=data['clean'] if data['clean'] is not None else data['source'].copy(),
                        source_name=page['name'],mask=data['mask'],manual_mask=data['manual_mask'],bubbles=data['bubbles'],
                        dialogues=data['dialogues'],region_graph=data['region_graph'],active_text_id=data['active_text_id'],detection_runs=data['detection_runs'],
                        composition=data['composition'],healed_mask=data.get('healed_mask'),text_clean_mask=data.get('text_clean_mask'),dirty=False)
                    row=chapter._page(doc);row['dirty']=False
                    temporary.replace(chapter.folder/(page['id']+'.mangaclean'))
                    chapter.pages.append(row)
                    if page['id'] == manifest['active'] or len(chapter._doc_cache) < _MAX_DOC_CACHE:
                        chapter.cache_put(page['id'], doc)
            # Upload staging paths are transient, not proof of a persisted user copy.
            chapter.id=chapter_id;chapter.saved_path=None
            chapter.initial_active=manifest['active']
            return chapter
        except (zipfile.BadZipFile, KeyError, json.JSONDecodeError, RuntimeError, NotImplementedError, zlib.error) as error:
            chapter.close()
            raise ValueError(f'Invalid MangaClean chapter: {error}') from error
        except Exception:
            chapter.close()
            raise
