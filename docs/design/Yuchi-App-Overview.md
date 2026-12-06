# Yuchi — Dokumentasi Lengkap Aplikasi & Tech Stack

> **Nama Produk:** Yuchi — Digital Image Processing (`Yuchi Labs — MangaClean Atelier`)  
> **Lokasi Workspace:** `E:\BagassZx\Yuchi-Diagnostics\Yuchi`  
> **Jenis Aplikasi:** Aplikasi desktop lokal (*local-first*) untuk deteksi balon/teks manga, OCR, pembersihan/inpainting gambar, penerjemahan AI, typesetting, dan ekspor multi-format.

---

## 1. Gambaran Umum & Arsitektur

Yuchi adalah aplikasi desktop **3-lapisan** yang menggabungkan shell native ringan, antarmuka web modern, dan mesin pemrosesan gambar/AI lokal di Python:

```mermaid
flowchart LR
  U["Desktop Window (Tauri 2 · Rust)"] --> FE["Frontend (React 19 + TypeScript + Vite 7)"]
  FE <-->|"REST API + WebSocket (127.0.0.1 dynamic port)"| BE["Backend (Python FastAPI + Uvicorn)"]
  BE --> CV["CV / AI Pipeline (OpenCV 5 + ONNX Runtime + Pillow + LaMa / Ogkalu / Shima / MangaOCR)"]
```

- **Desktop Shell (`src-tauri/`):** Mengelola jendela native Windows (`1440×900`, min `940×590`), keamanan CSP, dan meluncurkan proses backend Python secara otomatis pada port loopback dinamis (`127.0.0.1`) dengan autentikasi token sesi. Saat aplikasi ditutup, shell mematikan proses backend miliknya secara bersih.
- **Frontend (`src/`):** SPA berbasis React 19 + Konva canvas untuk manipulasi *dual-canvas* (Original vs Translated), bounding box interaktif, kuas masking/healing, dan live typesetting.
- **Backend (`backend/` & `mangaclean/`):** Server FastAPI lokal yang menangani pemrosesan gambar resolusi asli (*native-resolution*), pipeline deteksi, inpainting, OCR offline, penerjemahan LLM, manajemen chapter, serta ekspor ke berbagai format.

---

## 2. Daftar Lengkap Framework & Teknologi

### 2.1 Desktop Shell (Native)
| Teknologi | Versi / Detail | Fungsi |
|---|---|---|
| **Tauri** | `^2.0.0` (Rust edition `2021`) | Pembungkus aplikasi desktop native (pengganti PySide6) |
| **tauri-build** | `2` | Build system Tauri |
| **serde / serde_json / uuid** | `1` | Serialisasi IPC & pembuatan token/ID unik |

### 2.2 Frontend (UI & Canvas)
| Teknologi | Versi | Fungsi |
|---|---|---|
| **React** & **React DOM** | `^19.0.0` | Framework UI utama |
| **TypeScript** | `^5.6.0` | Type-checking ketat (`npm run typecheck`) |
| **Vite** | `^7.0.0` | Bundler & dev server (`npm run dev` / `npm run build`) |
| **Tailwind CSS** + `@tailwindcss/vite` | `^4.0.0` | Utility-first styling |
| **Konva** & **react-konva** | `^10.0.0` / `^19.0.0` | Rendering kanvas 2D interaktif (zoom, pan, bounding box, brush mask, text overlay) |
| **Lucide React** | `^0.468.0` | Set ikon vektor konsisten |
| **@radix-ui/react-tooltip** | `^1.2.8` | Tooltip aksesibel |

### 2.3 Backend & Mesin AI / Computer Vision (Python)
| Teknologi | Versi (`requirements.txt`) | Fungsi |
|---|---|---|
| **FastAPI** | `>=0.115,<1` | REST API lokal & manajemen job asinkron |
| **Uvicorn** | `>=0.30,<1` | ASGI server loopback |
| **WebSockets** | `>=13,<17` | Progres real-time & sinkronisasi status job |
| **python-multipart** & **httpx** | `>=0.0.9` / `>=0.27` | Upload file & client HTTP (koneksi ke LLM provider) |
| **OpenCV (`opencv-python-headless`)** | `>=5,<6` | Pemrosesan citra, mask, kontur, dan inpainting fallback |
| **ONNX Runtime** | `1.31.1` | Eksekusi model AI lokal (CPU / CUDA GPU dengan auto-fallback ke CPU) |
| **NumPy** | `>=2,<3` | Operasi matriks piksel |
| **Pillow** | `13.0.0` | Manipulasi gambar, komposisi layer, ekspor |
| **fontTools** | `>=4.50,<5` | Pembacaan & manajemen katalog font sistem/custom |

---

## 3. Pipeline Fitur Utama

1. **Deteksi Teks & Balon (`Bubble` & `Text only` mode):**
   - Mendukung **Shima V1**, **Ogkalu ONNX** (deteksi teks bebas/kompleks), dan fallback **OpenCV**.
   - Mendukung penyesuaian *crop* dan arah baca (*reading direction*) per region.
2. **OCR Offline:**
   - **Manga OCR** lokal (CPU/GPU) untuk mengekstrak teks Jepang per balon/region dengan tahap review sebelum menimpa teks manual.
3. **Cleaning & Inpainting (Non-Destruktif):**
   - Gambar sumber (*original*) selalu terpisah dari piksel kerja (*working*).
   - Mendukung **LaMa ONNX** lokal, **OpenCV Telea**, kuas manual (*Spot Clean / Mask Add & Erase / Pure Paint / Restore Raw*), serta undo/redo berbasis patch.
4. **Penerjemahan Kontekstual (`backend/translation.py`):**
   - Terintegrasi dengan API LLM (seperti Google Gemini dan provider lain) dengan dukungan glosarium, konteks karakter, dan preset prompt.
5. **Live Typesetting (`src/components/Typography.tsx` & `src/ui/typography.ts`):**
   - Auto-fit ukuran font di dalam balon, pengaturan font family (`fonttools`), weight/italic, alignment, line height, stroke/outline, serta deteksi overflow.
6. **Manajemen Proyek & Ekspor (`backend/export_studio.py`):**
   - Format proyek **`.mangaclean`** (v1–v4) dengan *verified save* (tulis lalu verifikasi reload).
   - Ekspor resolusi penuh (bukan screenshot kanvas) ke **PNG**, **JPEG (q95)**, **CBZ / ZIP**, **PDF**, **Krita (`.ora`)**, dan **Layered PSD**.

---

## 4. Struktur Direktori Kodebase

| Folder / File | Isi & Tanggung Jawab |
|---|---|
| `src/` | Kode frontend React + TypeScript (`App.tsx`, `api.ts`, `components/`, `design/`, `ui/`, `utils/`) |
| `src-tauri/` | Konfigurasi & source Rust Tauri 2 (`Cargo.toml`, `tauri.conf.json`, `src/`, `icons/`) |
| `backend/` | Server FastAPI (`main.py`, `workflow.py`, `translation.py`, `chapter_routes.py`, `export_studio.py`, `system_telemetry.py`) |
| `mangaclean/` | Core algoritma pembersihan & layanan bebas-Qt (`core/`, `services/`) |
| `models/` | Bobot/aset model lokal (`lama/`, `ogkalu/`) |
| `configs/` | Konfigurasi deteksi & OCR (`detection.json`, `ocr.json`) |
| `tests/` & `scripts/` | Pengujian workflow API, regresi migrasi, paritas Shima, dan skrip build/release |
| `outputs/` & `.cache/` | Hasil proyek/ekspor serta cache lokal WebView, Cargo, npm, dan pip |
| `YuchiDesain.md` & `Yuchi-SettingUI.md` | Spesifikasi desain UI/UX **Yuchi Hyper-Flow v2.0** |

---

## 5. Cara Menjalankan & Build Lokal

- **Mode Pengembangan (Desktop Tauri):**
  - Jalankan `Start-Yuchi-Dev.cmd` atau `Start-Yuchi-Tauri.cmd` (mengatur `CARGO_HOME`, `RUSTUP_HOME`, dan cache lokal ke workspace).
- **Rilis Lokal Windows:**
  - Buka **`MangaClean.lnk`** di root workspace (atau `MangaClean.exe` di folder rilis yang tercatat pada `.cache/latest-release.json`).
- **Verifikasi Frontend:**
  ```powershell
  npm run typecheck
  npm run build
  ```
