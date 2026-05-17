# Local Development

> Lokal makinada BorsaData stack'ini ayağa kaldırma, migrate etme, seed etme, test çalıştırma ve sık karşılaşılan sorunlar.

---

## Önkoşullar

- Docker + Docker Compose
- Python 3.12 (lokal venv için, container içinden çalıştırırsan gerek yok)
- `make` (kısayollar için, opsiyonel ama önerilen)
- `git`

Hesap/key gerekmiyor; Anthropic key boş bırakılırsa AI worker `failed` işaretler, geri kalan stack normal çalışır.

---

## İlk Kurulum

```bash
git clone git@github.com:yigitbuyuktunaa/borsadata.git
cd borsadata
cp .env.example .env          # değerleri doldur, lokal default'lar yeterli
make up                       # postgres + redis + api + worker
make migrate                  # alembic upgrade head
make seed                     # BIST 100 ticker
curl http://localhost:8000/v1/health
```

Servisler ayağa kalktığında:

| Servis | URL |
|---|---|
| API | http://localhost:8000 |
| Swagger UI | http://localhost:8000/docs |
| ReDoc | http://localhost:8000/redoc |
| Postgres | localhost:5432 (user/pass `borsadata`/`borsadata`, db `borsadata`) |
| Redis | localhost:6379 (db 0) |

Prod'da `/docs` ve `/redoc` kapalıdır; sadece `APP_ENV != "production"` iken açılır.

---

## Docker Compose Servisleri

`docker-compose.yml` 4 servis tanımlar:

| Servis | Image | Komut | Bağımlılık |
|---|---|---|---|
| `postgres` | postgres:16-alpine | server default | — |
| `redis` | redis:7-alpine | `redis-server --save 60 1 --loglevel warning` | — |
| `api` | `infra/Dockerfile.api` | `uvicorn app.main:app --host 0.0.0.0 --port 8000` | postgres healthy + redis healthy |
| `worker` | `infra/Dockerfile.worker` | `celery -A app.workers.celery_app worker -B -l info` | postgres + redis + api started |

Worker `-B` flag'iyle Beat'i içerir (tek instance scheduling).

Volume'lar:
- `postgres_data` — kalıcı DB state
- `redis_data` — RDB snapshot
- `./api:/app` (bind mount) — hot reload için kod değişiklikleri container'a yansır

---

## Lokal Venv ile Çalışma (alternatif)

Container yerine venv'den koşmak istersen:

```bash
cd api
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pre-commit install
```

Sonra env var'ları set ederek uvicorn çalıştır:

```bash
export DATABASE_URL=postgresql+asyncpg://borsadata:borsadata@localhost:5432/borsadata
export DATABASE_URL_SYNC=postgresql+psycopg2://borsadata:borsadata@localhost:5432/borsadata
export REDIS_URL=redis://localhost:6379/0
export APP_SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
uvicorn app.main:app --reload --port 8000
```

Postgres + Redis docker'da, API venv'de hybrid'i en sık kullanılan dev moddur (hot reload daha hızlı).

---

## Migration

```bash
make migrate          # alembic upgrade head (container içinde)
make migrate-down     # alembic downgrade -1
```

Manuel çağrı (venv'den):

```bash
cd api
DATABASE_URL_SYNC=postgresql+psycopg2://borsadata:borsadata@localhost:5432/borsadata \
alembic upgrade head
```

Yeni migration oluşturma:

```bash
cd api
DATABASE_URL_SYNC=... alembic revision --autogenerate -m "kısa açıklama"
```

Autogenerate sonrası dosyayı **mutlaka** review et; Alembic her şeyi yakalayamaz (constraint rename, server_default değişimi vb. manuel düzeltme gerekir).

`api/alembic/__init__.py` **yok ve olmamalı** — lokal `alembic` paketinin Alembic CLI ile çakışmasını önlemek için silinmiş durumda.

---

## Seed (BIST Şirketleri)

```bash
make seed                                   # container içinde
# veya
docker-compose exec api python scripts/seed_companies.py
```

Seed `api/scripts/seed_companies.py` içinde hardcoded 69 ticker listesini upsert eder. CSV file değildir; data Python dict olarak gömülüdür (`api/data/*.csv` gitignore'da, oraya CSV koymaya çalışırsan görmezden gelinir).

---

## Worker'ları Çalıştırma

```bash
make up                                     # tüm stack (worker dahil)
docker-compose up worker                    # sadece worker (api ayağa kalkmış olmalı)
docker-compose logs -f worker               # log tail
```

Scraper worker ayrı bir komut değil — `app.workers.scraper_worker` Celery worker process'inde **henüz Beat'le bağlı değil** (Sprint 0 POC kaldı). Şu an manuel çalıştırma:

```bash
docker-compose exec api python -m app.workers.scraper_worker
```

Bu loop forever çalışır, Ctrl+C ile durur. Sprint 3'te scraper worker'ı Celery Beat'e bağlanacak.

---

## AI Worker Davranışı

`ANTHROPIC_API_KEY` boşsa:
- `enrich_notification` task `MissingAPIKeyError` raise eder
- Notification `enrichment_status='failed'` olur
- Worker hayatta kalır, diğer task'leri işlemeye devam eder

Key gelince:
- `failed` satırlar otomatik retry **edilmez**. Manuel reset gerekli:

```sql
UPDATE kap_notifications SET enrichment_status='pending' WHERE enrichment_status='failed';
```

Sonraki Beat tetiklenmesinde (`enqueue_pending_enrichments`) pending'ler tekrar dispatch edilir.

---

## Test Komutları

```bash
make test          # unit + integration (Postgres + Redis çalışıyor olmalı)
make test-unit     # sadece unit, dış bağımlılık yok
make coverage      # HTML coverage raporu
```

Manuel:

```bash
cd api
pytest tests/unit/                                              # hızlı, mock'lu
pytest tests/integration/                                       # gerçek Postgres
pytest tests/integration/ -k "auth"                             # filtrele
pytest tests/integration/test_kap_endpoints.py -v --tb=long     # tek dosya
pytest --cov=app --cov-report=term-missing                      # coverage
```

Coverage gate `pyproject.toml`'da %70. Sprint 1 sonu fiili coverage %84.

Test DB lokal Postgres'in `borsadata_test` veritabanını kullanır. `tests/conftest.py` `TEST_DATABASE_URL` env var'ına bakar, set değilse `postgresql+asyncpg://borsadata:borsadata@localhost:5432/borsadata_test` default'una düşer. CI'da bu env var docker service tarafından sağlanır.

Test DB'yi manuel oluşturmak gerekiyorsa:

```bash
docker-compose exec postgres createdb -U borsadata borsadata_test
```

Schema her test başında drop + create — manuel migrate gerekmiyor.

---

## Lint, Format, Type-check

```bash
make lint          # ruff check
make format        # ruff format + auto-fix
make typecheck     # mypy app/ --strict
```

Pre-commit hook yüklediğinde her commit'te otomatik çalışır (`pre-commit install`).

mypy strict mode — `Any` kullanımı justification ister, `# type: ignore` mümkünse `[error-code]` belirtilir.

---

## Sık Karşılaşılan Lokal Sorunlar

### `N999 Invalid module name` (Ruff)

macOS sync'in (iCloud, OneDrive vb.) yarattığı duplicate dosyalar:

```
tests/integration/test_foo.py
tests/integration/test_foo 2.py    ← duplicate, isimde boşluk var
.coverage
.coverage 2                         ← duplicate
.coverage 3
```

Çözüm:

```bash
cd api
find . -name "* 2.py" -delete
find . -name ".coverage 2" -delete -o -name ".coverage 3" -delete
```

Gitignore'a yazılamaz çünkü dosya adı boşluklu glob pattern'i ile yakalanmaz. Manuel cleanup gerek. Pre-commit hook'a eklenebilir ama henüz eklenmedi.

### `MissingAPIKeyError` worker log'unda

`ANTHROPIC_API_KEY` boş. Beklenen davranış, key gelene kadar AI enrichment çalışmaz. Yukarıdaki **AI Worker Davranışı** bölümüne bak.

### Migration `psycopg2` not found

Lokal venv'de mypy strict çalıştırırken `psycopg2` import edilemiyorsa:

```bash
cd api
pip install -e ".[dev]"   # dev dependencies psycopg2-binary'i içerir
```

### Container içi `alembic command not found`

`api` container'ında pip install çalışmamış olabilir. Image'ı rebuild et:

```bash
docker-compose build --no-cache api
docker-compose up -d api
```

### Test DB'de schema bozulmuş

Conftest her test'e fresh schema verir. Yine de manuel sıfırlama:

```bash
docker-compose exec postgres dropdb -U borsadata borsadata_test
docker-compose exec postgres createdb -U borsadata borsadata_test
```

### Rate limit testleri silent geçiyor

`lupa>=2.0` lokal venv'de yüklü değilse fakeredis EVAL desteği yok → rate limit testleri fail-open path'ini test eder, gerçek limit doğrulanmaz. `pip install -e ".[dev]"` ile `lupa` gelir.

---

## VS Code Önerileri

`.vscode/settings.json` örnek (repo'da yok, kendi makinanda ayarla):

```json
{
  "python.defaultInterpreterPath": "api/.venv/bin/python",
  "python.testing.pytestEnabled": true,
  "python.testing.pytestArgs": ["api/tests"],
  "ruff.path": ["api/.venv/bin/ruff"],
  "mypy-type-checker.path": ["api/.venv/bin/mypy"],
  "[python]": {
    "editor.formatOnSave": true,
    "editor.defaultFormatter": "charliermarsh.ruff"
  }
}
```

---

## API Test Etmek (Manuel)

API key seed etmek için (DB'ye doğrudan):

```bash
# Plain key oluştur
python3 -c "import secrets; print(f'bdt_live_{secrets.token_urlsafe(32)}')"
# Çıktı: bdt_live_xxx... (kaydet, bir daha göremezsin)

# bcrypt hash
python3 -c "import bcrypt; print(bcrypt.hashpw(b'bdt_live_xxx...', bcrypt.gensalt(rounds=12)).decode())"
```

Sonra Postgres'e user + api_key insert (Sprint 2 / signup flow gelene kadar manuel):

```sql
INSERT INTO users (email, hashed_password, status)
VALUES ('test@example.com', '$2b$12$dummy', 'active')
RETURNING id;

INSERT INTO api_keys (user_id, key_prefix, key_hash, name, tier, status)
VALUES (
  1,
  'bdt_live_xxx12345',                    -- ilk 16 char
  '$2b$12$bcryptHashHere',
  'manual test key',
  'startup',
  'active'
);
```

Sonra:

```bash
curl -H "Authorization: Bearer bdt_live_xxx..." \
  http://localhost:8000/v1/companies?limit=5
```

Sprint 2'de `/auth/signup` endpoint'i bu manuel adımı otomatize edecek.
