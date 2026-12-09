# Arsip

Bahan pembanding dan riwayat pengembangan. **Tidak dipakai aplikasi saat berjalan** dan tidak
ikut diunggah ke Vercel (lihat `.vercelignore`).

| Isi | Keterangan |
|---|---|
| `model_indo.pt` | Checkpoint PyTorch asli hasil `riset/03_latih_uji_data_Indonesia.ipynb`. Aplikasi memakai hasil konversinya, `backend/data/model_indo.npz` (NumPy), karena PyTorch tidak dipakai di server. |
| `referensi_torch/` | Prototipe awal API + inferensi beserta 28 uji pytest, termasuk `tests/ref_notebook.py` (salinan logika pemotongan patch Notebook 3). Meski namanya "torch", `inferensi.py` di sini juga sudah memakai NumPy/`tifffile`/`utm`. |
| `ringkasan_indo.json` | Metrik evaluasi LOEO dan tabel ambang dari notebook. Dulu ditampilkan di panel *Kualitas model* di Ringkasan (panel itu sudah dihapus). |
| `bandingkan_backend.py` | Memeriksa bahwa backend aktif (NumPy) menghasilkan bobot, probabilitas, dan potongan patch yang sama dengan model PyTorch + logika Notebook 3. Butuh `torch` dan `rasterio`. |

Menjalankan pembanding (di lingkungan yang punya `torch` dan `rasterio`):

```powershell
python arsip/bandingkan_backend.py --backend backend --legacy arsip/referensi_torch --pt arsip/model_indo.pt --data backend/data
```

Pakai bila bobot model diganti: ekspor ulang `.pt` ke `.npz`, lalu pastikan hasilnya cocok.
