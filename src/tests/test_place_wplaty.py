"""Wpłata składek płatnika na rachunek składkowy ZUS (`uslugi.place.zaplac_skladki_platnika`).

Liczba oczekiwana liczona ręcznie i niezależnie od testowanej funkcji:
- IX.02 deklaracji DRA za 2026-12 = 3815,67 (plan E3c, kryterium 2; składa się z
  składek ubezpieczonych 822,60 + 337,80, zdrowotnej 465,97 + 239,60 + 180,00
  i składek płatnika 1769,70, czyli 1228,80 + 540,90, z list z `test_place_ksiegowanie`).
  Wpłata tej kwoty zamyka rozrachunek z ZUS: Wn 225 = Ma 130 = 3815,67.

Dane fikcyjne: NIP testowy z `tests.conftest`, bez prawdziwych danych osób.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_SKLADKI_IX_02 = "3815,67"


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym 2026 i planem kont (jak w `test_place_ksiegowanie`)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="rowna_podatkowej",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 poniżej limitu — protokół ZW nr 1/2026",
    )
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg(tmp_path: Path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa JDG", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": _START},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )
    conn = db.polacz(tmp_path / "jdg.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _zaplac(cfg, conn, *, data_tekst: str, kwota_tekst: str) -> int:
    return uslugi_place.zaplac_skladki_platnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("wpłata składek"),
        okres="2026-12",
        data_tekst=data_tekst,
        kwota_tekst=kwota_tekst,
    )


def test_wplata_skladek_spolki_zamyka_wn_225_i_ma_130(spolka):
    """Skutek: wiersz wpłaty z rodzajem i dekretem, a dekret zbilansowany: Wn 225 = Ma 130 = 3815,67."""
    cfg, conn = spolka
    # Data w otwartym okresie obrotowym 2026 (fixture otwiera tylko ten okres).
    wplata_id = _zaplac(cfg, conn, data_tekst="2026-12-15", kwota_tekst=_SKLADKI_IX_02)

    rodzaj, data_wplaty, okres, kwota, dekret_id = conn.execute(
        "SELECT rodzaj, data_wplaty, okres, kwota, dekret_id FROM wplata WHERE id = ?",
        (wplata_id,),
    ).fetchone()
    assert rodzaj == podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA
    assert data_wplaty == "2026-12-15"
    assert okres == "2026-12"
    assert Decimal(kwota) == Decimal("3815.67")
    assert dekret_id is not None

    pozycje = ksiegi_dziennik.pozycje_dekretu(conn, dekret_id)
    wn = {p.konto_numer: p.kwota for p in pozycje if p.strona == "Wn"}
    ma = {p.konto_numer: p.kwota for p in pozycje if p.strona == "Ma"}
    assert wn == {"225": Decimal("3815.67")}
    assert ma == {"130": Decimal("3815.67")}


def test_wplata_skladek_jdg_jest_ewidencja_bez_dekretu_i_bez_wpisu_kpir(jdg):
    """JDG: wiersz wpłaty bez dekretu; KPiR (tabela `kpir_wpis`) nie zmienia się."""
    cfg, conn = jdg
    kpir_przed = conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0]
    wplata_id = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst=_SKLADKI_IX_02)

    dekret_id = conn.execute("SELECT dekret_id FROM wplata WHERE id = ?", (wplata_id,)).fetchone()[0]
    assert dekret_id is None
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == kpir_przed


@pytest.mark.parametrize(
    ("data_tekst", "kwota_tekst"),
    [
        ("2027-01-15", "0,00"),
        ("2027-13-45", _SKLADKI_IX_02),
    ],
)
def test_odmowa_wplaty_skladek_nie_zostawia_wiersza_ani_dekretu(spolka, data_tekst, kwota_tekst):
    """Odmowa przed zapisem: brak wiersza wpłaty i brak dekretu, także w spółce."""
    cfg, conn = spolka
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError):
        _zaplac(cfg, conn, data_tekst=data_tekst, kwota_tekst=kwota_tekst)
    assert conn.execute("SELECT COUNT(*) FROM wplata").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
