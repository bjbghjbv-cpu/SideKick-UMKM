# Menjalankan SIDEKICK di Windows (PowerShell)

Perintah di bawah dijalankan di Windows 11 (bukan admin) saat verifikasi T8a, kecuali yang ditandai **belum dijalankan**.
Semua jalan lokal: Postgres tertanam (pgserver, hanya 127.0.0.1), FastAPI di port 8000, web Flutter di port 8080.
Tidak ada panggilan berbayar kecuali Anda sendiri mengaktifkannya (lihat "Mode AI").

## Prasyarat (sudah terpasang di mesin ini)

- Python 3.11 + `uv`; backend memakai `backend\.venv`.
- Flutter 3.50.1 di `C:\flutter\bin` (ada di PATH). Chrome.
- Android SDK, JDK, dan emulator **tidak** ada, jadi APK belum dibuat dan Android belum diuji.

## 1. Backend + database (satu perintah)

```powershell
cd C:\ureka\backend
.\start-dev.ps1
```

`start-dev.ps1` menyalakan Postgres, menerapkan migrasi 0001-0016, lalu menjalankan API di http://127.0.0.1:8000.
Data tersimpan di `backend\pgdata` (di-ignore git). Kata sandi peran aplikasi dibuat otomatis ke `backend\.env`
(file ini tidak boleh masuk git). Contoh isi: `backend\.env.example`.

Menjalankan tumpukan kedua yang terpisah (uji/demo) tanpa menyentuh data utama:

```powershell
$env:PGDATA_DIR = "C:\temp\sidekick-uji\pg"   # folder data lain
$env:PORT = "8002"                              # port lain
$env:CORS_ORIGINS = "http://127.0.0.1:8083"     # asal web yang dipakai
.\start-dev.ps1
```

## 2. Web (Chrome / desktop)

```powershell
cd C:\ureka\app
flutter build web                                    # API bawaan http://127.0.0.1:8000
python -m http.server 8080 --bind 127.0.0.1 --directory build\web
```

Buka http://127.0.0.1:8080. Untuk API di alamat lain:
`flutter build web --dart-define=API_BASE_URL=http://127.0.0.1:8001` (alamat itu juga harus ada di `CORS_ORIGINS`).

Android (emulator, belum diuji): `--dart-define=API_BASE_URL=http://10.0.2.2:8000`. Membangun APK memerlukan Android SDK dan JDK
yang belum terpasang di mesin ini.

## 3. Akun, paket, hak penguji, usaha demo (CLI admin, tidak ada di HTTP)

Daftar dulu dari aplikasi (atau `POST /auth/register`), lalu:

```powershell
cd C:\ureka\backend
$env:UV_PROJECT_ENVIRONMENT = ".venv"
uv run python -m sidekick.admin plan   email@anda.id pro                  # gratis | pro | kemitraan
uv run python -m sidekick.admin grant  email@anda.id penguji_hackathon    # 5 persona; paket tidak berubah
uv run python -m sidekick.admin demo   email@anda.id "Usaha Demo (Data Demo)"   # usaha contoh bertanda Data Demo
```

`plan` membuka produk tanpa batas dan chat tanpa kuota; `grant` hanya menaikkan batas persona untuk penguji.
Keduanya terpisah (kuota komersial vs hak penguji). Perintah ini terhubung ke database lokal yang sedang jalan
(atau memulainya sebentar bila belum jalan). Untuk tumpukan kedua, set `PGDATA_DIR` yang sama lebih dulu.

## 4. Mode AI

| Mode | Cara | Label di aplikasi |
|---|---|---|
| Usaha demo (fixture) | otomatis untuk usaha yang dibuat dengan `demo` | Data Demo (persona: Simulasi AI) |
| Live DeepSeek | variabel di bawah, **belum dijalankan** (butuh kunci pemilik; panggilan berbayar) | persona: Simulasi AI; pesaing: Data Aktual hanya bila lolos verifikasi halaman |
| Uji pribadi (Claude Code) | `uv run python -m sidekick.personal export\|import <version_id> reporting\|critic`, **belum dijalankan di T8a** | sesuai berkas yang diimpor |

Tanpa penyedia, produk milik Anda sendiri menampilkan "Layanan analisis belum dikonfigurasi" (jujur, bukan hasil contoh).

Mengaktifkan live (di jendela PowerShell yang sama dengan backend, sebelum `start-dev.ps1`; kunci tidak ditulis ke berkas):

```powershell
$k = Read-Host "DEEPSEEK_API_KEY" -AsSecureString
$env:DEEPSEEK_API_KEY = [System.Net.NetworkCredential]::new("", $k).Password
$env:SIDEKICK_LIVE = "1"            # saklar sengaja; tanpa ini tidak ada panggilan
# $env:SIDEKICK_MODEL = "nama-model" # opsional; bawaan DeepSeek: deepseek-flash
.\start-dev.ps1
```

Kunci hanya hidup di proses itu. Jangan menaruhnya di `.env` yang akan dibagikan, di git, atau di build Flutter.

## 5. Berhenti

- `Ctrl+C` di jendela `start-dev.ps1`: menghentikan API dan Postgres yang dinyalakannya.
- Bila proses dimatikan paksa (Stop-Process), hentikan Postgres dengan bersih agar data tidak perlu dipulihkan:

```powershell
cd C:\ureka\backend
uv run python -c "from pathlib import Path; import pgserver; from pgserver._commands import pg_ctl; d=Path('pgdata'); s=pgserver.get_server(d, cleanup_mode=None); pg_ctl(['-w','-m','fast','stop'], pgdata=d, user=s.system_user)"
```

(ganti `pgdata` dengan folder `PGDATA_DIR` bila memakai tumpukan kedua). Server web: `Ctrl+C` di jendelanya.
Dilarang mematikan proses lain secara massal (mis. semua `python.exe`): ada tumpukan lain yang mungkin sedang berjalan.

## 6. Tes

```powershell
cd C:\ureka\backend; uv run pytest -q
cd C:\ureka\app;     flutter analyze; flutter test; flutter build web
```

## 7. Skenario demo 5 menit dengan produk milik pemilik

Siapkan: akun baru, `plan pro` dan `grant penguji_hackathon` (langkah 3), web di 8080.

1. (0:00) Daftar -> pilih "Saya punya ide produk". Isi produk Anda sendiri: nama, deskripsi, sektor, harga + satuan, target, wilayah.
2. (1:00) "Analisis Produk". Tanpa kunci live akan tampil pesan belum dikonfigurasi; dengan kunci live: kartu pesaing, buka tautan bukti.
   Tanpa kunci, gunakan usaha Data Demo untuk menunjukkan alur (berlabel Data Demo) dan jelaskan bahwa produk Anda memerlukan penyedia.
3. (2:00) Tanggapan persona (Simulasi AI), wawancara satu persona, tab Konsultasi Bisnis (buka bukti).
4. (3:00) Rekomendasi Kesiapan: catat kriteria, catat uji nyata (Data Aktual), susun ulang rekomendasi. Simulasi saja maksimal
   "Siap Uji Pasar Terbatas"; "Siap Diluncurkan" hanya dengan uji nyata yang memenuhi kriteria pada versi yang sama dan tinjauan.
5. (4:00) Revisi produk (ubah harga) -> analisis ulang -> Bandingkan versi (persona sama, perubahan disorot).
6. (4:30) Produk "sudah dijual": Hubungkan data (tempel CSV penjualan 30+ hari, stok, ulasan) -> Pasca Rilis (tema, tren, prakiraan, rencana,
   What-If) -> Ringkasan Harian -> Lihat bukti -> Terima/Tunda/Tolak.

