# FinEventa - AI Enrichment Degerlendirme Metodolojisi

> Durum: Level 1 MVP uygulandi ve repo icinde kayitli ciktilarla tekrar
> uretilebilir hale getirildi. Bu dokuman, uygulanan Level 1 kapsamını ve
> sonraki Level 2/3 metodoloji yol haritasini birlikte aciklar.

Level 1 sonucu `fineventa-eval/` altinda durur: SEC EDGAR 8-K metinleri
toplandi, LLM sentiment'i sadece filing metninden uretildi, fiyat tepkisi ayri
bir asamada hesaplandi ve metrikler kayitli ciktilardan tekrar hesaplanabilir
hale getirildi. Ana sonuc `fineventa-eval/reports/SONUC_RAPORU.md` dosyasinda,
makine-okunur metrikler ise `fineventa-eval/data/outputs/eval_metrics.json`
dosyasindadir.

Level 1'in siniri bilincli olarak dar tutuldu: market-adjusted abnormal return
kullanir, market-model normal return, SCAR, quadratic weighted kappa,
permutation testleri ve coklu robustness pencereleri henuz uygulanmaz. Asagidaki
bolumler bu daha guclu Level 2/3 tasarimini tarif eder.

Not: Level 1 eval pipeline'i SEC `acceptanceDateTime` alanini MVP varsayimi
olarak ET wall-clock seklinde parse eder. Production historical-context servisi
ise `published_at` degerini timezone-aware UTC kabul edip `America/New_York`
donusumuyle olay gunu belirler. Bu fark sonuc yeniden hesaplamaz; sadece MVP
eval ile production endpoint'in timestamp kaynaginin ayni olmadigini acikca
belgeler.

Bu metodoloji iki ayri soruyu, iki ayri ground-truth ile olcer:

1. **Siniflandirma kalitesi (kategori):** AI bir filing'e dogru kategoriyi atiyor mu?
   Ground-truth: insan etiketi (kucuk gold set).
2. **Ongoru kalitesi (sentiment):** AI, SADECE filing metnine bakarak piyasanin
   tepkisini ongorebiliyor mu? Ground-truth: gerceklesmis fiyat tepkisi (abnormal
   return). Burada insan oznel karari YOK; etiket piyasadan gelir.

Asagidaki agirlik ikinci sorudadir, cunku asil ilginc ve savunulabilir kisim odur.

---

## Bolum A - Sentiment: olay calismasi (event study) tasarimi

### A.1 Arastirma sorusu

H1: AI'in filing metninden urettigi sentiment, ayni filing etrafindaki anormal
getiri (abnormal return) ile pozitif ve anlamli bir iliski gosterir.

Yani: metni okuyan model, fiyatin ne yapacagini sistematik olarak (sansin
ustunde) tahmin edebiliyor mu?

### A.2 Veri ve evren

- **Kaynak:** SEC EDGAR 8-K bildirimleri. Gerekce: ucretsiz, tam tarihsel arsiv,
  US ticker'lari icin temiz gunluk fiyat verisi (`yfinance`). KAP bu calismaya
  DAHIL EDILMEZ: tarihsel geçmis API'si yok ve yeniden dagitim lisans ihlali.
  (KAP yalnizca Bolum B - kategori tarafinda, guncel + insan etiketli kullanilir.)
- **Sirket evreni:** sabit ve onceden tanimli bir liste. Onerilen: S&P 500 (ya da
  piyasa degerine gore ilk N US sirketi), boylelikle likidite ve veri kalitesi
  yuksek olur. Liste ve tarih bir kez sabitlenip dondurulur (snapshot).
- **Donem:** ornegin 2023-01 ile 2025-12 arasi (~2-3 yil).
- **Hedef ornek sayisi (N):** birkac yuz olay (oneri: 300-500). Gerekce: 5 kova ve
  kova-basi metrikler icin kova basina ~60-100 olay makul guven araligi verir.
  60 toplam olay bu is icin AZ (kova basina ~12 olay = cok gurultulu).
- **Bu, "3 yillik cok sirketli veri" sezgisinin DOGRU yeri.** Hacim burada
  gereklidir; kategori gold set'inde degil.

### A.3 Olay tanimi (event definition)

- **Olay gunu t=0:** filing'in halka acik oldugu islem gunu. SEC, kabul
  zaman damgasini (acceptance datetime) verir. Kural: piyasa kapanisindan SONRA
  (16:00 ET sonrasi) dosyalanan filing icin t=0 = bir SONRAKI islem gunu.
- **Olay penceresi (event window):** kisa tutulur (confounding'i sinirlamak icin).
  Birincil: [0, +1] islem gunu. Ek raporlama: [0, 0] ve [-1, +1] (robustness).
- **Tahmin penceresi (estimation window):** normal getiri modelini kalibre etmek
  icin olay oncesi pencere. Oneri: [-120, -11] islem gunu (~110 gun), olaydan once
  bir bosluk birakilarak (MacKinlay 1997 standardi).

### A.4 Normal/beklenen getiri modeli

Anormal getiri = gerceklesen getiri - beklenen (normal) getiri. Beklenen getiri
icin iki secenek:

- **(A) Market model (ONERILEN):** tahmin penceresinde hisse getirisini piyasa
  getirisine regresyon ile baglar:
  R_it = alpha_i + beta_i * R_mt + e_it
  Anormal getiri: AR_it = R_it - (alpha_hat_i + beta_hat_i * R_mt).
  Piyasa vekili: S&P 500 (^GSPC) veya SPY. Ders kitabi standardi, akranlar bunu
  bekler.
- **(B) Market-adjusted (basit):** AR_it = R_it - R_mt (alpha=0, beta=1 varsayimi).
  Tahmin penceresi gerektirmez, daha az hassas. Robustness kontrolu olarak raporlanir.

**CAR (cumulative abnormal return):** olay penceresindeki AR'lerin toplami. Her olay
icin tek bir CAR sayisi uretir; sentiment etiketinin sayisal temeli budur.

### A.5 5 kovaya ayirma (sentiment etiketi)

Her olayin CAR'i hesaplanir, sonra 5 ordinal kovaya bolunur (kullanici tercihi: 5):
cok negatif / negatif / notr / pozitif / cok pozitif.

Iki yontem (bu bir TASARIM KARARI, akranlarla tartisilacak):

- **(1) Standardize CAR (SCAR) + sabit sigma esikleri:** CAR'i kendi standart
  hatasina bolerek standardize et; esikler ornegin {-1.5, -0.5, +0.5, +1.5} sigma.
  Yorumlanabilir ("cok pozitif" = beklenenin 1.5 sigma uzerinde tepki), hisseye
  ozgu oynakligi hesaba katar. Dezavantaj: kova dengesizligi olabilir (cogu olay
  notr cikar).
- **(2) Kuantil (esit-frekans):** tum CAR'lari sirala, 5 esit dilime bol. Kovalar
  dengeli olur (eval icin iyi), ama "notr" sifir etrafinda merkezlenmez ve esikler
  veriye bagimli hale gelir.

Oneri: birincil olarak (1) SCAR + sabit esik (yorumlanabilirlik), (2) kuantili
robustness kontrolu olarak raporla. Kova dengesini her durumda raporla.

### A.6 AI tarafi ve sizinti (leakage) onlemleri

- Enricher SADECE filing metnini gorur; fiyata, olay sonrasi hicbir veriye erisimi
  YOKTUR. Bu kati ayrim acikca belgelenir.
- AI'in surekli sentiment ciktisi (-1..+1) ayni sabit esiklerle 5 kovaya map'lenir.
- **Look-ahead / ezber tehdidi:** LLM'ler unlu olaylarin gercek sonucunu egitim
  verisinden "hatirliyor" olabilir. Azaltma: mumkunse modelin egitim kesim
  tarihinden SONRAKI filing'leri tercih et; degilse bunu gecerlilik tehdidi olarak
  acikca raporla. (Bu, sonuclari sisirebilecek en ciddi ic gecerlilik tehdidi.)

### A.7 Degerlendirme metrikleri

AI kovasi (metinden) ile piyasa kovasi (CAR'dan) arasindaki uyum:

- **5x5 confusion matrix.**
- **Tam-kova accuracy** (5 kova + gurultu nedeniyle dusuk cikar; beklenen).
- **Spearman rank korelasyonu** (rho): AI'in SUREKLI sentiment'i ile CAR arasinda.
  En temiz metrik; keyfi kova esiklerinden bagimsiz, monotonik iliskiyi olcer.
- **Quadratic weighted kappa:** ordinal uyum icin standart; uzak hatalari daha
  cok cezalandirir (cok-pozitif'i cok-negatif demek, pozitif demekten kotu).
- **Yon dogrulugu (3'e indirgenmis):** neg/notr/poz isaret uyumu.
- **Kova-cinsinden MAE:** ortalama kac kova sapma.

**Baseline'lar (baglam icin sart):** rastgele tahmin, hep-notr tahmin, cogunluk
sinifi. AI bunlari gecmiyorsa degeri yok.

**Anlamlilik:** AI-CAR iliskisi sansin ustunde mi? Spearman rho uzerinde permutasyon
testi; ve kappa > 0 testi.

### A.8 Gecerlilik tehditleri (acikca - akranlar bunu sorgulayacak)

- **Confounding:** ayni gun baska haber/kazanc/ikinci 8-K fiyati itebilir; tek
  olayda CAR gurultuludur. Azaltma: ayni gun earnings (8-K item 2.02) veya birden
  cok 8-K olan olaylari disla; kalan gurultuyu kabul et.
- **Gunluk granularite:** intraday tepki kaybolur; gunluk kapanis alakasiz gurultu
  tasir. (Ucretsiz veri sinirlamasi.)
- **LLM ezber/look-ahead:** A.6'da.
- **8-K item secimi:** 8-K'nin cok sayida item tipi var (1.01 anlasma, 2.02 sonuclar,
  5.02 yonetici degisikligi, ...). Hepsi mi yoksa "material" alt kume mi dahil?
  KARAR gerek; item tipini kovariate olarak da raporlamak ilginc olur.
- **Market model hatalari:** ince islem goren hisse, beta tahmin hatasi, model
  kararsizligi.
- **Tek ulke (US):** BIST'e dis gecerlilik kurulmaz (KAP veri erisimi nedeniyle
  dahil edilemiyor). Bu acikca soylenir.

---

## Bolum B - Kategori: insan etiketli siniflandirma degerlendirmesi

Sentiment'ten ayri ve daha basit. Kategorinin fiyat-temelli bir dogrusu yoktur;
insan etiketi kacinilmaz ve kabul edilebilir (kategori objektife yakin: bir bildirim
ya buyback'tir ya degil).

- **Gold set:** ~60 gercek bildirim. Kategori cesitliligi gozetilir (her 9
  kategoriden ornek). Kaynak karisik olabilir (SEC + guncel KAP), cunku burada
  fiyat verisi gerekmez.
- **Etiketleme:** AI taslak uretir, insan duzeltir (model-assisted annotation).
  Anchoring riskine karsi gercek gozden gecirme.
- **Metrikler:** accuracy, sinif-basi precision/recall/F1, macro-F1 (az temsil edilen
  siniflar icin), 9x9 confusion matrix (hangi kategoriler karisiyor).
- **Sinir:** tek etiketleyici -> inter-rater reliability (Cohen's kappa) YOK. Acikca
  raporlanir. Istenirse ikinci bir etiketleyici (arkadas) ile kappa eklenebilir -
  bu calismayi belirgin guclendirir.

---

## Bolum C - Tekrarlanabilirlik ve CI

- **Veri snapshot:** filing listesi, fiyat serileri ve secilen evren bir kez cekilip
  dondurulur (tarih damgali). Boylece sonuclar tekrar uretilebilir.
- **Kayitli ciktilar:** enrichment bir kez (lokal, kurus seviyesi maliyet)
  calistirilir; ciktilar fixture olarak saklanir.
- **CI:** gercek AI cagrisi YAPMADAN, kayitli ciktilar uzerinden metrikleri yeniden
  hesaplar ve esik zorlar (or. kategori macro-F1 >= 0.X, Spearman rho >= 0.Y).
  Deterministik, bedava, regresyon kapisi gorevi gorur. Canli prompt degisikligi
  lokalde yeniden kosularak olculur.
- **Esikler** ilk gercek kosudan sonra, dürüst baseline'a gore belirlenir (once
  olc, sonra esik koy; tersi degil).

---

## Bolum D - Acik tasarim kararlari (akran tartismasi icin)

1. Normal getiri modeli: market model mi, market-adjusted mi? (oneri: market model)
2. Olay penceresi: [0,+1] mi, [-1,+1] mi, [0,0] mi? (oneri: [0,+1] birincil)
3. Kova esikleri: SCAR sabit-sigma mi, kuantil mi? (oneri: SCAR birincil)
4. 8-K item kapsami: hepsi mi, material alt kume mi?
5. N: 300 yeterli mi, 500 mu? (kova-basi guven araligi ile karar)
6. LLM look-ahead: egitim kesimi sonrasi filing'lere mi sinirlayalim?
7. Birincil metrik: Spearman rho mu, quadratic weighted kappa mi? (ikisi de
   raporlanir; "manset" hangisi?)
8. Kategori gold'una ikinci etiketleyici (kappa) ekleyelim mi?

---

## Referanslar

- MacKinlay, A.C. (1997). "Event Studies in Economics and Finance." Journal of
  Economic Literature, 35(1), 13-39. (Olay calismasi standardi: pencereler, market
  model, CAR.)
- Brown, S.J. & Warner, J.B. (1985). "Using daily stock returns: The case of event
  studies." Journal of Financial Economics, 14(1), 3-31. (Gunluk veri metodolojisi.)
- Fama, E.F. et al. (1969). "The Adjustment of Stock Prices to New Information."
  (Olay calismasinin koku.)
- Cohen, J. (1968). Weighted kappa. (Ordinal uyum metrigi.)
