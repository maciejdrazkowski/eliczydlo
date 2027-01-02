"""Podatek od niezrealizowanych zysków CIT z kroku N09-1-8: reguła, terminy, zapis, zobowiązania i odczyt.

Oczekiwane wartości są przepisane z opisu kroku, a odliczenie z art. 24f ust. 11 ustawy o CIT jest liczone wprost z tekstu
ustawy. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.cit import usluga_exit as usluga
from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.cit.dane_exit import (
    CelCzasowy,
    CofnijExit,
    DaneExit,
    PokazExit,
    SkladnikExit,
    ZdarzenieExit,
)
from eliczydlo.moduly.cit.operacje_exit import OPERACJE_EXIT
from eliczydlo.moduly.cit.reguly_exit import (
    WYBOR_EXIT,
    RodzajSkladnika,
    grupy_do_liczenia,
    rodzaj_skladnika,
)
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
PRZEPISY = wczytaj_przepisy()
DZIEN = date(2026, 11, 30)
ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))


def _skladnik(
    rynkowa: str = "100000",
    podatkowa: str = "0",
    cel: CelCzasowy = CelCzasowy.BRAK,
    miesiace: int | None = None,
    zostaje: bool = False,
    zwolniony: bool = False,
) -> SkladnikExit:
    return SkladnikExit(
        nazwa="Udział w spółce zagranicznej",
        wartosc_rynkowa=Decimal(rynkowa),
        wartosc_podatkowa=Decimal(podatkowa),
        zostaje_w_polskim_zakladzie=zostaje,
        cel_czasowy=cel,
        miesiace_przeniesienia=miesiace,
        zwolniony_art_24h=zwolniony,
    )


def _dane(
    *skladniki: SkladnikExit,
    zdarzenie: ZdarzenieExit = ZdarzenieExit.PRZENIESIENIE_SKLADNIKA,
    dzien: date = DZIEN,
    podatek_zagraniczny: str = "0",
    dochod_zagraniczny: str = "0",
    ustanie: date | None = None,
) -> DaneExit:
    return DaneExit(
        zdarzenie=zdarzenie,
        dzien=dzien,
        skladniki=skladniki,
        podatek_zagraniczny=Decimal(podatek_zagraniczny),
        dochod_zagraniczny=Decimal(dochod_zagraniczny),
        dzien_ustania_bytu=ustanie,
    )


def _licz(d: DaneExit) -> Decimal:
    """Podatek z jednej grupy zdarzenia, gdy zdarzenie ma dokładnie jedną grupę."""
    (grupa,) = grupy_do_liczenia(d, Decimal(12))
    wynik = policz(WYBOR_EXIT, grupa, cechy=SPOLKA_CIT, na_dzien=grupa.dzien, przepisy=PRZEPISY)
    return wynik.kwota("podatek").wartosc


# Składnik z dochodem 120 000 zł: podatek 22 800 zł, a nie podatek od samej wartości rynkowej.
def test_podatek_od_dochodu_120_000_to_22_800() -> None:
    assert _licz(_dane(_skladnik("500000", "380000"))) == Decimal("22800")


def test_dochod_nie_jest_ujemny_i_strata_nie_zmniejsza_drugiego_skladnika() -> None:
    d = _dane(_skladnik("100000", "150000"), _skladnik("200000", "0"))
    (grupa,) = grupy_do_liczenia(d, Decimal(12))
    wynik = policz(WYBOR_EXIT, grupa, cechy=SPOLKA_CIT, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert wynik.kwota("podstawa").wartosc == Decimal("200000")
    assert wynik.kwota("podatek").wartosc == Decimal("38000")


def test_odliczenie_zagraniczne_nie_przekracza_czesci_przypadajacej_na_dochod_zagraniczny() -> None:
    # Podatek łączny 20 900 zł (110 000 zł), część z dochodu 10 000 zł to 1 900 zł, a zapłacono 1 000 zł.
    d = _dane(_skladnik("100000"), podatek_zagraniczny="1000", dochod_zagraniczny="10000")
    assert _licz(d) == Decimal("19900")


def test_odliczenie_zagraniczne_ograniczone_do_1900_zl() -> None:
    # Zapłacono 5 000 zł, ale odliczyć wolno tylko 1 900 zł przypadających na dochód zagraniczny.
    d = _dane(_skladnik("100000"), podatek_zagraniczny="5000", dochod_zagraniczny="10000")
    assert _licz(d) == Decimal("19000")


def test_zwolniony_z_art_24h_nie_tworzy_grupy() -> None:
    assert grupy_do_liczenia(_dane(_skladnik(zwolniony=True)), Decimal(12)) == ()


def test_zostajacy_przy_zmianie_rezydencji_jest_pominiety() -> None:
    d = _dane(_skladnik(zostaje=True), zdarzenie=ZdarzenieExit.ZMIANA_REZYDENCJI)
    assert rodzaj_skladnika(d, 0, d.skladniki[0], Decimal(12)) is RodzajSkladnika.POMINIETY


def test_zostajacy_przy_przeniesieniu_skladnika_podlega_podatkowi() -> None:
    # Art. 24f ust. 4 dotyczy zmiany rezydencji, więc przy przeniesieniu składnika flaga nie wyłącza go z podatku.
    d = _dane(_skladnik(zostaje=True))
    assert rodzaj_skladnika(d, 0, d.skladniki[0], Decimal(12)) is RodzajSkladnika.ZWYKLY


@pytest.mark.parametrize(
    ("miesiace", "rodzaj"),
    [
        pytest.param(12, RodzajSkladnika.TYMCZASOWY, id="dwanascie-miesiecy-nie-podlega"),
        pytest.param(13, RodzajSkladnika.ZWYKLY, id="trzynascie-miesiecy-podlega"),
    ],
)
def test_cel_czasowy_zwalnia_do_dwunastu_miesiecy(miesiace: int, rodzaj: RodzajSkladnika) -> None:
    d = _dane(_skladnik(cel=CelCzasowy.PLYNNOSC, miesiace=miesiace))
    assert rodzaj_skladnika(d, 0, d.skladniki[0], Decimal(12)) is rodzaj


def test_cel_brak_podlega_bez_wzgledu_na_czas() -> None:
    d = _dane(_skladnik(cel=CelCzasowy.BRAK, miesiace=2))
    assert rodzaj_skladnika(d, 0, d.skladniki[0], Decimal(12)) is RodzajSkladnika.ZWYKLY


@pytest.mark.parametrize(
    ("ustanie", "rodzaj"),
    [
        pytest.param(date(2027, 3, 31), RodzajSkladnika.USTANIE, id="ostatni-dzien-dwunastego-miesiaca-liczy-sie"),
        pytest.param(date(2027, 4, 1), RodzajSkladnika.TYMCZASOWY, id="nastepny-dzien-juz-nie"),
    ],
)
def test_ustanie_bytu_przed_uplywem_dwunastu_miesiecy(ustanie: date, rodzaj: RodzajSkladnika) -> None:
    # Przeniesienie 20.03.2026, więc dwanaście miesięcy kończy się 31.03.2027.
    d = _dane(_skladnik(cel=CelCzasowy.PLYNNOSC, miesiace=6), dzien=date(2026, 3, 20), ustanie=ustanie)
    assert rodzaj_skladnika(d, 0, d.skladniki[0], Decimal(12)) is rodzaj


def test_brak_miesiecy_przy_celu_to_odmowa_z_polem() -> None:
    d = _dane(_skladnik(cel=CelCzasowy.PLYNNOSC, miesiace=None))
    with pytest.raises(Odmowa) as blad:
        rodzaj_skladnika(d, 0, d.skladniki[0], Decimal(12))
    assert blad.value.kod == "cit.exit_brak_okresu"
    assert blad.value.pole == "skladniki.0.miesiace_przeniesienia"


def test_termin_zwykly_to_siodmy_dzien_nastepnego_miesiaca() -> None:
    # 7.12.2026 to poniedziałek, więc przesunięcie nie zmienia dnia.
    wynik = policz(WYBOR_EXIT, _dane(_skladnik()), cechy=SPOLKA_CIT, na_dzien=DZIEN, przepisy=PRZEPISY)
    termin = wynik.termin("cit.exit_termin")
    assert termin is not None
    assert termin.dzien == date(2026, 12, 7)


def test_termin_ustania_to_siedem_dni_przed_ustaniem() -> None:
    d = _dane(_skladnik(cel=CelCzasowy.PLYNNOSC, miesiace=6), dzien=date(2026, 3, 20), ustanie=date(2027, 3, 31))
    (grupa,) = grupy_do_liczenia(d, Decimal(12))
    wynik = policz(WYBOR_EXIT, grupa, cechy=SPOLKA_CIT, na_dzien=date(2026, 3, 20), przepisy=PRZEPISY)
    termin = wynik.termin("cit.exit_ustanie_termin")
    assert termin is not None
    assert termin.dzien == date(2027, 3, 24)


def test_operacje_exit_maja_wlasciwe_skutki() -> None:
    skutki = {operacja.klucz: operacja.skutek.name for operacja in OPERACJE_EXIT}
    assert skutki == {"cit.exit_zapisz": "ZAPIS", "cit.exit_cofnij": "ZAPIS", "cit.exit_pokaz": "ODCZYT"}


# Usługa na bazie z migracjami. Rok 2026 jest otwarty i ma odpowiedzi, a zegar stoi na 30.04.2027.
@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "exit.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-exit",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=PRZEPISY,
        zegar=Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)),
    )
    ksiegi_usluga.otworz_okres(
        kontekst, OtworzOkres("2026", date(2026, 1, 1), date(2026, 12, 31), RodzajOkresu.ZWYKLY, None, None),
    )
    usluga_rok.opisz_rok(
        kontekst,
        OpiszRok(
            rok=date(2026, 6, 1),
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=1,
        ),
    )
    return kontekst


def test_zapis_daje_zobowiazanie_z_terminem_i_zostaje_kwota(k: Kontekst) -> None:
    usluga.zapisz_exit(k, _dane(_skladnik("500000", "380000")))
    zobowiazania = usluga.zobowiazania_exit(k, ROK_2026)
    assert len(zobowiazania) == 1
    pozycja = zobowiazania[0]
    assert pozycja.kwota == Decimal("22800")
    assert pozycja.zostalo == Decimal("22800")
    assert pozycja.termin.dzien == date(2026, 12, 7)
    assert pozycja.encja_id == "2026-11-30"
    assert pozycja.powod_braku_kwoty is None


def test_cofniecie_zdejmuje_zobowiazanie_a_wpisy_zostaja(k: Kontekst, conn: sqlite3.Connection) -> None:
    usluga.zapisz_exit(k, _dane(_skladnik("500000", "380000")))
    usluga.cofnij_exit(k, CofnijExit(dzien=DZIEN, powod="Pomyłka w wartości."))
    assert usluga.zobowiazania_exit(k, ROK_2026) == ()
    wiersze = conn.execute("SELECT COUNT(*) FROM cit_exit_skladnik").fetchone()
    assert wiersze == (2,)


def test_przeniesienia_czasowe_sumuja_wartosci_rynkowe_w_roku(k: Kontekst) -> None:
    assert usluga.przeniesienia_czasowe(k, ROK_2026) is None
    usluga.zapisz_exit(
        k,
        _dane(
            _skladnik("300000", cel=CelCzasowy.PLYNNOSC, miesiace=6),
            _skladnik("50000"),
        ),
    )
    assert usluga.przeniesienia_czasowe(k, ROK_2026) == Decimal("300000")


def test_zapis_bez_miesiecy_przy_celu_nie_trafia_do_bazy(k: Kontekst, conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_exit(k, _dane(_skladnik(cel=CelCzasowy.PLYNNOSC, miesiace=None)))
    assert blad.value.pole == "skladniki.0.miesiace_przeniesienia"
    assert conn.execute("SELECT COUNT(*) FROM cit_exit_skladnik").fetchone() == (0,)


def test_pokaz_podaje_kwote_termin_i_zdanie_o_cit_nz(k: Kontekst) -> None:
    usluga.zapisz_exit(k, _dane(_skladnik("500000", "380000")))
    zdanie = usluga.pokaz_exit(k, PokazExit(dzien=DZIEN)).zdanie
    assert "termin 7.12.2026." in zdanie
    assert "Złóż deklarację CIT-NZ poza programem." in zdanie
