import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

import cv2
import numpy as np

from mangaclean.services.ocr import (
    AutoOCRProvider,
    OCRUnavailable,
    PPOCRv4EnglishProvider,
    WindowsOCRProvider,
    clean_bubble_border_safe,
    is_dark_bubble,
    normalize_ocr_text,
    ocr_config,
    preprocess_ocr_crop,
)


class OcrPreprocessingAndPPOCRv4Tests(unittest.TestCase):
    def test_dark_bubble_auto_invert_before_padding(self):
        # White text on dark background (black bubble)
        dark = np.full((80, 220, 3), 18, dtype=np.uint8)
        cv2.putText(dark, 'HELLO', (24, 54), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (245, 245, 245), 3, cv2.LINE_AA)
        self.assertTrue(is_dark_bubble(cv2.cvtColor(dark, cv2.COLOR_BGR2GRAY)))

        prepared, meta = preprocess_ocr_crop(dark, pad=14, clean_border=True)
        self.assertTrue(meta['inverted'])
        # Background after invert + padding should be bright (> 200) and text strokes dark (< 60)
        self.assertGreater(float(np.median(prepared)), 200.0)
        self.assertLess(float(np.min(prepared)), 60.0)

        # Standard black text on white bubble must NOT be inverted
        light = np.full((80, 220, 3), 250, dtype=np.uint8)
        cv2.putText(light, 'HELLO', (24, 54), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (15, 15, 15), 3, cv2.LINE_AA)
        self.assertFalse(is_dark_bubble(cv2.cvtColor(light, cv2.COLOR_BGR2GRAY)))
        _, light_meta = preprocess_ocr_crop(light, pad=14, clean_border=True)
        self.assertFalse(light_meta['inverted'])

    def test_safe_border_cleaning_removes_frame_without_clipping_edge_letter(self):
        crop = np.full((100, 180, 3), 255, dtype=np.uint8)
        # Draw a long black bubble border along the entire left & top perimeter
        cv2.line(crop, (0, 0), (0, 99), (10, 10, 10), 2)
        cv2.line(crop, (0, 0), (179, 0), (10, 10, 10), 2)
        # Draw a compact letter touching the right edge (x+cw == 180) that MUST NOT be clipped
        cv2.rectangle(crop, (162, 35), (179, 62), (15, 15, 15), -1)

        cleaned = clean_bubble_border_safe(crop)
        # Perimeter frame on left/top should be whitened
        self.assertGreater(int(cleaned[50, 0, 0]), 240)
        self.assertGreater(int(cleaned[0, 90, 0]), 240)
        # Compact edge-touching letter on right must remain intact (dark)
        self.assertLess(int(cleaned[48, 170, 0]), 40)

    def test_normalize_ocr_text_rejoins_hyphenation_and_fullwidth_ellipsis(self):
        self.assertEqual(normalize_ocr_text('CIVILI-\nZATION'), 'CIVILIZATION')
        self.assertEqual(normalize_ocr_text('UNDER-\nSTAND THEM'), 'UNDERSTAND THEM')
        self.assertEqual(normalize_ocr_text('．．．．．'), '.....')
        self.assertEqual(normalize_ocr_text('WHAT  IS   THIS ?'), 'WHAT IS THIS?')
        # Japanese text must stay intact
        self.assertEqual(normalize_ocr_text('みんなの驚き'), 'みんなの驚き')

    def test_ppocr_v4_en_reads_english_and_dark_bubble_via_onnx(self):
        cfg = ocr_config()
        model_dir = Path(cfg['ppocr_model_directory'])
        if not (model_dir / 'ch_PP-OCRv4_det_infer.onnx').is_file():
            self.skipTest('PP-OCRv4 ONNX models not installed')

        # Light bubble
        light = np.full((90, 320, 3), 255, dtype=np.uint8)
        cv2.putText(light, 'TOMATO SOUP', (18, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (15, 15, 15), 3, cv2.LINE_AA)
        res = PPOCRv4EnglishProvider().recognize(light, cfg, Event())
        self.assertEqual(res['provider'], 'ppocr_v4_en')
        self.assertIn('TOMATO', res['text'].upper())
        self.assertIn('SOUP', res['text'].upper())

        # Dark bubble (white text on black)
        dark = np.full((90, 320, 3), 15, dtype=np.uint8)
        cv2.putText(dark, 'READ HIS MIND', (16, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.15, (245, 245, 245), 3, cv2.LINE_AA)
        res_dark = PPOCRv4EnglishProvider().recognize(dark, cfg, Event())
        self.assertTrue(res_dark['preprocess']['inverted'])
        self.assertIn('READ', res_dark['text'].upper())
        self.assertIn('MIND', res_dark['text'].upper())

    def test_auto_ocr_preserves_windows_ocr_fallback_when_ppocr_unavailable(self):
        crop = np.full((80, 200, 3), 255, dtype=np.uint8)
        cv2.putText(crop, 'HELLO', (20, 55), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (10, 10, 10), 2, cv2.LINE_AA)
        cfg = dict(ocr_config(), provider='auto', ppocr_model_directory='models/__nonexistent_ppocr__')
        with patch.object(
            WindowsOCRProvider,
            'recognize',
            return_value={'text': 'HELLO WORLD', 'provider': 'windows_ocr', 'model_id': 'windows_ocr', 'device': 'cpu'},
        ) as win_mock:
            res = AutoOCRProvider().recognize(crop, cfg, Event())
        win_mock.assert_called_once()
        self.assertEqual(res['provider'], 'windows_ocr')
        self.assertEqual(res['text'], 'HELLO WORLD')
        self.assertEqual(res['routing']['lightweight_engine'], 'windows_ocr')


if __name__ == '__main__':
    unittest.main()
