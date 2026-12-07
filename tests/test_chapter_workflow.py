from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from unittest.mock import patch
import json
import unittest
import cv2
import numpy as np
from fastapi.testclient import TestClient
from backend import main
from YuchiClean.services import chapter as chapter_io

class ChapterWorkflow(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(main.app);self.headers={'Authorization':'Bearer '+main.TOKEN}
        main.store.job=None;main.store.document=None;main.store.chapter=None

    def post(self,path,data=None):return self.client.post(path,headers=self.headers,json=data or {})

    def import_pages(self,count=12):
        files=[]
        for index in reversed(range(1,count+1)):
            image=np.full((100,80,3),170+index,np.uint8);ok,png=cv2.imencode('.png',image)
            files.append(('files',(f'page_{index}.png',BytesIO(png.tobytes()),'image/png')))
        response=self.client.post('/v1/pages/import',headers=self.headers,files=files)
        self.assertEqual(response.status_code,200,response.text)
        return response.json()['chapter']['pages']

    def test_twelve_pages_natural_order_edit_switch_history_save_reload_export(self):
        pages=self.import_pages()
        self.assertEqual([p['name'] for p in pages],[f'page_{i}.png' for i in range(1,13)])
        self.assertEqual(len({p['id'] for p in pages}),12)
        original=main.store.document.source.copy()
        for index,text in [(0,'First corrected'),(10,'Eleventh corrected')]:
            self.assertEqual(self.post('/v1/pages/'+pages[index]['id']+'/activate').status_code,200)
            self.post('/v1/text-regions',{'rect':[10,10,30,40],'text':text,'bubbleId':None})
        self.post('/v1/pages/'+pages[0]['id']+'/activate')
        self.assertEqual(main.store.document.region_graph.text_regions[0].source_text,'First corrected')
        self.post('/v1/undo');self.assertEqual(len(main.store.document.region_graph.text_regions),0)
        self.post('/v1/redo');self.assertEqual(len(main.store.document.region_graph.text_regions),1)
        saved=self.post('/v1/save/project');self.assertEqual(saved.status_code,200,saved.text)
        path=Path(saved.json()['path']);self.assertTrue(path.is_file())
        loaded=self.client.post('/v1/open?discard=true',headers=self.headers,files={'file':('chapter.mangaclean',BytesIO(path.read_bytes()),'application/octet-stream')})
        self.assertEqual(loaded.status_code,200,loaded.text)
        self.assertEqual([p['id'] for p in loaded.json()['chapter']['pages']],[p['id'] for p in pages])
        self.post('/v1/pages/'+pages[10]['id']+'/activate')
        self.assertEqual(main.store.document.region_graph.text_regions[0].source_text,'Eleventh corrected')
        exports=self.post('/v1/pages/export',{'kind':'png','ids':[p['id'] for p in pages]})
        self.assertEqual(exports.status_code,200,exports.text)
        self.assertEqual(len(exports.json()['files']),12);self.assertEqual(exports.json()['errors'],[])
        for row in exports.json()['files']:
            self.assertTrue(Path(row['path']).is_file())
        self.post('/v1/pages/'+pages[0]['id']+'/activate');np.testing.assert_array_equal(main.store.document.source,original)

    def test_repeated_filenames_still_have_distinct_ids_and_invalid_switch_is_safe(self):
        pages=self.import_pages(10);before=main.store.document.region_graph.page_id
        self.assertEqual(self.post('/v1/pages/'+'0'*32+'/activate').status_code,404)
        self.assertEqual(main.store.document.region_graph.page_id,before)
        image=np.full((20,20,3),255,np.uint8);_,png=cv2.imencode('.png',image)
        response=self.client.post('/v1/pages/import?append=true',headers=self.headers,files=[('files',('page_1.png',BytesIO(png.tobytes()),'image/png'))])
        self.assertEqual(response.status_code,200,response.text)
        ids=[p['id'] for p in response.json()['chapter']['pages']];self.assertEqual(len(ids),11);self.assertEqual(len(set(ids)),11)

    def test_append_identical_image_keeps_old_page_id_and_rolls_back_invalid_batch(self):
        [first] = self.import_pages(1)
        _, png = cv2.imencode('.png', main.store.document.source)
        def append(*items):
            return self.client.post('/v1/pages/import?append=true', headers=self.headers,
                files=[('files', (name, payload, 'image/png')) for name, payload in items])
        invalid = append(('page_1.png', png.tobytes()), ('page_2.png', b'bad data'))
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual([row['id'] for row in main.store.chapter.pages], [first['id']])
        valid = append(('page_1.png', png.tobytes()))
        self.assertEqual(valid.status_code, 200, valid.text)
        ids = [row['id'] for row in valid.json()['chapter']['pages']]
        self.assertEqual(ids[0], first['id'])
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual(main.store.document.region_graph.page_id, first['id'])

    def test_reopen_reuses_verified_page_bytes_without_reencoding(self):
        self.import_pages(2)
        main.store.document.composition = {'text_mode':'overlay'}
        main.store.document.revision += 1
        with TemporaryDirectory(dir=main.CACHE) as folder:
            path = Path(folder) / 'saved.mangaclean'
            main.store.chapter.save(main.store,path)
            with patch.object(chapter_io,'save_project',side_effect=AssertionError('Unnecessary chapter reencode')):
                loaded = chapter_io.Chapter.load(path,folder,main.Document)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                for row in manifest['pages']:
                    self.assertEqual((loaded.folder/(row['id']+'.mangaclean')).read_bytes(),archive.read(row['entry']))
            self.assertEqual(loaded.decode(loaded.initial_active).composition, {'text_mode':'overlay'})

    def test_twenty_pages_and_linked_dialogue_history_remain_page_local(self):
        pages=self.import_pages(20)
        self.assertEqual(len(main.store.chapter.pages),20)
        source=self.post('/v1/text-regions',{'rect':[10,10,30,40],'text':'source','bubbleId':None}).json()['document']['textRegions'][0]
        dialogue=self.post('/v1/dialogues',{'x':10,'y':10,'width':30,'height':40,'text':'Indonesia','source_region_id':source['id']})
        self.assertEqual(dialogue.status_code,200,dialogue.text)
        self.assertEqual(self.post('/v1/pages/'+pages[19]['id']+'/activate').status_code,200)
        self.assertEqual(len(main.store.document.dialogues),0)
        switched=self.post('/v1/pages/'+pages[0]['id']+'/activate')
        self.assertEqual(switched.status_code,200,switched.text)
        self.assertEqual(main.store.document.dialogues[0].text,'Indonesia')
        self.post('/v1/undo');self.assertEqual(len(main.store.document.dialogues),0)
        self.post('/v1/undo');self.assertEqual(len(main.store.document.region_graph.text_regions),0)
        self.post('/v1/redo');self.post('/v1/redo')
        self.assertEqual(main.store.document.dialogues[0].source_region_id,source['id'])

    def test_clean_pixels_survive_repeated_chapter_reload_and_switch(self):
        pages=self.import_pages(2)
        original=main.store.document.source.copy()
        main.store.document.working[20:25,30:36]=255
        main.store.document.revision+=1;main.store.document.dirty=True
        expected=main.store.document.working.copy()
        for _ in range(2):
            saved=self.post('/v1/save/project')
            self.assertEqual(saved.status_code,200,saved.text)
            path=Path(saved.json()['path'])
            loaded=self.client.post('/v1/open?discard=true',headers=self.headers,files={'file':('chapter.mangaclean',BytesIO(path.read_bytes()),'application/octet-stream')})
            self.assertEqual(loaded.status_code,200,loaded.text)
            self.post('/v1/pages/'+pages[1]['id']+'/activate')
            self.post('/v1/pages/'+pages[0]['id']+'/activate')
            np.testing.assert_array_equal(main.store.document.working,expected)
            np.testing.assert_array_equal(main.store.document.source,original)

    def test_mask_image_webp_upload_and_zip_export(self):
        img_a = np.full((64, 64, 3), 240, np.uint8)
        img_b = np.full((64, 64, 3), 210, np.uint8)
        ok_a, webp_a = cv2.imencode('.webp', img_a)
        ok_b, webp_b = cv2.imencode('.webp', img_b)
        self.assertTrue(ok_a and ok_b)

        opened = self.client.post(
            '/v1/open?discard=true',
            headers=self.headers,
            files={'file': ('single.webp', BytesIO(webp_a.tobytes()), 'image/webp')},
        )
        self.assertEqual(opened.status_code, 200, opened.text)

        imported = self.client.post(
            '/v1/pages/import',
            headers=self.headers,
            files=[
                ('files', ('p1.webp', BytesIO(webp_a.tobytes()), 'image/webp')),
                ('files', ('p2.webp', BytesIO(webp_b.tobytes()), 'image/webp')),
            ],
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        pages = imported.json()['chapter']['pages']
        self.assertEqual([p['name'] for p in pages], ['p1.webp', 'p2.webp'])

        doc = main.store.document
        doc.text_clean_mask = np.zeros((64, 64), np.uint8)
        doc.text_clean_mask[10:20, 12:24] = 255
        single_mask = self.client.get('/v1/image/mask', headers=self.headers)
        page_mask = self.client.get(f"/v1/pages/{pages[0]['id']}/image/mask", headers=self.headers)
        self.assertEqual(single_mask.status_code, 200)
        self.assertEqual(page_mask.status_code, 200)
        for payload in (single_mask.content, page_mask.content):
            decoded = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_UNCHANGED)
            self.assertEqual(decoded.shape[:2], (64, 64))
            self.assertEqual(set(np.unique(decoded).tolist()), {0, 255})

        exported = self.client.get('/v1/export/zip?kind=png', headers=self.headers)
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertEqual(exported.headers['content-type'], 'application/zip')
        with ZipFile(BytesIO(exported.content)) as archive:
            self.assertEqual(sorted(archive.namelist()), ['001-p1.png', '002-p2.png'])

    def test_delete_page_removes_duplicate_and_active_page_safely(self):
        pages = self.import_pages(3)
        chapter = main.store.chapter
        second_file = chapter.folder / (pages[1]['id'] + '.mangaclean')
        self.assertTrue(second_file.is_file())

        # Delete non-active page
        res = self.post(f"/v1/pages/{pages[1]['id']}/delete")
        self.assertEqual(res.status_code, 200, res.text)
        remaining = [p['id'] for p in res.json()['chapter']['pages']]
        self.assertEqual(remaining, [pages[0]['id'], pages[2]['id']])
        self.assertFalse(second_file.exists())
        self.assertEqual(res.json()['chapter']['activePageId'], pages[0]['id'])

        # Delete active page -> switches cleanly to adjacent page
        first_file = chapter.folder / (pages[0]['id'] + '.mangaclean')
        res2 = self.post(f"/v1/pages/{pages[0]['id']}/delete")
        self.assertEqual(res2.status_code, 200, res2.text)
        self.assertEqual([p['id'] for p in res2.json()['chapter']['pages']], [pages[2]['id']])
        self.assertEqual(res2.json()['chapter']['activePageId'], pages[2]['id'])
        self.assertEqual(main.store.document.region_graph.page_id, pages[2]['id'])
        self.assertFalse(first_file.exists())

        # Cannot delete last remaining page
        res_last = self.post(f"/v1/pages/{pages[2]['id']}/delete")
        self.assertEqual(res_last.status_code, 409)

    def test_cbz_zip_pdf_import_and_krita_psd_cbz_pdf_export_roundtrip(self):
        from PIL import Image
        import xml.etree.ElementTree as ET

        img_a = np.full((90, 70, 3), 245, np.uint8)
        img_a[15:30, 15:35] = [10, 20, 210]
        img_b = np.full((90, 70, 3), 220, np.uint8)
        img_b[40:55, 20:50] = [200, 30, 10]
        img_c = np.full((90, 70, 3), 195, np.uint8)
        _, png_a = cv2.imencode('.png', img_a)
        _, png_b = cv2.imencode('.png', img_b)
        _, jpg_c = cv2.imencode('.jpg', img_c)

        # Build a .cbz with reverse-alphabetical / non-padded numbering + macOS junk entries
        cbz_buf = BytesIO()
        with ZipFile(cbz_buf, 'w') as zf:
            zf.writestr('__MACOSX/._page_2.png', b'junk')
            zf.writestr('ComicInfo.xml', b'<ComicInfo/>')
            zf.writestr('ch01/page_10.jpg', jpg_c.tobytes())
            zf.writestr('ch01/page_2.png', png_b.tobytes())
            zf.writestr('ch01/page_1.png', png_a.tobytes())

        opened = self.client.post(
            '/v1/open?discard=true',
            headers=self.headers,
            files={'file': ('chapter_01.cbz', BytesIO(cbz_buf.getvalue()), 'application/octet-stream')},
        )
        self.assertEqual(opened.status_code, 200, opened.text)
        cbz_pages = opened.json()['chapter']['pages']
        self.assertEqual([p['name'] for p in cbz_pages], ['page_1.png', 'page_2.png', 'page_10.jpg'])
        self.assertEqual(cbz_pages[0]['height'], 90)

        # Append a single .zip page via /v1/pages/import?append=true
        zip_buf = BytesIO()
        with ZipFile(zip_buf, 'w') as zf:
            zf.writestr('extra_11.png', png_a.tobytes())
        appended = self.client.post(
            '/v1/pages/import?append=true',
            headers=self.headers,
            files=[('files', ('extra.zip', BytesIO(zip_buf.getvalue()), 'application/zip'))],
        )
        self.assertEqual(appended.status_code, 200, appended.text)
        self.assertEqual(len(appended.json()['chapter']['pages']), 4)

        # Export CBZ -> verify ComicInfo.xml + 4 images
        cbz_out = self.client.get('/v1/export/cbz?kind=png&scope=chapter', headers=self.headers)
        self.assertEqual(cbz_out.status_code, 200, cbz_out.text)
        with ZipFile(BytesIO(cbz_out.content)) as zf:
            names = zf.namelist()
            self.assertIn('ComicInfo.xml', names)
            self.assertEqual(sorted(n for n in names if n.endswith('.png')), ['001.png', '002.png', '003.png', '004.png'])

        # Export PDF -> verify multi-page PDF and round-trip open via /v1/open
        pdf_out = self.client.get('/v1/export/pdf?scope=chapter', headers=self.headers)
        self.assertEqual(pdf_out.status_code, 200, pdf_out.text)
        self.assertEqual(pdf_out.headers['content-type'], 'application/pdf')
        self.assertTrue(pdf_out.content.startswith(b'%PDF'))

        reopened_pdf = self.client.post(
            '/v1/open?discard=true',
            headers=self.headers,
            files={'file': ('chapter.pdf', BytesIO(pdf_out.content), 'application/pdf')},
        )
        self.assertEqual(reopened_pdf.status_code, 200, reopened_pdf.text)
        pdf_pages = reopened_pdf.json()['chapter']['pages']
        self.assertEqual(len(pdf_pages), 4)
        self.assertEqual((pdf_pages[0]['width'], pdf_pages[0]['height']), (70, 90))

        # Krita (.ora) single page & multi-page zip export
        ora_single = self.client.get('/v1/export/krita?scope=page', headers=self.headers)
        self.assertEqual(ora_single.status_code, 200, ora_single.text)
        self.assertEqual(ora_single.headers['content-type'], 'image/openraster')
        with ZipFile(BytesIO(ora_single.content)) as zf:
            self.assertEqual(zf.read('mimetype'), b'image/openraster')
            for expected in ('stack.xml', 'mergedimage.png', 'data/01_Original_Raw.png', 'data/02_Cleaned_Inpaint.png', 'data/03_Typeset_Text.png', 'data/04_Redraw_SFX.png'):
                self.assertIn(expected, zf.namelist())
            root = ET.fromstring(zf.read('stack.xml'))
            self.assertEqual((root.attrib['w'], root.attrib['h']), ('70', '90'))

        ora_zip = self.client.get('/v1/export/krita?scope=chapter', headers=self.headers)
        self.assertEqual(ora_zip.status_code, 200, ora_zip.text)
        with ZipFile(BytesIO(ora_zip.content)) as zf:
            self.assertEqual(len([n for n in zf.namelist() if n.endswith('.ora')]), 4)

        # Layered Photoshop (.psd) single page & multi-page zip export
        psd_single = self.client.get('/v1/export/psd?scope=page', headers=self.headers)
        self.assertEqual(psd_single.status_code, 200, psd_single.text)
        self.assertEqual(psd_single.headers['content-type'], 'image/vnd.adobe.photoshop')
        with Image.open(BytesIO(psd_single.content)) as psd_img:
            self.assertEqual(psd_img.format, 'PSD')
            self.assertEqual(psd_img.size, (70, 90))
            layer_names = [layer[0] for layer in getattr(psd_img, 'layers', [])]
            self.assertEqual(layer_names, ['1 - Original Raw', '2 - Cleaned Artwork', '3 - Typeset Text', '4 - SFX Redraw'])

        psd_zip = self.client.get('/v1/export/psd?scope=chapter', headers=self.headers)
        self.assertEqual(psd_zip.status_code, 200, psd_zip.text)
        with ZipFile(BytesIO(psd_zip.content)) as zf:
            self.assertEqual(len([n for n in zf.namelist() if n.endswith('.psd')]), 4)

    def test_reorder_and_batch_delete_pages(self):
        pages = self.import_pages(4)
        ids = [p['id'] for p in pages]
        active_before = main.store.chapter.active
        self.assertEqual(active_before, ids[0])

        # Reorder pages: move page 4 to first position
        reordered_ids = [ids[3], ids[0], ids[2], ids[1]]
        res_reorder = self.post('/v1/pages/reorder', {'ids': reordered_ids})
        self.assertEqual(res_reorder.status_code, 200, res_reorder.text)
        self.assertEqual([p['id'] for p in res_reorder.json()['chapter']['pages']], reordered_ids)
        self.assertEqual(res_reorder.json()['chapter']['activePageId'], active_before)

        # Invalid reorder (missing id) -> 422
        bad_reorder = self.post('/v1/pages/reorder', {'ids': reordered_ids[:3]})
        self.assertEqual(bad_reorder.status_code, 422)

        # Batch delete active page + another page -> switches to surviving page cleanly
        del_res = self.post('/v1/pages/delete-batch', {'ids': [ids[0], ids[2]]})
        self.assertEqual(del_res.status_code, 200, del_res.text)
        surviving = [p['id'] for p in del_res.json()['chapter']['pages']]
        self.assertEqual(surviving, [ids[3], ids[1]])
        self.assertIn(del_res.json()['chapter']['activePageId'], surviving)
        self.assertEqual(main.store.document.region_graph.page_id, del_res.json()['chapter']['activePageId'])

        # Reject deleting all remaining pages
        bad_del = self.post('/v1/pages/delete-batch', {'ids': surviving})
        self.assertEqual(bad_del.status_code, 409)

    def test_fast_activate_omit_thumbnails_and_preview_meta(self):
        pages = self.import_pages(3)
        # Add a text region on page 1 so preview-meta exposes regions & reading order
        self.post('/v1/text-regions', {'rect': [10, 10, 30, 40], 'text': 'Halo', 'bubbleId': None})
        p0, p1 = pages[0]['id'], pages[1]['id']
        # Fast activate with defer_flush=1&omit_thumbnails=1 omits heavy base64 thumbnails
        res = self.post(f'/v1/pages/{p1}/activate?defer_flush=1&omit_thumbnails=1')
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body['chapter']['activePageId'], p1)
        for row in body['chapter']['pages']:
            self.assertNotIn('thumbnail', row)
        # Lightweight preview-meta reads inactive page 0 metadata without switching active page
        meta = self.client.get(f'/v1/pages/{p0}/preview-meta', headers=self.headers)
        self.assertEqual(meta.status_code, 200, meta.text)
        mjson = meta.json()
        self.assertEqual(mjson['pageId'], p0)
        self.assertEqual(len(mjson['textRegions']), 1)
        self.assertEqual(mjson['textRegions'][0]['text'], 'Halo')
        self.assertEqual(main.store.chapter.active, p1)
        # Unmodified page 2 reports workingDiffers=False
        meta2 = self.client.get(f"/v1/pages/{pages[2]['id']}/preview-meta", headers=self.headers)
        self.assertEqual(meta2.status_code, 200, meta2.text)
        self.assertFalse(meta2.json()['workingDiffers'])


if __name__=='__main__':unittest.main()
