# Evrakçı

[English](README.md) | **Türkçe**

[![CI](https://github.com/ZackHaronOriginal/Evrakci/actions/workflows/ci.yml/badge.svg)](https://github.com/ZackHaronOriginal/Evrakci/actions/workflows/ci.yml)

**Ticaret ve sanayi odalarında evrak işleri için açık kaynaklı, çok yönlü bir kolaylık aracı.**
İlk modül *Tara ve Ayır*, taranmış büyük bir desteyi her belge için ayrı, aranabilir ve sayfadaki
bilgilere göre adlandırılmış PDF'lere dönüştürür. Belgeler binadan hiç çıkmaz.

Her oda ve borsa için tasarlanmıştır, herkes kendine göre ayarlayabilir: uygulama belgelerinizin
içeriği hakkında hiçbir şeyi önceden varsaymaz.

## Durum

🚧 Geliştirme aşamasında. Henüz günlük kullanıma hazır değil.

## Nasıl çalışır?

```
Evrak destesi ──► zımbaları bir kez sök ──► fotokopi besleyicisinden partiler halinde tara ──► PDF'ler
                                                                                               │
   1. İş           partileri sırasıyla birleştir  ◄───────────────────────────────────────────┘
   2. Ayır         QR ayıraç sayfaları + seçili sayfalara filtre ("her N sayfa bir belge")
   3. Zaman çizgisi tüm sayfaları gör, kesimleri düzelt, sayfa döndür veya sil
   4. OCR          Türkçe metin katmanı, aranabilir PDF'ler
   5. Şablonlar    kendi değişkenleriniz, örn. {Firma_Unvani}, örnek belge üzerinde işaretlenir
   6. Kontrol      okunan değerleri kontrol et ve düzelt
   7. Dışa aktar   her belge için ayrı PDF, değişkenlerinize göre adlandırılmış + Excel listesi
```

1–3. adımlar bugün komut satırından çalışıyor (aşağıya bakın). Diğerleri yapım aşamasında.
Tasarım belgesi: [docs/superpowers/specs/2026-11-06-scan-and-split-design.md](docs/superpowers/specs/2026-11-06-scan-and-split-design.md)

## Pencere

Başlık şeridinde altı sekme (Ctrl+1 – Ctrl+6), komut satırıyla aynı çekirdek. Ctrl+K komut
paletini, Shift+F1 tüm kısayolları, Ctrl+, ayarları açar (açık, koyu ve yüksek karşıtlık
temaları, %100 – %150 yazı boyutu, yoğunluk). Ekranlarda yalnızca uydurma örnek veriler vardır
(açık tema, 1366x768).

| | |
|---|---|
| ![Yükle](docs/screenshots/yukle.png) | ![Kontrol](docs/screenshots/kontrol.png) |
| ![Şablonlar](docs/screenshots/sablonlar.png) | ![Değerler](docs/screenshots/degerler.png) |
| ![Dışa Aktar](docs/screenshots/disa-aktar.png) | ![Rehber](docs/screenshots/rehber.png) |

## İlkeler

- **Yerel çalışır.** Odanın kendi bilgisayarlarında çalışan bir masaüstü uygulamasıdır (önce Windows, ardından Linux ve macOS). Bulut OCR yok, üçüncü taraflara yükleme yok. KVKK açısından güvenlidir.
- **Son söz insanda.** Uygulama önerir, personel onaylar. OCR hata yapabilir; Kontrol ekranı bu hataları yakalamak içindir.
- **Önce Türkçe.** Arayüz, komut satırı ve rehber Türkçedir.
- **Ayarlanabilir, sabit kodlanmamış.** Şablonları ve değişkenleri kullanıcı oluşturur. Kodda
  belirli bir belgeye özgü hiçbir şey yoktur.
- **Önce komut satırı.** Her şey `evrakci` komut satırından yapılabilir. Pencere, aynı çekirdeğin
  üzerindeki ikinci bir giriş noktasıdır.
- **Kolay kurulum.** Personel için normal bir Windows kurulum dosyası. Python bilgisi gerekmez.

## Klasör yapısı

```
src/evrakci/pipeline/   Çekirdek işleme (Qt'siz): işler, sayfa inceleme, kesimler, PDF yazma
src/evrakci/cli/        `evrakci` komut satırı
src/evrakci/ui/         PySide6 (Qt) penceresi (`evrakci-arayuz`)
tests/                  Otomatik testler
docs/                   Mimari, lisans ve tarama rehberi
samples/synthetic/      Yalnızca SAHTE test belgeleri (aşağıya bakın)
```

Tarama rehberi: [docs/tarama-rehberi.md](docs/tarama-rehberi.md)

## ⚠️ Gerçek belgeleri asla yüklemeyin

Bu depo herkese açıktır. **Gerçek belgeleri veya üye bilgisi içeren hiçbir şeyi depoya
eklemeyin.** "Sadece test için" bile olsa. `samples/synthetic/` içindeki sahte belgeleri kullanın.
Gerçek taramalar git tarafından yok sayılan `data/` klasöründe durmalıdır.

## Kurulum (Windows)

Kurulum dosyası GitHub Actions'ta otomatik üretilir ("Windows installer" iş akışı): son başarılı
çalıştırmayı açıp **Evrakci-Kurulum** dosyasını indirin. Pencereyi (`evrakci-arayuz`), komut satırını
(`evrakci`), Tesseract'ı ve resmi Türkçe OCR verisini kurar; başka bir şey kurmanız gerekmez. İş
verileri kullanıcı klasörünüzde durur ve kaldırırken silinmez. Paketlenen bileşenlerin lisansları:
kurulum klasöründe `licenses\NOTICE.txt`.

## Geliştirme

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
ruff check . && pytest
```

`evrakci` komut satırını çalıştırır. `evrakci-arayuz` pencereyi açar.

### Komut satırı

```bash
evrakci ayirac ayirac.pdf --adet 10                 # QR ayıraç sayfaları yazdır
evrakci is olustur "Seçim 2026" tarama1.pdf tarama2.pdf   # iş numarasını yazar
evrakci is filtre <no> 1-40 2                       # 1-40. sayfalar: her 2 sayfa bir belge
evrakci is kes <no> 57                              # 57. sayfanın önüne ek kesim
evrakci is kesim-onayla <no> 57                      # 57. sayfadaki belirsiz kesimi onayla
evrakci is goster <no>                              # belgeleri listele
evrakci is disa-aktar <no> --cikti cikti            # her belge için ayrı PDF
```

Dışa aktarılan her PDF'e aranabilir Türkçe metin katmanı eklenir ve PDF/A-2b olarak kaydedilir
(Ghostscript gerekmez). PDF/A doğrulamasından geçemeyen dosya normal aranabilir PDF olarak yazılır
ve bu çıktıda belirtilir. `--metin-katmani-yok` metin katmanını atlar. Tek dosya için:
`evrakci ocr giris.pdf cikti.pdf`. OCR, kuruluysa Tesseract'ın resmi `tur_best` verisini kullanır
(`evrakci ocr-modelleri-indir`). Motor karşılaştırması:
[docs/ocr-motor-karsilastirma.md](docs/ocr-motor-karsilastirma.md).

Sayfa numaraları her zaman taranan destenin sırasıyla aynıdır. Tüm komutlar için:
`evrakci --help` ve `evrakci is --help`.

### Şablonlar

Şablonu siz yaparsınız: değişkenlere kendiniz ad verin, sonra her birinin sayfadaki yerini
işaretleyin (sol üst köşeden milimetre). Aynı türden başka örnek belgelerden ek kutular (varyant)
ekleyebilirsiniz; sırayla denenir, ilk güvenilir okuma kullanılır.

```bash
evrakci sablon olustur "Seçim Yetki Belgesi"                      # şablon numarasını yazar
evrakci sablon degisken-ekle <sablon> "Firma Ünvanı" --zorunlu
evrakci sablon bolum-ekle <sablon> "Firma Ünvanı" --sayfa 1 --kutu 20,40,150,50
evrakci sablon bolum-ekle <sablon> "Firma Ünvanı" --sayfa 1 --kutu 20,40,150,62 --ornek uzun.pdf
evrakci sablon dosya-adi <sablon> "{Firma Ünvanı}"
evrakci sablon test <sablon> ornek.pdf                            # her kutunun ne okuduğunu gör
evrakci is sablon-uygula <no> 1-40 <sablon>
evrakci is oku <no>                                               # şablonlu tüm belgeleri oku
```

Şablonlar `sablon disa-aktar` / `sablon ice-aktar` ile başka bilgisayarlara taşınabilir.

### Etiketle okuma, değer biçimleri, ortak etiket listeleri

Bir bölüm sayfada bir **etiketi** arayıp değeri yanından okuyabilir; değerin her belgede aynı
yerde olması gerekmez. İsteğe bağlı **biçimler** (`#` rakam, `@` harf, `+` bir ya da daha çok)
uymayan okumaları işaretler, listelenen **ekler** saklanan değerden çıkarılır.

```bash
evrakci etiket-listesi olustur "Ünvanlar" --tur Ünvan             # şablonların ortak listesi
evrakci etiket-listesi ekle "Ünvanlar" "Şube ünvanı"
evrakci sablon etiket <sablon> "Firma Ünvanı" 1 --etiket "Ünvanı" --ortak "Ünvanlar" --sag
evrakci sablon etiket <sablon> "Firma Ünvanı" 1 --aralik 1 -1 80 5 --serit --hassas
evrakci sablon etiket <sablon> "Firma Ünvanı" 1 --kaldir          # yeniden düz kutu
evrakci sablon bicim <sablon> "Sicil No" ekle "####"              # ayrıca: kaldir N, listele
evrakci sablon ek <sablon> ekle "ŞUBESİ"                         # çıkarılacak ekler (kaldir N, listele)
evrakci sablon ek <sablon> "Firma Ünvanı" acik                   # ekler bu değişkende uygulanır
evrakci sablon firma-adi <sablon> "Firma Ünvanı" acik            # bu değişken firmayı adlandırır
evrakci sablon ice-aktar paylas.json --birlestir                  # ya da --atla (liste farklıysa)
evrakci etiket-listesi listele                                    # ayrıca: kaldir AD N, sil AD
```

`sablon test` her etiketin nerede bulunduğunu ve okunan alanı (mm) da yazar.

**Pencerede (Şablonlar).** Bir kutuyu seçip **Etikete göre bul**'u işaretleyin: kutu artık bir
*arama alanıdır*. **Etiketler** kutusuna sayfadaki etiketi yazın (her satıra bir yazılış),
isterseniz **Ortak liste** seçin. **Okunacak aralık (mm)** dört alanla ayarlanır, **Sağında** ve
**Altında** düğmeleri, gösterilen örnekte bulunan etiketin ölçüsüne göre hazır aralık koyar.
Etiket orada henüz bulunmadıysa, arama alanının sol kenarında 4 mm yüksekliğinde ve 22 mm
genişliğinde bir etiket varsayılır (komut satırı her zaman böyle yapar). Aralığı sayfa üzerinde
sürükleyip değiştirmek henüz yok: yalnızca alanlar ve bu iki düğme. Her değişiklikten sonra
gösterilen örnek yeniden okunur: bulunan etiket çerçevelenir ve okunan aralık çizilir; etiket
bulunamazsa nedeni yazılır. **Bütün örneklerde dene** (Ctrl+T) bütün örnekleri okur. Sayfalar
hiçbir zaman yeniden sıralanmaz: etiket aramak yalnızca değerin yerini belirler.

**Biçimler.** Şablonlar'daki **Biçimler…** düğmesi, değişken için biçim listesini açar
(`#` rakam, `@` harf, `+` bir ya da daha çok). Uymayan okuma kontrol için işaretlenir. Biçim,
ekler çıkarıldıktan sonra saklanan değere bakar. Biçim eklemek ya da kaldırmak yeniden okuma
gerektirmez: okunmuş değerler Değerler, Kontrol ve dışa aktarmada biçimlerin şimdiki hâline göre
yeniden değerlendirilir.

**Ortak etiket listeleri.** Aynı alanın farklı yazılışlarını (örneğin "Ünvanı", "Şube ünvanı")
bir kez yazıp birçok şablonda kullanmak için **Ortak liste** > **Düzenle…**. Liste, şablon dışa
aktarılırken birlikte taşınır.

**Hassas alan.** Bölümde **Hassas alan** işaretliyse, o alanın metni dışa aktarılan PDF'in *metin
katmanına* girmez (aranamaz, kopyalanamaz). Sayfa görüntüsü aynen kalır: alan kağıtta olduğu gibi
görünür. Etiketi bulunamayan sayfada o sayfanın metin katmanı hiç yazılmaz. Değer yine de
okunur: Değerler'de, `index.xlsx`'te ve ad kalıbı kullanıyorsa dosya adında görünmeye devam eder.

Mürekkep ve renk süzgeci bu sürümde yok: kaşe ve mühürler yalnızca işaretlenir, süzülmez.

| | |
|---|---|
| ![Etikete göre bul ve okunan örnek](docs/screenshots/label-reading/sablonlar-etiket.png) | ![Ortak etiket listesi](docs/screenshots/label-reading/etiket-listesi.png) |

### İçeriğe göre bölme (değere göre bölme)

Her sayfası ayrı PDF olan taramalar için: sayfadaki bir değer (örneğin sicil numarası)
değiştiğinde yeni belge başlar. Şablonda bir ya da daha çok değişkeni **gruplama anahtarı**
yapın; sayfalar okunur, firmanın değiştiği yerden kesilir (aşağıda *Firma bağlama*) ve her
grupta en çok görülen okuma kazanır (oylama). Yakın yanlış okumalar (şablonun benzerlik payı içinde, varsayılan 1 karakter)
ve eşdeğer yazımlar ("LİMİTED ŞİRKETİ" = "LTD. ŞTİ.") aynı değer sayılır. Şüpheli kesimler
sessizce karara bağlanmaz, kontrol için işaretlenir.

```bash
evrakci sablon anahtar <sablon> "Sicil No" acik                  # değişken gruplama anahtarı olur
evrakci sablon esdeger <sablon> ekle "LİMİTED ŞİRKETİ" "LTD. ŞTİ."
evrakci sablon benzerlik <sablon> 1                              # benzerlik payı, 0-5 karakter
evrakci is olustur "Kasım taramaları" --klasor tarama/ --sirala olusturma   # bütün klasör
evrakci is plan-olustur <no> --sablon <sablon> --cikti plan.json  # okur, gruplar, oylar
evrakci is plan-uygula <no> plan.json                            # kesimler + değerler işe yazılır
evrakci is sec <no> kesim                                        # belirsiz kesimler
evrakci is disa-aktar <no> --cikti cikti
```

`plan.json` düz metindir, uygulamadan önce elle düzeltilebilir: bir sayfayı komşu gruba taşıyın
ya da bir grubun `value` değerini değiştirin (değiştirilen değer düzeltme olarak saklanır). Plan
yapıldıktan sonra değişen bir iş planı reddeder; planı yeniden oluşturun. Pencerede **Kontrol →
Değere göre böl…** aynı işi tek geri alma adımıyla yapar, **Şablonlar**'da gruplama anahtarı
kutusu ve "Gruplama…" ayarları, **Değerler**'de oylama ("Oylama: 3/4 sayfa", diğer okunanlar)
görünür.

Büyük bir iş parça parça okunabilir (`--sayfalar 1-500`, sonra `501-1000`, …); ancak bir belgenin
ortasından başlayan plan, aralığın başında keser ve bu kesimi belirsiz işaretler ("Aralık
sınırı"). En sonda bütün iş için bir plan daha yapın: okumalar işte saklandığından son geçiş
hiçbir sayfayı yeniden okumaz, yalnızca gruplar. `--klasor` yalnızca klasörün kendi içindeki
PDF'leri alır; penceredeki **Klasör ekle** alt klasörlerdekileri de alır.

| | |
|---|---|
| ![Gruplama ayarları](docs/screenshots/content-grouping/sablonlar-gruplama.png) | ![Değere göre böl](docs/screenshots/content-grouping/kontrol-bol-diyalog.png) |
| ![Değer kesimleri](docs/screenshots/content-grouping/kontrol-deger-kesimi.png) | ![Oylama](docs/screenshots/content-grouping/degerler-oylama.png) |

**Firma bağlama (yaratılış sırası boyunca).** Şablonda bir değişkeni **Firma adı** yapın (aynı
değişken hem gruplama anahtarı hem firma adı olamaz). Bölme, belgeleri sayfaların yaratılış sırası
boyunca keser; bir belge kesintisiz bir dizidir ve zaman (saat) tek başına asla kesmez. Her sayfa
anahtarlarının firmasını, anahtarı yoksa adlarının ait olduğu firmayı alır; art arda iki sayfa
farklı firmalara aitse yeni belge başlar:

- **Arada kalan:** aynı firmanın iki sayfası arasındaki her şey o firmaya aittir; aradaki bir
  sayfa başka bir firmanın güvenilir anahtarını taşıyorsa sıra korunur, o sayfanın çevresinden
  kesilir ve iki kesim de belirsiz işaretlenir (`karisik`).
- **Komşu:** yalnızca firma adı taşıyan ve hiçbir firmaya (ya da iki firmaya) uyan sayfa, adları
  benzerlik payı içinde kalan önceki ya da sonraki belgeye katılır; ikisi de uymuyorsa ya da ikisi
  de uyuyorsa önceki belgede kalır ve `okunamadi` işaretlenir.
- **Tekrar (`tekrar`):** daha sonra yeniden görünen bir firma orada yeni belge başlatır ve belirsiz
  işaretlenir ("Bu firma daha önce de geçti").

İki firmanın anahtarını birden taşıyan sayfa ve iki firmayı birleştiren sayfa belirsiz
işaretlenir. Belirsiz bir kesimi doğruysa **Kontrol**'de sağ tık menüsündeki **Kesimi onayla** ile
(komut satırı: `evrakci is kesim-onayla <no> 57`) onaylayın; bir sonraki bölmede yeniden
işaretlenmez. Sayfalar hiçbir zaman yeniden sıralanmaz. Gruplama… ayarlarında **Kaldırılacak
ekler** ("ŞUBESİ", "LTD. ŞTİ." gibi), **Ekleri kaldır** işaretli değişkenlerin saklanan
değerinden çıkarılır.
Firma adı olan bir değişkende **Ekleri kaldır** işaretliyse dosya adına ünvan, şirket türü
("LİMİTED ŞİRKETİ", "A.Ş.") ve ardından gelen şube kısmı olmadan yazılır
(`1234 - ÖRNEK GIDA SANAYİ`); değer ve index.xlsx tam ünvanı tutar.

İçerikle gruplanan bir belgenin değerleri, sayfalarının oyudur: firmanın adı ve numarası ilk
sayfada değil herhangi bir sayfada olabilir. Aynı ünvan her sayfada biraz farklı okunur; aynı
başlayan okumalar tek ad sayılır ve en çok sayfanın adı kazanır. Emin olunmayan bir okuma, aynı
metni okuyan emin bir okumayı destekler. Hiçbir sayfada okunmayan isteğe bağlı bir değer (örneğin
eski ünvan) belgede yoktur; kontrol gerektirmez.

![Kaldırılacak ekler](docs/screenshots/label-reading/sablonlar-gruplama-ekler.png)

### Kontrol ve dışa aktarma

```bash
evrakci is degerler <no> --kontrol              # yalnızca kontrol gereken belgeler
evrakci is deger <no> 3 "Firma Ünvanı" "Örnek Ticaret Ltd. Şti."   # değeri düzelt
evrakci is deger <no> 5 "Kayıt No" --oneri      # OCR'ın önerisini kabul et
evrakci is disa-aktar <no> --cikti cikti        # adlandırılmış PDF'ler + index.xlsx
```

- Dosya adları şablonun kalıbından oluşur. Windows'un kabul etmediği karakterler çıkarılır, Türkçe
  harfler korunur, çakışan adlara ` (2)`, ` (3)` eklenir.
- Eksik veya emin olunamayan **zorunlu** değer dosya adına asla girmez: o belge `belge_NNN.pdf`
  olarak yazılır ve işaretlenir.
- `index.xlsx` her dosyayı sayfaları, şablonu, değerleri, PDF/A durumu ve kontrol nedenleriyle listeler.
- Dışa aktarma boş bir klasör ister; önceki dışa aktarımın dosyaları karışmaz.
- Saklama: `evrakci ayar saklama sakla` (varsayılan, hiçbir şey silinmez), `disa-aktarinca-sil`
  (tam dışa aktarımdan sonra iş silinir) veya gün sayısı (örn. `30`).

OCR için gerekli sistem programı (sonraki adımlar): Türkçe dil paketiyle (`tur`) Tesseract.

## Katkıda bulunma

Katkılarınızı bekliyoruz. Lütfen önce [CONTRIBUTING.md](CONTRIBUTING.md) dosyasını okuyun.
Tüm katkıda bulunanlar ilk pull request'lerinde kısa bir
[Katkıda Bulunan Lisans Sözleşmesi (CLA)](CLA.md) imzalar.

## Lisans

[AGPL-3.0-or-later](LICENSE). Her oda uygulamayı ücretsiz kullanabilir ve değiştirebilir. Uygulamayı
dağıtan veya değiştirilmiş bir sürümünü başkalarına hizmet olarak sunan herkes kaynak kodunu
paylaşmak zorundadır. Ticari lisans, destek ve barındırma hizmeti için proje sahibiyle iletişime
geçebilirsiniz. Ayrıntılar: [docs/licensing.md](docs/licensing.md)
