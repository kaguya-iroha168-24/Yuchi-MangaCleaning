import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from backend import main
from backend.manual_bridge import parse_manual_bridge_text
from mangaclean.core.region_graph import RegionGraph, TextRegion
from mangaclean.services.chapter import Chapter

Dialogue = main.Dialogue


class ManualBridgeTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.headers = {'Authorization': 'Bearer ' + main.TOKEN}

    def tearDown(self):
        with main.store.lock:
            main.store.chapter = None
            main.store.document = None
            main.store.undo.clear()
            main.store.redo.clear()
            main.store.job = None

    def test_parser_handles_fences_preamble_coords_multiline_duplicates_and_empty(self):
        raw = """
Berikut hasil terjemahannya:
```text
[P01-B01] (x:120, y:340) Halo dunia!
Baris kedua dialog.
- [p1-b2] px[10,20,30,40]: Seriusan nih?!
[P01-B02] Beneran serius?!
[P01-B03]
```
Semoga membantu!
"""
        parsed = parse_manual_bridge_text(raw)
        self.assertEqual(parsed['order'], ['P01-B01', 'P01-B02', 'P01-B03'])
        self.assertEqual(parsed['entries']['P01-B01'], 'Halo dunia!\nBaris kedua dialog.')
        self.assertEqual(parsed['entries']['P01-B02'], 'Beneran serius?!')
        self.assertEqual(parsed['entries']['P01-B03'], '')
        self.assertEqual(parsed['duplicates'], ['P01-B02'])
        self.assertEqual(parsed['empty'], ['P01-B03'])

    def test_export_validate_import_overwrite_and_undo_single_page(self):
        source = np.full((240, 200, 3), 245, np.uint8)
        graph = RegionGraph.for_legacy(source, 'p1.png')
        r1 = TextRegion((10, 10, 80, 40), source_text='どう思ってるんだ？')
        r2 = TextRegion((10, 70, 80, 40), source_text='本気で言ってるのか！？')
        r3 = TextRegion((10, 130, 80, 40), source_text='待ってくれ！')
        graph.add(r1)
        graph.add(r2)
        graph.add(r3)
        existing_dialogue = Dialogue(
            text='Editan manual lama',
            bubble_id=None,
            source_region_id=r2.id,
            x=10,
            y=70,
            width=80,
            height=40,
            auto_fit=True,
        )
        doc = main.Document(
            source,
            source.copy(),
            'p1.png',
            np.zeros((240, 200), np.uint8),
            region_graph=graph,
            dialogues=[existing_dialogue],
        )
        with main.store.lock:
            main.store.document = doc
            main.store.chapter = None

        # Export without coords
        exp = self.client.post(
            '/v1/translation/manual/export',
            headers=self.headers,
            json={'scope': 'page', 'includeCoords': False, 'promptPresetName': 'Natural Santai'},
        )
        self.assertEqual(exp.status_code, 200, exp.text)
        body = exp.json()
        self.assertEqual(body['totalBubbles'], 3)
        self.assertEqual(body['missingOcrCount'], 0)
        self.assertIn('[P01-B01] どう思ってるんだ？', body['fullText'])
        self.assertNotIn('(x:10, y:10)', body['fullText'])

        # Export with coords ON
        exp_pos = self.client.post(
            '/v1/translation/manual/export',
            headers=self.headers,
            json={'scope': 'page', 'includeCoords': True},
        )
        self.assertEqual(exp_pos.status_code, 200)
        self.assertIn('[P01-B01] (x:10, y:10) どう思ってるんだ？', exp_pos.json()['fullText'])

        # Validate partial paste (P01-B03 missing, P01-B99 unknown, P01-B02 already translated)
        pasted = '[P01-B01] Gimana menurutmu?\n[P01-B02] Kamu serius?!\n[P01-B99] Halusinasi'
        val = self.client.post(
            '/v1/translation/manual/validate',
            headers=self.headers,
            json={'scope': 'page', 'rawText': pasted, 'overwriteExisting': False},
        )
        self.assertEqual(val.status_code, 200, val.text)
        v = val.json()
        self.assertEqual(v['matchedCount'], 2)
        self.assertEqual(v['willApplyCount'], 1)
        self.assertEqual(v['skippedExistingCount'], 1)
        self.assertEqual(v['missingCount'], 1)
        self.assertEqual(v['unknownCount'], 1)
        self.assertFalse(v['allMatched'])

        # Import with overwriteExisting=False preserves r2's existing translation
        imp = self.client.post(
            '/v1/translation/manual/import',
            headers=self.headers,
            json={'scope': 'page', 'rawText': pasted, 'overwriteExisting': False},
        )
        self.assertEqual(imp.status_code, 200, imp.text)
        res = imp.json()
        self.assertEqual(res['appliedCount'], 1)
        self.assertEqual(res['skippedExistingCount'], 1)
        by_src = {d.source_region_id: d for d in main.store.document.dialogues}
        self.assertEqual(by_src[r1.id].text, 'Gimana menurutmu?')
        self.assertTrue(by_src[r1.id].auto_fit)
        self.assertEqual(by_src[r2.id].text, 'Editan manual lama')

        # Undo via manual batch undo restores original 1 dialogue
        und = self.client.post(
            '/v1/translation/manual/undo',
            headers=self.headers,
            json={'batchId': res['batchId']},
        )
        self.assertEqual(und.status_code, 200, und.text)
        self.assertEqual(len(main.store.document.dialogues), 1)
        self.assertEqual(main.store.document.dialogues[0].text, 'Editan manual lama')

        # Import with overwriteExisting=True updates both r1 and r2
        imp2 = self.client.post(
            '/v1/translation/manual/import',
            headers=self.headers,
            json={'scope': 'page', 'rawText': pasted, 'overwriteExisting': True},
        )
        self.assertEqual(imp2.status_code, 200)
        self.assertEqual(imp2.json()['appliedCount'], 2)
        by_src2 = {d.source_region_id: d.text for d in main.store.document.dialogues}
        self.assertEqual(by_src2[r1.id], 'Gimana menurutmu?')
        self.assertEqual(by_src2[r2.id], 'Kamu serius?!')

    def test_multi_page_chapter_auto_ocr_import_and_atomic_batch_undo(self):
        with TemporaryDirectory(dir=main.CACHE) as temporary:
            chapter = Chapter(Path(temporary), main.Document)
            page_ids = []
            for idx in range(2):
                src = np.full((160, 160, 3), 240 - idx * 5, np.uint8)
                g = RegionGraph.for_legacy(src, f'page_{idx + 1}.png')
                g.add(TextRegion((12, 12, 80, 48), source_text=''))
                d = main.Document(src, src.copy(), f'page_{idx + 1}.png', np.zeros((160, 160), np.uint8), region_graph=g)
                chapter.add(d)
                page_ids.append(g.page_id)
            main.store.chapter = chapter
            chapter.activate(main.store, page_ids[0], flush=False)

            # Before OCR: 2 bubbles missing OCR across chapter
            pre = self.client.post('/v1/translation/manual/export', headers=self.headers, json={'scope': 'chapter'})
            self.assertEqual(pre.status_code, 200)
            self.assertEqual(pre.json()['missingOcrCount'], 2)

            # Run local OCR job across chapter
            ocr_returns = [
                {'text': 'おはようございます', 'provider': 'manga-ocr', 'model_id': 'manga-ocr', 'device': 'cpu'},
                {'text': 'Good morning!', 'provider': 'windows-ocr', 'model_id': 'windows-ocr', 'device': 'cpu'},
            ]
            orig_recognize = main.recognize
            call_iter = iter(ocr_returns)
            main.recognize = lambda crop, cfg, cancel: next(call_iter)
            try:
                started = self.client.post('/v1/translation/manual/ocr/start', headers=self.headers, json={'scope': 'chapter'})
                self.assertEqual(started.status_code, 200, started.text)
                deadline = monotonic() + 5
                while main.store.job and main.store.job['status'] == 'running' and monotonic() < deadline:
                    sleep(0.01)
                self.assertEqual(main.store.job['status'], 'done', main.store.job)
            finally:
                main.recognize = orig_recognize

            # Export now has 0 missing OCR and contains both pages
            post = self.client.post('/v1/translation/manual/export', headers=self.headers, json={'scope': 'chapter'})
            self.assertEqual(post.status_code, 200)
            post_body = post.json()
            self.assertEqual(post_body['missingOcrCount'], 0)
            self.assertIn('[P01-B01] おはようございます', post_body['fullText'])
            self.assertIn('[P02-B01] Good morning!', post_body['fullText'])

            # Import both pages in one batch
            imp = self.client.post(
                '/v1/translation/manual/import',
                headers=self.headers,
                json={'scope': 'chapter', 'rawText': '[P01-B01] Selamat pagi\n[P02-B01] Pagi juga!'},
            )
            self.assertEqual(imp.status_code, 200, imp.text)
            imp_body = imp.json()
            self.assertEqual(imp_body['appliedCount'], 2)
            self.assertEqual(imp_body['affectedPages'], 2)
            self.assertEqual(main.store.document.dialogues[0].text, 'Selamat pagi')

            chapter.activate(main.store, page_ids[1])
            self.assertEqual(main.store.document.dialogues[0].text, 'Pagi juga!')
            chapter.activate(main.store, page_ids[0])

            # Atomic batch undo reverts BOTH pages
            und = self.client.post(
                '/v1/translation/manual/undo',
                headers=self.headers,
                json={'batchId': imp_body['batchId']},
            )
            self.assertEqual(und.status_code, 200, und.text)
            self.assertEqual(und.json()['undonePages'], 2)
            self.assertEqual(len(main.store.document.dialogues), 0)
            chapter.activate(main.store, page_ids[1])
            self.assertEqual(len(main.store.document.dialogues), 0)


if __name__ == '__main__':
    unittest.main()
