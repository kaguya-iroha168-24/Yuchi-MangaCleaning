# YuchiVers

**Local-first Desktop Studio for Manga Cleaning, Digital Image Processing, and Scanlation**  
Created by **Bagas**

YuchiVers adalah aplikasi desktop Windows berbasis **Tauri 2 + React 19 + TypeScript + FastAPI (Python) + ONNX Runtime** yang dirancang untuk membersihkan, mengekstrak, menerjemahkan, dan menata ulang teks pada halaman manga secara cepat, presisi, dan mengutamakan pemrosesan lokal (*local-first*).

---

## Fitur Utama

### 1. Pengolahan Citra Digital (100% Lokal / Offline)
- **Deteksi Balon & Teks Otomatis:**
  - **Shima V1 (YOLO)** untuk deteksi balon percakapan (*speech bubble*) dan teks bebas/narasi.
  - **Ogkalu ONNX (`detector-v4-s_int8`)** untuk mode *Text only* dan isolasi huruf di dalam balon.
  - **OpenCV fallback** apabila akselerasi GPU tidak tersedia.
- **Masking & Inpainting Presisi:**
  - **LaMa ONNX** lokal untuk rekonstruksi arsiran (*screentone*) dan efek suara (SFX).
  - **OpenCV (Telea / Navier-Stokes)** dan *White Fill* untuk balon bersih.
  - Alat koreksi interaktif: **Spot Brush**, **Bubble Touch-up (`W`)**, **Kotak Manual (`L`)**, **Mask Eraser (`E`)**, mode inspeksi **Raw / Mask / Clean / Final**, serta **Undo/Redo** penuh.

### 2. OCR, Terjemahan & Manual Bridge
- **OCR Lokal:** **Manga OCR** (Jepang), **PP-OCRv4 English** (`det + rec` via ONNX Runtime dengan pra-pemrosesan balon gelap & pembersihan tepi), serta **Windows OCR** sebagai fallback.
- **Terjemahan API:** Mendukung **Gemini**, **OpenAI**, dan **DeepSeek** dengan preset gaya bahasa, editor prompt kustom, dan penguji kalimat langsung.
- **Manual Bridge (`.txt`):** Jalur alternatif *copy-paste* berbasis ID stabil (`[P01-B01]`) untuk halaman aktif atau seluruh chapter saat kuota API habis, lengkap dengan *import* balik dan *Undo* satu klik.

### 3. Tipografi, Manajemen Chapter & Ekspor
- **Live Typesetting:** Auto-Fit teks di dalam balon, 5 slot preset tipografi, dukungan unggah font `.ttf`/`.otf`, dan pratinjau langsung di kanvas.
- **Alur Kerja Multi-Halaman:** Buka berkas tunggal, folder chapter, arsip **`.cbz` / `.pdf`**, atau proyek **`.mangaclean`**.
- **Ekspor Resolusi Asli:** Flat **`.png` / `.jpg`**, paket **`.cbz` / `.pdf` / `.zip`**, serta file berlapis untuk editor eksternal (**Krita `.ora`** & **Layered `.psd`**).

---

## Arsitektur & Struktur Folder

```text
Yuchi Labs Tauri/
├─ src/                     # Frontend React 19 + TypeScript + Vite 7 (Home v3, Settings, Canvas, Inspector)
├─ src-tauri/               # Desktop shell Rust (Tauri 2: window lifecycle, IPC, backend launcher)
├─ engine/                  # Mesin backend Python (ditambahkan ke PYTHONPATH)
│  ├─ backend/              # Server FastAPI + Uvicorn (routes, workflow, telemetry, translation, export)
│  └─ mangaclean/           # Modul inti PCD (core inpainting/masking & services deteksi/OCR/typesetting)
├─ resources/               # Aset & bobot model lokal
│  ├─ models/               # Model ONNX lokal (lama, ogkalu, ppocr_v4_en) — tidak di-commit ke Git
│  ├─ configs/              # Konfigurasi lokal (ocr.json, detection.json)
│  └─ assets/               # Ikon & aset pendukung proyek
├─ scripts/                 # Worker inferensi terisolasi & skrip build/staging rilis Windows
├─ tests/                   # 129 unit test frontend (Node) + unit test backend (Python unittest)
├─ docs/                    # Dokumentasi proyek
│  ├─ design/               # PRD & spesifikasi UI (Home v3, Settings, Manual Bridge)
│  └─ papers/               # Dokumen akademik Pengolahan Citra Digital
├─ releases/                # Paket rilis desktop lokal siap pakai (YuchiVers.exe)
├─ outputs/                 # Output runtime lokal (exports/ & projects/)
├─ YuchiVers.lnk            # Shortcut cepat ke YuchiVers.exe terbaru
└─ Start-YuchiVers-Dev.cmd  # Launcher mode pengembangan
```

---

## Cara Menjalankan

### A. Menjalankan Rilis Lokal (Siap Pakai)
Cukup klik dua kali **`YuchiVers.lnk`** di root folder, atau jalankan **`YuchiVers.exe`** di dalam folder rilis yang tercatat pada `.cache/latest-release.json`.
- Tidak memerlukan terminal, Vite, atau Cargo saat dijalankan.
- Pertahankan folder `runtime/` tetap berdampingan dengan `YuchiVers.exe`.

### B. Mode Pengembangan (Development) & Setup Setelah `git clone`
Repositori Git hanya berisi kode sumber (~9–11 MB) tanpa `node_modules`, `.venv-standalone`, atau bobot model di `resources/models/`, dan **`requirements.txt` tidak mengunduh PyTorch** (hanya backend FastAPI + ONNX Runtime).

Setelah melakukan `git clone` ke folder baru, jalankan langkah berikut:
1. **Install dependensi frontend (`node_modules`):**
   ```powershell
   npm install
   ```
2. **Buat virtual environment Python backend & install `requirements.txt` (tanpa PyTorch):**
   ```powershell
   python -m venv .venv-standalone
   .\.venv-standalone\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. **Sediakan model ONNX lokal (`resources/models/`):**
   Folder `resources/models/` (`lama`, `ogkalu`, `ppocr_v4_en`, ~129 MB) tidak di-commit ke Git. Salin folder `resources/models/` dari workspace utama ke hasil clone agar deteksi teks ONNX, PP-OCRv4, dan LaMa inpainting berjalan.
4. *(Opsional jika pindah PC/lokasi)* Periksa path interpreter & checkpoint AI eksternal di `resources/configs/detection.json` (`Shima V1` / YOLO) dan `resources/configs/ocr.json` (`Manga OCR`).
5. **Jalankan mode development:**
   ```powershell
   .\Start-YuchiVers-Dev.cmd
   ```
   Launcher akan mengarahkan `CARGO_HOME`, `RUSTUP_HOME`, `CARGO_TARGET_DIR`, dan cache sementara ke `.cache/` lokal workspace lalu membuka jendela desktop Tauri.

> **Estimasi ruang disk di hasil clone:** `git clone` saja ~11 MB · setelah `npm install` + `.venv-standalone` + `resources/models` ~540 MB · jika ditambah kompilasi penuh Rust (`src-tauri/target`) ~2,1 GB.

---

## Pengujian & Verifikasi

Jalankan perintah berikut dari root workspace:

```powershell
# 1. TypeScript check & production frontend build
npm run build

# 2. Frontend unit tests (129 tests)
node --experimental-vm-modules --test tests/*.test.mjs

# 3. Backend Python unit tests
.\.venv-standalone\Scripts\python.exe -m unittest tests\test_manual_bridge.py tests\test_ocr_preprocessing_and_ppocr.py tests\test_p0_p1_regressions.py tests\test_release_staging.py
```

---

## Build & Staging Rilis Desktop

Untuk mem-build ulang `YuchiVers.exe` dan memperbarui `YuchiVers.lnk`:

```powershell
# Build Rust + Frontend + stage rilis baru ke releases/
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_release.ps1

# Stage ulang tanpa kompilasi Rust ulang
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_release.ps1 -SkipBuild
```

> **Catatan Rilis Lokal:** Paket di `releases/` adalah *local-machine release* yang menyertakan runtime Python API dan model ONNX lokal (`resources/models/`), sementara interpreter/checkpoint eksternal yang tercantum di `RELEASE_MANIFEST.json` tetap diakses secara *read-only*. Informasi lisensi komponen pihak ketiga tersedia di [THIRD_PARTY_SOURCE.md](THIRD_PARTY_SOURCE.md).

---

## Penulis & Lisensi

- **Author:** Bagas
- **Proyek:** YuchiVers (Tauri Desktop Studio)
- Lihat [THIRD_PARTY_SOURCE.md](THIRD_PARTY_SOURCE.md) untuk atribusi pustaka & model pihak ketiga.
