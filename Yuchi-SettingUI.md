# Yuchi-SettingUI.md — Spesifikasi UI/UX Yuchi Settings (`05.1 – 05.1g`)

> **Cakupan:** Desain final Settings Yuchi yang di-ACC (`05.1` – `05.1g` di FigCraft `Yuchi_HyperFlow_UI`).
> **Arsitektur:** Satu dialog **satu kolom (`560×640`)** tanpa sidebar, tanpa tab, dan tanpa pencarian global, ditambah **2 sub-dialog kecil terpisah (`520×540`)** untuk **Editor prompt** dan **Atur pintasan**.
> **Basis Visual:** Identik dengan sistem **Yuchi Hyper-Flow v2.0** di `YuchiDesain.md` (3 permukaan flat `#0D0E11` / `#14161B` / `#1C1F26`, ikon `lucide-react` stroke `1.5px`, min `11px`, nol gradasi, nol glow, nol emoji).

---

## 0. Prinsip Inti Settings

1. **Zero-Navigation Overhead.** Tidak ada sidebar kategori, tidak ada tab, tidak ada pencarian di dialog utama. Seluruh pengaturan dapat dijangkau dalam maksimal **1–2× scroll**, dan section **Terjemahan** (paling sering dipakai) terlihat penuh **tanpa scroll**.
2. **Satu CTA Vermilion (`#E5484D`).** Warna merah Vermilion hanya dipakai untuk tombol **Simpan** di footer (dan border `#E5848A` khusus state error nyata API Key). Fokus input memakai ring putih 30% (`rgba(255,255,255,0.30)`).
3. **Satu Sumber Status API Key.** Tidak ada toast hasil tes dan tidak ada banner hijau `"Saved..."` di bawah field. Status koneksi, latensi, atau penyebab gagal tampil sebagai **satu chip** di kanan label `API Key`.
4. **Progressive Disclosure via Accordion & Sub-Dialog.** Pengaturan jarang dipakai dilipat di accordion **Lanjutan** (default tertutup). Editing teks panjang (**Editor prompt**) dan tabel pintasan (**Atur pintasan**) dibuka sebagai **sub-dialog kecil terpisah (`520×540`)** agar dialog utama tetap ringan dan bebas scroll panjang.

---

## 1. Design Tokens & Skala (Konsisten dengan `tokens.css`)

```css
:root {
  /* 3-Level Flat Surfaces */
  --set-bg-input:       #0D0E11; /* Well input, dropdown, segmented well, textarea */
  --set-bg-dialog:      #14161B; /* Permukaan dialog, header & footer sticky */
  --set-bg-control:     #1C1F26; /* Tombol secondary, segmen aktif, hover baris */

  /* Borders & Focus */
  --set-border:         rgba(255, 255, 255, 0.08); /* Divider section & header/footer */
  --set-border-ctrl:    rgba(255, 255, 255, 0.12); /* Border input, dropdown, tombol */
  --set-border-dialog:  rgba(255, 255, 255, 0.18); /* Border luar dialog */
  --set-focus-ring:     rgba(255, 255, 255, 0.30); /* Fokus input & rebind pintasan (BUKAN merah) */

  /* Typography */
  --set-text-primary:   #F4F3EE;
  --set-text-secondary: #9C9FA9;
  --set-text-muted:     #6E7280;

  /* Accent & 3 Muted Semantic Statuses */
  --set-cta:            #E5484D; /* HANYA untuk tombol Simpan */
  --set-ok:             #3FA66B;
  --set-ok-bg:          rgba(63, 166, 107, 0.10);
  --set-warn:           #D4A74A; /* Titik "belum disimpan" */
  --set-error:          #E5848A; /* Error nyata API Key (401/403/timeout) */
  --set-error-bg:       rgba(229, 132, 138, 0.11);

  /* Neutral Controls */
  --set-toggle-on:      #E4E5E9;
  --set-toggle-on-knob: #0D0E11;
  --set-progress-fill:  #C9CDD6;

  /* Metrics (4/8px Grid) */
  --set-dialog-w:       560px;
  --set-dialog-max-h:   640px;
  --set-subdialog-w:    520px;
  --set-subdialog-h:    540px;
  --set-ctrl-h:         32px;
  --set-row-gap:        12px;
  --set-section-gap:    20px;
  --set-radius-ctrl:    8px;
  --set-radius-dialog:  12px;
}
```

### Tipografi & Ikon
- **UI Font:** `Inter` / `Geist`, **sentence case** (`Terjemahan`, `Engine`, `Tampilan & Ekspor`, `Lanjutan`). Tanpa penomoran (`1. ...`) dan tanpa uppercase tracking lebar.
- **Mono Font:** `JetBrains Mono` / `Liberation Mono` — khusus untuk masked API key (`AQ.A••••••••r3Ow`), latensi (`142ms`), nama model (`gemini-2.5-flash-lite`), VRAM/ukuran (`1.2 GB VRAM · 84 MB`), path folder, token count (`148 token`), variabel (`{source}`), dan shortcut chip (`Ctrl+↵`, `Esc`).
- **Minimum ukuran teks:** `11px` (caption, meta, chip). Kontrol & label `12px`, judul section `13px` semibold, judul sub-dialog `14px` semibold.
- **Ikon:** `lucide-react` stroke `1.5px` (`14–16px`), warna netral. Nol emoji.

---

## 2. Struktur Dialog Utama (`560×640`)

```
┌──────────────────────────────────────────────────────────┐
│ STICKY HEADER (48px)                                     │
│ [Yuchi Seal] Pengaturan                              [×] │
├──────────────────────────────────────────────────────────┤
│ SCROLL BODY (max 540px, padding 16px 20px, inner 520px)  │
│                                                          │
│  1. Terjemahan        (terlihat penuh tanpa scroll)      │
│  ───────────────────  (divider 1px, gap 20px)            │
│  2. Engine            [● GPU terdeteksi]                 │
│  ───────────────────                                     │
│  3. Tampilan & Ekspor (4 baris seragam 40px)             │
│  ───────────────────                                     │
│  4. ▾ Lanjutan        (accordion tertutup by default)    │
│                                                          │
├──────────────────────────────────────────────────────────┤
│ STICKY FOOTER (52px)                                     │
│ ● 2 perubahan belum disimpan   [Batal Esc] [Simpan ⌃↵]   │
└──────────────────────────────────────────────────────────┘
```

### Sticky Header (`48px`)
- Kiri: Yuchi Seal (`22×22`) + `"Pengaturan"` (`13px` semibold). Tanpa ikon sparkle merah.
- Kanan: Tombol tutup (`32×32`, Lucide `X 16px`).

### Sticky Footer (`52px`)
- Kiri — indikator status simpan:
  - **Bersih (tidak ada perubahan):** ikon `Check 14px` `#3FA66B` + `"Semua perubahan tersimpan"` (`12px` muted). Tombol `Simpan` **nonaktif** (`opacity: 0.50`, background `#1C1F26`).
  - **Ada perubahan:** titik `6px` `#D4A74A` + `"N perubahan belum disimpan"` (`12px` `#9C9FA9`). Tombol `Simpan` **aktif** (flat Vermilion `#E5484D`).
- Kanan:
  - `Batal` (`Button/Ghost` + chip netral `Esc`)
  - `Simpan` (`Button/Primary` + chip netral `Ctrl+↵`)

---

## 3. Spesifikasi 4 Section Dialog Utama

### 3.1 Section 1 — Terjemahan (`05.1`, `05.1a`, `05.1b`)
*Seluruh isi section ini muat 100% di viewport atas tanpa scroll.*

1. **Baris 1 — Penyedia & Bahasa target (1 baris, gap `12px`):**
   - Kiri (`328px`): Segmented control **Penyedia** (`Gemini` | `OpenAI` | `Anthropic` | `Lokal`, tinggi `32px`). Item aktif `#1C1F26` + teks `#F4F3EE`.
   - Kanan (`180px`): Dropdown searchable **Bahasa target** (`Indonesia (ID)`, tinggi `32px`).
2. **Baris 2 — API Key (1 baris field + status chip + Test):**
   - Header baris: label `"API Key"` (`11px` muted) di kiri + **1 chip status** di kanan:
     | State | Frame | Tampilan Chip | Field Border | Tombol `Test` |
     |---|---|---|---|---|
     | **Terhubung** | `05.1` | `● Terhubung · 142ms` (`#3FA66B`) | Netral `1px` (`#FFFFFF1F`) | Aktif (secondary) |
     | **Menguji** | *(runtime)* | Spinner `Loader2` + `Menguji...` | Netral `1px` | Disabled |
     | **Kosong** | `05.1a` | `Belum diisi` (abu netral) | Fokus: ring putih 30% (`#FFFFFF4D`) | Disabled (`opacity: 0.45`) |
     | **Gagal** | `05.1b` | `▲ Key ditolak (401)` (`#E5848A`) | Error: `1.5px #E5848A` | Aktif (secondary) |
   - Field (`444×32`): menampilkan key tersamar dalam font mono (`AQ.A••••••••r3Ow`) + tombol menu ikon **`...`** (`MoreHorizontal 16px`) di ujung kanan field yang membuka popover aksi **Tampilkan / Salin / Ganti / Hapus key**.
   - Tombol `Test` (`68×32`, `Button/Secondary`) tepat di kanan field.
   - Baris bantu bawah (`11px`): kiri `"Terenkripsi di perangkat ini"`, kanan tautan netral `"Dapatkan key"`.
3. **Baris 3 — Model (`520×32` Dropdown kaya informasi):**
   - Kiri: nama model (`gemini-2.5-flash-lite`, `Mono 12px` semibold) + chip netral `Disarankan` (`#1C1F26`, `11px`).
   - Kanan: dua indikator 3-titik netral **`Cepat` (`● ● ●`)** dan **`Biaya` (`● ○ ○`)** + `ChevronDown`. Nol emoji, nol badge warna-warni.
4. **Baris 4 — Prompt terjemahan (Dropdown + Ghost `Kustomisasi`):**
   - Kiri (`416×32`): Dropdown 4 preset (`Natural Santai`, `Formal`, `Literal`, `Kustom`). Saat dropdown dibuka, tiap opsi menampilkan judul + deskripsi 1 baris.
   - Kanan (`96×32`): Tombol ghost `Kustomisasi` (`Pencil 13px` + label `12px` netral) → membuka sub-dialog **`05.1f / Editor prompt`**.
5. **Baris 5 — Uji kalimat (1 baris ringkas, `520×36`):**
   - Input kalimat Jepang singkat (`みんなの驚きで土砂降りになった`) → panah `ArrowRight 14px` → hasil terjemahan langsung dengan prompt aktif (`Saking kagetnya semua, turun hujan deras.`).

---

### 3.2 Section 2 — Engine (`05.1c`)
- **Header baris:** judul `"Engine"` (`13px` semibold) di kiri + chip kecil `● GPU terdeteksi` (atau `CPU saja`) di kanan.
- **2 Dropdown berdampingan dalam 1 baris (2 kolom, masing-masing `254px`, gap `12px`):**
  - Kiri: **Model deteksi** (`ComicTextDetector v2` · status `Terpasang` / `Unduh` / `Perlu GPU`) + meta mono di bawah (`Cepat · 1.2 GB VRAM · 84 MB`).
  - Kanan: **Mode inpainting** (`Auto LaMa (ONNX)` · status `Terpasang` / `Unduh` / `Perlu GPU`) + meta mono di bawah (`Cepat · 1.4 GB VRAM · 198 MB`).
- **Progress unduh:** saat status mengunduh (`05.1c`), teks meta berubah menjadi `Mengunduh 48% · 198 MB` dengan **progress bar tipis `3px`** (`#C9CDD6` di atas track `#1C1F26`) tepat di bawah dropdown terkait.

---

### 3.3 Section 3 — Tampilan & Ekspor (`05.1d`)
Empat baris seragam (`height: 40px`, label `Inter 12px` di kiri, kontrol `32px` di kanan, divider tipis `1px` antar baris):

| Baris | Kontrol Kanan | Opsi / Detail |
|---|---|---|
| **Tema** | Segmented (`184×32`) | `Sumi Dark` (aktif `#1C1F26`) \| `Washi Light` |
| **Format ekspor default** | Segmented (`176×32`) | `CBZ` (aktif `#1C1F26`) \| `PSD` \| `PNG` |
| **Folder tujuan** | Path mono + `Ubah` (`64×32`) | `~/Yuchi/Exports` (`Mono 11px`) + tombol secondary `Ubah` |
| **Bahasa antarmuka** | Dropdown (`156×32`) | `Indonesia` \| `English` \| `日本語` |

---

### 3.4 Section 4 — Lanjutan (Accordion Dilipat, `05.1d` ↔ `05.1e`)
- **Tertutup (default — `05.1d`):** satu tombol kartu (`h: 44px`, `#0D0E11`, `radius: 10px`), ikon `SlidersHorizontal 16px` kiri, judul `Lanjutan` + hint `Font default, preset 1–5, Auto-Fit, Pintasan, Tentang`, dan `ChevronDown 14px` kanan.
- **Terbuka inline (`05.1e`):** menyatu menjadi satu kartu (`#14161B`, `border 1px`, `radius 12px`, tanpa shadow, header `#1C1F26` + `ChevronDown 16px`) berisi 4 baris:
  1. **Font default & preset:** Dropdown font (`CC Wild Words`, `32px`) + segmented preset `1 · 2 · 3 · 4 · 5` (aktif `#1C1F26` + underline tipis `1.5px #E5484D`).
  2. **Auto-Fit default:** label + deskripsi `11px` di kiri, **Toggle ON netral** (`#E4E5E9` track + `#0D0E11` knob) di kanan.
  3. **Pintasan keyboard:** tombol secondary `Atur pintasan...` (`32px`) → membuka sub-dialog **`05.1g`**.
  4. **Tentang Yuchi:** `v2.0.0 · Local-first Tauri + ONNX · MIT` (`Mono 11px`, 1 baris rata kanan).

---

## 4. Dua Sub-Dialog Terpisah (`520×540`, Tanpa Sidebar)

### 4.1 `05.1f / Editor prompt` (`PromptEditorDialog.tsx`)
Muncul di atas dialog utama saat user mengklik `Kustomisasi` di section Terjemahan.
- **Header (`48px`):** judul `"Editor prompt"` (`14px` semibold) + pill penghitung token (`148 token`, `Mono 11px`) + tombol tutup `×`.
- **Body:**
  - Editor teks tinggi penuh (`480×336`, `#0D0E11`, ring fokus putih 30%, `Liberation/JetBrains Mono 12px`, `line-height: 19px`) menampilkan **seluruh prompt tanpa terpotong** dengan scroll internal.
  - Baris **Sisipkan variabel** (`11px` muted): 4 chip mono klik-untuk-sisip (`{source}`, `{glossary}`, `{speaker}`, `{target_lang}`).
- **Footer (`56px`):** kiri `Reset ke preset` (`Button/Ghost`), kanan `Simpan sebagai preset baru` (`Button/Secondary`) dan `Simpan [Ctrl+↵]` (`Button/Primary`).

### 4.2 `05.1g / Atur pintasan` (`ShortcutsDialog.tsx`)
Muncul di atas dialog utama saat user mengklik `Atur pintasan...` di accordion Lanjutan.
- **Header (`48px`):** judul `"Atur pintasan"` (`14px` semibold) + tombol tutup `×`.
- **Toolbar atas:** input pencarian ringkas (`Cari aksi atau pintasan...`, `32px`) + tombol ghost `Reset semua`.
- **Daftar pintasan:** baris seragam `44px` (label `12px` + deskripsi `11px` di kiri, chip shortcut `Mono 11px` klik-untuk-ubah di kanan, divider `1px`).
  - **State rebinding aktif:** baris memakai background `#1C1F26`, chip memakai ring fokus putih 30% (`#FFFFFF4D`) dengan teks `"Tekan tombol..."`.
- **Footer (`56px`):** kiri `"Perubahan pintasan tersimpan otomatis"`, kanan tombol secondary `Selesai`.

---

## 5. Daftar Frame & Komponen di FigCraft (`Yuchi_HyperFlow_UI`)

| Frame | Ukuran | State yang Ditampilkan |
|---|---|---|
| `05.1 / Settings — Terjemahan (Terhubung)` | `560×640` | Scroll teratas, Terjemahan penuh, key terhubung (`142ms`), footer dirty |
| `05.1a / Settings — Terjemahan (Key Kosong)` | `560×640` | Field kosong (ring fokus putih 30%), chip `Belum diisi`, `Test` & `Simpan` nonaktif |
| `05.1b / Settings — Terjemahan (Key Gagal)` | `560×640` | Border error `#E5848A`, chip `▲ Key ditolak (401)` |
| `05.1c / Settings — Engine` | `560×640` | Scroll tengah, Engine 2-kolom + progress bar unduh `48%`, Tampilan & Ekspor |
| `05.1d / Settings — Scroll Bawah` | `560×640` | Tampilan & Ekspor (4 baris `40px`) + `Lanjutan` tertutup |
| `05.1e / Settings — Lanjutan Terbuka` | `560×640` | `Lanjutan` terbuka inline (Font, Preset 1–5, Auto-Fit, Pintasan, Tentang) |
| `05.1f / Settings — Prompt Editor` | `520×540` | Sub-dialog editor prompt mono penuh + token + chip variabel |
| `05.1g / Settings — Pintasan` | `520×540` | Sub-dialog tabel pintasan + pencarian kecil + state rebind |

**15 Shared Main Components (`Components / Settings v2 Compact Kit`):** `Button Primary`, `Button Primary Disabled`, `Button Secondary`, `Button Ghost`, `Button Ghost Key`, `Dropdown`, `Engine Dropdown`, `Engine Dropdown Download`, `Toggle On`, `Status Connected`, `Status Empty`, `Status Error`, `Variable Chip`, `ShortcutRow Default`, `ShortcutRow Recording`.

---

## 6. Kontrak State & Pemetaan Kode (`src/`)

```ts
export type ApiKeyStatus =
  | { state: 'empty' }
  | { state: 'testing' }
  | { state: 'connected'; latencyMs: number }
  | { state: 'error'; reason: string }; // contoh: "Key ditolak (401)"

export interface SettingsDialogState {
  dirtyCount: number;
  advancedOpen: boolean;                  // default: false
  activeSubDialog: null | 'prompt' | 'shortcuts';
  apiKeyStatus: ApiKeyStatus;
  downloadingModelId: string | null;
  downloadProgress: number;               // 0..100
}
```

| File Target | Tanggung Jawab |
|---|---|
| `src/components/PreferencesDialog.tsx` | Dialog utama satu kolom `560×640` (sticky header/footer + 4 section + menu `...` API Key) |
| `src/components/PromptEditorDialog.tsx` | Sub-dialog `520×540` Editor prompt (`05.1f`) |
| `src/components/ShortcutsDialog.tsx` | Sub-dialog `520×540` Atur pintasan (`05.1g`) |

---

## 7. Checklist Penerimaan Build Settings

- [ ] Dialog utama `560×640` satu kolom tanpa sidebar, tanpa tab, dan tanpa kolom pencarian global.
- [ ] Header & footer sticky; `Esc` menutup, `Ctrl+Enter` menyimpan; tombol `Simpan` nonaktif saat tidak ada perubahan.
- [ ] Section **Terjemahan** terlihat utuh tanpa scroll; aksi key (tampilkan/salin/ganti/hapus) ada di menu `...`.
- [ ] Status API Key hanya muncul 1× sebagai chip di kanan label (4 state: kosong, menguji, terhubung + ms, gagal + penyebab).
- [ ] Tidak ada warna merah di luar tombol `Simpan` dan state error nyata; fokus input memakai ring putih 30%; toggle ON netral.
- [ ] Section **Engine** memakai 2 dropdown berdampingan + chip `GPU terdeteksi` + bar progress unduh `3px`.
- [ ] **Prompt Editor** (`05.1f`) dan **Atur pintasan** (`05.1g`) adalah sub-dialog terpisah `520×540` tanpa sidebar.
- [ ] Semua kontrol tinggi seragam `32px`, jarak baris `12px`, jarak section `20px`, semua teks ≥ `11px`, ikon `lucide-react` stroke `1.5px`.
