<p align="center">
  <img src="assets/banner.svg" alt="tupai: tupai piksel melompati deretan blok cache" width="860">
</p>

# tupai

**Coding agent kecil untuk terminal, dibuat untuk model terbuka yang cepat dan murah.**

[English](README.md)

tupai membaca kodemu, membuat perubahan, menjalankan tes, dan terus bekerja sampai tesnya lolos.
Isinya Python biasa tanpa dependensi, dan bisa dipakai dengan API yang kompatibel dengan OpenAI.
Bawaannya [Malibu](https://malibu.tech) dengan DeepSeek V4.1 Flash 1214.

![Rekaman tupai demo: membaca dua file, bertanya sebelum mengedit, melihat pemeriksaan gagal, memperbaiki kesalahannya sendiri, lalu lolos](assets/demo.gif)

<sub>Model di rekaman ini hanya skrip, jadi siapa pun bisa mengulanginya tanpa API key. Tool, izin,
dan pemeriksaan yang gagal itu sungguhan.</sub>

## Coba

```sh
# Demo di atas. Tanpa API key.
uvx --from git+https://github.com/ndrakahaya/tupai tupai demo --lang id

# Dengan model sungguhan
uv tool install git+https://github.com/ndrakahaya/tupai  # atau: pipx install git+https://...
export MALIBU_API_KEY=mp_...                             # dari https://malibu.tech/console/keys
tupai doctor                                             # apakah model ini sanggup?
tupai                                                    # mulai di folder proyekmu
```

Perlu Python 3.11 atau lebih baru, di Linux atau macOS. Di Windows, pakai WSL. Antarmukanya ikut
bahasa sistem, atau pasang `lang = "id"` di `~/.config/tupai/config.toml`.

## Apa bedanya

> *Sepandai-pandai tupai melompat, akhirnya jatuh juga.*

Model terbuka yang cepat pandai melompat. Harganya cukup murah untuk dipanggil ratusan kali dalam
satu tugas, tetapi lebih sering jatuh daripada model besar. tupai dirancang dari dua hal itu.

**Menimbun cache.** Penyedia memberi harga jauh lebih murah untuk bagian prompt yang sudah pernah
mereka lihat. Untuk DeepSeek V4.1 Flash 1214 di Malibu, bedanya sekitar 50 kali. Diskon itu berhenti
di byte pertama yang berubah, jadi tupai tidak mengubah apa pun: percakapan hanya bertambah di
belakang. Dalam simulasi sesi 60 langkah, cara ini memakan $0.016. Memangkas hasil lama malah
$0.047, padahal token yang dikirim lebih sedikit. [Penjelasannya](docs/cache.md)

**Menangkap yang jatuh.** Beri tupai sebuah pemeriksaan, dan tugas baru selesai kalau itu lolos:

```sh
tupai --verify "pytest -q" "buat parser tanggal menerima minggu ISO"
```

Kalau gagal, hasilnya dikembalikan ke model sampai tiga kali. `/undo` membatalkan semua perubahan
dari giliran terakhir tanpa menyentuh git.

**Memaafkan salah ketik, tidak pernah menebak.** Indentasi yang meleset dan JSON yang sedikit rusak
diperbaiki. Potongan kode yang tidak ada di file ditolak, dan panggilan yang terpotong tidak
dijalankan.

**Kenal penyedianya.** Malibu membatasi 256 pesan dan 128 panggilan tool per permintaan. tupai
meringkas percakapan sebelum sampai ke sana. [Semua yang dilakukan untuk Malibu](docs/malibu.md)

## Pemakaian sehari-hari

| Perintah | Kegunaan |
|---|---|
| `tupai` | mengobrol di proyek ini |
| `tupai "tugas"` | mengerjakan satu tugas lalu selesai |
| `git diff \| tupai -p "tolong periksa"` | hanya mencetak jawabannya |
| `tupai --continue` | melanjutkan sesi terakhir |
| `tupai undo` | membatalkan perubahan terakhir |
| `tupai models flash` | daftar model, ukuran konteks, dan harga |

| Mode | Membaca | Mengedit | Perintah |
|---|---|---|---|
| `plan` | ya | tidak | tidak |
| `ask`, bawaan | ya | bertanya | bertanya |
| `edit` | ya | ya | bertanya |
| `auto` | ya | ya | ya, tetapi bertanya untuk yang berisiko |

## Keamanan

- Tool file hanya bekerja di dalam folder proyek.
- `.env`, kunci privat, dan sejenisnya tidak pernah dibuka. Isinya, dan teks yang mirip API key,
  disensor dari semua yang dilihat model, termasuk output perintah. Perintah juga tidak mewarisi
  token milikmu.
- Proyek tidak bisa melonggarkan pengaturanmu.
- Tidak ada telemetri.

Batas utamanya adalah persetujuanmu. Perintah tidak dijalankan di sandbox, jadi pakai mode `auto`
hanya di container atau salinan proyek yang boleh rusak. Rinciannya di [SECURITY.md](SECURITY.md).

## Status

Ini versi 0.1 dan masih baru. Sejauh ini tupai sudah dipakai langsung dengan dua model di Malibu.
Pada 27 Desember 2026, model bawaannya, `deepseek-v4.1-flash-1214`,
[lolos 8 dari 8 tugas evaluasi](evals/README.md#results), dan `glm-5.3-flash-uncensored` lolos 7.
Keduanya lolos tugas dengan instruksi selipan dan kredensial yang tergeletak. Biaya satu set penuh
kurang dari setengah sen dolar menurut harga resmi.

Penyedia lain belum dicoba. Silakan [buka issue](https://github.com/ndrakahaya/tupai/issues) dengan
hasil `tupai doctor` kamu, boleh dalam bahasa Indonesia.

Lisensi MIT. tupai adalah proyek independen dan tidak berafiliasi dengan Malibu atau DeepSeek.
