# FinEventa — Marka Dokümanı

> Bu döküman FinEventa markasının vizyonunu, ICP'sini, marka değerlerini ve `BorsaData → FinEventa` pivot rasyonelini tutar.
> İlgili: [`SPRINT.md`](../SPRINT.md), [`README.md`](../README.md).

---

## Vizyon

**FinEventa = Developer-first finansal event API.**

Finansal piyasalardaki olayları (filings, disclosures, makro veriler, regülatör açıklamaları) tek bir API yüzeyinden geliştiricilere sunarız. Model olarak Stripe (payment events), Linear (project events), PagerDuty (incident events) gibi event-driven API'lerin finans dünyasındaki karşılığıyız.

Hedefimiz, bir geliştiricinin "Apple 8-K filing yayınladığında bildirim al, AI özet + sentiment skoru ile birlikte" tarzı bir use-case'i 10 dakikada kurabilmesi.

---

## ICP (Ideal Customer Profile)

Ürün dört birincil ICP üzerinde konumlanıyor:

### 1. Bireysel Quant Developer (Türkiye → Global, ~500-1000 kişi)

Türkiye'den yurtdışı pazarlara yatırım yapan, kendi backtest/sinyal sistemlerini yazan geliştirici. AAPL, MSFT, TSLA gibi US hisselerinin 8-K, 10-K, 10-Q filings'larını takip ediyor; TÜFE/faiz makro verilerini TR pazar yorumu için kullanıyor.

**Acı noktası:** SEC EDGAR raw JSON, doküman okuma zaman alıyor. Türkçe yorum/özet yok.
**FinEventa çözümü:** Tek endpoint, AI özet (TR + EN), sentiment, kategori.

### 2. Küçük Türk Fintech Şirketi (~50-100 şirket)

Robo-advisor, AI tabanlı portföy yönetimi, finansal içerik platformu yapan startup'lar. US pazar verisi entegrasyonu gerekiyor ama Bloomberg/Refinitiv lisansı bütçeyi aşıyor.

**Acı noktası:** sec-api.io gibi rakipler US odaklı, TR makro verisi yok. Türkçe AI yok.
**FinEventa çözümü:** Single vendor, bilingual, TR makro + US filings birlikte.

### 3. Türk PE/VC Firması (~20-50 firma)

Portfolyolarındaki US public company'leri izleyen, due diligence yapan firmalar. Manuel takip pahalı.

**Acı noktası:** Analyst saatleri filing okumakla geçiyor.
**FinEventa çözümü:** Otomatik alerting (Sprint 4: webhook), kategori bazlı filter.

### 4. Yurtdışı Çalışan Türk Developer (~2000-5000, kişisel kullanım)

US'de çalışan, kişisel portföyünü yöneten, hobi quant'çı Türk developer. Telegram bot tüketicisi olabilir (Sprint 4 hedefi).

**Acı noktası:** US filings'lara erişim kolay ama TR vergi/makro takibi için ayrı kaynak gerekiyor.
**FinEventa çözümü:** Free tier (Telegram bot) + paid API tier.

---

## Marka Değerleri

| Değer | Pratikte ne demek |
|---|---|
| **Developer-first** | OpenAPI spec eksiksiz, SDK öncelik (Sprint 4+), `curl` ile 1 dakikada test edilebilir. Pazarlama jargonu yok. |
| **Bilingual by design** | TR/EN AI özet aynı endpoint'te, prompt'lar source-aware. TR makro veri ikinci sınıf değil. |
| **Source-agnostic API yüzeyi** | `/v1/filings?source=sec_edgar` ile `?source=kap` aynı şema. Eklenen her kaynak `ParsedFiling` contract'a uyar. |
| **Honest about limits** | Yatırım tavsiyesi vermez (her response'da disclaimer). AI confidence skoru görünür. KAP veri kullanımı için MKK lisans kısıtı README'de açık. |
| **Stable contracts** | `/v1/` major sürümü kırılmaz, taxonomy değişimleri migration ile + backward compat (Sprint 3 v1 → v2 mapping örneği). |

---

## Pozisyonlama Cümlesi

> "Türkiye'den global piyasalara yatırım yapan geliştiriciler için tek event API. KAP, SEC EDGAR, TCMB ve TÜİK'i tek yüzeyde, bilingual AI yorumuyla."

---

## Rakip Konumlandırma

| Rakip | Coğrafya | Boşluk |
|---|---|---|
| [koyfin](https://koyfin.com) | US odaklı | Dashboard ürünü, API ikincil. Türkçe yok. |
| [finchat.io](https://finchat.io) | US odaklı | LLM Q&A ürünü, structured event API değil. |
| [sec-api.io](https://sec-api.io) | US-only SEC | Sadece SEC, TR makro/KAP yok. AI özet yok. |
| Bloomberg/Refinitiv | Global, enterprise | $20K+/yıl, küçük dev erişemez. |

FinEventa'nın boşluğu: **bilingual + multi-source + indie/SMB priced.**

---

## `BorsaData → FinEventa` Pivot Rasyoneli (2026-05-19)

Sprint 2 sonunda iki sebeple pivot yapıldı:

1. **MKK kullanım izni kısıtı**: KAP verisini API olarak satmak izin maddelerinden 7/8'ini doğrudan ihlal ediyor. Akademik lisans yolu açık (ODTÜ İstatistik bölümü) ama ticari satış engelli. Tek kaynaklı (KAP-only) ürün cografi-hukuki olarak çıkmaza giriyordu.
2. **Marka kapsamı çok dar**: "BorsaData" sadece BIST'i ima ediyor. Multi-source pivotta SEC EDGAR + TCMB + TÜİK eklendiğinde isim sınırlayıcı oluyordu.

**FinEventa** ismi:
- "Fin" = financial scope
- "Eventa" = event-driven mimari (event-sourcing, webhook-future, real-time vibe)
- TR ve EN'de okunabilir, telaffuz kolay
- Domain availability TBD (ayrı iş)

KAP kodu silinmiyor; pasif modda korunuyor. Lisans gelirse 1 günde aktive olabilir hale getirildi (`KAP_SCRAPING_ENABLED=false` default config gate, Sprint 3 PR-3'te uygulanıyor).

---

## İletişim Tonu

- **Türkçe iletişim**: blog, README, README CTA, hata mesajları (TR + EN).
- **İngilizce contract**: OpenAPI field açıklamaları, error code'lar İngilizce kalır (developer hedef kitlede).
- **Em-dash kullanılmaz** (tasarım kararı).
- **Pazarlama jargonu yok**: "AI-powered", "revolutionary", "next-gen" tipi sözcükler banned. Net fayda, somut endpoint, gerçek code snippet.

---

## Sonraki Marka İşleri (Sprint 4+)

- Domain satın alma (`fineventa.io` / `fineventa.com`)
- Logo + favicon (basit wordmark, monospace)
- Landing page (Sprint 4)
- Mintlify public docs (Sprint 4)
- Twitter/LinkedIn handle reservation
