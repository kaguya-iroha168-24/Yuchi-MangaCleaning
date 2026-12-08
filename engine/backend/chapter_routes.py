"""Chapter routes around the established single-page editor and codecs."""
from pathlib import Path
from contextlib import nullcontext
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4
from hashlib import sha256
import json
import os
import re
import zipfile
from fastapi import HTTPException, Request, UploadFile, Response
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field
from YuchiClean.services.archive_io import ARCHIVE_CONTAINER_EXTS, extract_archive_pages
from YuchiClean.services.chapter import Chapter, chapter_manifest, natural_key
from YuchiClean.services.export_preflight import write_verified_image
from backend.export_studio import (
    KritaOptions,
    MetadataOptions,
    _bgr_to_pil_rgb,
    build_cbz_archive,
    build_ora_file,
    build_pdf_file,
    build_psd_file,
)


def chapter_state(store, *, include_thumbnails: bool = True):
    chapter=getattr(store,'chapter',None)
    if not chapter or not store.document or chapter.active!=store.document.region_graph.page_id:return None
    return chapter.summary(store, include_thumbnails=include_thumbnails)


def open_chapter(m,path):
    old_chapter=getattr(m.store,'chapter',None)
    chapter=Chapter.load(path,m.CACHE,m.Document)
    chapter.activate(m.store,chapter.initial_active,flush=False)
    m.store.chapter=chapter;m.store.preview=None;m.clear_render_cache()
    if old_chapter is not None and old_chapter is not chapter and hasattr(old_chapter,'close'):
        old_chapter.close()


def save_chapter(m):
    chapter=m.store.chapter
    linked=getattr(chapter,'yui_path',None)
    if linked is not None and Path(linked).parent.is_dir():
        path=Path(linked)
    else:
        folder=m.ROOT/'outputs/projects';folder.mkdir(parents=True,exist_ok=True)
        path=folder/('chapter-'+uuid4().hex+'.yui')
    chapter.save(m.store,path)
    if m.store.document is not None:
        m.store.document.saved_path=str(path)
        m.store.document.project_name=path.name
    return dict(path=str(path),sha256=sha256(path.read_bytes()).hexdigest(),bytes=path.stat().st_size,
                revision=m.store.document.revision,verified=True,state=m.public_state())


def autosave_linked_yui(m):
    """Automatically persist .yui next to the source manga folder/file when opened from disk."""
    try:
        chapter=getattr(m.store,'chapter',None)
        if chapter is not None:
            linked=getattr(chapter,'yui_path',None)
            if linked is not None and Path(linked).parent.is_dir():
                path=Path(linked)
                chapter.save(m.store,path)
                if m.store.document is not None:
                    m.store.document.saved_path=str(path)
                    m.store.document.project_name=path.name
                return str(path)
        doc=getattr(m.store,'document',None)
        if doc is not None:
            linked=getattr(doc,'yui_path',None)
            if linked is not None and Path(linked).parent.is_dir():
                path=Path(linked)
                from copy import deepcopy as _dc
                m.save_project(path,_dc(doc.snapshot()))
                doc.saved_path=str(path)
                doc.project_name=path.name
                return str(path)
    except Exception:
        pass
    return None


class ExportPages(BaseModel):
    kind: str='png'
    ids: list[str]=Field(default_factory=list,max_length=200)


class OpenPathPayload(BaseModel):
    path: str
    discard: bool = False


class SaveManifestPayload(BaseModel):
    folderPath: str
    manifest: dict


class PageIdsPayload(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)


def register(namespace):
    m=SimpleNamespace(**namespace)
    app,store=m.app,m.store
    store.chapter=None

    @app.post('/v1/open-path')
    def open_disk_path(payload: OpenPathPayload, request: Request):
        m.require_auth(request.headers.get('authorization'))
        target = Path(payload.path)
        if not target.exists():
            raise HTTPException(404, f'File or folder not found: {payload.path}')
        with store.lock:
            m.check_idle()
            if not payload.discard and store.document and (store.document.dirty or (chapter_state(store) or {}).get('dirty')):
                raise HTTPException(409, 'Save current project or discard changes before opening another project.')
            try:
                # 1. If it's a chapter package or single-page project .yui/.yuchiclean/.mangaclean file
                if target.is_file() and target.suffix.lower() in {'.yui', '.yuchiclean', '.mangaclean'}:
                    if chapter_manifest(target):
                        open_chapter(m, target)
                        if getattr(store, 'chapter', None) is not None:
                            store.chapter.source_folder = target.parent
                            store.chapter.yui_path = target.with_suffix('.yui')
                        return m.public_state()
                    else:
                        data = m.load_project(target)
                        source = data["source"]
                        doc = m.Document(source=source, working=data["clean"] if data["clean"] is not None else source.copy(),
                                       source_name=data["path"], mask=data["mask"], manual_mask=data["manual_mask"],
                                       bubbles=data["bubbles"], dialogues=data["dialogues"], region_graph=data["region_graph"],
                                       active_text_id=data["active_text_id"], detection_runs=data["detection_runs"], composition=data['composition'],
                                       project_name=target.name, healed_mask=data.get("healed_mask"), text_clean_mask=data.get("text_clean_mask"))
                        doc.source_folder = target.parent
                        doc.yui_path = target.with_suffix('.yui')
                        old_chapter = getattr(store, 'chapter', None)
                        store.document = doc
                        store.chapter = None
                        if old_chapter is not None and hasattr(old_chapter, 'close'):
                            old_chapter.close()
                        store.undo.clear(); store.redo.clear(); store.preview = None
                        m.clear_render_cache()
                        return m.public_state()

                # 2. If it's a single image file
                if target.is_file() and target.suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp'}:
                    source = m.read_image(target)
                    name = target.name
                    doc = m.Document(source=source, working=source.copy(), source_name=name,
                                   mask=m.np.zeros(source.shape[:2], m.np.uint8), region_graph=m.RegionGraph.for_legacy(source, name))
                    old_chapter = getattr(store, 'chapter', None)
                    store.document = doc
                    store.chapter = None
                    if old_chapter is not None and hasattr(old_chapter, 'close'):
                        old_chapter.close()
                    store.undo.clear(); store.redo.clear(); store.preview = None
                    m.clear_render_cache()
                    return m.public_state()

                # 2b. If it's a comic archive or PDF (.cbz, .zip, .pdf)
                if target.is_file() and target.suffix.lower() in ARCHIVE_CONTAINER_EXTS:
                    extracted = extract_archive_pages(target, target.name)
                    chapter = Chapter(m.CACHE, m.Document)
                    try:
                        for img_name, source in extracted:
                            graph = m.RegionGraph.for_legacy(source, img_name)
                            doc = m.Document(source, source.copy(), img_name, m.np.zeros(source.shape[:2], m.np.uint8), region_graph=graph, dirty=False)
                            chapter.add(doc, raw=True)
                            chapter.cache_put(graph.page_id, doc)
                        chapter.activate(store, chapter.pages[0]['id'], flush=False)
                    except Exception:
                        chapter.close()
                        raise
                    old_chapter = getattr(store, 'chapter', None)
                    chapter.source_folder = target
                    chapter.yui_path = target / f'{target.name}.yui'
                    store.chapter = chapter
                    if old_chapter is not None and old_chapter is not chapter and hasattr(old_chapter, 'close'):
                        old_chapter.close()
                    store.undo.clear(); store.redo.clear(); store.preview = None
                    m.clear_render_cache()
                    return m.public_state()

                # 3. If it's a directory
                if target.is_dir():
                    mc_files = [f for pat in ('*.yui', '*.yuchiclean', '*.mangaclean') for f in target.glob(pat) if f.is_file()]
                    for mc in mc_files:
                        if chapter_manifest(mc):
                            open_chapter(m, mc)
                            if getattr(store, 'chapter', None) is not None:
                                store.chapter.source_folder = target
                                store.chapter.yui_path = mc.with_suffix('.yui')
                            return m.public_state()

                    images = [f for f in target.iterdir() if f.is_file() and f.suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp'}]
                    if not images:
                        raise HTTPException(422, 'No PNG, JPEG, or WebP images found in that folder.')
                    images.sort(key=lambda f: natural_key(f.name))
                    if len(images) > 200:
                        images = images[:200]

                    chapter = Chapter(m.CACHE, m.Document)
                    try:
                        for img_path in images:
                            source = m.read_image(img_path)
                            graph = m.RegionGraph.for_legacy(source, img_path.name)
                            doc = m.Document(source, source.copy(), img_path.name, m.np.zeros(source.shape[:2], m.np.uint8), region_graph=graph, dirty=False)
                            chapter.add(doc, raw=True)
                            chapter.cache_put(graph.page_id, doc)
                        chapter.activate(store, chapter.pages[0]['id'], flush=False)
                    except Exception:
                        chapter.close()
                        raise
                    old_chapter = getattr(store, 'chapter', None)
                    chapter.source_folder = target
                    chapter.yui_path = target / f'{target.name}.yui'
                    store.chapter = chapter
                    if old_chapter is not None and old_chapter is not chapter and hasattr(old_chapter, 'close'):
                        old_chapter.close()
                    store.preview = None
                    m.clear_render_cache()
                    return m.public_state()

                raise HTTPException(422, 'Unsupported file or folder format.')
            except HTTPException:
                raise
            except (ValueError, OSError, KeyError) as error:
                raise HTTPException(422, str(error)) from error

    @app.post('/v1/chapter/save-manifest')
    def save_manifest(payload: SaveManifestPayload, request: Request):
        m.require_auth(request.headers.get('authorization'))
        folder = Path(payload.folderPath)
        if not folder.exists() or not folder.is_dir():
            folder = m.ROOT / 'outputs/projects'
            folder.mkdir(parents=True, exist_ok=True)
        manifest_file = folder / 'project.yui.json'
        try:
            manifest_file.write_text(json.dumps(payload.manifest, indent=2), encoding='utf-8')
            return dict(ok=True, path=str(manifest_file))
        except Exception as e:
            return dict(ok=False, error=str(e))

    @app.post('/v1/pages/import')
    async def import_pages(request: Request,files: list[UploadFile]):
        m.require_auth(request.headers.get('authorization'))
        if not 1<=len(files)<=200:raise HTTPException(422,'Select 1–200 pages.')
        append=request.query_params.get('append')=='true'
        paths=[]
        with store.lock:
            m.check_idle()
            if not append and store.document and (store.document.dirty or (chapter_state(store) or {}).get('dirty')) and request.query_params.get('discard')!='true':
                raise HTTPException(409,'Save the current project before replacing its pages.')
            identity=(id(store.document),store.document.revision if store.document else 0)
        try:
            decoded_items=[]
            for file in sorted(files,key=lambda f:natural_key(f.filename or '')):
                orig_name = Path(file.filename or 'page.png').name
                ext = Path(orig_name).suffix.lower()
                is_container = ext in ARCHIVE_CONTAINER_EXTS
                if not is_container and ext not in {'.png','.jpg','.jpeg','.webp'}:
                    raise HTTPException(422,'Chapter import supports PNG, JPEG, WebP, CBZ, ZIP, and PDF.')
                tmp_path = await m.bounded_upload(file, 300_000_000 if is_container else 100_000_000)
                paths.append(tmp_path)
                if is_container:
                    extracted = extract_archive_pages(tmp_path, orig_name)
                    if len(decoded_items) + len(extracted) > 200:
                        raise HTTPException(422, 'Chapter supports at most 200 pages.')
                    decoded_items.extend(extracted)
                else:
                    if len(decoded_items) >= 200:
                        raise HTTPException(422, 'Chapter supports at most 200 pages.')
                    decoded_items.append((orig_name, m.read_image(tmp_path)))
            with store.lock:
                m.check_idle()
                if identity!=(id(store.document),store.document.revision if store.document else 0):raise HTTPException(409,'The current page changed during import. Retry.')
                existing=getattr(store,'chapter',None) if append else None
                chapter=existing
                if not chapter:
                    chapter=Chapter(m.CACHE,m.Document)
                    if append and store.document:
                        chapter.active=chapter.add(store.document)
                        chapter.pages[-1]['dirty']=store.document.dirty
                if len(chapter.pages)+len(decoded_items)>200:raise HTTPException(422,'Chapter supports at most 200 pages.')
                # Validate every input before changing the live chapter. Decoded
                # images are released on each iteration, not retained as a list.
                with (TemporaryDirectory(dir=m.CACHE) if existing else nullcontext(m.CACHE)) as folder:
                    staged=Chapter(folder,m.Document) if existing else chapter
                    staged_docs=[]
                    reserved={page['id'] for page in chapter.pages}
                    for name,source in decoded_items:
                        graph=m.RegionGraph.for_legacy(source,name)
                        if graph.page_id in reserved:graph.page_id=uuid4().hex
                        doc=m.Document(source,source.copy(),name,m.np.zeros(source.shape[:2],m.np.uint8),region_graph=graph,dirty=True)
                        staged.add(doc,raw=True)
                        staged_docs.append((graph.page_id,doc))
                    if existing:
                        linked=[]
                        try:
                            for page in staged.pages:
                                filename=page['id']+'.mangaclean';target=chapter.folder/filename
                                os.link(staged.folder/filename,target);linked.append(target)
                        except OSError:
                            for target in linked:target.unlink(missing_ok=True)
                            raise
                        chapter.pages.extend(staged.pages)
                    for pid, doc in staged_docs[:48]:
                        chapter.cache_put(pid, doc)
                old_chapter = getattr(store, 'chapter', None)
                if chapter.active is None:chapter.activate(store,chapter.pages[0]['id'],flush=False)
                store.chapter=chapter
                if old_chapter is not None and old_chapter is not chapter and hasattr(old_chapter, 'close'):
                    old_chapter.close()
                store.preview=None;m.clear_render_cache()
                return m.public_state()
        except (ValueError,OSError,KeyError) as error:raise HTTPException(422,str(error)) from error
        finally:
            for path in paths:path.unlink(missing_ok=True)

    def _resolve_chapter_doc(identifier: str):
        """Return (chapter, doc) without holding store.lock during cold disk decode."""
        with store.lock:
            chapter = getattr(store, 'chapter', None)
            if not chapter or not any(p['id'] == identifier for p in chapter.pages):
                raise HTTPException(404, 'Page not found.')
            if chapter.active == identifier and store.document is not None:
                return chapter, store.document
            doc = chapter.cache_get(identifier)
            if doc is not None:
                return chapter, doc
            page_meta = dict(chapter.row(identifier))
            pkg_path = chapter.folder / (identifier + '.mangaclean')
            doc_type = chapter.document_type
            io_lock = getattr(chapter, '_io_lock', None)
        # Disk unzip + PNG decode happens completely outside store.lock!
        with (io_lock if io_lock is not None else nullcontext()):
            data = m.load_project(pkg_path)
        if data['region_graph'].page_id != identifier:
            raise HTTPException(422, 'Page package identity mismatch.')
        source = data['source']
        decoded_doc = doc_type(
            source=source,
            working=data['clean'] if data['clean'] is not None else source.copy(),
            source_name=page_meta['name'],
            mask=data['mask'],
            manual_mask=data['manual_mask'],
            bubbles=data['bubbles'],
            dialogues=data['dialogues'],
            region_graph=data['region_graph'],
            active_text_id=data['active_text_id'],
            detection_runs=data['detection_runs'],
            dirty=page_meta['dirty'],
            revision=page_meta['revision'],
            saved_path=page_meta.get('savedPath'),
            composition=data['composition'],
            healed_mask=data.get('healed_mask'),
            text_clean_mask=data.get('text_clean_mask'),
        )
        with store.lock:
            if getattr(store, 'chapter', None) is chapter:
                if chapter.active == identifier and store.document is not None:
                    return chapter, store.document
                existing = chapter.cache_get(identifier)
                if existing is not None:
                    return chapter, existing
                chapter.cache_put(identifier, decoded_doc)
        return chapter, decoded_doc

    @app.get('/v1/pages/{identifier}/preview-meta')
    def page_preview_meta(identifier: str, request: Request):
        m.require_auth(request.headers.get('authorization'))
        _, doc = _resolve_chapter_doc(identifier)
        with store.lock:
            return m.doc_preview_meta(doc)

    @app.get('/v1/pages/{identifier}/image/{kind}')
    def page_image(identifier: str, kind: str, request: Request, fmt: str = 'png'):
        m.require_auth(request.headers.get('authorization'))
        use_jpeg = (fmt == 'jpeg' and kind in ('original', 'working'))
        media_type = 'image/jpeg' if use_jpeg else 'image/png'
        src_attr = '_encoded_source_jpg' if use_jpeg else '_encoded_source'
        src_key_attr = '_encoded_source_jpg_key' if use_jpeg else '_encoded_source_key'
        wrk_attr = '_encoded_working_jpg' if use_jpeg else '_encoded_working'
        wrk_key_attr = '_encoded_working_jpg_key' if use_jpeg else '_encoded_working_key'
        raw_target = None
        cache_kind = None
        cache_key = None
        _, doc = _resolve_chapter_doc(identifier)
        with store.lock:
            if kind == 'original':
                src_key = (id(doc.source), doc.source.shape)
                if getattr(doc, src_key_attr, None) == src_key and hasattr(doc, src_attr):
                    return Response(getattr(doc, src_attr), media_type=media_type, headers={'Cache-Control': 'no-store'})
                raw_target = doc.source
                cache_kind = 'original'
                cache_key = src_key
            elif kind == 'working':
                artwork = m.page_artwork(doc)
                if artwork is doc.source or (doc.revision == 0 and not getattr(doc, 'composition', None) and m.np.array_equal(artwork, doc.source)):
                    src_key = (id(doc.source), doc.source.shape)
                    if getattr(doc, src_key_attr, None) == src_key and hasattr(doc, src_attr):
                        return Response(getattr(doc, src_attr), media_type=media_type, headers={'Cache-Control': 'no-store'})
                    raw_target = doc.source
                    cache_kind = 'original'
                    cache_key = src_key
                else:
                    working_key = (doc.revision, id(doc.working), doc.working.shape, str(getattr(doc, 'composition', None)))
                    if getattr(doc, wrk_key_attr, None) == working_key and hasattr(doc, wrk_attr):
                        return Response(getattr(doc, wrk_attr), media_type=media_type, headers={'Cache-Control': 'no-store'})
                    raw_target = artwork.copy() if artwork is doc.working else artwork
                    cache_kind = 'working'
                    cache_key = working_key
            elif kind == 'mask':
                raw_target = m.render_detection_mask(doc)
            else:
                raise HTTPException(400, 'Invalid image kind.')

        payload = m.encode_jpeg(raw_target) if use_jpeg else m.encode_png(raw_target)
        if cache_kind is not None:
            with store.lock:
                if cache_kind == 'original' and (id(doc.source), doc.source.shape) == cache_key:
                    setattr(doc, src_attr, payload)
                    setattr(doc, src_key_attr, cache_key)
                elif cache_kind == 'working' and (doc.revision, id(doc.working), doc.working.shape, str(getattr(doc, 'composition', None))) == cache_key:
                    setattr(doc, wrk_attr, payload)
                    setattr(doc, wrk_key_attr, cache_key)
        return Response(payload, media_type=media_type, headers={'Cache-Control': 'no-store'})

    @app.post('/v1/pages/{identifier}/activate')
    def activate_page(identifier: str, request: Request, defer_flush: bool = False, omit_thumbnails: bool = False):
        m.require_auth(request.headers.get('authorization'))
        with store.lock:
            m.check_idle(); chapter = getattr(store, 'chapter', None)
            if not chapter or not any(p['id'] == identifier for p in chapter.pages): raise HTTPException(404, 'Page not found.')
            try:
                chapter.activate(store, identifier, defer_flush=defer_flush)
            except (ValueError, OSError) as error:
                raise HTTPException(422, str(error)) from error
            if defer_flush:
                chapter.schedule_background_flush(store)
            m.clear_render_cache(); return m.public_state(include_thumbnails=not omit_thumbnails)

    @app.post('/v1/pages/{identifier}/delete')
    def delete_page(identifier: str, request: Request):
        m.require_auth(request.headers.get('authorization'))
        with store.lock:
            m.check_idle()
            chapter = getattr(store, 'chapter', None)
            if not chapter or not any(p['id'] == identifier for p in chapter.pages):
                raise HTTPException(404, 'Page not found.')
            if len(chapter.pages) <= 1:
                raise HTTPException(409, 'Minimal harus ada 1 halaman tersisa.')
            try:
                chapter.remove(store, identifier)
            except (ValueError, OSError) as error:
                raise HTTPException(422, str(error)) from error
            m.clear_render_cache()
            return m.public_state()

    @app.post('/v1/pages/reorder')
    def reorder_pages(payload: PageIdsPayload, request: Request):
        m.require_auth(request.headers.get('authorization'))
        with store.lock:
            m.check_idle()
            chapter = getattr(store, 'chapter', None)
            if not chapter or not chapter.pages:
                raise HTTPException(409, 'Open a chapter first.')
            try:
                chapter.reorder(store, payload.ids)
            except (ValueError, OSError) as error:
                raise HTTPException(422, str(error)) from error
            m.clear_render_cache()
            return m.public_state()

    @app.post('/v1/pages/delete-batch')
    def delete_pages_batch(payload: PageIdsPayload, request: Request):
        m.require_auth(request.headers.get('authorization'))
        with store.lock:
            m.check_idle()
            chapter = getattr(store, 'chapter', None)
            if not chapter or not chapter.pages:
                raise HTTPException(409, 'Open a chapter first.')
            try:
                chapter.remove_many(store, payload.ids)
            except ValueError as error:
                msg = str(error)
                if 'Minimal harus' in msg:
                    raise HTTPException(409, msg) from error
                if 'not found' in msg.lower():
                    raise HTTPException(404, msg) from error
                raise HTTPException(422, msg) from error
            except OSError as error:
                raise HTTPException(422, str(error)) from error
            m.clear_render_cache()
            return m.public_state()

    @app.post('/v1/pages/export')
    def export_pages(payload: ExportPages,request: Request):
        m.require_auth(request.headers.get('authorization'))
        if payload.kind not in {'png','jpeg'}:raise HTTPException(422,'Choose PNG or JPEG.')
        with store.lock:
            m.check_idle();chapter=getattr(store,'chapter',None)
            if not chapter:raise HTTPException(409,'Open a chapter first.')
            ids=payload.ids or [p['id'] for p in chapter.pages]
            if len(set(ids))!=len(ids) or any(not any(p['id']==i for p in chapter.pages) for i in ids):raise HTTPException(422,'Invalid page selection.')
            chapter.flush(store)
            folder=m.ROOT/'outputs/exports'/('chapter-'+uuid4().hex);folder.mkdir(parents=True)
            written=[];errors=[]
            for index,page in enumerate(chapter.pages,1):
                if page['id'] not in ids:continue
                try:
                    doc=store.document if page['id']==chapter.active else chapter.decode(page['id'])
                    m.require_export_ready(doc)
                    image=m.composite_page(doc)
                    stem=re.sub(r'[^A-Za-z0-9_-]+','-',Path(page['name']).stem)[:70] or 'page'
                    path=folder/f'{index:03d}-{stem}.{ "png" if payload.kind=="png" else "jpg" }'
                    if path.exists():raise FileExistsError('Export file already exists.')
                    digest,size=write_verified_image(path,image)
                    written.append(dict(pageId=page['id'],path=str(path),sha256=digest,bytes=size))
                except (ValueError,OSError,m.TypesettingUnavailable,HTTPException) as error:
                    errors.append(dict(pageId=page['id'],message=str(getattr(error,'detail',error))))
            return dict(directory=str(folder),files=written,errors=errors,verified=not errors,state=m.public_state())

    @app.get('/v1/export/zip')
    def export_pages_zip(request: Request, kind: str = 'png'):
        m.require_auth(request.headers.get('authorization'))
        if kind not in {'png', 'jpeg'}:
            raise HTTPException(422, 'Choose PNG or JPEG.')
        ext = '.png' if kind == 'png' else '.jpg'
        with store.lock:
            m.check_idle()
            doc_active = store.require()
            chapter = getattr(store, 'chapter', None)
            folder = m.CACHE / 'exports'
            folder.mkdir(exist_ok=True)
            zip_path = folder / f'{uuid4().hex}.zip'
            with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                if chapter and chapter.pages:
                    chapter.flush(store)
                    for index, page in enumerate(chapter.pages, 1):
                        doc = store.document if page['id'] == chapter.active else chapter.decode(page['id'])
                        m.require_export_ready(doc)
                        rendered = m.composite_page(doc)
                        stem = re.sub(r'[^A-Za-z0-9_-]+', '-', Path(page['name']).stem)[:70] or 'page'
                        img_tmp = folder / f'{uuid4().hex}{ext}'
                        try:
                            write_verified_image(img_tmp, rendered)
                            archive.write(img_tmp, f'{index:03d}-{stem}{ext}')
                        finally:
                            img_tmp.unlink(missing_ok=True)
                    base_name = 'yuchi-chapter-export.zip'
                else:
                    m.require_export_ready(doc_active)
                    rendered = m.composite_page(doc_active)
                    stem = re.sub(r'[^A-Za-z0-9_-]+', '-', Path(doc_active.source_name).stem)[:70] or 'page'
                    img_tmp = folder / f'{uuid4().hex}{ext}'
                    try:
                        write_verified_image(img_tmp, rendered)
                        archive.write(img_tmp, f'{stem}-clean{ext}')
                    finally:
                        img_tmp.unlink(missing_ok=True)
                    base_name = f'{stem}-clean.zip'
            return FileResponse(zip_path, media_type='application/zip', filename=base_name,
                                background=BackgroundTask(zip_path.unlink, missing_ok=True))

    def _collect_export_docs(scope: str) -> list:
        doc_active = store.require()
        chapter = getattr(store, 'chapter', None)
        if scope == 'chapter' and chapter and chapter.pages:
            chapter.flush(store)
            return [
                store.document if page['id'] == chapter.active else chapter.decode(page['id'])
                for page in chapter.pages
            ]
        return [doc_active]

    @app.get('/v1/export/cbz')
    def export_pages_cbz(request: Request, kind: str = 'png', scope: str = 'chapter'):
        m.require_auth(request.headers.get('authorization'))
        if kind not in {'png', 'jpeg'}:
            raise HTTPException(422, 'Choose PNG or JPEG.')
        img_fmt = 'png' if kind == 'png' else 'jpg'
        with store.lock:
            m.check_idle()
            docs = _collect_export_docs(scope)
            rendered_pages = []
            for doc in docs:
                m.require_export_ready(doc)
                rendered_pages.append((doc.source_name, _bgr_to_pil_rgb(m.composite_page(doc))))
            folder = m.CACHE / 'exports'
            folder.mkdir(exist_ok=True)
            cbz_path = folder / f'{uuid4().hex}.cbz'
            meta = MetadataOptions(includeCover=False)
            build_cbz_archive(rendered_pages, cbz_path, meta, image_fmt=img_fmt, quality=95)
            stem = re.sub(r'[^A-Za-z0-9_-]+', '-', Path(docs[0].source_name).stem).strip('-')[:70] or 'page'
            filename = 'yuchi-chapter-export.cbz' if len(docs) > 1 else f'{stem}-clean.cbz'
            return FileResponse(
                cbz_path,
                media_type='application/vnd.comicbook+zip',
                filename=filename,
                background=BackgroundTask(cbz_path.unlink, missing_ok=True),
            )

    @app.get('/v1/export/pdf')
    def export_pages_pdf(request: Request, scope: str = 'chapter'):
        m.require_auth(request.headers.get('authorization'))
        with store.lock:
            m.check_idle()
            docs = _collect_export_docs(scope)
            rendered_pages = []
            for doc in docs:
                m.require_export_ready(doc)
                rendered_pages.append((doc.source_name, _bgr_to_pil_rgb(m.composite_page(doc))))
            folder = m.CACHE / 'exports'
            folder.mkdir(exist_ok=True)
            pdf_path = folder / f'{uuid4().hex}.pdf'
            build_pdf_file(rendered_pages, pdf_path)
            stem = re.sub(r'[^A-Za-z0-9_-]+', '-', Path(docs[0].source_name).stem).strip('-')[:70] or 'page'
            filename = 'yuchi-chapter-export.pdf' if len(docs) > 1 else f'{stem}-clean.pdf'
            return FileResponse(
                pdf_path,
                media_type='application/pdf',
                filename=filename,
                background=BackgroundTask(pdf_path.unlink, missing_ok=True),
            )

    @app.get('/v1/export/krita')
    def export_pages_krita(request: Request, scope: str = 'page'):
        m.require_auth(request.headers.get('authorization'))
        with store.lock:
            m.check_idle()
            docs = _collect_export_docs(scope)
            folder = m.CACHE / 'exports'
            folder.mkdir(exist_ok=True)
            opts = KritaOptions()
            if len(docs) == 1:
                doc = docs[0]
                ora_path = folder / f'{uuid4().hex}.ora'
                build_ora_file(doc, ora_path, opts)
                stem = re.sub(r'[^A-Za-z0-9_-]+', '-', Path(doc.source_name).stem).strip('-')[:70] or 'page'
                return FileResponse(
                    ora_path,
                    media_type='image/openraster',
                    filename=f'{stem}-krita.ora',
                    background=BackgroundTask(ora_path.unlink, missing_ok=True),
                )
            zip_path = folder / f'{uuid4().hex}.zip'
            with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for index, doc in enumerate(docs, start=1):
                    stem = re.sub(r'[^A-Za-z0-9_-]+', '-', Path(doc.source_name).stem).strip('-')[:70] or f'page_{index:03d}'
                    ora_tmp = folder / f'{uuid4().hex}.ora'
                    try:
                        build_ora_file(doc, ora_tmp, opts)
                        archive.write(ora_tmp, f'{index:03d}_{stem}.ora')
                    finally:
                        ora_tmp.unlink(missing_ok=True)
            return FileResponse(
                zip_path,
                media_type='application/zip',
                filename='yuchi-krita-ora.zip',
                background=BackgroundTask(zip_path.unlink, missing_ok=True),
            )

    @app.get('/v1/export/psd')
    def export_pages_psd(request: Request, scope: str = 'page'):
        m.require_auth(request.headers.get('authorization'))
        with store.lock:
            m.check_idle()
            docs = _collect_export_docs(scope)
            folder = m.CACHE / 'exports'
            folder.mkdir(exist_ok=True)
            opts = KritaOptions()
            if len(docs) == 1:
                doc = docs[0]
                psd_path = folder / f'{uuid4().hex}.psd'
                build_psd_file(doc, psd_path, opts)
                stem = re.sub(r'[^A-Za-z0-9_-]+', '-', Path(doc.source_name).stem).strip('-')[:70] or 'page'
                return FileResponse(
                    psd_path,
                    media_type='image/vnd.adobe.photoshop',
                    filename=f'{stem}-layered.psd',
                    background=BackgroundTask(psd_path.unlink, missing_ok=True),
                )
            zip_path = folder / f'{uuid4().hex}.zip'
            with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for index, doc in enumerate(docs, start=1):
                    stem = re.sub(r'[^A-Za-z0-9_-]+', '-', Path(doc.source_name).stem).strip('-')[:70] or f'page_{index:03d}'
                    psd_tmp = folder / f'{uuid4().hex}.psd'
                    try:
                        build_psd_file(doc, psd_tmp, opts)
                        archive.write(psd_tmp, f'{index:03d}_{stem}.psd')
                    finally:
                        psd_tmp.unlink(missing_ok=True)
            return FileResponse(
                zip_path,
                media_type='application/zip',
                filename='yuchi-layered-psd.zip',
                background=BackgroundTask(zip_path.unlink, missing_ok=True),
            )

    @app.post('/v1/bubbles/{identifier}/exclude')
    def exclude_bubble(identifier: str,request: Request):
        m.require_auth(request.headers.get('authorization'))
        with store.lock:
            m.check_idle(editing=True);doc=store.require();bubble=m.bubble_by_id(identifier)
            store.capture(('bubbles',));bubble.provenance=dict(bubble.provenance,excluded=True)
            doc.revision+=1;doc.dirty=True;store.preview=None
            return m.public_state()
