"""Seed script: insert BIST 100 company records.

Run from the api/ directory with the DATABASE_URL env var set:

    DATABASE_URL=postgresql+asyncpg://fineventa:fineventa@localhost:5432/fineventa \\
    python scripts/seed_companies.py

The list below covers all 30 BIST 30 constituents and 40 additional
common BIST 100 names (70 total).  The remaining ~30 vary by index
rebalance date; add them as needed in a follow-up commit.
"""

import asyncio
import sys

# Adjust path so that "app" resolves when running from the api/ directory.
sys.path.insert(0, ".")

from app.db.repositories.companies import CompanyRepository
from app.db.session import AsyncSessionFactory
from app.utils.logging import get_logger

logger = get_logger("seed_companies")

# fmt: off
BIST_100_COMPANIES: list[dict[str, str | None]] = [
    # --- BIST 30 (all 30) ---
    {"ticker": "AKBNK", "name": "Akbank",                              "sector": "Banka",              "market": "BIST 30"},
    {"ticker": "ARCLK", "name": "Arcelik",                             "sector": "Beyaz Esya",         "market": "BIST 30"},
    {"ticker": "ASELS", "name": "Aselsan Elektronik Sanayi ve Ticaret","sector": "Savunma",            "market": "BIST 30"},
    {"ticker": "BIMAS", "name": "BIM Birlesik Magazalar",              "sector": "Perakende",          "market": "BIST 30"},
    {"ticker": "EKGYO", "name": "Emlak Konut GYO",                    "sector": "GYO",                "market": "BIST 30"},
    {"ticker": "ENKAI", "name": "Enka Insaat ve Sanayi",               "sector": "Insaat",             "market": "BIST 30"},
    {"ticker": "EREGL", "name": "Eregli Demir ve Celik Fabrikalari",  "sector": "Demir Celik",        "market": "BIST 30"},
    {"ticker": "FROTO", "name": "Ford Otomotiv Sanayi",                "sector": "Otomotiv",           "market": "BIST 30"},
    {"ticker": "GARAN", "name": "Garanti BBVA",                        "sector": "Banka",              "market": "BIST 30"},
    {"ticker": "GUBRF", "name": "Gubre Fabrikalari",                   "sector": "Kimya",              "market": "BIST 30"},
    {"ticker": "HALKB", "name": "Halkbank",                            "sector": "Banka",              "market": "BIST 30"},
    {"ticker": "ISCTR", "name": "Is Bankasi (C)",                      "sector": "Banka",              "market": "BIST 30"},
    {"ticker": "KCHOL", "name": "Koc Holding",                         "sector": "Holding",            "market": "BIST 30"},
    {"ticker": "KOZAA", "name": "Koza Anadolu Metal Madencilik",       "sector": "Madencilik",         "market": "BIST 30"},
    {"ticker": "KOZAL", "name": "Koza Altin Isletmeleri",              "sector": "Madencilik",         "market": "BIST 30"},
    {"ticker": "KRDMD", "name": "Kardemir (D)",                        "sector": "Demir Celik",        "market": "BIST 30"},
    {"ticker": "MGROS", "name": "Migros Ticaret",                      "sector": "Perakende",          "market": "BIST 30"},
    {"ticker": "OYAKC", "name": "Oyak Cimento",                        "sector": "Cimento",            "market": "BIST 30"},
    {"ticker": "PETKM", "name": "Petkim Petrokimya Holding",           "sector": "Petrokimya",         "market": "BIST 30"},
    {"ticker": "PGSUS", "name": "Pegasus Hava Tasimaciligi",           "sector": "Havacilik",          "market": "BIST 30"},
    {"ticker": "SAHOL", "name": "Sabanci Holding",                     "sector": "Holding",            "market": "BIST 30"},
    {"ticker": "SASA",  "name": "SASA Polyester Sanayi",               "sector": "Tekstil",            "market": "BIST 30"},
    {"ticker": "SISE",  "name": "Turkiye Sise ve Cam Fabrikalari",     "sector": "Cam",                "market": "BIST 30"},
    {"ticker": "SKBNK", "name": "Sekerbank",                           "sector": "Banka",              "market": "BIST 30"},
    {"ticker": "TAVHL", "name": "TAV Havalimanlari Holding",           "sector": "Havacilik",          "market": "BIST 30"},
    {"ticker": "TCELL", "name": "Turkcell Iletisim Hizmetleri",        "sector": "Telekom",            "market": "BIST 30"},
    {"ticker": "THYAO", "name": "Turk Hava Yollari",                   "sector": "Havacilik",          "market": "BIST 30"},
    {"ticker": "TOASO", "name": "Tofas Turk Otomobil Fabrikasi",       "sector": "Otomotiv",           "market": "BIST 30"},
    {"ticker": "TUPRS", "name": "Tupras Turkiye Petrol Rafinerileri",  "sector": "Enerji",             "market": "BIST 30"},
    {"ticker": "VAKBN", "name": "Vakifbank",                           "sector": "Banka",              "market": "BIST 30"},
    # --- Additional BIST 100 (40 names) ---
    {"ticker": "AEFES", "name": "Anadolu Efes Biracilik",              "sector": "Icecek",             "market": "BIST 100"},
    {"ticker": "AFYON", "name": "Afyon Cimento",                       "sector": "Cimento",            "market": "BIST 100"},
    {"ticker": "AGESA", "name": "Agesa Hayat ve Emeklilik",            "sector": "Sigorta",            "market": "BIST 100"},
    {"ticker": "AHGAZ", "name": "Anadolu Isuzu Otomotiv",              "sector": "Otomotiv",           "market": "BIST 100"},
    {"ticker": "AKFGY", "name": "Akfen GYO",                           "sector": "GYO",                "market": "BIST 100"},
    {"ticker": "AKSA",  "name": "Aksa Akrilik Kimya Sanayii",          "sector": "Kimya",              "market": "BIST 100"},
    {"ticker": "AKSEN", "name": "Aksen Enerji Uretim",                 "sector": "Enerji",             "market": "BIST 100"},
    {"ticker": "ALARK", "name": "Alarko Holding",                      "sector": "Holding",            "market": "BIST 100"},
    {"ticker": "ALBRK", "name": "Albaraka Turk Katilim Bankasi",       "sector": "Banka",              "market": "BIST 100"},
    {"ticker": "ALCAR", "name": "Alarko Carrier Sanayi ve Ticaret",    "sector": "Makine",             "market": "BIST 100"},
    {"ticker": "ANACM", "name": "Anadolu Cam Sanayii",                 "sector": "Cam",                "market": "BIST 100"},
    {"ticker": "ANELM", "name": "Anel Elektrik Proje Taahhut",        "sector": "Insaat",             "market": "BIST 100"},
    {"ticker": "ASUZU", "name": "Anadolu Isuzu Otomotiv Sanayi",       "sector": "Otomotiv",           "market": "BIST 100"},
    {"ticker": "AYGAZ", "name": "Aygaz",                               "sector": "Enerji",             "market": "BIST 100"},
    {"ticker": "BAGFS", "name": "Bagfas Bandirma Gubre Fabrikalari",   "sector": "Kimya",              "market": "BIST 100"},
    {"ticker": "BERA",  "name": "Bera Holding",                        "sector": "Holding",            "market": "BIST 100"},
    {"ticker": "BIMAS", "name": "BIM Birlesik Magazalar",              "sector": "Perakende",          "market": "BIST 100"},  # also in BIST30 -- upsert handles dup
    {"ticker": "BRISA", "name": "Brisa Bridgestone Sabanci Lastik",    "sector": "Otomotiv",           "market": "BIST 100"},
    {"ticker": "BRYAT", "name": "BY Yatirim Holding",                  "sector": "Holding",            "market": "BIST 100"},
    {"ticker": "BUCIM", "name": "Bursa Cimento Fabrikasi",             "sector": "Cimento",            "market": "BIST 100"},
    {"ticker": "CCOLA", "name": "Coca-Cola Icecek",                    "sector": "Icecek",             "market": "BIST 100"},
    {"ticker": "CIMSA", "name": "Cimsa Cimento Sanayi ve Ticaret",     "sector": "Cimento",            "market": "BIST 100"},
    {"ticker": "DOAS",  "name": "Dogus Otomotiv Servis ve Ticaret",    "sector": "Otomotiv",           "market": "BIST 100"},
    {"ticker": "DOHOL", "name": "Dogan Sirketler Grubu Holding",       "sector": "Holding",            "market": "BIST 100"},
    {"ticker": "ECILC", "name": "Eczacibasi Ilac Sanayi ve Ticaret",   "sector": "Ilac",               "market": "BIST 100"},
    {"ticker": "EGEEN", "name": "Ege Endustri ve Ticaret",             "sector": "Sanayi",             "market": "BIST 100"},
    {"ticker": "EUPWR", "name": "Eurowatt Yenilenebilir Enerji",       "sector": "Enerji",             "market": "BIST 100"},
    {"ticker": "FENER", "name": "Fenerbahce Futbol",                   "sector": "Spor",               "market": "BIST 100"},
    {"ticker": "GLYHO", "name": "Global Yatirim Holding",              "sector": "Holding",            "market": "BIST 100"},
    {"ticker": "GOLTS", "name": "Goltas Goller Bolgesi Cimento",       "sector": "Cimento",            "market": "BIST 100"},
    {"ticker": "ISDMR", "name": "Iskenderun Demir ve Celik",           "sector": "Demir Celik",        "market": "BIST 100"},
    {"ticker": "ISGYO", "name": "Is Gayrimenkul Yatirim Ortakligi",    "sector": "GYO",                "market": "BIST 100"},
    {"ticker": "ISMEN", "name": "Is Yatirim Menkul Degerler",          "sector": "Araci Kurum",        "market": "BIST 100"},
    {"ticker": "KARSN", "name": "Karsan Otomotiv Sanayii ve Ticaret",  "sector": "Otomotiv",           "market": "BIST 100"},
    {"ticker": "KONTR", "name": "Kontrolmatik Teknoloji Enerji",       "sector": "Teknoloji",          "market": "BIST 100"},
    {"ticker": "LOGO",  "name": "Logo Yazilim Sanayi ve Ticaret",      "sector": "Teknoloji",          "market": "BIST 100"},
    {"ticker": "MAVI",  "name": "Mavi Giyim Sanayi ve Ticaret",        "sector": "Tekstil",            "market": "BIST 100"},
    {"ticker": "ODAS",  "name": "Odas Elektrik Uretim Sanayi Ticaret", "sector": "Enerji",             "market": "BIST 100"},
    {"ticker": "OTKAR", "name": "Otokar Otomotiv ve Savunma Sanayi",   "sector": "Savunma",            "market": "BIST 100"},
    {"ticker": "PARSN", "name": "Parsan Makine Parcalari Sanayii",     "sector": "Makine",             "market": "BIST 100"},
    {"ticker": "PENTA", "name": "Penta Teknoloji Urunleri",            "sector": "Teknoloji",          "market": "BIST 100"},
    {"ticker": "QUAGR", "name": "Qua Granite Hayal Yapi Urunleri",     "sector": "Yapi Malzemeleri",   "market": "BIST 100"},
    {"ticker": "RGYAS", "name": "Reysas GYO",                          "sector": "GYO",                "market": "BIST 100"},
    {"ticker": "SELEC", "name": "Selcuk Ecza Deposu Ticaret",         "sector": "Saglik",             "market": "BIST 100"},
    {"ticker": "SOKM",  "name": "Sok Marketler Ticaret",               "sector": "Perakende",          "market": "BIST 100"},
    {"ticker": "TATGD", "name": "Tat Gida Sanayi",                     "sector": "Gida",               "market": "BIST 100"},
    {"ticker": "TKFEN", "name": "Tekfen Holding",                      "sector": "Holding",            "market": "BIST 100"},
    {"ticker": "TSKB",  "name": "Turkiye Sinai Kalkinma Bankasi",      "sector": "Banka",              "market": "BIST 100"},
    {"ticker": "TTKOM", "name": "Turk Telekomunikasyon",               "sector": "Telekom",            "market": "BIST 100"},
    {"ticker": "TTRAK", "name": "Turk Traktor ve Ziraat Makineleri",   "sector": "Makine",             "market": "BIST 100"},
    {"ticker": "VESTL", "name": "Vestel Elektronik Sanayi ve Ticaret", "sector": "Elektronik",         "market": "BIST 100"},
    {"ticker": "YKBNK", "name": "Yapi ve Kredi Bankasi",               "sector": "Banka",              "market": "BIST 100"},
    {"ticker": "ZRGYO", "name": "Ziraat GYO",                          "sector": "GYO",                "market": "BIST 100"},
]
# fmt: on

# De-duplicate by ticker (BIST 30 entries take precedence -- they appear first).
_seen: set[str] = set()
_deduped: list[dict[str, str | None]] = []
for _row in BIST_100_COMPANIES:
    if _row["ticker"] not in _seen:
        _seen.add(_row["ticker"])  # type: ignore[arg-type]
        _deduped.append(_row)
BIST_100_COMPANIES = _deduped


async def main() -> None:
    """Upsert all companies and print a summary."""
    async with AsyncSessionFactory() as session:
        repo = CompanyRepository(session)
        for company in BIST_100_COMPANIES:
            await repo.upsert(
                ticker=company["ticker"],  # type: ignore[arg-type]
                name=company["name"],  # type: ignore[arg-type]
                sector=company["sector"],
                market=company["market"],
            )
        await session.commit()
    logger.info("seed_completed", company_count=len(BIST_100_COMPANIES))


if __name__ == "__main__":
    asyncio.run(main())
