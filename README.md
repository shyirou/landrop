# 📡 LAN Drop

Transfer file **Desktop ⇄ HP** lewat **1 jaringan WiFi / LAN yang sama**.
Tanpa QR code, tanpa aplikasi tambahan di HP, dan tanpa install paket pihak ketiga.

## Cara pakai

1. Pastikan **komputer dan HP terhubung ke WiFi / jaringan lokal yang sama** (atau hotspot HP / Mobile Hotspot Windows).
2. Klik dua kali **`start.bat`** (atau jalankan `python app.py`).
3. Browser di komputer akan terbuka dan menampilkan alamat jaringan, misalnya:
   - `http://10.10.10.139:8000` (IP lokal)
   - `http://nama-komputer.local:8000` (nama komputer)
4. Ketik alamat tersebut di **browser HP** (Chrome / Safari).
   - Di komputer, bagian **HP Terhubung** akan otomatis mendeteksi HP yang masuk.
5. Mengirim file:
   - **Komputer → HP**: seret/pilih file di komputer, lalu tekan **Unduh** di HP.
   - **HP → Komputer**: ketuk area pilih file di HP. File tersimpan otomatis di folder `files/`.

> Saat pertama kali dijalankan, Windows Firewall akan meminta izin. Pilih **Allow / Izinkan** untuk
> jaringan **Private** agar HP di jaringan yang sama bisa terhubung.

## Fitur

- **Khusus 1 jaringan lokal**: hanya perangkat dari jaringan lokal (LAN/WiFi/Hotspot) yang diizinkan mengakses, akses dari internet ditolak otomatis
- **Tanpa QR & tanpa token berubah-ubah**: alamat bisa langsung di-bookmark di browser HP untuk pemakaian berikutnya
- **Deteksi jaringan & HP terhubung**: menampilkan adapter aktif (Wi-Fi / Ethernet / Mobile Hotspot), alamat `.local`, dan daftar HP yang sedang aktif
- **Transfer dua arah**: kirim banyak file sekaligus dengan progress bar dan kecepatan transfer
- **Aman untuk file besar**: streaming per 1 MB ke disk, download mendukung resume (HTTP Range)
- **Murni Python bawaan**: tidak perlu `pip install` apa pun

## Pengaturan

| Variabel | Default | Keterangan |
|---|---|---|
| `PORT` | `8000` | Port server (otomatis cari port kosong lain jika sedang dipakai) |

Contoh: `set PORT=9000 && python app.py`
Tambahkan `--no-browser` jika tidak ingin browser komputer dibuka otomatis.

## Troubleshooting

- **HP tidak bisa membuka alamat** → pastikan HP & komputer berada di jaringan/WiFi yang sama, izinkan Python di Windows Firewall, dan pastikan profil jaringan Windows = *Private*. Jika WiFi publik/kantor memblokir komunikasi antar perangkat (*AP/client isolation*), gunakan Mobile Hotspot Windows atau hotspot HP.
- **Ada beberapa alamat yang tampil** → pilih alamat yang berlabel **Utama** (atau **Mobile Hotspot** jika HP tersambung ke hotspot Windows).
