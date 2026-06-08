# FinEventa - AI Enrichment Degerlendirmesi: Sonuc Raporu (Level 1 MVP)

Tarih: 2026-06-08 (revize: olay penceresi duzeltmesi sonrasi)
Model: Claude Haiku 4.5 (reliable knowledge cutoff 2025-02-28), yalnizca metin
Evren: S&P 100 (~98 sirket), donem 2025-06-01 / 2026-05-31
Ornek: 495 filing toplandi, 494'u degerlendirildi
Toplam maliyet: ~$3-5 (tum LLM kosulari)

---

## 0. Onemli not: bir manset bulgu cürütüldü

Bu raporun ilk surumu "zayif ama anlamli bir NEGATIF iliski (Spearman rho =
-0.127, p = 0.005)" diye bir manset iceriyordu. Akran elestirisi sonrasi bunun
**hatali bir olay penceresinden kaynaklanan bir artefakt** oldugu anlasildi ve
duzeltildi. Asagidaki sayilar duzeltilmis (dogru) surume aittir. Bu cürütme
sürecinin kendisi raporun en degerli kismidir (Bolum 5).

---

## 1. Ozet (kisa)

Soru: AI, bir SEC 8-K bildiriminin **sadece metnini** okuyarak piyasanin kisa
vadeli tepkisini sezebiliyor mu?

Bulgu (duzeltilmis): **Level 1 kurulumunda saglam bir iliski yok.**
- [0,+1] penceresinde (olay gunu + ertesi gun): Spearman rho = +0.029, p = 0.53.
  Yani null, sanstan ayirt edilemez.
- Sadece olay gunu [0,0]: rho = +0.097, p = 0.032. Hipotez yonunde (pozitif)
  zayif bir iz, ama sinirda ve kirilgan (multiple comparison + kumelenme).

Yorum: AI metni dogru okuyor, ama metnin tonu kisa vadeli fiyat tepkisini
guvenilir bicimde tahmin etmiyor. Olay gununde hafif bir hizalanma var, ertesi
gun geri cekilmeyle (reversal) sifirlaniyor.

Degerin kaynagi pozitif bir sonuc degil; soruyu sizinti olmadan, tekrarlanabilir
bir cerceveyle, **ve hatali bir manset bulguyu durustce cürüterek** cevaplamaktir.

---

## 2. Soru ve amac

H1: AI'in filing metninden urettigi sentiment, ayni filing etrafindaki anormal
getiri (abnormal return) ile pozitif ve anlamli bir iliski gosterir.

Bu Level 1 MVP, daha kapsamli metodoloji taslaginin (ana repoda
`docs/eval-methodology.md`) basitlestirilmis halidir. Market model, SCAR,
quadratic weighted kappa gibi Level 2/3 unsurlari bilerek ertelenmistir.

---

## 3. Veri ve yontem

- Kaynak: SEC EDGAR 8-K bildirimleri.
- Evren: S&P 100, sabit liste (snapshot, tekrarlanabilirlik icin donduruldu).
- Olay gunu (t=0): filing'in piyasaya yansiyabilecegi ilk islem gunu. 16:00
  ET'den sonra dosyalanan filing'ler bir sonraki islem gunune kaydirilir.
- Olay penceresi: birincil [0,+1] (t-1 kapanis -> t+1 kapanis, olay gunu
  tepkisi DAHIL); ek olarak [0,0] (t-1 -> t, sadece olay gunu) robustness icin.
- Anormal getiri: `stok_getirisi - benchmark_getirisi` (benchmark = SPY,
  market-adjusted; alpha=0, beta=1).
- AI tarafi: her filing'in temiz metni Claude Haiku 4.5'e gonderilir, model
  -1..+1 sentiment_score + etiket + gerekce dondurur. Fiyat verisi gormez.

---

## 4. Sizinti (leakage) ve ezber (look-ahead) kontrolu

1. **Sizinti:** AI yalnizca filing metnini gorur. Fiyat/getiri/etiket prompt'a
   girmez; sentiment asamasi getiri dosyasini hic acmaz, birlestirme yalnizca
   skorlama bittikten sonra yapilir. Mimari garanti.
2. **Ezber:** Filing penceresi modelin egitim kesim tarihinden (Haiku 4.5 icin
   2025-02-28) sonraya alindi (2025-06 / 2026-05). Her filing'in fiyat tepkisi
   egitim sonrasi olustugundan ezber insa geregi imkansiz.

---

## 5. Surecte bulunan ve duzeltilen hatalar (raporun cekirdegi)

### 5.1 Iki veri toplama hatasi (bos kabuk)

Ilk kosularda AI bildirimlerin coguna "notr" diyordu; teshis sonucu sorunun
modelin degil veri toplamanin oldugu anlasildi.

- **Hata 1:** Cogu 8-K, ozellikle earnings (item 2.02), sadece bir kapak
  sayfasidir; asil haber ayri bir ek dosyada (EX-99.1 press release) yasar.
  Collector yalnizca kapagi cekiyordu. Duzeltme: ek dosyalar da cekilip metne
  eklendi, basin bulteni one alindi (truncation'da kesilmesin diye).
- **Hata 2:** Ek dosya yakalama yalnizca "ex99" isimli dosyalari ariyordu;
  NVDA (`q1fy27pr.htm`), META, GOOGL gibi farkli isimli bultenleri kaciriyordu.
  Duzeltme: tum icerik dosyalari alinir, yalnizca bilinen gereksizler elenir.

### 5.2 Olay penceresi hatasi (manseti cürüten)

Ilk surum getiriyi `close[t] -> close[t+1]` olarak hesapliyordu, yani sadece
olay-sonrasi ertesi gunun getirisini. Standart event-study'de [0,+1] ise
`close[t-1] -> close[t+1]`'dir ve **olay gununun kendi tepkisini (t-1 -> t)
icerir.** Eski kod bu tepkiyi tamamen atliyor, sadece ertesi gunun drift'ini
olcuyordu.

Sonuc: pozitif bir haberden sonra ertesi gun tipik hafif geri cekilme
(reversal) oldugu icin, "AI pozitif okudu -> ertesi gun negatif getiri" gibi
gorunen iliski, ekonomik bir gercek degil yanlis pencereden olculen reversal'di.
Permutasyon/bootstrap/temporal-split bunu yakalayamadi cunku hepsi ayni
yanlis-olculmus veriyi tutarli yansitiyordu.

Duzeltme + yeniden kosma sonucu: negatif iliski **kayboldu** (asagi bkz). Yani
eski manset bir olcum artefaktiydi.

### 5.3 Saglamlik (kod)

LLM cagri katmanina 45sn timeout + retry (asili kalma onlemi) ve her skorun
aninda diske yazildigi checkpoint (yeniden baslatinca kaldigi yerden devam)
eklendi.

---

## 6. Sonuclar (N = 494, duzeltilmis pencere)

### Birincil metrik (Spearman, esikten bagimsiz)

| Pencere | Spearman rho | p | Yorum |
|---|---|---|---|
| [0,+1] (t-1 -> t+1) **birincil** | **+0.029** | 0.53 | null |
| [0,0] (t-1 -> t, olay gunu) | +0.097 | 0.032 | zayif pozitif, kirilgan |
| [0,+1] permutasyon testi | rho +0.028 | 0.52 | null'i dogrular |

Pearson [0,+1]: r = +0.078, p = 0.085 (anlamsiz).

### Karsilastirma: hatali vs dogru pencere

| | Spearman rho | p |
|---|---|---|
| ESKI (hatali, close[t]->close[t+1]) | -0.127 | 0.005 (ARTEFAKT) |
| YENI [0,+1] (dogru) | +0.029 | 0.53 (null) |

### Baseline'lar ve direction accuracy

Piyasa dagilimi: negatif 250, pozitif 213, notr 32.

- AI direction accuracy: 0.310
- Baseline hep-notr: 0.065
- Baseline majority ("hep negatif"): **0.504**
- Baseline rastgele: 0.328

AI, en guclu naif baseline'i (majority 0.50) gecemiyor. Ancak 3-etiket direction
accuracy bu kurulumda guvenilmez bir metriktir: neutral_threshold cok kucuk
oldugundan piyasa neredeyse hic notr degil, AI ise bol notr diyor. Bu yuzden
birincil metrik esikten bagimsiz Spearman'dir (ki o da null cikti).

### Earnings (2.02) alt-kumesi (n=143)

- [0,+1]: rho = +0.090, p = 0.28 (anlamsiz)
- [0,0]: rho = +0.122, p = 0.15 (anlamsiz, ayni yon)

---

## 7. Yorum

AI metni dogru anliyor (earnings'te buyuk sirketlerin guclu sonuclarini ~0.9
pozitif okuyor). Ama metnin tonu kisa vadeli fiyati guvenilir tahmin etmiyor.
Olay gununde hipotez yonunde zayif bir hizalanma var (+0.097), ertesi gun
geri cekilme bunu sifirliyor, dolayisiyla [0,+1] kumulatifi null. Kisa vadeli
getiri ham tonun degil, beklentiye gore surprizin fonksiyonudur (buyuk-cap iyi
haber genelde zaten fiyatlanmistir).

---

## 8. Sinirlamalar

- Saglam bir sinyal yok; olay-gunu [0,0] izi zayif (p=0.03), birden cok
  pencere/alt-kume test edildigi icin multiple-comparison'a acik, ve kumelenme
  (~100 sirket, ortusen tarih) naif p'yi oldugundan kucuk gosterir. Saglam
  degil, ipucu duzeyinde.
- Anormal getiri "gercek" sentiment'in kusursuz olcusu degil, vekildir.
- Gunluk kapanis verisi gurultuludur; intraday tepki kaybolur.
- Ayni gun cikan baska haberler (confounding) fiyati bagimsiz hareket ettirebilir.
- Tek 12 aylik pencere; bagimsiz donemde out-of-sample replikasyon yapilmadi.
- Market-adjusted getiri (market model degil); tek model (Haiku 4.5).

---

## 9. FinEventa icin cikarim

- AI sentiment zenginlestirmesi metni dogru karakterize eder, ancak kisa vadeli
  fiyati **tahmin etmez** (Level 1'de null). Urunde "metinsel ton / olay
  karakterizasyonu" olarak konumlandirilmalidir; fiyat tahmini ya da yatirim
  sinyali olarak degil. Bu, FinEventa'nin mevcut disclaimer'ini dogrular.
- Bu degerlendirme kaydedilmis ciktilar uzerinden bir CI regresyon kapisina
  donusturulebilir.

---

## 10. Sonraki adimlar (Level 2/3)

- Olay-gunu [0,0] izini bagimsiz donemde replike et (gercek mi, gurultu mu).
- Market model ile normal getiri (tahmin penceresi regresyonu).
- Cok-pencereli analizde multiple-comparison duzeltmesi (or. Bonferroni).
- Standardize CAR (SCAR), 5 kova, quadratic weighted kappa.
- Daha buyuk evren (S&P 500) ve daha buyuk N; sirket/tarih bazinda kumelenmis
  standart hatalar.

---

## 11. Tekrarlanabilirlik

```bash
cd fineventa-eval
pip install -r requirements.txt   # .env icine SEC_USER_AGENT + ANTHROPIC_API_KEY
python -m src.run_pipeline         # tam pipeline (gercek LLM)
python -m src.run_pipeline --mock  # API'siz boru testi
```

Konfig: `config/tickers.yaml`, `config/eval_config.yaml`. Ara ciktilar `data/`
altinda; otomatik metrik raporu `reports/eval_report.md`'dedir.

---

_Sonuc: Level 1'de AI metin-sentiment'i ile kisa vadeli abnormal return arasinda
saglam bir iliski yok. Ilk surumdeki negatif manset, hatali olay penceresinden
kaynaklanan bir artefakttir ve duzeltilmistir. Olay-gunu izi zayif ve kirilgan.
Asil deger: sizintisiz, tekrarlanabilir bir duzenek ve kendi bulgusunu durustce
cürütebilen bir analiz._
