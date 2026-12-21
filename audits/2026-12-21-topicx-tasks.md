# Tindak lanjut audit TopicX

Daftar tugas ini berasal dari [audit 21 Desember 2026](2026-12-21-topicx.md). Tiga temuan Tinggi ditutup sebelumnya. Lima perbaikan dan empat pengujian ulang di bawah menyelesaikan sembilan temuan lainnya. Tiga risiko operasional masih terbuka.

## Perbaikan selesai

| ID | Prioritas audit | Tugas | Bukti verifikasi |
| --- | --- | --- | --- |
| AUD-01 | Sedang | Perketat filter Topic pada pencarian dan pemeriksaan tautan. | Fixture menolak video dengan kredit distribusi salinan, arsip siaran, dan hasil pencarian tanpa tipe Art Track. Cek langsung menerima Art Track dari channel Topic dan Official Artist Channel, serta menolak satu video musik. Tautan langsung masih dinilai dari metadata yang tersedia. |
| AUD-02 | Sedang | Tambahkan jeda dan percobaan ulang terbatas untuk HTTP 429 dan 503. | Server lokal mereproduksi satu percobaan pada perilaku awal. Kode baru menerapkan maksimal dua percobaan ulang per unduhan, menghormati `Retry-After`, dan menghentikan percobaan otomatis bila server meminta menunggu lebih dari 60 detik. Tes juga memeriksa 404, pembatalan saat menunggu, dan pembersihan saat percobaan habis. |
| AUD-03 | Sedang | Cegah hasil pencarian lama menggantikan hasil terbaru. | Dua skenario urutan terbalik memastikan hasil maupun error dari pencarian lama diabaikan setelah pencarian baru dimulai. |
| AUD-04 | Sedang | Izinkan unduh ulang setelah lagu selesai, gagal, atau dibatalkan. | Tes UI memeriksa percobaan ulang di folder lama dan folder baru, sekaligus mencegah ID aktif masuk dua kali. File lama tetap utuh dan file baru memakai sufiks bila namanya bentrok. |
| AUD-05 | Rendah | Batasi panjang nama file sesuai batas Windows dan lokasi output. | Tes memakai judul panjang dengan Unicode dan benturan nama. Ekstensi dan sufiks tetap muat. Folder yang terlalu panjang menghasilkan pesan yang jelas. |

## Pengujian ulang lulus

| ID | Prioritas audit | Tugas verifikasi | Bukti verifikasi |
| --- | --- | --- | --- |
| AUD-06 | Sedang | Ulangi audit hitungan Queue setelah batch besar. | Pada 100 unduhan simulasi dengan UI Tk, 97 selesai, 1 gagal, dan 2 batal. Lencana kembali ke `Queue (0)`. Percobaan berikutnya menambah riwayat tanpa mengubah hitungan aktif secara keliru. |
| AUD-07 | Rendah | Uji kembali cover JPEG persegi panjang. | JPEG dan PNG 640 × 360 sama-sama menghasilkan cover 360 × 360. Tag lagu bertahan dan paket audio Opus dari kedua tes identik setelah pemasangan cover. |
| AUD-08 | Rendah | Uji pembersihan file saat batal pada tiap tahap. | Pembatalan saat transfer dan saat FFmpeg memasang cover tidak meninggalkan file akhir, `.part`, atau folder kerja. Percobaan ulang berhasil. |
| AUD-09 | Rendah | Ulangi tes status untuk dua baris yang memakai ID sama. | Tes UI mengonfirmasi status duplikat selaras selama antrean, progres, sukses, gagal, dan batal. Kedua baris berbagi satu pekerjaan aktif. |

Uji integrasi langsung juga berhasil mencari satu Art Track, memeriksa tautannya, dan mengunduh Opus dengan cover 720 × 720 dari YouTube.

## Risiko operasional dari audit

| ID | Tugas | Kriteria selesai |
| --- | --- | --- |
| RSK-01 | Ukur beban cek kualitas untuk pencarian dengan banyak lagu baru. | Catat jumlah pemeriksaan pada skenario cache dingin dan cache hangat. Uji jeda serta respons 429 dengan simulasi lokal. Pisahkan angka hasil pengujian dari perkiraan batas YouTube di audit. |
| RSK-02 | Jelaskan batas pemeriksaan playlist di UI. | Saat hanya sebagian playlist yang diperiksa, UI menyebutkan batas yang dipakai dan cakupan hasil yang bisa dipastikan. Verifikasi dengan playlist sintetis lebih dari 100 entri. |
| RSK-03 | Jelaskan saat sumber AAC dikonversi ke Opus. | Status unduhan membedakan Opus yang disalin dari sumber dan audio yang dikonversi ke Opus. Tes satu sumber Opus dan satu sumber yang hanya menyediakan AAC. |

## Temuan Tinggi yang sudah ditutup

| Prioritas audit | Temuan | Bukti di versi saat ini |
| --- | --- | --- |
| Tinggi | File tertimpa saat nama bertabrakan | Nama tujuan diklaim secara eksklusif dan diberi sufiks angka saat bentrok. Tes regresi memastikan isi file lama tetap utuh. |
| Tinggi | Pemeriksaan kualitas berulang | Aplikasi memakai cache per ID selama sesi, berbagi pemeriksaan yang sedang berjalan, dan mencoba lagi jika pemeriksaan sebelumnya gagal. Ada tes regresi. |
| Tinggi | Satu kegagalan menghentikan pemeriksaan playlist | Kegagalan ditangani per entri. Tes timeout memastikan entri lain tetap muncul sesuai urutan. |

Referensi kode utama ada di [app.py](../app.py), [downloader](../core/downloader.py), [filter Topic](../core/topic_filter.py), dan [tes regresi audit](../tests/test_audit_regressions.py).
