# YuchiDesain.md — Yuchi Hyper-Flow v2.0 UI/UX & Component Specification

> **Aplikasi:** Yuchi — Desktop Manga Digital Image Processing, Cleaning, Translation & Typesetting Studio (`Tauri 2 + React 19 + TypeScript + Python/ONNX Local Engine`).
> **Identitas Visual:** **Yuchi Hyper-Flow (Graphite Night × Calm Blue)** — original desktop studio architecture yang telah di-ACC melalui 8 artboard & 26 komponen di FigCraft (`Yuchi_HyperFlow_UI`).
> **Prinsip Inti:** Kanvas selalu 100% lega & tak tertutup panel tambahan; satu aksi utama Calm Blue per layar; progressive disclosure inline ke bawah di dalam Inspector; zero-gradient, zero-glow, zero-redundancy.

---

## 0. Prinsip Desain & Guardrails (Non-Negotiable)

1. **Kanvas adalah Raja (100% Bebas Halangan).** Tidak ada flyout, popover inspector, atau panel tambahan yang melayang menutupi kanvas. Semua panel lanjutan (`Advanced`, `Mask & behavior`, `Page layers`) terbuka **ke bawah secara inline** di dalam kolom Inspector kanan.
2. **Disiplin Warna Ketat — 1 CTA Calm Blue per Layar.** `#E5484D` hanya dipakai untuk **satu** primary action di tiap layar (`Auto-Clean Page` di Clean, `Approve` di Typeset HUD, `Export Chapter` di QA) dan garis fokus tipis `1.5px`. Toggle ON, tab aktif, scrubber, label kanvas, dan badge bubble non-aktif wajib **netral** (putih/abu).
3. **Permukaan Flat 3 Tingkat.** Hanya `#14171C` (kanvas/latar) → `#1A1D24` (panel) → `#222630` (kontrol/aktif/hover). **Tidak ada gradasi, tidak ada glow berwarna, tidak ada outline seleksi hijau neon.**
4. **Satu Informasi, Satu Tempat.** Progres chapter hanya tampil **1× di top bar**. Teks terjemahan & `Approve` hanya ada di **On-Canvas HUD**. Inspector Typeset khusus untuk **Style**.
5. **Status Selalu Berpasangan Warna Redup + Bentuk/Ikon.** Tidak pernah mengandalkan warna saja; tidak ada oranye, biru, atau ungu pada status UI.
6. **Keyboard-First & Instan.** `Tab`/`Shift+Tab` pindah balon, `Ctrl+Enter` render + approve + lanjut, `Ctrl+K` Command Palette, pindah halaman ≤ 1 frame (preload), pratinjau teks ≤ 100 ms, seluruh edit non-destruktif (undo/redo).

---

## 1. Design Tokens & Tema Visual (`src/design/tokens.css`)

### 1.1 Palet Warna — 3-Level Flat Graphite Night × Calm Blue

```css
:root {
  color-scheme: dark;

  /* 3-Level Flat Surfaces (NO gradients, NO glows) */
  --bg-canvas:          #14171C; /* Kanvas, latar utama, well segmented control */
  --bg-panel:           #1A1D24; /* Top bar, Page Rail, Inspector, HUD, Command Palette, Status bar */
  --bg-control:         #222630; /* Input, tombol aktif, hover, header kartu accordion aktif */
  --bg-control-hover:   #242833; /* Hover halus di atas bg-control */

  /* Borders (1px low-opacity only) */
  --border-subtle:      rgba(255, 255, 255, 0.08); /* #FFFFFF14 — panel & divider */
  --border-control:     rgba(255, 255, 255, 0.12); /* #FFFFFF1F — input, kartu terbuka */
  --border-strong:      rgba(255, 255, 255, 0.18); /* #FFFFFF2E — modal / focus hover */
  --ring-page-active:   rgba(255, 255, 255, 0.40); /* #FFFFFF66 — ring 1.5px halaman aktif (BUKAN merah) */

  /* Typography */
  --text-primary:       #E8EAEE; /* Warm ivory — nyaman di samping kertas manga putih */
  --text-secondary:     #A3A9B6; /* Label kontrol, teks sekunder */
  --text-muted:         #838A99; /* Caption, hint, label grup 11px */
  --text-done-primary:  #A8ABB5; /* Judul kartu halaman selesai (tenang) */
  --text-done-secondary:#646876; /* Angka kartu halaman selesai */

  /* Primary Accent — Vermilion Ink (STRICT: 1 Primary CTA per screen + thin 1.5px focus only) */
  --accent:              #2F6BEA;
  --accent-hover:        #2459CC; /* Hover solid flat */
  --accent-selection:    rgba(47, 107, 234, 0.18); /* Bounding box aktif */

  /* 3 Muted Semantic Statuses (NO orange, NO blue, NO purple) */
  --status-ok:          #3FA66B; /* Hijau muted + ikon Ceklis (✓) */
  --status-ok-70:       rgba(63, 166, 107, 0.70); /* Progress bar selesai & bbox ok */
  --status-ok-bg:       rgba(63, 166, 107, 0.10);

  --status-warn:        #D4A74A; /* Kuning redup + Titik (●) — perlu cek / draft */
  --status-warn-70:     rgba(212, 167, 74, 0.70);
  --status-warn-bg:     rgba(212, 167, 74, 0.10);

  --status-error:       #E5848A; /* Merah muda redup + Segitiga (▲) — error / overflow */
  --status-error-70:    rgba(229, 132, 138, 0.70);
  --status-error-bg:    rgba(229, 132, 138, 0.11);

  /* Page Rail Progress Bar (Neutral Progress Language) */
  --rail-track:         #222630;
  --rail-fill-active:   #C9CDD6; /* Sedang dikerjakan & error (tanpa kuning/oranye) */
  --rail-fill-done:     rgba(63, 166, 107, 0.70); /* Selesai */

  /* Neutral Interactive Controls (NO red toggles/scrubbers) */
  --toggle-on-track:    #E4E5E9;
  --toggle-on-knob:     #14171C;
  --toggle-off-track:   #222630;
  --toggle-off-knob:    #787C8A;
  --scrubber-fill:      #262A34;
  --scrubber-edge:      #D4D5DC;

  /* Overlays */
  --backdrop-palette:   rgba(0, 0, 0, 0.70); /* #000000B3 + backdrop-filter: blur(4px) */
  --shadow-overlay:     0 12px 28px rgba(0, 0, 0, 0.48); /* Hanya HUD on-canvas */
  --shadow-modal:       0 20px 48px rgba(0, 0, 0, 0.60); /* Hanya Command Palette / Dialog */

  /* Spacing & Radius (4/8px Grid) */
  --space-1: 4px;
  --space-2: 8px;
  --space-3: 12px;
  --space-4: 16px;
  --radius-thumb:   4px;
  --radius-control: 8px;
  --radius-card:    10px;
  --radius-panel:   12px;
  --control-height: 32px;

  /* Layout Dimensions */
  --topbar-height:    48px;
  --statusbar-height: 28px;
  --rail-width:       192px;
  --inspector-width:  304px;
}
```

### 1.2 Skala Tipografi Tegas (Minimum `11px`)

- **Font UI:** `Inter, Geist, system-ui, sans-serif` — selalu **sentence case**. Dilarang memakai `UPPERCASE` + `letter-spacing` lebar pada label kontrol/section.
- **Font Angka & Shortcut:** `JetBrains Mono, Liberation Mono, Consolas, monospace` — **khusus** untuk angka teknis (dimensi `1114 × 1600`, fit `92%`, zoom `48%`, nilai scrubber `18 px`, hex `#111216`, shortcut `Ctrl+K`, ID `#03`). **Dilarang** memakai monospaced pada label teks biasa atau angka progres di Page Rail (Page Rail memakai `Inter` dengan `font-variant-numeric: tabular-nums`).

| Level | Font | Size / Line-Height | Weight | Pemakaian |
|---|---|---|---|---|
| **Caption / Meta** | `Inter` (atau `Mono` untuk angka) | `11px` / `16px` | 400–500 | Label grup di dalam kartu (`Teks`, `Outline & Halo`), hint, angka `12/12`, zoom, shortcut chip |
| **Label / Control** | `Inter` | `12px` / `16px` | 500–600 | Label kontrol, tombol, tab, stage switcher, header `Pages`, nama layer |
| **Body** | `Inter` | `13px` / `18px` | 400–600 | Nomor halaman di rail (`Page 07`), isi textarea HUD, judul baris Command Palette, nama chapter |
| **Panel Title** | `Inter` | `16px` / `22px` | 600 | Judul Inspector (`Clean & Inpaint`, `Typography`), judul `QA Lightbox` |

> **Aturan Keras:** Tidak boleh ada teks UI berukuran `7–10px`. Semua elemen terbaca jelas pada zoom 100%.

### 1.3 Ikonografi

- **Satu set ikon konsisten:** `lucide-react` (`strokeWidth={1.5}`), warna netral `--text-secondary` (atau `--text-primary` saat aktif).
- **Ukuran standar:** `16px` untuk UI/toolbar atas/inspector/command palette, `18px` untuk toolbar vertikal Clean (`32×32px`), `12px` untuk mikro-ikon status di Page Rail (`Check`, `AlertTriangle`, `Lock`).

---

## 2. Arsitektur Layar & Alur 4 Tahap

```mermaid
flowchart LR
  H["01 Home Hub"] --> S1["02 Clean & Inpaint"]
  S1 --> S2["Translate"]
  S2 --> S3["03 Translate & Typeset"]
  S3 --> S4["04 QA Lightbox & Export"]
```

### 2.1 Grid Workspace (`1440×900`, Tanpa Scroll Inspector pada Default State)

```
┌────────────────────────────────────────────────────────────────────────────┐
│ TOP BAR (48px, #1A1D24)                                                    │
│ [⌂][Seal] Ch. 6 · Rain  ‹ 07/11 ›  │ Clean · Translate · Typeset · QA │   │
│                                    │ [1P|All] [✓ 16/16] [Ctrl+K] [Export]  │
├─────────────┬──────────────────────────────────────────────┬───────────────┤
│ PAGE RAIL   │ CENTER WORKSPACE (#14171C)                   │ INSPECTOR     │
│ (192px)     │ • Stage 01 Clean: Curtain Wipe + Tool Dock   │ (304px)       │
│ #1A1D24     │ • Stage 03 Typeset: Dual-Canvas + Bubble HUD │ #1A1D24       │
│ radius 12px │ • Stage 04 QA: 4-Col Grid (+ Ctrl+K Overlay) │ radius 12px   │
│             │            [ Split | Curtain | Focus · 54% ] │ Inline Cards  │
├─────────────┴──────────────────────────────────────────────┴───────────────┤
│ STATUS BAR (28px, #1A1D24):  [Konteks Aktif]      [Zoom %]      [▲ 1 error]│
└────────────────────────────────────────────────────────────────────────────┘
```

- Margin panel mengambang (`Page Rail` & `Inspector`): `16px` dari tepi layar, `radius: 12px`, `border: 1px solid var(--border-subtle)`, `background: var(--bg-panel)`.
- **Sidebar kiri & kanan** dapat di-collapse (`Ctrl+B`, `Ctrl+I`) dan di-resize tanpa mengubah posisi kontrol utama.

---

## 3. Spesifikasi Detail Per Layar (Sesuai Artboard FigCraft)

### 3.1 `01 / Editorial Studio Home Hub` (`AtelierHomeScreen.tsx`)

- **Top Bar (`48px`):** Yuchi Vermilion Seal + `Yuchi` + pill status engine lokal (`Engine Ready · Local GPU`, hijau muted + titik), search trigger terpusat (`Ctrl+K`), Primary CTA `+ Open Manga` (Vermilion `#E5484D`), Settings.
- **Left Studio Rail (`224px`):** Navigasi `Studio Home`, `All Chapters`, `Glossary Bank`, `Comic Fonts`, `AI Models` + kartu telemetry GPU lokal (`LaMa ONNX · VRAM`).
- **Hero Active Session Card:** Preview visual halaman aktif + judul chapter + ringkasan 4 tahap (`Detect · Clean · Typeset · QA`) + CTA `Continue Page 07` (`↵`) + area **Quick Dropzone** (`PNG · JPG · WEBP · CBZ · PDF · .mangaclean`) dengan tombol `Open Files` & `Open Folder`.
- **Recent Studio Shelf:** Grid cover chapter dengan status bar & progress tanpa ruang kosong mati.

---

### 3.2 Shared Top Bar & Bottom Status Bar (`StudioShell.tsx`)

#### Top Bar (`48px`)
- **Kiri:** Tombol Home (`32×32`, ikon `Home 16px`), Yuchi Seal (`24px`), nama chapter (`13px` semibold), Page Stepper (`‹ 07 / 11 ›`, tinggi `32px`, `Mono 11px`).
- **Tengah:** **4-Stage Pipeline Switcher** (`Clean` · `Translate` · `Typeset` · `QA`) di dalam well `#14171C`. Tahap aktif memakai background netral `#222630`, teks `#E8EAEE`, dan garis bawah tipis `1.5px` `#E5484D`.
- **Kanan:**
  - Scope toggle netral `1P | All`.
  - **Satu-satunya StatusChip progres chapter** di seluruh layar (`✓ 16/16 cleaned` di Clean; `● 14/16 approved` di Typeset; `● 142/148 approved` di QA).
  - Trigger Command Palette (`Search 16px` + `Ctrl+K`).
  - Tombol `Export` (`Button/Secondary`, `32px`), Settings (`32×32`).

#### Bottom Status Bar (`28px`) — Minimalis 3 Slot
- **Kiri:** Konteks aktif saja (`Brush` di Clean, `Bubble #03` di Typeset, `QA Lightbox` di QA) — `Inter 11px` abu.
- **Tengah:** Zoom aktif (`54%` / `48%` / `100%`) — `Mono 11px`.
- **Kanan:** Jumlah error saja (`✓ 0 errors` atau `▲ 1 error` merah muda redup `#E5848A`).
- **Dihapus:** Progres chapter duplikat, hint shortcut berulang, dan badge merah solid.

---

### 3.3 Left Page Rail (`ChapterNavigator.tsx`) — Final Polish Spec

- **Container:** Lebar `192px`, background `#1A1D24`, border `1px solid rgba(255,255,255,0.08)`, radius `12px`. Tanpa outline seleksi neon.
- **Header:** `"Pages"` (sentence case, `Inter 12px`, `#A3A9B6`) di kiri, `"7 / 11"` (`Inter 11px tabular-nums`, `#838A99`) di kanan. Tanpa uppercase, tanpa letter-spacing.
- **Filter Segmented Control (`h: 30px`, `#14171C`, `radius: 8px`):**
  - 3 segmen netral: `All 11` (aktif: `#222630` + teks `#E8EAEE`), `Todo 4`, `▲ 1` (ikon segitiga `11px` `#E5848A` + angka netral — **tanpa chip oranye**).
- **Kartu Halaman (`padding: 10px`, `gap: 8px`, `radius: 10px`, tinggi `76px`):**
  - **Tanpa garis warna vertikal** di sisi kiri kartu.
  - **Susunan:** Thumbnail `40×56` (`radius: 4px`) | kolom kanan: `"Page 07"` (`Inter 13px`) + angka `"14/16"` (`Inter 11px tabular-nums`, abu — **bukan monospaced, bukan hijau**) + progress bar `3px` full pill (track `#222630`).
  - **Aturan 4 Status & Hierarki Visual:**
    | Status | Thumbnail & Teks | Label & Ikon | Progress Bar (`3px`) |
    |---|---|---|---|
    | **Selesai** (`12/12`) | Tenang: thumbnail `opacity: 0.70`, teks `#A8ABB5` / `#646876` | `"12/12"` abu + ikon `Check 12px` (`#3FA66B`) | Fill `#3FA66B` @ `70%` |
    | **Aktif & Dikerjakan** (`Page 07`) | Kontras penuh, bg `#222630`, ring **`1.5px rgba(255,255,255,0.40)`** (**bukan merah**) | `"14/16"` `#A3A9B6` | Fill `#C9CDD6` |
    | **Error** (`Page 08`) | Kontras penuh (`100%`) agar langsung menarik mata | Ikon `AlertTriangle 12px` `#E5848A` + `"1 error"` menggantikan angka | Fill `#C9CDD6` |
    | **Belum Dimulai** (`0/13`) | Kontras penuh (`100%`) | `"0/13"` `#A3A9B6` | **Track saja** (`#222630`, tanpa fill) |

---

### 3.4 `02 / Clean & Inpaint` + Inline States `02b` & `02c` (`CanvasWorkspace.tsx`, `HealingPanel.tsx`, `LayersPanel.tsx`)

- **Vertical Tool Dock (kiri kanvas):** Panel `#1A1D24`, `radius: 12px`, 6 tombol seragam **`32×32px`** dengan ikon Lucide `18px` (`Pointer`, `Brush`, `Eraser`, `Lasso`, `Scan`, `Wand`). Tool aktif memakai background netral **`#222630`** (bukan merah solid) + tooltip nama & shortcut (`Brush` `[B]`).
- **Center Canvas — Curtain Wipe Compare:**
  - Satu kanvas besar terbelah vertikal: kiri `Original` (raw + bbox tipis `1.5px` 70% opacity + mask stroke halus), kanan `Cleaned` (hasil LaMa).
  - Garis pembagi tajam `2px` `#18191E` + handle geser bulat netral (`ChevronsLeftRight 18px`) di tengah.
  - Label sudut bawah `Original` & `Cleaned` (`11px` sentence case).
  - Pill view bawah (`Split | Curtain | Focus` · `Raw · Mask · Clean · Final` · `54%` · `Fit`) seluruhnya netral (`#222630` saat aktif, tanpa hint shortcut tambahan).
- **Right Inspector (`Clean & Inpaint`, `304px`, ZERO scroll di default state):**
  - **Engine:** Segmented control (`Auto LaMa` | `Local` | `AI Art`, `32px`) + **Primary CTA Vermilion tunggal**: `Auto-Clean Page` `[D]` (`36px`, flat `#E5484D`).
  - **Spot brush:** Segmented `Brush` | `Eraser` (`32px`) + `Scrubber` `Size` (`20 px`, `32px`, netral) + `Scrubber` `Hardness` (`85%`, `32px`, netral).
  - **Inline Downward Accordion Cards (hanya 1 terbuka pada satu waktu, 0px pergeseran elemen atas):**
    - State tertutup (`02`): tombol `Mask & behavior` (ikon `SlidersHorizontal 16px` kiri + `ChevronDown 14px` kanan) dan `Page layers` (ikon `Layers 16px` kiri + `ChevronDown 14px` kanan).
    - State **`02b` (`Mask & behavior` terbuka ke bawah):** satu kartu menyatu (`#1A1D24`, `border 1px`, `radius 12px`, tanpa shadow, tanpa tombol `X`), header aktif `#222630` + `ChevronDown 16px`, isi: `Dilate / Feather` (`Scrubber 32px`), `Auto-Heal on release`, `Show mask overlay`, `Zen collapse while painting` (3 `Toggle 32px` netral). `Page layers` tetap tertutup di bawahnya.
    - State **`02c` (`Page layers` terbuka ke bawah):** `Mask & behavior` tertutup di atasnya; kartu menyatu `Page layers` berisi 3 `LayerRow` (`32px`): `Cleaned / Inpainted` (`Eye` + `100%`), `Manual Heal Mask` (`Eye` + `60%`), `Original Raw Scan` (`Eye` + `Lock 12px` + `100%`).

---

### 3.5 `03 / Translate & Typeset` + Inline State `03b` (`CanvasWorkspace.tsx`, `Typography.tsx`)

- **Center Synced Dual-Canvas:**
  - Header bersih netral: kiri `Original` + `1114 × 1600`, kanan `Translated · Live Typeset` (`Inter 12px`, `#A3A9B6`). **Tidak ada** pill `"Synced Pan & Zoom"`.
  - Bounding box pada `Original`: stroke tipis `1.5px` opacity ~70% (`#3FA66BB3` ok, `#D4A74AB3` draft, `#E5848AB3` dashed error, `#E5484DB3` aktif). Badge nomor bubble non-aktif netral `#222630`; bubble aktif `#03` memakai ring tipis `1.5px #E5484D`.
  - **On-Canvas Quick-Edit HUD (`416px`, `#1A1D24`, `radius 12px`, `--shadow-overlay`, tanpa glow):**
    - Satu-satunya tempat untuk mengedit teks terjemahan dan klik `Approve`.
    - Header: badge `#03` (ring tipis `#E5484D`) + speaker `Chito · Calm` + `StatusChip` `✓ Fit 92%`.
    - Textarea `13px` (`#14171C`, `radius 8px`).
    - Baris aksi: `AI Polish` (`Button/Secondary`), `Auto-Fit` (`Button/Secondary`), dan **Primary CTA Vermilion tunggal**: `Approve` `[Ctrl+↵]` (flat `#E5484D`).
- **Right Inspector (`Typography`, `304px`) — Khusus Style (Tanpa Teks Terjemahan & Tanpa Approve):**
  - Header `Typography` (`16px`) + `#03` (`Mono 11px`) + stepper `‹ ›`.
  - Tab netral `Style` | `Layers` (`32px`).
  - **Kontrol Utama (tetap di posisi semula di `03` maupun `03b`, maksimal 5 per grup):**
    1. `Font` dropdown (`CC Wild Words`, `32px`)
    2. `Presets 1–5` (aktif `#222630` + underline tipis `1.5px #E5484D`, `32px`)
    3. `Size` (`Scrubber 32px`, `18 px`, netral)
    4. `Leading` (`Scrubber 32px`, `1.18`, netral)
    5. `Alignment` (`AlignLeft | AlignCenter | AlignRight`, `32px`, netral)
    6. `Auto-Fit inside bubble` (`Toggle/On 32px`, netral putih/abu)
  - **Inline Downward `Advanced` Card (`03` tertutup ↔ `03b` terbuka di antara `Auto-Fit` & banner overflow):**
    - Satu kartu menyatu (`#1A1D24`, `border 1px`, `radius 12px`, tanpa shadow, tanpa judul `"Advanced"` ganda di dalam isi, tanpa tombol `X`). Jika ruang layar lebih kecil, hanya area isi kartu yang `overflow-y: auto`.
    - Grup **`Teks`** (`Inter 11px` abu, gap antar kontrol `8px`): `Text color` (`ColorSwatch 32px`, `#111216` mono), `Gaya huruf` (`B | I`, `32px`), `Tracking` (`Scrubber 32px`, `+0.4 px`).
    - *(Jarak antar grup `12px`)*
    - Grup **`Outline & Halo`** (`Inter 11px` abu): `Stroke width` (`Scrubber 32px`, `2.5 px`), `Stroke color` (`ColorSwatch 32px`, `#FFFFFF` mono), `Halo` (`ToggleSwatch 32px`: swatch `#FFFFFF` + label `Halo` + hex mono + toggle ON netral).
  - **Baris Peringatan Overflow Tersemat di Dasar Inspector (Selalu Terlihat):**
    - Satu baris ringkas (`h: 40px`, `--status-error-bg`, `radius: 8px`): ikon `AlertTriangle 16px` `#E5848A` + `#04 overflow` + tombol netral `Lompat ke #04`.

---

### 3.6 `04 / QA Lightbox + Command Palette (Ctrl+K)` (`QALightbox.tsx`, `CommandPalette.tsx`)

- **QA Lightbox Grid (Latar):**
  - Header `QA Lightbox` (`16px`) + filter netral (`All | Approved | Check | Error`) + **Primary CTA Vermilion tunggal**: `Export Chapter` `[Ctrl+E]`.
  - Kartu halaman 4 kolom: **thumbnail besar + `"Page 01"` (`12px`) + 1 ikon/dot status** (`✓` / `●` / `▲`). Dimensi & jumlah bubble hanya tampil saat hover.
- **Universal Command Palette (`Ctrl+K`, `600px`, `#1A1D24`, `radius 12px`, `--shadow-modal`):**
  - Backdrop gelap `rgba(0,0,0,0.70)` + `backdrop-filter: blur(4px)`.
  - Input pencarian (`56px`, `#222630`): ikon `Search 16px` + input `13px` + chip `Esc`.
  - Header grup sentence case (`Pipeline`, `View & Typography`, `11px` abu).
  - Baris perintah (`CommandRow`, tinggi `42px`): **ikon Lucide `16px` + judul `13px` + 1 shortcut chip netral di kanan**. Baris terpilih memakai `#222630` + indikator kiri `2px` `#E5484D`. **Tanpa chip kategori** dan **tanpa teks dekoratif** di footer.

---

### 3.7 `05.1 – 05.1g / Settings — Single-Column & Sub-Dialogs`

> Spesifikasi lengkap Settings Yuchi (`560×640` satu kolom + sub-dialog `520×540` Editor prompt & Atur pintasan) dipisahkan ke dokumen khusus: **`Yuchi-SettingUI.md`**.

---

## 4. Sistem Komponen Bersama (41 Komponen dari FigCraft)

Seluruh layar wajib menggunakan **komponen bersama** yang sama (tinggi kontrol seragam **`32px`**, radius kontrol **`8px`**, radius panel **`12px`**) — bukan styling copy-paste:

| Komponen | Varian | Kontrak Visual |
|---|---|---|
| `Button` | `primary` · `secondary` · `ghost` | `primary`: flat `#E5484D` (maks 1/layar) + shortcut chip netral; `secondary`: `#222630` + border `1px` |
| `Scrubber` | `default` | `32px`, drag horizontal langsung di nilai, fill netral `#262A34`, edge `#D4D5DC`, nilai `Mono 11px` |
| `Toggle` | `on` · `off` | `32px`, ON = track `#E4E5E9` + knob `#14171C` (netral, bukan merah); OFF = track `#222630` |
| `ColorSwatch` | `default` | `32px`, kotak warna `16×16` (`radius 4px`) + label `Inter 12px` + hex `Mono 11px` |
| `ToggleSwatch` | `on` · `off` | `32px`, gabungan swatch + label + hex + toggle ON/OFF (untuk `Halo`) |
| `LayerRow` | `visible` · `locked` | `32px`, tombol mata `Eye`/`EyeOff 16px` + nama layer `Inter 12px` + opsi `Lock 12px` + opacity `Mono 11px` |
| `StatusChip` | `ok` · `warn` · `err` | `24px`, selalu ikon/bentuk (`✓` / `●` / `▲`) + teks `11px` warna redup |
| `PageRailItem` | `done` · `active` · `error` · `todo` | `76px`, `padding 10px`, thumb `40×56` (`radius 4px`), `Inter 13px` + `11px tabular-nums`, bar `3px` |
| `DisclosureCard` | `closed` · `open` | Kartu menyatu ke bawah di Inspector (`#1A1D24`, `radius 12px`), `chevron-down`, tanpa `X`, tanpa shadow |
| `CommandRow` | `default` · `selected` | `42px`, ikon Lucide `16px` + judul `Inter 13px` + 1 shortcut chip `Mono 11px` |

---

## 5. Pintasan Keyboard Utama & Alur Produksi

| Pintasan | Aksi |
|---|---|
| `Ctrl+K` | Buka / tutup Universal Command Palette |
| `Tab` / `Shift+Tab` | Balon berikutnya / sebelumnya, fokus ke On-Canvas HUD, auto-pan kanvas |
| `Ctrl+Enter` | Render teks ke kanvas + tandai Approved + lompat ke balon berikutnya |
| `Esc` | Tutup kartu accordion aktif / Command Palette / keluar dari HUD |
| `V · B · E · L · D · H` | Alat Clean & Canvas (Select, Brush, Eraser, Lasso, Auto-Detect, Magic Heal) |
| `[` / `]` | Perkecil / perbesar ukuran Brush |
| `\` | Toggle Split / Curtain Wipe / Focus View |
| `Space` (tahan) | Intip Original instan / pan kanvas |
| `Alt+1..5` | Terapkan preset tipografi 1–5 |
| `Ctrl+Shift+N` | Lompat ke balon overflow / error berikutnya (lintas halaman) |
| `Ctrl+Z` / `Ctrl+Shift+Z` | Undo / Redo non-destruktif (teks, style, geometri, healing) |
| `Ctrl+S` / `Ctrl+E` | Simpan proyek / Buka Export Studio |

---

## 6. Pemetaan Implementasi ke Kodebase (`src/`)

| Area Desain | File Target di `E:\BagassZx\Yuchi-Diagnostics\Yuchi` |
|---|---|
| Token 3-Surface, Status Muted, Tipografi | `src/design/tokens.css`, `src/design/workspace.css`, `src/design/chapter.css` |
| Primitif Bersama (`Scrubber`, `Toggle`, `ColorSwatch`, `DisclosureCard`) | `src/components/ui/` *(baru, dipakai lintas Inspector)* |
| Top Bar 4-Stage & Minimal Status Bar | `src/components/StudioShell.tsx` |
| Refined Page Rail (4 status, segmented filter, hierarki tenang) | `src/components/ChapterNavigator.tsx` |
| Home Studio Hub | `src/components/AtelierHomeScreen.tsx` |
| Curtain Wipe Compare, Dual-Canvas, On-Canvas Bubble HUD, Tool Dock | `src/components/CanvasWorkspace.tsx`, `src/components/TextRegionOverlay.tsx` |
| Clean Inspector (`Engine`, `Brush`, Inline `Mask & behavior` & `Page layers`) | `src/components/HealingPanel.tsx`, `src/components/LayersPanel.tsx` |
| Typeset Inspector (Style-only, Inline `Advanced`, Pinned Overflow Row) | `src/components/Typography.tsx` |
| QA Lightbox Grid & Universal Command Palette (`Ctrl+K`) | `src/components/QALightbox.tsx`, `src/components/CommandPalette.tsx` *(baru)* |
| Settings Single-Column (`05.1`) + Sub-Dialog Prompt Editor & Pintasan | `src/components/PreferencesDialog.tsx`, `src/components/PromptEditorDialog.tsx`, `src/components/ShortcutsDialog.tsx` |
| Orkestrasi State & Stage Switching | `src/App.tsx` |

---

## 7. Edge Cases & Kriteria Penerimaan (Checklist Implementasi)

### 7.1 Edge Cases Wajib
- **Proyek kosong:** Tampilkan `01 / Home Hub` dengan dropzone penuh; shortcut `Ctrl+O` langsung aktif.
- **Halaman tanpa balon:** Kanvas normal; Inspector menampilkan CTA `Auto-Clean Page` / hint `Tekan D untuk deteksi`.
- **Job berjalan (`Detect / Clean / Translate / Export`):** Indikator progres terpusat tanpa memblokir navigasi non-destruktif; tombol `Cancel` tersedia.
- **Overflow teks:** Auto-fit turun hingga ukuran minimum; jika tetap meluap → status `error` (`▲` `#E5848A`, garis putus-putus `1.5px` di kanvas), baris `#04 overflow` muncul di dasar Inspector dengan aksi 1-klik `Lompat ke #04`.
- **Ruang vertikal sempit (`< 820px` tinggi):** Isi kartu accordion terbuka (`Advanced` / `Mask & behavior`) scroll internal (`max-height` dinamis) tanpa mendorong `#04 overflow` keluar layar.
- **Layar sempit (`< 1280px` lebar):** Otomatis pindah dari `Split` ke `Focus` / `Curtain`.

### 7.2 Checklist Penerimaan Build
- [ ] Hanya 3 permukaan flat (`#14171C` / `#1A1D24` / `#222630`), nol gradasi & nol glow.
- [ ] Maksimal 1 CTA Vermilion `#E5484D` per layar; toggle ON & tab aktif 100% netral.
- [ ] Semua teks UI ≥ `11px`, `Inter` sentence case, `Mono` khusus angka/hex/shortcut.
- [ ] Page Rail: tanpa garis warna kiri, tanpa chip oranye, aktif pakai ring putih 40% (bukan merah), selesai tampil lebih tenang (thumb 70%).
- [ ] Kanvas 100% bebas di semua state; `Advanced`, `Mask & behavior`, dan `Page layers` terbuka inline ke bawah di dalam Inspector (hanya 1 terbuka sekaligus, tanpa `X`, tanpa pergeseran elemen atas).
- [ ] Teks terjemahan & `Approve` hanya di On-Canvas HUD; progres chapter hanya 1× di Top Bar; Status Bar hanya konteks aktif, zoom %, dan error count.
- [ ] Semua ikon dari `lucide-react` stroke `1.5px`; semua kontrol Inspector & Settings tinggi seragam `32px`.
- [ ] Settings (`05.1`): satu kolom `560×640` tanpa sidebar/tab, sticky header & footer, Terjemahan penuh tanpa scroll, Prompt Editor & Pintasan sebagai sub-dialog terpisah `520×540`.
- [ ] `npm run typecheck` (`tsc -b`) dan `npm run build` (`vite build`) lulus tanpa error.
