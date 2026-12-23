# SIDEKICK

Flutter (Android + Web) dengan backend FastAPI. Panduan lokal: `docs/RUN_WINDOWS.md`.
 
## Jalankan lokal

- Backend: `backend\start-dev.ps1` (Postgres lokal + migrasi + API di `http://127.0.0.1:8000`).
- Web: `cd app; flutter run -d chrome --web-port 8080` (`API_BASE_URL` bawaan `http://127.0.0.1:8000`).

## Deploy ke Vercel (satu proyek, satu origin)

Frontend memanggil `/api/...`; fungsi Python `api/index.py` memasang FastAPI di `/api` (awalan `/api` dilepas, jadi `/api/health` sampai ke `/health`).

Pengaturan proyek Vercel (Root Directory = root repo, `vercel.json` sudah memuat sisanya):

| Pengaturan | Nilai | 
|---|---|
| Framework Preset | Other |
| Install Command | `echo skip` (dari `vercel.json`) |
| Build Command | `bash scripts/vercel-build.sh` (unduh Flutter 3.50.1, `flutter build web --release --dart-define=API_BASE_URL=/api`) |
| Output Directory | `app/build/web` |
| Python | 3.12 (`.python-version` di root; Vercel hanya mendukung 3.12, 3.13, 3.14) |
| Dependensi Python | `requirements.txt` di root (diekspor dari `backend/uv.lock`, tanpa grup dev) |
| Fungsi | `api/index.py`, `maxDuration` 300 dtk, menyertakan `backend/sidekick`, `backend/fixtures`, `backend/migrations` |

Perbarui `requirements.txt` setiap `backend/uv.lock` berubah:
`cd backend; uv export --no-dev --no-hashes --no-emit-project --frozen -o ../requirements.txt`

### Variabel lingkungan (Vercel > Settings > Environment Variables)

| Nama | Scope | Keterangan |
|---|---|---|
| `DATABASE_URL` | Production, Preview | Wajib. Postgres (dengan pgvector) sebagai role `sidekick_app`. Tanpa ini `/api/*` menjawab 503 JSON. |
| `DEEPSEEK_API_KEY` | Production, Preview | Opsional, hanya server. |
| `SIDEKICK_LIVE` | Production (Preview bila perlu) | `1` hanya bila pemilik menyetujui panggilan berbayar. |
| `SIDEKICK_PROVIDER`, `SIDEKICK_MODEL`, `SIDEKICK_TIMEOUT_S` | Production, Preview | Opsional. |
| `ANTHROPIC_API_KEY`, `TAVILY_API_KEY` | Production | Hanya bila `SIDEKICK_PROVIDER=anthropic`. |
| `SIDEKICK_ID_HASH_KEY` | Production | Acak, bila ada ulasan nyata. |
| `CORS_ORIGINS` | - | Kosongkan (satu origin). |
| `API_BASE_URL` | Production, Preview | Opsional; bawaan `/api`. Build gagal bila kosong atau berisi localhost/127.0.0.1. |

Jangan pasang `ADMIN_DATABASE_URL` di Vercel. Tidak ada rahasia yang masuk `--dart-define`; hanya `API_BASE_URL` yang ikut ke bundel web.

### Postgres dan migrasi

Butuh Postgres dengan ekstensi `vector` (mis. Supabase). Jalankan migrasi sekali dari laptop, tidak pernah lewat request:

```
cd backend
$env:ADMIN_DATABASE_URL = "<url admin, koneksi langsung atau session pooler>"
$env:SIDEKICK_APP_DB_PASSWORD = "<sandi alfanumerik untuk role sidekick_app>"
uv run python -m sidekick.migrate
```

Perintah membuat role `sidekick_app` dan menerapkan `backend/migrations/*.sql` (idempoten, memakai advisory lock; hanya nama migrasi yang dicetak). Lalu isi `DATABASE_URL` dengan URL yang sama tetapi user `sidekick_app` dan sandi tadi. Bila user admin berbentuk `postgres.<ref>` (pooler Supabase), user aplikasi otomatis menjadi `sidekick_app.<ref>`. Query `?sslmode=require` ikut terbawa. Jangan memakai transaction pooler (port 6543) untuk migrasi: advisory lock dan DDL butuh sesi.

### Cek setelah deploy

`GET https://<domain>/api/health` harus `{"status":"ok"}`; `/api/apa-saja` harus JSON 404; refresh di halaman dalam Flutter harus memuat aplikasi.

## Batasan produksi

- Pekerjaan AI yang berjalan sebagai `BackgroundTasks` di serverless (analisis, retry, perluas riset, interpretasi rekomendasi/skenario/rencana) belum terverifikasi sampai ada uji deploy publik. Fungsi dapat dihentikan setelah respons dikirim; pemulihan lewat `STALE_AFTER` 10 menit hanya membuka kunci, bukan melanjutkan pekerjaan.
- Pembatas percobaan masuk ada di memori proses; tidak dibagi antar instance serverless.
- Reset kata sandi lewat outbox dimatikan di produksi (belum ada penyedia email); `DEV_OUTBOX_DIR` dikosongkan.
- Ukuran dependensi Python terpasang (Linux, Python 3.12) sekitar 376 MB, di bawah batas bundel 500 MB; tambahan paket besar perlu dicek ulang.
- Build mengunduh Flutter SDK (~1 menit tiap build; cache Vercel tidak dijamin).
- Perutean `/api/*` ke fungsi dengan path asli utuh diasumsikan dari perilaku runtime Vercel; belum diuji di deploy nyata.
