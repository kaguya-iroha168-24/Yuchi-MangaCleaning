# PRD — Yuchi Studio Home (Redesign v3)

> **Status:** Siap diimplementasikan · **Layar:** `AtelierHomeScreen.tsx` (Studio Home)
> **Basis desain:** `YuchiDesain.md` (Hyper-Flow v2.0), `Yuchi-SettingUI.md`, `Yuchi-ManualBridgeUI.md`
> **Referensi skill (Skill Global Universal):** `hallmark` (The Floor, app-screen rules), `ui-ux-pro-max` (design-system, ui-styling), `primitives` (Radix), `cmdk`, `sonner`, `motion`, `lucide`, `floating-ui`, `dnd-kit`, `axe-core`, `playwright`, `andrej-karpathy-skills` (perubahan bedah, tanpa overbuild)

---

## 1. Masalah pada Home saat ini (dari screenshot)

| # | Masalah | Dampak |
| :--- | :--- | :--- |
| P1 | Tiga tombol "buka" bersaing: `Open Manga` (merah, top bar), `Open Files`, `Open Folder` (dropzone) | Pengguna ragu mana aksi utama |
| P2 | Empat kotak `01 Clean & Inpaint … 04 QA & Export` tampak seperti tombol, padahal tidak bisa diklik | Affordance palsu, makan tinggi hero |
| P3 | Status engine tampil dua kali (chip `Engine Ready · RTX 4050` di top bar + kartu `Local Engine` di sidebar) | Redundan, sidebar terasa berat di bawah |
| P4 | Rak `Recent Studio Shelf` hanya 1 kartu kecil 160px, ±60% layar kosong | Layar terasa kosong/belum jadi |
| P5 | Tidak ada jalan cepat "lanjutkan kerja terakhir" (resume) padahal ada sesi aktif | Langkah ekstra tiap buka aplikasi |
| P6 | Sidebar berisi 4 item; `Comic Fonts` dan `AI Models` adalah halaman pengaturan, bukan navigasi kerja | Navigasi campur aduk |
| P7 | Meta pakai titik tengah (`11 pages · Just now`), angka di font UI | Melanggar Hallmark Floor #10 & aturan mono |

## 2. Tujuan & Non-Tujuan

**Tujuan**
1. Satu aksi utama yang jelas: **Buka manga** (Calm Blue #2F6BEA, satu-satunya di layar).
2. Pengguna yang punya sesi aktif bisa **lanjut dalam 1 klik** (`Enter`).
3. Rak proyek terisi rapi pada 1–N proyek, punya empty state yang berguna.
4. Seluruh layar muat di 1280×800 tanpa scroll untuk ≤ 8 proyek.

**Non-tujuan**
- Tidak mengubah token warna/font/radius (tetap `tokens.css`).
- Tidak menambah fitur backend baru; memakai `api.ts`, `recentProjectsStorage.ts`, `fetchSystemTelemetry` yang ada.
- Tidak mengubah layar workspace (02/03/04).

## 3. Struktur Layar Baru

```
┌ Title bar (native Tauri) ──────────────────────────────────────────────┐
├ Top bar 48px: [Logo Yuchi]        [ Cari bab, perintah…  Ctrl K ]   [⚙] │
├──────────┬──────────────────────────────────────────────────────────────┤
│ Sidebar  │  A. Lanjutkan (hanya jika ada sesi aktif)                     │
│ 200px    │  ┌ thumb ┐ Vol 1 Ch 6 – Rain      Hal 7/11   [Lanjutkan ↵]   │
│          │  └───────┘ progres tahap: Clean ▮▮▮ Translate ▮▯ Typeset ▯   │
│ Beranda  │                                                              │
│ Semua bab│  B. Mulai baru  (dropzone lebar penuh, 120px)                 │
│          │  [ikon] Seret folder, arsip, atau .mangaclean ke sini         │
│          │         PNG JPG WEBP CBZ PDF .mangaclean   [Buka manga] [Folder]│
│          │                                                              │
│          │  C. Rak studio   (12)        [Semua | Berjalan | Selesai] [⊞ ≡]│
│ ──────── │  ┌card┐ ┌card┐ ┌card┐ ┌card┐ ┌card┐                         │
│ Font     │  └────┘ └────┘ └────┘ └────┘ └────┘                         │
│ Model AI │                                                              │
├──────────┴──────────────────────────────────────────────────────────────┤
│ Status bar 24px: [ikon] RTX 4050   LaMa ONNX   0,8/6 GB   Local-first   Ctrl O Buka│
└─────────────────────────────────────────────────────────────────────────┘
```

### 3.1 Top bar (48px, `#14171C`)
- Kiri: logo + `Yuchi`. **Hapus** chip engine (pindah ke status bar → selesai P3).
- Tengah: tombol pencarian 360px membuka `CommandPalette` (`cmdk`), chip `Ctrl K` mono.
- Kanan: ikon `Settings` (ghost 32px). **Hapus** tombol merah `Open Manga` dari top bar (pindah ke dropzone → P1).

### 3.2 Sidebar (200px, `#1A1D24`)
- Grup kerja: `Beranda` (`Home`), `Semua bab` (`BookOpen`) + jumlah mono kanan.
- Divider, grup sumber daya (teks `#A3A9B6`): `Font komik` (`Type`), `Model AI` (`Cpu`) — membuka `PreferencesDialog` di section terkait, bukan halaman baru.
- **Hapus** kartu `Local Engine` dari bawah sidebar.
- Item aktif: bg `#222630` + teks `#E8EAEE`; hover bg `rgba(255,255,255,0.04)`.

### 3.3 Section A — Lanjutkan (kondisional)
- Tampil hanya bila `currentProject || state.chapter` ada.
- Panel `#1A1D24`, radius 12, tinggi 88px: thumbnail 56×72 (`activePreviewUrl`), judul 14px semibold, `Hal 7/11` mono 12px, bar progres 3 tahap (Clean / Translate / Typeset) dari `activeStageSummary`, tombol secondary `Lanjutkan` + chip `Enter`.
- Keyboard: `Enter` di Home memanggil `onResumeSession` (bila section tampil).

### 3.4 Section B — Mulai baru (dropzone)
- Menggantikan hero + 4 kotak tahap (**hapus** kotak 01–04 → P2) dan Quick Dropzone kanan.
- Lebar penuh, tinggi 120px, border `1px dashed rgba(255,255,255,0.12)`, radius 12.
- Kiri: ikon `FolderUp` 20px + judul `Seret folder, arsip, atau proyek ke sini` (14px) + baris format mono 11px `PNG JPG WEBP CBZ PDF .mangaclean` (dipisah spasi, tanpa titik tengah).
- Kanan: **primer Calm Blue** `Buka manga` (`onOpenProject`, chip `Ctrl O`) + secondary `Buka folder` (`onOpenFolder`).
- Drag-over: border solid `rgba(255,255,255,0.30)` + bg `#222630`, teks berubah `Lepaskan untuk membuka`. Tanpa glow.

### 3.5 Section C — Rak studio
- Header: judul `Rak studio` 13px medium + hitungan mono; kanan `HfSegmented` (Semua / Berjalan / Selesai) + toggle tampilan grid/daftar.
- **Grid:** `grid-template-columns: repeat(auto-fill, minmax(176px, 1fr))`, gap 12. Kartu: cover rasio 3:4 (`resolveCoverUrl`), judul 13px (1 baris, ellipsis), meta `11 hal` + `Baru saja` dalam dua span terpisah (bukan titik tengah → P7), bar progres 2px di dasar cover.
- **Daftar:** baris 48px: thumb 32×40, judul, tahap, jumlah halaman mono, waktu, menu `…`.
- Aksi kartu via menu `…` (Radix `DropdownMenu`): Buka, Tampilkan di folder, Hapus dari rak. Tombol `X` lama dihapus.
- Hapus dari rak → toast `sonner` "Dihapus dari rak" + aksi `Urungkan` (5 dtk).
- Status kartu: chip kecil `Selesai` (hijau muted + ikon `Check`) atau `Hilang` (merah muda + ikon `AlertTriangle`) bila `validateRecentProjects` gagal; kartu hilang klik → dialog "Cari ulang lokasi".
- **Empty state** (0 proyek): ikon `LayoutGrid` + "Belum ada proyek. Buka manga pertama untuk mulai." Tanpa ilustrasi palsu.
- Mode `Semua bab` (sidebar) = rak tanpa batas 8 + pencarian lokal di header.

### 3.6 Status bar (24px, `#14171C`)
- Kiri: ikon status + `RTX 4050` + `LaMa ONNX` + `0,8/6 GB` (mono, dipisah gap 12px). Offline: ikon `WifiOff` merah muda + `Engine offline` + tautan `Coba lagi`.
- Kanan: chip pintasan `Ctrl O Buka`, `Ctrl K Perintah`, `Ctrl , Pengaturan`.

## 4. Aturan Visual (wajib)

- Token saja: semua warna/font lewat `var(--…)` dari `tokens.css` (Hallmark Floor #1).
- Vermilion `#E5484D` **hanya** pada `Buka manga`.
- Font: Inter/Geist untuk UI; JetBrains Mono untuk angka, ukuran, format, shortcut.
- Teks min 11px; judul sentence case; tanpa label uppercase berspasi lebar, tanpa eyebrow `01/02`.
- Tanpa gradasi, glow, emoji, card-in-card, titik tengah sebagai pemisah.
- Grid 4/8px; radius 8 kontrol, 12 panel; ikon Lucide stroke 1.5.

## 5. Interaksi & Motion

- `motion`: kartu rak masuk `opacity 0→1, y 4→0`, 160ms, stagger 20ms, maks 8 kartu dianimasikan.
- Tidak pernah `transition: all`; hanya `opacity`, `transform`, `background-color`, `border-color`.
- `prefers-reduced-motion: reduce` → semua animasi mati.
- Fokus `:focus-visible` ring `rgba(255,255,255,0.30)` 2px, muncul instan.
- Pintasan: `Ctrl O` buka, `Ctrl Shift O` folder, `Ctrl K` palet, `Ctrl ,` pengaturan, `Enter` lanjutkan, `/` fokus cari di mode Semua bab.

## 6. Aksesibilitas

- Dropzone: `role="button"`, `tabIndex=0`, `Enter/Space` = `onOpenProject`, `aria-describedby` format.
- Kartu rak: `<button>` dengan `aria-label="Buka Vol 1 Ch 6 – Rain, 11 halaman"`; menu `…` punya label.
- Kontras teks ≥ 4.5:1 (`#A3A9B6` di `#14171C` lolos); verifikasi dengan `axe-core`.
- Status engine diumumkan via `aria-live="polite"` saat berubah.

## 7. Rencana Implementasi (file)

| Langkah | File | Perubahan |
| :--- | :--- | :--- |
| 1 | `src/components/AtelierHomeScreen.tsx` | Pecah render jadi `HomeTopBar`, `HomeSidebar`, `ResumePanel`, `StartDropzone`, `StudioShelf`, `HomeStatusBar` (komponen lokal di file yang sama atau `src/components/home/`). Hapus hero, kotak tahap, kartu Local Engine, tombol top-bar Open Manga. |
| 2 | `src/components/home/StudioShelf.tsx` (baru) | Grid/daftar, filter, menu Radix, empty state, status hilang. |
| 3 | `src/design/hyperflow.css` | Kelas `.hf-home-*` baru; hapus kelas hero/step lama yang tak terpakai. |
| 4 | `src/utils/recentProjectsStorage.ts` | Tambah `restoreRecentProject(project)` untuk undo toast (tanpa ubah format storage). |
| 5 | `src/App.tsx` | Daftarkan pintasan `Enter`/`Ctrl Shift O` di Home; pasang `<Toaster />` `sonner` bila belum ada. |
| 6 | `tests/` | Playwright: buka Home, cek 1 tombol Calm Blue (--accent), resume via Enter, filter rak, hapus+undo, axe tanpa pelanggaran serius. |

Dependensi baru (bila belum ada): `@radix-ui/react-dropdown-menu`, `sonner`, `motion`. `cmdk`/`lucide-react` sudah dipakai.

## 8. Kriteria Penerimaan

- [ ] Hanya satu elemen berwarna `#E5484D` di Home.
- [ ] Tidak ada elemen yang tampak klikabel tetapi tidak berfungsi (kotak 01–04 hilang).
- [ ] Status engine hanya muncul di status bar.
- [ ] Dengan sesi aktif, `Enter` membuka workspace terakhir.
- [ ] Rak 1, 5, 12, 0 proyek tampil rapi; 0 proyek menampilkan empty state.
- [ ] Muat 1280×800 tanpa scroll (≤ 8 proyek); di 1920px kontainer konten maks 1360px, gutter melebar.
- [ ] `npm run build` lolos tanpa error TypeScript; Playwright + axe lolos.
- [ ] Tidak ada teks < 11px, tidak ada titik tengah sebagai pemisah meta, tidak ada `transition: all`.
