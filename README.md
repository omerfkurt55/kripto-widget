# Kripto Widget

Windows masaüstü için, her zaman üstte duran **hafif bir Binance fiyat ve kâr/zarar widget'ı**.
Tek dosya, ek kütüphane yok, arka planda neredeyse sıfır kaynak.

<p align="center">
  <img src="docs/widget.png" width="333" alt="Kripto Widget: canlı fiyatlar, 24 saatlik değişim ve pozisyon kâr/zararı">
  <br><sub>Fiyatlar canlı; pozisyonlar örnek verilerdir.</sub>
</p>

## Öne çıkanlar

- **Canlı fiyatlar**: BTC, PAXG, ETH, USDT/TRY ya da istediğin coin; 5 / 15 / 60 sn'de bir
- **Seçilebilir % değişim**: son 4, 8, 12 veya 24 saat
- **Pozisyon ve K/Z ($)**: Binance TR + Binance Global hesaplarını birleştirir, ortalama maliyeti
  işlem geçmişinden hesaplar (TL ile yapılan alımlar o anki kurdan dolara çevrilir)
- **Çok hafif**: ~37 MB RAM, tek çekirdeğin ~%0.1'i
- **API ban'ına karşı korumalı**: dahili rate limiter, pozisyon senkronu varsayılan kapalı
- **Sistem tepsisi**: tıkla gizle/göster, üzerine gel fiyatları gör
- **Konumunu hatırlar**: çoklu monitör destekli, nerede bıraktıysan orada açılır
- **Gizlilik modu**: miktar ve $ değerlerini `***` ile gizle (ekran paylaşırken)

## Kurulum

1. Bu repoyu indir (**Code → Download ZIP**) ve bir klasöre çıkar
2. `kur.bat`'a çift tıkla

Hepsi bu. Python yoksa sorup kendisi kurar (yönetici izni gerekmez), widget'ı başlatır ve
bilgisayar açılınca otomatik çalışacak şekilde ayarlar. Kaldırmak için: `kur.bat kaldir`

> Gereksinim: Windows 10/11. Python 3.10+ (yoksa `kur.bat` kurar).

## Kullanım

| Eylem | Sonuç |
|---|---|
| Sürükle | Taşı (konum kaydedilir) |
| Çift tık | Kompakt mod (sadece fiyatlar) |
| Sağ tık | Menü: coin ekle/çıkar, süreler, saydamlık, üstte tut, konumu sabitle, değerleri gizle |
| Tepsi simgesi: sol tık | Gizle / göster |
| Tepsi simgesi: sağ tık | Aynı menü |

## Pozisyon ve kâr/zarar (isteğe bağlı)

Fiyatlar için hiçbir şey gerekmez. Pozisyonlarını görmek için:

1. Binance'te **sadece okuma (Read Only)** yetkili bir API anahtarı oluştur.
   İşlem ve çekim yetkisi **verme**.
2. Widget'a sağ tık → **API anahtarları...** → yapıştır → **Kaydet ve test et**

Anahtarlar yalnızca kendi bilgisayarındaki `.env` dosyasında durur, Binance dışında hiçbir yere
gönderilmez. İşlem geçmişi bir kez çekilir ve yerelde saklanır; sonraki senkronlar sadece yeni
işlemleri ister.

## API limitleri

Tüm istekler tek bir rate limiter'dan geçer, Binance'in limitlerinin çok altında kalır:

| Kural | Değer |
|---|---|
| Dakikalık weight bütçesi | 1200 (Binance limiti 6000) |
| İstek sıklığı | Global: saniyede en fazla 10, Binance TR: 0.4 sn arayla |
| Binance kullanımı %80'i geçerse | Dakika sonuna kadar bekler (aynı IP'deki başka programlar dahil) |
| 429 / 418 hatası | `Retry-After` süresi boyunca **hiç** istek atmaz |

Fiyatlar 5 sn'de bir tek bir istekle gelir (dakikada ~24 weight). Pozisyon senkronu varsayılan
**kapalı**; elle "Yenile" (en sık 2 dk'da bir) ya da 10 dk – 24 sa aralıkla açılabilir.

## Dosyalar

| Dosya | İçerik |
|---|---|
| `kripto_widget.pyw` | Uygulamanın tamamı (Python + tkinter) |
| `kur.bat` | Kurulum / kaldırma |
| `.env`, `kripto_widget.json`, `kripto_widget_data.json` | Senin anahtarların, ayarların ve verilerin; ilk çalıştırmada oluşur, repoya girmez |
