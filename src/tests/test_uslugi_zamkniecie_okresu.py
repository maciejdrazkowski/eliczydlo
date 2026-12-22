"""Predykat zamknięcia miesiąca dla obu torów (`uslugi.zamkniecie_okresu`).

Spółka pieczętuje okres obrotowy, więc jej miesiąc jest zamknięty, gdy
okres obrotowy, do którego należy, ma pieczęć. Miękkie domknięcie miesiąca
spółki zostawia ślad i miesiąca nie zamyka. JDG zachowuje odczyt z KPiR.

Odmowy mierzy skutek w bazie (dokument ma nadal brak daty, ustawienia nie
zmieniają się), a nie tylko wyjątek. Predykat pracuje na miesiącu, nie na
roku, więc okres obrotowy z innymi granicami niż rok kalendarzowy jest
odczytywany tak samo.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import DokumentyError, KsiegiError, UstawieniaError
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import ustawienia as uslugi_ustawienia
from eliczydlo.uslugi import zamkniecie_okresu
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, potwierdz_stawke_cit_testowo

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_OKRES_ZAMKNIETY = "2026-08"
_OKRES_NOWY = "2027-03"


class Spolka:
    def __init__(
        self, cfg: Konfiguracja, conn: sqlite3.Connection, plik_config: Path, sciezka_bazy: Path
    ) -> None:
        self.cfg = cfg
        self.conn = conn
        self.plik_config = plik_config
        self.sciezka_bazy = sciezka_bazy


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym 2026, założona procedurą startu
    (nie ręczną konfiguracją: gałąź `sp_zoo` szablonu ma własne sekcje)."""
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
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    # Bez polityki rachunkowości `zamknij_okres` odmawia (program nie zgaduje wariantu).
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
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
    potwierdz_stawke_cit_testowo(conn)
    yield Spolka(cfg, conn, wynik.plik_config, wynik.sciezka_bazy)
    conn.close()


def _zamknij_okres_2026(spolka: Spolka) -> None:
    okres = uslugi_ksiegi.okresy(spolka.conn)[0]
    uslugi_ksiegi.zamknij_okres(
        spolka.conn, kontekst=kontekst_testowy("zamknięcie okresu"), okres_id=okres.id
    )


def _dokument_bez_daty(spolka: Spolka, tmp_path: Path) -> int:
    plik = tmp_path / "faktura-bez-daty.pdf"
    plik.write_bytes(b"tresc-faktura-bez-daty")
    wynik = uslugi_dokumenty.zarejestruj_plik(
        spolka.conn,
        plik,
        rodzaj="faktura_zakupu",
        kontekst=kontekst_testowy("rejestracja dokumentu"),
        data_dokumentu=None,
    )
    return wynik.dokument_id


def _data_w_bazie(conn: sqlite3.Connection, dokument_id: int) -> str | None:
    return conn.execute(
        "SELECT data_dokumentu FROM dokument WHERE id = ?", (dokument_id,)
    ).fetchone()[0]


def test_jdg_predykat_czyta_znacznik_kpir(tmp_path: Path):
    """JDG: odczyt bez zmian — wiersz `zamkniecie_miesiaca` znaczy zamknięty."""
    cfg = Konfiguracja(
        katalog_glowny=tmp_path, dane_surowe={"firma": {"forma_prawna": "jdg"}}
    )
    conn = db.polacz(tmp_path / "jdg.db")
    try:
        db.migruj(conn)
        oznacz_podmiot(conn)
        conn.execute(
            "INSERT INTO zamkniecie_miesiaca (okres, suma_kontrolna_kpir, wersja_regul) "
            "VALUES (?, ?, ?)",
            (_OKRES_ZAMKNIETY, "przychod=0;koszty=0", None),
        )
        assert zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, _OKRES_ZAMKNIETY)
        assert not zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, "2026-09")
    finally:
        conn.close()


def test_spolka_miesiac_nie_jest_zamkniety_przed_pieczecia_okresu(spolka: Spolka):
    assert not zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, _OKRES_ZAMKNIETY)


def test_spolka_miesiac_w_zamknietym_okresie_jest_zamkniety(spolka: Spolka):
    _zamknij_okres_2026(spolka)
    assert zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, _OKRES_ZAMKNIETY)
    assert zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, "2026-12")


def test_spolka_miesiac_w_otwartym_okresie_jest_otwarty(spolka: Spolka):
    """Drugi okres obrotowy nie jest pieczętowany, więc jego miesiące są otwarte."""
    _zamknij_okres_2026(spolka)
    uslugi_ksiegi.otworz_okres_obrotowy(
        spolka.conn,
        kontekst=kontekst_testowy("nowy okres"),
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )
    osoba.ustal(spolka.conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    assert not zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, _OKRES_NOWY)
    assert zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, _OKRES_ZAMKNIETY)


def test_spolka_miekkie_domkniecie_miesiaca_nie_zamyka_go(spolka: Spolka):
    """Miękkie domknięcie miesiąca spółki zostawia ślad w dzienniku, a predykat
    nie uznaje za to miesiąca za zamknięty: zamknięcie jest tylko pieczęcią okresu."""
    uslugi_rozliczenie.domknij_miesiac(
        spolka.cfg,
        spolka.conn,
        _OKRES_ZAMKNIETY,
        kontekst=kontekst_testowy("miękkie domknięcie sierpnia"),
        mimo_ostrzezen=True,
        uzasadnienie="test: miękkie domknięcie nie zamyka miesiąca",
    )
    assert not zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, _OKRES_ZAMKNIETY)
    assert spolka.conn.execute("SELECT COUNT(*) FROM zamkniecie_miesiaca").fetchone()[0] == 0
    assert (
        spolka.conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?",
            (uslugi_rozliczenie.ZDARZENIE_DOMKNIECIE_MIESIACA,),
        ).fetchone()[0]
        == 1
    )


def _okres_po_nazwie(conn: sqlite3.Connection, nazwa: str):
    return next(o for o in uslugi_ksiegi.okresy(conn) if o.nazwa == nazwa)


def test_spolka_miesiac_przeciety_granica_okresow_nalezy_do_okresu_konczacego(spolka: Spolka):
    """Okres I kończy się 15 czerwca, okres II zaczyna się 16 czerwca. Czerwiec
    należy do okresu, w którym się KOŃCZY (II, otwartego), nie do I (zamkniętego).
    Gdyby predykat patrzył na pierwszy dzień miesiąca, czerwiec byłby zamknięty."""
    _zamknij_okres_2026(spolka)
    uslugi_ksiegi.otworz_okres_obrotowy(
        spolka.conn,
        kontekst=kontekst_testowy("okres I"),
        nazwa="2027-I",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 6, 15),
    )
    osoba.ustal(spolka.conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    uslugi_ksiegi.zamknij_okres(
        spolka.conn,
        kontekst=kontekst_testowy("zamknięcie okresu I"),
        okres_id=_okres_po_nazwie(spolka.conn, "2027-I").id,
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        spolka.conn,
        kontekst=kontekst_testowy("okres II"),
        nazwa="2027-II",
        data_od=date(2027, 6, 16),
        data_do=date(2028, 6, 30),
        podstawa="okres po zmianie roku obrotowego (test)",
    )
    osoba.ustal(spolka.conn, nazwa="Anna Testowa", od=date(2027, 6, 16))
    czy = zamkniecie_okresu.czy_miesiac_zamkniety
    assert czy(spolka.cfg, spolka.conn, "2027-05")
    assert not czy(spolka.cfg, spolka.conn, "2027-06")
    assert not czy(spolka.cfg, spolka.conn, "2027-07")
    assert not czy(spolka.cfg, spolka.conn, "2028-06")
    assert not czy(spolka.cfg, spolka.conn, "2028-07")
    assert not czy(spolka.cfg, spolka.conn, "2025-03")


def test_spolka_zmiana_daty_dokumentu_w_zamknietym_okresie_odmowa(spolka: Spolka, tmp_path: Path):
    dokument_id = _dokument_bez_daty(spolka, tmp_path)
    _zamknij_okres_2026(spolka)

    with pytest.raises(DokumentyError, match="2026-08"):
        uslugi_dokumenty.ustaw_date(
            spolka.cfg,
            spolka.conn,
            dokument_id,
            data_dokumentu="2026-08-15",
            kontekst=kontekst_testowy("zmiana daty"),
        )
    assert _data_w_bazie(spolka.conn, dokument_id) is None


def test_spolka_zmiana_daty_dokumentu_w_otwartym_okresie_przechodzi(spolka: Spolka, tmp_path: Path):
    dokument_id = _dokument_bez_daty(spolka, tmp_path)
    uslugi_dokumenty.ustaw_date(
        spolka.cfg,
        spolka.conn,
        dokument_id,
        data_dokumentu="2026-08-15",
        kontekst=kontekst_testowy("zmiana daty"),
    )
    assert _data_w_bazie(spolka.conn, dokument_id) == "2026-08-15"


def test_spolka_zmiana_ustawien_w_zamknietym_okresie_odmowa(spolka: Spolka):
    _zamknij_okres_2026(spolka)
    with pytest.raises(UstawieniaError, match="jest już zamknięty"):
        uslugi_ustawienia.zapisz_dane_firmy(
            spolka.cfg,
            spolka.conn,
            (),
            kontekst=kontekst_testowy("zmiana ustawień"),
            obowiazuje_od_tekst="2026-08-01",
        )


def test_spolka_cli_ustaw_date_w_zamknietym_okresie(spolka: Spolka, tmp_path: Path, capsys):
    dokument_id = _dokument_bez_daty(spolka, tmp_path)
    _zamknij_okres_2026(spolka)

    kod = main(
        [
            "--config",
            str(spolka.plik_config),
            "dokumenty",
            "ustaw-date",
            "--id",
            str(dokument_id),
            "--data",
            "2026-08-15",
        ]
    )
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "2026-08" in wyjscie

    conn = db.polacz(spolka.sciezka_bazy)
    try:
        assert _data_w_bazie(conn, dokument_id) is None
    finally:
        conn.close()


def test_zamkniecie_okresu_przed_jego_koncem_odmawia(spolka, monkeypatch):
    """Zamknięcia nie da się cofnąć, a księgi zamyka się na dzień kończący rok obrotowy (art. 12 ust. 2 UoR)."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: _KONIEC)
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2026(spolka)
    assert blad.value.kod == "ksiegi.okres_trwa"
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"

    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 1))
    _zamknij_okres_2026(spolka)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "zamkniety"
