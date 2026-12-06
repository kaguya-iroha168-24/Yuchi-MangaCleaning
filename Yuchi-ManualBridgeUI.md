# Yuchi-ManualBridgeUI.md — Spesifikasi UI/UX Manual Bridge (.txt) (`06 – 06d`)

> **Cakupan:** Desain lengkap fitur **Manual Bridge (.txt)** pada layar **Translate & Typeset** (`06` – `06d` + `Components / Manual Bridge Kit` di FigCraft `Yuchi_HyperFlow_UI`, Page 1 `'Yuchi Hyper-Flow — UI/UX System'`).
> **Tujuan:** Memungkinkan penerjemahan manga lewat LLM web eksternal (Gemini / ChatGPT / Claude web) dengan ekspor `.txt` berformat tag `[P01-B01]` dan impor kembali ke kanvas dengan validasi otomatis, opsi timpa, dan dukungan Undo non-destruktif.
> **Basis Visual:** Identik dengan sistem **Yuchi Hyper-Flow v2.0** di `YuchiDesain.md` & `Yuchi-SettingUI.md` (3 permukaan flat `#0D0E11` / `#14161B` / `#1C1F26`, ikon `lucide-react` stroke `1.5px`, font `Inter` / `JetBrains Mono`, radius `8px` kontrol / `12px` panel, minimum teks `11px`, nol gradasi, nol glow, nol emoji).

---

## 0. Prinsip Inti Manual Bridge (.txt)

1. **Satu Tombol Sekunder di Inspector, Nol Scroll Tambahan.** Akses fitur diletakkan di bagian bawah tab **Translate** pada Inspector layar 03 sebagai tombol secondary lebar penuh (`Manual Bridge (.txt)`), bukan CTA merah, dan tidak menambah tinggi/scroll Inspector.
2. **Satu Modal Dua Mode (`Export` & `Import`).** Klik tombol membuka modal `560px` (tinggi adaptif maks `640px`, backdrop gelap ±70%, `Esc` menutup) dengan segmented control dua tab di bawah header. Tab aktif netral (`#1C1F26`), bukan merah.
3. **Satu CTA Vermilion (`#E5484D`) per State.**
   - Tab **Export**: `Salin ke Clipboard` (berubah sementara menjadi ceklis + `Tersalin` selama 2 detik; nonaktif saat OCR belum selesai).
   - Tab **Import**: `Terapkan ke Halaman` (menampilkan jumlah target, mis. `Terapkan ke 12 bubble`; nonaktif saat input kosong atau belum ada baris valid).
4. **Status Muted + Ikon Selalu Berpasangan.** Status OCR dan validasi impor memakai hijau muted (`#3FA66B`), kuning (`#D4A74A`), atau merah muda redup (`#E5848A`) — selalu disertai ikon Lucide `1.5px`.
5. **Non-Destruktif & Dapat Dibatalkan.** Setelah menerapkan hasil impor, modal menutup dan muncul **Toast Undo** di pojok bawah kanvas dengan ringkasan jumlah bubble terisi/dilewati serta tombol `Urungkan (Ctrl+Z)`.

---

## 1. Design Tokens & Skala (Konsisten dengan `tokens.css`)

```css
:root {
  /* 3-Level Flat Surfaces */
  --mb-bg-input:        #0D0E11; /* Kotak pratinjau .txt, textarea import, segmented well */
  --mb-bg-modal:        #14161B; /* Permukaan modal, header & footer, kartu status */
  --mb-bg-control:      #1C1F26; /* Tombol secondary, tab aktif, chip meta netral */

  /* Borders & Focus */
  --mb-border:          rgba(255, 255, 255, 0.08); /* Divider header/footer & blok instruksi */
  --mb-border-ctrl:     rgba(255, 255, 255, 0.12); /* Border tombol, textarea, preview box */
  --mb-border-modal:    rgba(255, 255, 255, 0.18); /* Border luar modal & toast */
  --mb-focus-ring:      rgba(255, 255, 255, 0.30); /* Fokus textarea (bukan merah) */

  /* Typography */
  --mb-text-primary:    #F4F3EE; /* Judul, teks bubble, label aktif */
  --mb-text-secondary:  #9C9FA9; /* Subjudul, tag [P01-B01], deskripsi */
  --mb-text-muted:      #6E7280; /* Placeholder, koordinat (x,y) redup, meta token */

  /* Accent & 3 Muted Semantic Statuses */
  --mb-cta:             #E5484D; /* HANYA 1 CTA primer per state */
  --mb-ok:              #3FA66B; /* OCR siap / Semua cocok / Terapkan selesai */
  --mb-ok-bg:           rgba(63, 166, 107, 0.10);
  --mb-warn:            #D4A74A; /* Validasi sebagian (mismatch/duplikat/kosong) */
  --mb-warn-bg:         rgba(212, 167, 74, 0.10);
  --mb-error:           #E5848A; /* Error format / ID tidak dikenali */
  --mb-error-bg:        rgba(229, 132, 138, 0.11);

  /* Neutral Controls */
  --mb-toggle-on:       #E4E5E9; /* Toggle ON netral (putih/abu, BUKAN merah) */
  --mb-toggle-on-knob:  #0D0E11;
  --mb-progress-track:  rgba(255, 255, 255, 0.08);
  --mb-progress-fill:   #C9CDD6;

  /* Metrics (4/8px Grid) */
  --mb-modal-w:         560px;
  --mb-modal-max-h:     640px;
  --mb-preview-h:       200px;
  --mb-textarea-h:      160px;
  --mb-ctrl-h:          32px;
  --mb-radius-ctrl:     8px;
  --mb-radius-modal:    12px;
}
```

---

## 2. Daftar Artboard & Tata Letak FigCraft (`06 – 06d`)

Semua frame berada di **Page 1 (`Yuchi Hyper-Flow — UI/UX System`)** tepat di bawah deretan frame Settings (`05`–`05.1g`), mulai `y = 5720`:

| ID Frame | Nama Artboard di FigCraft | Posisi `(x, y)` | Ukuran | Fokus State |
| :--- | :--- | :--- | :--- | :--- |
| `06` | `06 / Translate Inspector — Tombol Manual Bridge` | `(0, 5720)` | `1440 × 900` | Titik akses tombol `Manual Bridge (.txt)` di Inspector tab Translate |
| `06d` | `06d / Setelah Terapkan — Kanvas dengan Toast Undo` | `(1560, 5720)` | `1440 × 900` | Kanvas sesudah impor diterapkan (`12` bubble terisi, `2` dilewati + Toast Undo) |
| `06b` | `06b / Manual Bridge — Export (OCR Siap, 1P)` | `(0, 6740)` | `560 × 640` | Tab Export, scope `Halaman aktif (1P)`, semua bubble sudah di-OCR, CTA `Salin ke Clipboard` aktif |
| `06b-2` | `06b-2 / Manual Bridge — Export (OCR Berjalan, All)` | `(640, 6740)` | `560 × 640` | Tab Export, scope `Semua halaman (All)`, progress bar `OCR 4/6 · Manga OCR` + tombol `Batal`, CTA nonaktif |
| `06b-3` | `06b-3 / Manual Bridge — Export (Toggle Posisi ON)` | `(1280, 6740)` | `560 × 640` | Tab Export, toggle `Sertakan posisi piksel (x,y)` aktif (netral), pratinjau menampilkan `(x:123, y:456)` |
| `06c` | `06c / Manual Bridge — Import (Kosong)` | `(0, 7460)` | `560 × 600` | Tab Import kosong, placeholder paste + tautan `atau muat file .txt`, CTA nonaktif |
| `06c-2` | `06c-2 / Manual Bridge — Import (Validasi Sebagian, Detail Tertutup)` | `(640, 7460)` | `560 × 620` | Chip file `.txt` terpasang, ringkasan validasi otomatis (`12 cocok`, `2 tidak ditemukan`, `1 duplikat`) dengan accordion tertutup |
| `06c-3` | `06c-3 / Manual Bridge — Import (Detail Terbuka)` | `(1280, 7460)` | `560 × 640` | Accordion `Lihat detail (3)` terbuka menampilkan daftar tag bermasalah + alasan singkat |
| `06c-4` | `06c-4 / Manual Bridge — Import (Semua Cocok, Opsi Timpa ON)` | `(1920, 7460)` | `560 × 600` | Semua `14/14` bubble cocok (hijau muted), toggle `Timpa bubble yang sudah diterjemahkan` ON, CTA `Terapkan ke 14 bubble` |
| `Kit` | `Components / Manual Bridge Kit` | `(0, 8200)` | `1440 × 560` | 21 Main Components yang dipakai ulang lintas frame `06`–`06d` |

---

## 3. Spesifikasi Detail per Komponen & Flow

### A. Titik Akses di Inspector Translate (`06`)
- **Lokasi:** Bagian bawah Inspector kanan pada tab **Translate** (layar 03), di bawah blok kontrol terjemahan utama.
- **Komponen:** Tombol secondary lebar penuh (`width: 100%`, `height: 36px`, background `#1C1F26`, border `1px rgba(255,255,255,0.12)`, radius `8px`).
- **Konten:** Ikon `file-text` (`15px`, `#9C9FA9`) di kiri, label `Manual Bridge (.txt)` (`12px`, `#F4F3EE`, medium), dan ikon `chevron-right` (`14px`, `#6E7280`) di kanan.
- **Aturan:** Bukan CTA merah; tidak menambah tinggi panel atau memicu scrollbar pada Inspector.

### B. Struktur Modal Umum (`06b` – `06c-4`)
- **Dimensi:** Lebar tetap `560px`, tinggi mengikuti konten hingga maksimal `640px`, terpusat di atas backdrop gelap `rgba(0,0,0,0.70)`.
- **Header (sticky):**
  - Kiri: judul `Manual Bridge` (`15px` semibold) + subjudul `Terjemahkan lewat LLM web, lalu tempel hasilnya` (`12px` `#9C9FA9`).
  - Kanan: chip shortcut `Esc` + tombol ikon tutup (`X`).
- **Switcher Tab:** Segmented control dua segmen lebar penuh (`Export` | `Import`) di dalam well `#0D0E11`. Tab aktif memakai `#1C1F26` + teks `#F4F3EE`.

### C. Tab Export (`06b`, `06b-2`, `06b-3`)
1. **Baris Scope:**
   - Kiri: segmented control kecil `Halaman aktif (1P)` / `Semua halaman (All)`. Default mengikuti pilihan scope di top bar kanvas.
   - Kanan: chip meta netral dalam font `JetBrains Mono` (`Page 07 · 14 bubble` atau `11 halaman · 148 bubble`).
2. **Baris Status OCR (1 baris ringkas, 3 state):**
   - **Siap (`06b`, `06b-3`):** Ikon ceklis hijau muted (`#3FA66B`) + `Semua bubble sudah punya teks OCR`.
   - **Ada yang belum:** Ikon info (`#9C9FA9`) + `6 bubble belum di-OCR. OCR lokal akan dijalankan otomatis (Manga OCR)`.
   - **Sedang berjalan (`06b-2`):** Progress bar tipis `3px` + teks mono `OCR 4/6 · Manga OCR` + tombol `Batal` (ghost).
3. **Baris Opsi Posisi Piksel:**
   - Kiri: label `Sertakan posisi piksel (x,y)` + deskripsi `11px` `#6E7280`: `Menambah token. Diabaikan otomatis saat import`.
   - Kanan: toggle netral (default `OFF`; saat `ON` berwarna `#E4E5E9` dengan knob `#0D0E11`, bukan merah).
4. **Kotak Pratinjau `.txt` (scroll internal, tinggi `200px`, `#0D0E11`):**
   - **Blok Instruksi:** Header terkelompok dengan label kecil `Instruksi · Natural Santai` (mengikuti preset prompt aktif) + aturan agar LLM tidak mengubah tag ID `[Pxx-Bxx]`.
   - **Daftar Baris:** Format `[P01-B01] teks` dalam `JetBrains Mono 12px` — tag berwarna abu terang (`#9C9FA9`), teks sumber berwarna `#F4F3EE`. Jika toggle posisi `ON` (`06b-3`), tampilkan `(x:123, y:456)` dengan warna `#6E7280` setelah tag.
   - **Penghitung Sudut Bawah:** `14 bubble · ±420 token` atau `148 baris · ±4,2k token` (`11px` mono).
5. **Footer Export:**
   - Kiri: teks bantu `11px` `#6E7280`: `Tempel ke Gemini web, lalu kembali ke tab Import`.
   - Kanan: tombol secondary `Simpan .txt` (ikon `download`) + tombol primer Vermilion `Salin ke Clipboard` (ikon `copy`). Saat OCR berjalan (`06b-2`), kedua tombol ekspor dinonaktifkan dengan tooltip penjelasan. Setelah disalin, tombol primer berubah menjadi ceklis + `Tersalin` selama `2s`.

### D. Tab Import (`06c`, `06c-2`, `06c-3`, `06c-4`)
1. **Input Dua Cara (Textarea + File `.txt`):**
   - Textarea besar (tinggi `160px`, `#0D0E11`, `JetBrains Mono 12px`) dengan placeholder `Tempel jawaban dari LLM di sini` + ikon `clipboard-paste`.
   - Di sudut kanan atas/bawah area input: tombol ghost `atau muat file .txt`.
   - Bila file dimuat (`06c-2`), tampilkan chip nama file + ukuran (mis. `ch12_translated.txt · 4,8 KB`) beserta tombol hapus (`X`).
2. **Validasi Otomatis (muncul seketika saat ada teks, tanpa tombol ekstra):**
   - **Baris Ringkasan Status:**
     - Sebagian cocok (`06c-2`, `06c-3`): ikon peringatan kuning (`#D4A74A`) + `12 cocok · 2 ID tidak ditemukan · 1 duplikat` + pemicu accordion `Lihat detail (3)`.
     - Semua cocok (`06c-4`): ikon ceklis hijau muted (`#3FA66B`) + `Semua 14 bubble cocok & siap diterapkan`.
   - **Detail Accordion (`06c-3`):** Saat dibuka, menampilkan daftar ringkas baris bermasalah beserta alasan singkat (mis. `[P07-B99] ID tidak ada di halaman aktif`, `[P07-B04] Duplikat — baris terakhir yang dipakai`, `[P07-B11] Teks kosong`).
3. **Opsi Timpa:**
   - Satu baris toggle `Timpa bubble yang sudah diterjemahkan` (default `OFF`, toggle ON netral `#E4E5E9`). Saat `OFF`, bubble yang sudah memiliki terjemahan dilewati dan tidak tertimpa.
4. **Footer Import:**
   - Kiri: info scope aktif atau jumlah yang akan dilewati (mis. `2 bubble sudah terisi akan dilewati` saat toggle timpa `OFF`).
   - Kanan: tombol `Batal` (ghost) + tombol primer Vermilion `Terapkan ke N bubble` (nonaktif pada state kosong `06c`).

### E. State Pasca-Terapkan & Undo (`06d`)
- Modal menutup otomatis setelah tombol `Terapkan` diklik.
- Teks terjemahan langsung terpasang pada bubble di kanvas dan diperbarui di Inspector Translate.
- **Toast Undo** muncul di pojok kanan bawah kanvas: ikon ceklis hijau muted + `12 bubble diterapkan · 2 dilewati` + tombol `Urungkan (Ctrl+Z)` + tombol tutup.

---

## 4. Shared Main Components (`Components / Manual Bridge Kit`)

Seluruh 9 artboard (`06`–`06d`) me-reuse 21 Main Components dari `Components / Manual Bridge Kit` di Page 1 (`y = 8200`):

- **Entry & Navigation:** `MB/InspectorEntryBtn`, `MB/TabSwitcher` (Export/Import), `MB/ScopeSegmented` (1P/All), `MB/MetaChip`
- **Export States:** `MB/OcrStatus/Ready`, `MB/OcrStatus/Running`, `MB/OcrStatus/NeedOcr`, `MB/ToggleRow`, `MB/PreviewHeader`, `MB/PreviewRow`, `MB/PreviewRowPos`
- **Import States:** `MB/FileChip`, `MB/ValidationSummary/Warn`, `MB/ValidationSummary/Ok`, `MB/ValidationDetailRow`
- **Actions & Feedback:** `MB/Btn/Primary`, `MB/Btn/PrimaryCopied`, `MB/Btn/Secondary`, `MB/Btn/Ghost`, `MB/ToastUndo`

---

## 5. Daftar Periksa Kepatuhan Desain

- [x] Permukaan flat `#0D0E11` / `#14161B` / `#1C1F26` dengan border `1px` opacity rendah
- [x] `Inter` untuk UI & `JetBrains Mono` khusus tag `[P01-B01]`, koordinat `(x,y)`, token, dan metrik
- [x] Radius `8px` pada kontrol dan `12px` pada panel/modal/toast, grid `4/8px`
- [x] Ikon `Lucide` stroke `1.5px`, nol emoji, nol glow, nol gradasi, nol outline hijau
- [x] Teks minimum `11px` di seluruh komponen
- [x] Vermilion `#E5484D` hanya dipakai untuk satu CTA primer per state (`Salin ke Clipboard` / `Terapkan ke N bubble`)
