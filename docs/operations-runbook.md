# Operations Runbook

> Deploy, smoke test, AI model swap, Redis/Postgres incident yanıtı, worker izleme. Production canlı değil ama runbook hazır olsun ki canlıya çıkarken sıfırdan yazmayalım.

---

## Pre-Deploy Checklist

Production'a `main`'den deploy etmeden önce:

- [ ] CI yeşil (`gh pr checks` veya GitHub Actions sayfası)
- [ ] `main` lokal güncel (`git pull --ff-only origin main`)
- [ ] Yeni migration var mı? `ls api/alembic/versions/ | sort | tail -3`
- [ ] Yeni env var var mı? `git diff HEAD~1 api/app/config.py` ile yeni Field eklenip eklenmediğini kontrol et
- [ ] Breaking change var mı? Conventional commit'lerde `feat!:` veya body'de `BREAKING CHANGE:` ara
- [ ] Coverage düşmedi mi? CI artifact'inde `coverage.xml` raporuna bak
- [ ] CHANGELOG güncel mi? (henüz CHANGELOG.md yok — Sprint 2 docs sprint'inde eklenecek)

---

## Deploy (Railway)

Railway `main` push'unda otomatik deploy yapacak şekilde set edilmeli (henüz değil; manuel `railway up` ile deploy ediliyor).

### Manuel Deploy

```bash
railway login
railway link borsadata-api               # ilk seferde
railway up                                # api service
railway up --service worker               # worker service
```

### Migration

Deploy sırasında migration çalıştırmak için iki yöntem var:

1. **Pre-deploy hook** (önerilen, henüz set edilmedi): `railway.json` `releaseCommand` field'ı ile
2. **Manuel**: `railway run alembic upgrade head` her deploy sonrası

Migration **idempotent** olmalı (Alembic upgrade her zaman). Aynı revision iki kez `upgrade head` çağrılırsa no-op döner.

### Rollback

- **Image rollback:** Railway dashboard → Deployments → previous deploy → Redeploy
- **Migration rollback:** `railway run alembic downgrade -1`
  - Data migration varsa rollback **yapma** — fix-forward bir migration yaz

---

## Smoke Test (Post-Deploy)

Her deploy sonrası manuel olarak (Sprint 2'de script'leşecek):

```bash
BASE=https://api.borsadata.io
KEY=bdt_live_xxx_smoke_test_key

# 1. Health
curl -s $BASE/v1/health | jq '.status'
# beklenen: "ok"

# 2. Auth (no key)
curl -s -o /dev/null -w "%{http_code}\n" $BASE/v1/companies
# beklenen: 401

# 3. Auth (valid key)
curl -s -H "Authorization: Bearer $KEY" $BASE/v1/companies?limit=1 | jq '.data | length'
# beklenen: 1

# 4. KAP list
curl -s -H "Authorization: Bearer $KEY" "$BASE/v1/kap/notifications?limit=1" | jq '.data | length'
# beklenen: >=0

# 5. Rate limit headers
curl -s -I -H "Authorization: Bearer $KEY" $BASE/v1/companies?limit=1 | grep -i x-ratelimit
# beklenen: X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Reset

# 6. Usage
curl -s -H "Authorization: Bearer $KEY" $BASE/v1/usage | jq '.data.period'
# beklenen: "today_utc"
```

Herhangi biri fail → ya Sentry'ye bak ya Railway logs (aşağıda).

---

## Sentry

Production'da `SENTRY_DSN` set edilmiş olmalı. Her uncaught exception otomatik gider. Manuel capture sadece fail-open path'larda:

```python
sentry_sdk.capture_exception(exc)   # rate_limit + usage_tracking Redis fail-open
```

Sentry dashboard:
- **Issues** tab'ında yeni gelenleri tetikleyici exception class'ına göre filtrele
- `tags.environment: production` ile staging'i ayır
- `traces_sample_rate=0.1` olduğu için performance trace'lerin %10'u sample'lı

---

## Railway Logs

```bash
railway logs                          # canlı tail
railway logs --service api -n 200     # api son 200 satır
railway logs --service worker -n 200  # worker son 200 satır
```

Structured (JSON) log'lar, `jq` ile filtrele:

```bash
railway logs --service api -n 1000 | jq -c 'select(.level == "error")'
railway logs --service worker -n 1000 | jq -c 'select(.event == "ai_worker_cost_recorded") | {id: .notification_id, cost: .total_cost_usd}'
```

---

## Worker Sağlığı

Worker tek instance + Beat ile çalışır. Health probe için HTTP endpoint yok — kontrol yolu:

```bash
# 1. Worker process ayakta mı?
railway status --service worker
# RUNNING bekleniyor

# 2. Son enrichment çalıştı mı?
docker-compose exec postgres psql -U borsadata -d borsadata -c "
SELECT enrichment_status, COUNT(*), MAX(fetched_at)
FROM kap_notifications
GROUP BY enrichment_status;
"

# 3. Pending birikmiş mi? (worker durmuş işareti)
psql ... -c "SELECT COUNT(*) FROM kap_notifications WHERE enrichment_status='pending' AND fetched_at < NOW() - INTERVAL '10 minutes';"
# >0 ise alarm
```

Internal snapshot için:

```bash
curl -H "Authorization: Bearer $INTERNAL_ADMIN_TOKEN" \
  https://api.borsadata.io/internal/status
```

`INTERNAL_ADMIN_TOKEN` set değilse endpoint 404 döner. Yanlış token 401 döner.

### Orphan processing recovery

Celery Beat her 5 dakikada `rescue_orphan_processing` çalıştırır. `processing_started_at` 10 dakikadan eski olan veya legacy olarak timestamp'i boş kalmış `processing` satırlar `pending` durumuna döner, `last_error='orphan_recovered'` yazılır. `processing_attempts` rescue sırasında artmaz.

Manuel tetiklemek gerekirse:

```bash
docker-compose exec worker celery -A app.workers.celery_app call rescue_orphan_processing \
  --kwargs='{"timeout_minutes": 10, "limit": 200}'
```

### Failed satır reprocess

Manuel SQL yerine script kullan:

```bash
docker-compose exec api python scripts/reprocess.py --id 12345
docker-compose exec api python scripts/reprocess.py --status failed --limit 100
docker-compose exec api python scripts/reprocess.py --ticker AKBNK --status failed
```

Script enrichment satırını siler, notification'ı `pending` yapar, attempt/error alanlarını resetler. Sonraki Beat tick doğal olarak işler.
`--limit` üst sınırı 500'dür; daha büyük işler için script'i parça parça çalıştır.
`failed` satırlar otomatik claim edilmez; reprocess script'i terminal hataları bilinçli olarak tekrar kuyruğa almak için tek yoldur.

Sprint 3'te bunu Grafana/Prometheus'a bağlayacağız.

---

## Redis Down İncident Yanıtı

**Davranış:** Sadece rate limit etkilenir. Auth Postgres üzerinden çalışıyor, usage tracking Postgres'e yazıyor — ikisi de Redis bağımsız.

- **Auth:** etkilenmez (ApiKey lookup Postgres)
- **Rate limit:** fail-open → swallow + Sentry capture + log warning + request geçer. Kullanıcılar geçici sınırsız istek atabilir; bilinçli karar (CLAUDE.md fail-open + maliyet koruması, hizmet kesintisi değil)
- **Usage tracking:** etkilenmez (ApiUsage insert Postgres'e)

Sentry'de fail-open path'leri için warning'ler patlar (rate limit handler'da `sentry_sdk.capture_exception(exc)`).

### Adımlar

1. Upstash dashboard'una bak → uptime + connection metrics
2. Connection count limit yedi mi? Plan upgrade veya `REDIS_MAX_CONNECTIONS` düşür
3. TLS sorunu mu? `REDIS_URL` `rediss://` ile başlamalı (production validator)
4. Geçiciyse bekle, Redis dönünce her şey kendi kendine düzelir (cleanup gereksiz)
5. Uzun sürerse user'a status page üzerinden bildir

---

## Postgres Down İncident Yanıtı

**Davranış:** API tamamen patlar, 500 döner. Worker da DB lazım, durur.

- `/v1/health` `degraded` döner, postgres `down`
- Tüm endpoint'ler 500 `internal_error`

### Adımlar

1. Supabase dashboard'una bak → uptime + connection count
2. Connection pool exhaustion mı? `pg_stat_activity` count
3. Disk dolu mu? Supabase usage tab
4. Geçici degradation → bekle
5. Uzun süreli (1h+) → kullanıcıya status page bildirimi + RCA hazırla

---

## AI Provider Down / Cost Spike İncident

### Anthropic down

- `enrich_notification` task retry exhausted → satır `failed`
- Worker hayatta, diğer task'leri işlemeye devam eder
- `OPENAI_API_KEY` set'liyse failover'a düşer → GPT-4o-mini kullanılır
- API endpoint'leri etkilenmez (stored result'ları okuyor)

Sentry'de `ai_anthropic_failed_falling_over_to_openai` warning sayısı artar.

### Cost spike (günde >$X)

`ai_worker_cost_recorded` log event'larından total günlük cost'u izle:

```bash
railway logs --service worker -n 10000 | \
  jq -c 'select(.event == "ai_worker_cost_recorded") | .total_cost_usd' | \
  awk '{sum+=$1} END {print sum}'
```

Spike varsa:
- Yeni model'e (daha pahalı) geçiş mi yaptın? → `AI_PRIMARY_MODEL` env var'ı kontrol et
- Spam notification mı geliyor? KAP scraper anormal hacim üretmiş olabilir
- Worst case: `ANTHROPIC_API_KEY` bilinçli boş set → tüm enrichment'lar `failed` olur, AI çalışmaz ama API çalışır

---

## AI Model Swap (Haiku ↔ Sonnet 4.6)

```bash
# Production'da Sonnet 4.6'ya geç
railway variables set AI_PRIMARY_MODEL=claude-sonnet-4-6 --service worker
railway restart --service worker

# Geri al
railway variables set AI_PRIMARY_MODEL=claude-haiku-4-5-20251001 --service worker
railway restart --service worker
```

Boot validator yanlış model ismini reddeder, prod restart fail eder. Önce `MODEL_PRICING_PER_MTOK` keys'inde olduğunu doğrula.

API service'i de aynı env'i alıyor olmalı (cost hesabı orada hesaplanmıyor ama tutarlılık için).

Sonnet 4.6 maliyet etkisi: ~3.75x daha pahalı (Haiku $0.80/$4 vs Sonnet $3/$15 per MTok).

---

## Kill Switch — AI Çağrılarını Tamamen Durdur

`ANTHROPIC_API_KEY` ve `OPENAI_API_KEY`'i boş set et + worker restart:

```bash
railway variables set ANTHROPIC_API_KEY="" --service worker
railway variables set OPENAI_API_KEY="" --service worker
railway restart --service worker
```

Pending notification'lar `failed` olur. Cost durur. API endpoint'leri stored data döndürmeye devam eder.

Key'i geri set ettiğinde `failed` satırları reset etmek gerekir:

```bash
docker-compose exec api python scripts/reprocess.py --status failed --limit 500
```

Sonraki Beat tetiklemesinde yeniden işlenir.

---

## Initial Backfill

BIST 30 son 6 ay backfill için script:

```bash
docker-compose exec api python scripts/initial_backfill.py \
  --from 2025-11-19 \
  --to 2026-05-19
```

Opsiyonel explicit ticker list:

```bash
docker-compose exec api python scripts/initial_backfill.py \
  --tickers AKBNK,GARAN,THYAO \
  --from 2026-05-01 \
  --to 2026-05-03
```

Özellikler:
- Companies tablosunda `market ILIKE '%BIST 30%'` ile ticker seçer
- `--tickers` verilirse DB seçimini bypass eder
- `.kap_backfill_checkpoint.json` ile resumable çalışır
- 1 req/sec default throttle uygular
- `kap_id` unique upsert sayesinde idempotent çalışır

Production backfill'i single-call AI deploy edildikten sonra gece çalıştır. Böylece eski 3-call enrichment maliyeti yanmaz.

---

## Database Backup / Restore

Supabase otomatik daily backup yapıyor (Pro plan). Manuel restore'a ihtiyaç olursa:

1. Supabase dashboard → Database → Backups
2. Restore point seç
3. Yeni branch DB'de restore (production'u override etmez)
4. Test edip OK'se promote

Manuel `pg_dump`:

```bash
pg_dump -U postgres -h <supabase-host> -d postgres -F c -f backup.dump
```

---

## Yeni Migration Deploy

```bash
# 1. Lokalde test
cd api
DATABASE_URL_SYNC=postgresql+psycopg2://borsadata:borsadata@localhost:5432/borsadata alembic upgrade head
DATABASE_URL_SYNC=... alembic downgrade -1   # rollback test
DATABASE_URL_SYNC=... alembic upgrade head   # tekrar uygula

# 2. CI yeşil
git push

# 3. Production
railway run alembic upgrade head --service api
```

Migration süresi uzunsa (büyük table alter), maintenance window aç + read-only mode'a geç (henüz read-only mode yok, Sprint 4).

---

## Bilinen Konfig Tuzakları

1. **`APP_ENV=production` ama `REDIS_URL=redis://`** → boot fail (validator). Lokal config'i prod'a yanlışlıkla taşırsan.
2. **`AI_PRIMARY_MODEL` typo** → boot fail (validator). Pricing tablosunda olmayan model.
3. **`DATABASE_URL`'de `+asyncpg` yok** → SQLAlchemy sync driver dener → asyncio loop hatası
4. **`CORS_ALLOWED_ORIGINS=*`** → CORS preflight her domain'e izin verir; production'da yasak (manuel discipline, validator yok)
5. **`DEBUG=true` production'da** → log volume patlar, performance trace artar
6. **Webhook secret değişti ama env güncellenmedi** → Stripe signature verification fail, signup flow durur (Sprint 2 sonrası riski)
