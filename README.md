# ESP32 Otopark Kapısı Demo Sunucusu

ESP32 kapı kontrol firmware'inin canlı Go backend sözleşmesini taklit eden,
bağımlılıksız (Python stdlib) tek dosyalık demo API'si. Durum bellekte tutulur.

## Endpoint'ler
- `GET /api/gate/str?mem=&time=` → `id:acikMi:doluMu` (body + `X-Gate-Data` header)
- `PUT /api/open_gate/1` → acikMi=1 (tek atımlık tetikleyici, ilk okumada tüketilir)
- `PUT /api/gate-fullness/1?is_full=0|1` → doluMu değiştir
- `GET /api/state` → debug JSON
- `GET /` → canlı test paneli

## Çalıştırma
```
python server.py            # varsayılan PORT=8090
PORT=8080 python server.py
```
Docker / PaaS: `$PORT` env'i otomatik okunur.
