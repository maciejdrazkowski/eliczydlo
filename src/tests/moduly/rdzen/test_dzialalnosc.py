"""Zawieszenie działalności: przykłady 001-021 reguły oraz przykłady D-01 do D-18 usługi.

Wartości oczekiwane są przepisane z `N10-cykl-zycia-wspolnicy-1z4.przyklady.md`, sekcja N10-1-3.
Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import baza
from eliczydlo.moduly.rdzen.baza_dzialalnosc import zawieszenie_czynne
from eliczydlo.moduly.rdzen.dane_dzialalnosc import (
    DaneZawieszenia,
    PokazZawieszenia,
    Wznow,
    WycofajZawieszenie,
    Zatrudnienie,
    Zawies,
)
from eliczydlo.moduly.rdzen.operacje_dzialalnosc import OPERACJE_DZIALALNOSCI
from eliczydlo.moduly.rdzen.reguly_dzialalnosc import ZAWIESZENIE
from eliczydlo.moduly.rdzen.usluga import (
    lista_zawieszen,
    okresy_opieki,
    podglad_wycofaj_zawieszenie,
    wznow,
    wycofaj_zawieszenie,
    zawieszenia,
    zawies,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, WynikLista
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NIP = "1234567890"
ROZPOCZECIE = date(2024, 1, 10)
UWAGA_30 = "Zawieszenie ma dokładnie 30 dni. Bezpieczniej podać dzień więcej."

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "dzialalnosc.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow, cechy: Cechy) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(ROZPOCZECIE, None), cechy=cechy),),
    )
    k = replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma)
    with transakcja(k.conn):
        baza.wstaw_podmiot(k.conn, NIP, ROZPOCZECIE, k.zegar.teraz())
    return k


def _zawies(
    od: date,
    wznowienie: date | None,
    *,
    dzien_wniosku: date | None = None,
    przychody_kasowo: bool | None = None,
    opieka: bool = False,
) -> Zawies:
    return Zawies(
        od=od,
        zatrudnienie=Zatrudnienie.BRAK,
        dzien_wznowienia=wznowienie,
        dzien_wniosku=dzien_wniosku,
        wszyscy_wspolnicy=None,
        opieka=opieka,
        przychody_kasowo=przychody_kasowo,
    )


# Przykłady 001-021 reguły. Każdy wpis to (nr, cechy, dzień zawieszenia, dane, wynik).
# Wynik to długość i ostatni dzień albo kod odmowy. Bezterminowe zawieszenie ma wynik „bez końca”.
PRZYKLADY_REGULY: tuple[tuple[str, Cechy, date, DaneZawieszenia, tuple[object, ...]], ...] = (
    ("001", JDG, date(2026, 3, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 3, 31), None, None), ("dlugosc", 30, date(2026, 3, 30))),
    ("002", JDG, date(2026, 3, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 3, 30), None, None), ("kod", "rdzen.zawieszenie_za_krotkie")),
    ("003", JDG, date(2026, 3, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 4, 1), None, None), ("dlugosc", 31, date(2026, 3, 31))),
    ("004", JDG, date(2026, 2, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 3, 1), None, None), ("dlugosc", 28, date(2026, 2, 28))),
    ("005", JDG, date(2026, 2, 2), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 3, 1), None, None), ("kod", "rdzen.zawieszenie_za_krotkie")),
    ("006", JDG, date(2028, 2, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2028, 3, 1), None, None), ("dlugosc", 29, date(2028, 2, 29))),
    ("007", JDG, date(2025, 1, 1), DaneZawieszenia(Zatrudnienie.BRAK, None, None, None), ("bez_konca",)),
    ("008", JDG, date(2026, 3, 1), DaneZawieszenia(Zatrudnienie.PRACUJACY, date(2026, 4, 1), None, None), ("kod", "rdzen.zawieszenie_pracownicy")),
    ("009", JDG, date(2026, 3, 1), DaneZawieszenia(Zatrudnienie.TYLKO_NA_URLOPACH, date(2026, 4, 1), None, None), ("dlugosc", 31, date(2026, 3, 31))),
    ("010", SPOLKA_CYWILNA, date(2026, 3, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 4, 1), None, True), ("dlugosc", 31, date(2026, 3, 31))),
    ("011", SPOLKA_CYWILNA, date(2026, 3, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 4, 1), None, False), ("kod", "rdzen.zawieszenie_wspolnicy")),
    ("012", SPOLKA_CYWILNA, date(2026, 3, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 4, 1), None, None), ("kod", "rdzen.zawieszenie_brak_odpowiedzi")),
    ("013", SPOLKA_ZOO, date(2026, 2, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2028, 2, 2), date(2026, 2, 1), None), ("dlugosc", 731, date(2028, 2, 1))),
    ("014", SPOLKA_ZOO, date(2026, 2, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2028, 2, 1), date(2026, 2, 1), None), ("dlugosc", 730, date(2028, 1, 31))),
    ("015", SPOLKA_ZOO, date(2026, 2, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2028, 2, 3), date(2026, 2, 1), None), ("kod", "rdzen.zawieszenie_za_dlugie")),
    ("016", SPOLKA_ZOO, date(2026, 2, 1), DaneZawieszenia(Zatrudnienie.BRAK, None, date(2026, 2, 1), None), ("bez_konca_krs", date(2028, 2, 1))),
    ("017", SPOLKA_ZOO, date(2026, 2, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 3, 1), date(2026, 2, 2), None), ("kod", "rdzen.zawieszenie_przed_wnioskiem")),
    ("018", SPOLKA_ZOO, date(2026, 2, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 4, 1), date(2026, 1, 31), None), ("dlugosc", 59, date(2026, 3, 31))),
    ("019", SPOLKA_ZOO, date(2026, 2, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 3, 1), None, None), ("kod", "rdzen.zawieszenie_brak_wniosku")),
    ("020", JDG, date(2026, 3, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 3, 1), None, None), ("kod", "rdzen.wznowienie_przed_zawieszeniem")),
    ("021", SPOLKA_ZOO, date(2026, 3, 1), DaneZawieszenia(Zatrudnienie.BRAK, date(2026, 3, 30), date(2026, 3, 1), None), ("kod", "rdzen.zawieszenie_za_krotkie")),
)


@pytest.mark.parametrize(("nr", "cechy", "od", "dane", "oczekiwane"), PRZYKLADY_REGULY, ids=[p[0] for p in PRZYKLADY_REGULY])
def test_przyklad_reguly(
    przepisy: ZbiorPrzepisow,
    nr: str,
    cechy: Cechy,
    od: date,
    dane: DaneZawieszenia,
    oczekiwane: tuple[object, ...],
) -> None:
    try:
        wynik = policz(ZAWIESZENIE, dane, cechy=cechy, na_dzien=od, przepisy=przepisy)
    except Odmowa as odmowa:
        assert oczekiwane[0] == "kod", nr
        assert odmowa.kod == oczekiwane[1], nr
        return
    assert oczekiwane[0] != "kod", nr
    if oczekiwane[0] == "dlugosc":
        assert wynik.kwota("dlugosc").wartosc == oczekiwane[1], nr
        assert wynik.ustalenie("ostatni_dzien").wartosc == oczekiwane[2], nr
    elif oczekiwane[0] == "bez_konca":
        assert wynik.ustalenie("bezterminowo").wartosc is True, nr
    elif oczekiwane[0] == "bez_konca_krs":
        assert wynik.ustalenie("ostatni_dzien").wartosc == oczekiwane[1], nr


def test_d01_uwaga_o_30_dniach(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, JDG)
    wynik = zawies(k, _zawies(date(2026, 3, 1), date(2026, 3, 31)))
    assert wynik.uwagi == (
        "Program nie wysyła wniosku. Złóż go w CEIDG. Złożenie odnotuj w operacji Odnotuj złożenie.",
        UWAGA_30,
    )


def test_d01_zapis_31_dni_bez_uwagi_o_30(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, JDG)
    wynik = zawies(k, _zawies(date(2026, 3, 1), date(2026, 4, 1)))
    assert UWAGA_30 not in wynik.uwagi


def test_d02_nakladanie_odmawia(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, JDG)
    zawies(k, _zawies(date(2026, 3, 1), date(2026, 3, 31)))
    with pytest.raises(Odmowa) as blad:
        zawies(k, _zawies(date(2026, 3, 15), date(2026, 5, 1)))
    assert blad.value.kod == "rdzen.zawieszenie_naklada_sie"


def test_d03_dzien_przed_poczatkiem_dzialalnosci(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, JDG)
    with pytest.raises(Odmowa) as blad:
        zawies(k, _zawies(date(2024, 1, 9), date(2024, 2, 10)))
    assert blad.value.kod == "rdzen.zawieszenie_poza_dzialalnoscia"


def test_d05_wznowienie_krs_przed_wnioskiem(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_ZOO)
    zapisane = zawies(k, _zawies(date(2026, 2, 1), date(2026, 6, 1), dzien_wniosku=date(2026, 2, 1)))
    with pytest.raises(Odmowa) as blad:
        wznow(k, Wznow(zapisane.id, date(2026, 6, 1), date(2026, 6, 2)))
    assert blad.value.kod == "rdzen.wznowienie_przed_wnioskiem"


def test_d14_wznowienie_krs_zapisuje_wniosek_o_wznowienie(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_ZOO)
    zapisane = zawies(k, _zawies(date(2026, 2, 1), None, dzien_wniosku=date(2026, 2, 1)))
    wznow(k, Wznow(zapisane.id, date(2026, 6, 1), date(2026, 5, 28)))
    wiersz = zawieszenie_czynne(conn, zapisane.id)
    assert wiersz is not None
    assert wiersz.dzien_wniosku == date(2026, 2, 1)
    assert wiersz.dzien_wniosku_wznowienia == date(2026, 5, 28)
    assert wiersz.do == date(2026, 5, 31)


def test_d06_wycofanie_z_powodem(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, JDG)
    zapisane = zawies(k, _zawies(date(2026, 3, 1), date(2026, 3, 31)))
    podglad = podglad_wycofaj_zawieszenie(k, WycofajZawieszenie(zapisane.id, "Pomyłka w dacie."))
    assert podglad.od == date(2026, 3, 1)
    assert podglad.skutki == ("Składki ZUS, zaliczki i amortyzacja za te dni policzą się od nowa.",)
    wycofaj_zawieszenie(k, WycofajZawieszenie(zapisane.id, "Pomyłka w dacie."))
    assert zawieszenia(k, Okres(date(2026, 1, 1), date(2026, 12, 31))) == ()


def test_d16_przychody_kasowo_brak_nie_jest_nie(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, JDG)
    brak = zawies(k, _zawies(date(2026, 3, 1), date(2026, 3, 31), przychody_kasowo=None))
    nie = zawies(k, _zawies(date(2026, 4, 1), date(2026, 5, 1), przychody_kasowo=False))
    wiersze = {w.id: w.przychody_kasowo for w in lista_zawieszen(k, PokazZawieszenia()).wiersze}
    assert wiersze[brak.id] is None
    assert wiersze[nie.id] is False


def test_d17_bezterminowe_przycina_do_konca_firmy(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, JDG)
    zapisane = zawies(k, _zawies(date(2026, 5, 1), None))
    conn.execute("UPDATE podmiot SET data_zakonczenia = ? WHERE id = 1", ("2026-06-30",))
    okna = zawieszenia(k, Okres(date(2026, 1, 1), date(2026, 12, 31)))
    assert okna == (Okno(date(2026, 5, 1), date(2026, 6, 30)),)
    wiersz = zawieszenie_czynne(conn, zapisane.id)
    assert wiersz is not None
    assert wiersz.do is None


def test_d18_nieistniejacy_numer(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, JDG)
    with pytest.raises(Odmowa) as blad:
        wycofaj_zawieszenie(k, WycofajZawieszenie(999, "Brak."))
    assert blad.value.kod == "rdzen.zawieszenia_nie_ma"


def test_lista_pokazuje_numer_do_wznowienia_zawieszenia_bez_konca(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    # Przypadek z recenzji r056: zawieszenie od 1.03.2026 bez dnia wznowienia, wznawiane od 1.09.2026 po numerze z listy
    k = _kontekst(conn, przepisy, JDG)
    zapisane = zawies(k, _zawies(date(2026, 3, 1), None))
    (wiersz,) = lista_zawieszen(k, PokazZawieszenia()).wiersze
    assert wiersz.id == zapisane.id
    wznow(k, Wznow(wiersz.id, date(2026, 9, 1), None))
    assert zawieszenia(k, Okres(date(2026, 1, 1), date(2026, 12, 31))) == (Okno(date(2026, 3, 1), date(2026, 8, 31)),)


def test_operacja_listy_ma_numer_i_czynnosci_wznowienia_i_wycofania() -> None:
    lista = next(op for op in OPERACJE_DZIALALNOSCI if op.klucz == "rdzen.zawieszenia")
    wynik = lista.wynik
    assert isinstance(wynik, WynikLista)
    assert wynik.kolumny[0] == KolumnaWyniku("id", "Numer")
    assert {czynnosc.operacja: czynnosc.z_wiersza for czynnosc in wynik.czynnosci} == {
        "rdzen.wznow": (("zawieszenie_id", "id"),),
        "rdzen.zawieszenie_wycofaj": (("zawieszenie_id", "id"),),
    }


def test_opieka_w_spolce_zoo_odmawia(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_ZOO)
    with pytest.raises(Odmowa) as blad:
        zawies(k, _zawies(date(2026, 3, 1), date(2026, 4, 1), dzien_wniosku=date(2026, 3, 1), opieka=True))
    assert blad.value.kod == "rdzen.opieka_nie_dla_spolki"


def test_opieka_w_jdg_zapisuje_podstawe_sus(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, JDG)
    zawies(k, _zawies(date(2026, 3, 1), date(2026, 4, 1), opieka=True))
    assert len(okresy_opieki(k)) == 1


def test_zawieszenie_przed_12_06_2024_bez_reguly(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(conn, przepisy, JDG)
    wynik = zawies(k, _zawies(date(2024, 5, 1), date(2024, 6, 1)))
    assert wynik.ostatni_dzien == date(2024, 5, 31)
    assert "Warunków dla tak dawnego zawieszenia program nie sprawdził." in wynik.uwagi
