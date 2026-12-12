# PDF Studio (çalışma adı) — Aşama 6 (güvenlik + paketleme)

Hızlı, yerel çalışan, Acrobat benzeri PDF uygulaması. Bu sürüm **Aşama 0**: görüntüleyici.
Sonraki aşamalar: sayfa işlemleri, düzenleme, çeviri (DeepL/Google/yapay zekâ), Office dönüşümleri, OCR.

## Çalıştırma

**Windows:** `run.bat` dosyasına çift tıklayın. İlk çalıştırmada sanal ortam kurar ve paketleri indirir (Python 3.10+ gerekir).
Belirli bir dosyayla açmak için: `run.bat "C:\dosyalar\brosur.pdf"`

**Mac / Linux:** `./run.sh [dosya.pdf]`

Elle kurulum: `pip install -e .` sonra `python -m pdfstudio [dosya.pdf]`

## Şu an neler var

| Özellik | Kısayol |
|---|---|
| Aç / sürükle-bırak / son açılanlar | Ctrl+O |
| Yakınlaştır / uzaklaştır | Ctrl+= / Ctrl+- veya Ctrl+fare tekerleği (imleç noktasına sabitlenir) |
| Genişliğe sığdır / sayfaya sığdır / %100 | Ctrl+1 / Ctrl+2 / Ctrl+0 |
| Sayfa gezinme | Ctrl+↑/↓, Ctrl+Home/End, Ctrl+G, sayfa kutusu |
| Bul (tüm belge, vurgulu) | Ctrl+F, F3 / Shift+F3 |
| Küçük resimler, yer imleri (kenar çubuğu) | F9 |
| Parola korumalı PDF | açarken sorulur |
| Bozuk / kesik PDF | otomatik onarılır, durum çubuğunda belirtilir |
| Tutma-sürükle ile kaydırma | sol fare tuşu |

### Aşama 1 — sayfa düzenleme, kaydetme, dosya işleri

| Özellik | Nasıl |
|---|---|
| Sayfaları seç | Küçük resim panelinde tıkla / Ctrl / Shift (seçim yoksa görünen sayfa hedeftir) |
| Döndür | Sayfa menüsü veya sağ tık; Ctrl+Shift+R (sağa) / Ctrl+Shift+L (sola) |
| Sil | Delete (küçük resim paneli odaktayken) veya Sayfa → Sayfaları sil |
| Yeniden sırala | Küçük resimleri sürükle-bırak (mavi çizgi hedefi gösterir) veya Ctrl+Shift+↑/↓ |
| Boş sayfa / başka PDF'ten sayfa ekle | Sayfa menüsü, sağ tık |
| Geri al / ileri al (sınırsız, kayıttan sonra da) | Ctrl+Z / Ctrl+Y |
| Kaydet / Farklı kaydet | Ctrl+S / Ctrl+Shift+S — atomik yazım (önce geçici dosya); hedef kilitliyse değişiklikler korunur, "Farklı kaydet" önerilir |
| Kaydedilmemiş değişiklik uyarısı | başlıkta `*`, kapatırken/başka dosya açarken sorulur |
| Birleştir (sıralı, yer imi ekler) | Dosya → Dosyaları birleştir… |
| Böl (her N sayfa / aralıklar / yer imleri) | Dosya → Böl… |
| Sayfaları yeni dosyaya çıkar | Dosya → Sayfaları dosyaya çıkar… |
| Boyutu küçült (Hafif kayıpsız / Orta ~150 dpi / Güçlü ~100 dpi) | Dosya → Boyutu küçült… — orijinale dokunmaz, sonucu ayrı dosyaya yazar |
| PDF motoru çökerse | düzenlemeler otomatik yeniden uygulanır, kullanıcıya bildirilir |

Sayfa aralığı yazımı: `1-3, 5, 8-` (`son` da yazılabilir).

### Aşama 2 — metin seçme, işaretleme, metin düzenleme

| Özellik | Nasıl |
|---|---|
| Araçlar | El (H), Metin seç (T), Metin düzenle (E), Metin ekle (A) — Araçlar menüsü / araç çubuğu |
| Metin seç + kopyala | "Metin seç" aracı, sürükle; Ctrl+C |
| Vurgula / altını çiz / üstünü çiz | seçimden sonra Ctrl+Alt+H / U / S (gerçek PDF notlarıdır, geri alınır, kaydedilir) |
| Metin düzenle | "Metin düzenle" aracıyla paragrafa tıkla → metni/boyutu/rengi değiştir. Eski metin silinir (görseller ve çizimler korunur), yenisi gömülü **Inter** yazı tipiyle yazılır (Türkçe karakterler tamam) |
| Metin ekle | "Metin ekle" aracıyla sayfada tıkla |

Metin düzenleme sınırları: orijinal yazı tipi birebir korunmaz (Inter'e geçer); bir paragraf içindeki karışık stiller (kalın/normal) tek stile iner; görsel içindeki yazılar düzenlenemez; yeni metin sığmazsa %60'a kadar küçülür, olmazsa hata verir.

### Aşama 3 — İngilizce → Türkçe çeviri (Çeviri menüsü, Ctrl+T)

Akış: metinler paragraf birimleri olarak okunur → çeviri hizmeti → **gözden geçirme tablosu** (düzenle, istemediğini işaretten çıkar) → Türkçe, orijinal metnin yerine aynı kutuya sığdırılarak yazılır. Orijinal dosyaya dokunulmaz; sonuç ayrı PDF.

| Seçenek | Not |
|---|---|
| DeepL | API anahtarı (`...:fx` ile biten ücretsiz anahtar da olur) |
| Google Cloud Translation | v2 API anahtarı |
| Claude (Anthropic API) | API anahtarı; sözlük doğrudan isteme eklenir, kalın/renkli etiketleri en iyi o korur |
| Elle (API yok) | metinleri `.tsv` olarak dışa aktarır; çevirip “Çeviri dosyasını içe aktar…” ile geri alırsın |

* **Sözlük:** CSV (`kaynak,Türkçe`). DeepL/Google'da terim yer tutucuyla korunup sonra yerine konur; Claude'da isteme eklenir.
* **Çevrilmeyenler:** model kodları (VIS-A2T200), URL/e-posta, sayılar, marka adları (`translate/rules.py` içinde `DEFAULT_KEEP`).
* **Önbellek:** `~/.pdfstudio/translation_cache.json` — aynı metin tekrar ücretlendirilmez, hata/iptalde kaldığın yerden devam edilir.
* **Sığdırma:** önce kutuyu yana genişletir, sonra %80'e, gerekirse %62'ye kadar küçültür, gerekirse +1 satır ekler; olanlar uyarı olarak raporlanır.
* Görsellerin içindeki yazılar çevrilmez (Aşama 4: OCR ile ele alınacak).
* API anahtarı yalnızca “hatırla” işaretliyse (şifrelenmeden) saklanır.
* **Test durumu:** DeepL/Google/Claude istekleri gerçek anahtarla denenmedi; istek/yanıt biçimleri birim testlerde sahte sunucuyla doğrulandı.

### Aşama 4 — dönüştürme ve OCR (Dosya menüsü)

| İş | Nasıl çalışır |
|---|---|
| Word/Excel/PowerPoint → PDF | **Windows:** Microsoft Office COM ile (en sadık sonuç; `pip install -e ".[windows]"` ile pywin32 gerekir). Office/pywin32 yoksa veya hata olursa LibreOffice'e düşer. Mac/Linux: LibreOffice |
| PDF → Word | `pdf2docx` (düzen korunmaya çalışılır; karmaşık broşürlerde elle düzeltme gerekebilir) |
| PDF → Excel | sayfalardaki tabloları bulur (her tablo ayrı sayfa); tablo yoksa metin satırlarını aktarır |
| PDF → metin / resim | .txt; PNG/JPG (36–600 dpi) |
| OCR | Tesseract dil verisiyle (Türkçe+İngilizce): taranmış sayfaların üstüne **görünmez** metin katmanı ekler → arama, kopyalama, çeviri çalışır; görünüm değişmez |

* OCR için Tesseract dil verisi (`tur`, `eng`) gerekir. Windows: Tesseract (UB-Mannheim kurulumu) ile “Turkish” dilini seçin; `TESSDATA_PREFIX` otomatik bulunur.
* Taranmış bir PDF'i çevirmek için sıra: önce OCR, sonra Çeviri.
* Test durumu: Linux'ta LibreOffice, pdf2docx ve Tesseract ile denendi. Windows'taki Office COM yolu **denenmedi**.

### Güvenlik ve sağlamlık

| Özellik | Nasıl |
|---|---|
| Parola ile koru | Dosya → Parola ile koru… (AES-256; açma/sahip parolası, yazdırma/kopyalama izni) — ayrı dosyaya yazar |
| Parolasız kopya | parolalı belgeyi açtıktan sonra Dosya → Parolasız kopya kaydet… |
| Üstveri/gizli içerik temizle | yazar/başlık/XML üstverisi, gömülü dosya, JavaScript, gizli metin, küçük resimler |
| Karart (Ctrl+Shift+K) | metin veya kalıp (e-posta, telefon, T.C. kimlik no, IBAN) → siyaha boyanır, altındaki metin ve görsel pikselleri **silinir**. Geri alınabilir; **kaydedilince kalıcı** |
| Takılan motor | yanıt beklerken 30 sn hiç yanıt gelmezse (uzun işlerde 30 dk) motor öldürülüp yeniden başlatılır, düzenlemeler tekrar uygulanır |

### Windows kurulumu (tek tıkla)

* `build_windows.bat` → `dist\PDFStudio\PDFStudio.exe`. Bilgisayarda [Inno Setup 6](https://jrsoftware.org/isinfo.php) kuruluysa ayrıca **`dist\PDFStudio-Kurulum.exe`** üretir: çift tıkla kur, Başlat menüsü/masaüstü kısayolu, “Birlikte aç” listesi, yönetici izni gerekmez.
* Python/derleme araçlarını kurmak istemezsen: projeyi GitHub'a yükle → Actions → “Windows kurulum dosyasi” → Run workflow; çıkan `PDFStudio-Kurulum` dosyasını indir (`.github/workflows/build-windows.yml`).
* Kurulumdan sonra Python gerekmez. `run.bat` yalnızca geliştirme içindir (daha yavaş açılır).
* Açılış hızı: arayüz işlemi PDF motorunu yüklemez; motor ayrı işlemde arka planda başlar. İlk açılışta Windows Defender dosyaları taradığı için birkaç saniye daha uzun sürebilir.
* Linux'ta paketleme + açılış denendi; Windows'ta **denenmedi**. OCR için Tesseract ayrıca kurulmalı.

## Mimari (kısaca)

```
Arayüz işlemi (PySide6, PDF motoruna HİÇ dokunmaz)
   │  borular (multiprocessing, spawn)
   ▼
Sunucu işlemi (PyMuPDF)  ← tüm PDF işi burada: render, arama, küçük resim, sayfa boyutları
```

* **Tile tabanlı çizim:** sayfa 512×512 px parçalara bölünür, yalnızca görünen + biraz çevresi çizilir.
  13.000 pt'lik tek sayfa ya da binlerce sayfa aynı şekilde akıcı çalışır; bellek bütçeli LRU önbellek (384 MB).
* **Son istek kazanır:** hızlı kaydırmada eski, artık görünmeyen tile'lar hiç çizilmez.
* **Yakınlaştırırken bulanık ara görüntü:** yeni tile gelene kadar eski ölçekli tile esnetilerek gösterilir.
* **Kararlılık:** PyMuPDF thread-safe değildir ve bozuk bir PDF motoru çökertebilir → motor ayrı işlemde.
  Çökerse arayüz kapanmaz; motor otomatik yeniden başlar ve belge yeniden açılır.
* **Sayfa boyutları arka planda taranır** (200'erli paketler); ilk sayfa anında görünür.

```
src/pdfstudio/
  core/   layout.py (yerleşim, tile matematiği)  cache.py (LRU)  server.py (motor işlemi)  client.py (işlem yönetimi)
  ui/     viewer.py (görüntüleyici)  panels.py (küçük resim/yer imi/arama)  main_window.py  client_qt.py
tests/    test_core.py (motor, 15 test)   test_ui.py (arayüz, offscreen, 11 test)
tools/    bench.py (ölçüm + ekran görüntüsü):  python tools/bench.py dosya.pdf /tmp/cikti "aranacak"
```

## Testler

```
pip install -e ".[dev]"
python -m pytest -q
```

## Bilinen sınırlar (sıradaki aşamalarda)

* Birleştir/böl/küçült işleri sırasında motor meşgul olur (ilerleme penceresi görünür, iptal yok); çok büyük dosyada bu süre içinde sayfa çizimi bekler.
* Küçültme yalnızca görselleri yeniden örnekler ve yazı tiplerini küçültür; PDF içindeki vektör/gömülü dosya içeriği değişmez.
* Kilitli hedef dosyada kayıt başarısız olursa yanında `.pdfstudio-*.tmp` geçici dosyası kalabilir.
* Metin seçme/kopyalama henüz yok.
* Çok uzun tek sayfalarda küçük resim anlamlı değil (ince şerit).
* Motor takılırsa (çökmeden donarsa) zaman aşımı koruması henüz yok; yalnızca çökme korunuyor.
* Windows'ta `run.bat` ile denenmedi; testler Linux üzerinde (offscreen) yapıldı.
