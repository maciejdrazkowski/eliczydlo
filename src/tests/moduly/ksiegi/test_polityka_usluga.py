"""Usługa polityki rachunkowości na prawdziwej bazie: przykłady 7.10 do 7.12, odmowy, podgląd i dokument.

Zapis i odmowy idą przez usługę, tak jak z operacji. Przykłady 7.1 do 7.9 są w testach reguł.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.ksiegi.dane_polityka import (
    DokumentacjaPolityki,
    MetodaZapasow,
    PokazPolityke,
    UstalPolityke,
    UstawOsobe,
    WariantRzis,
    ZalacznikSprawozdania,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()

SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)

# Dane fikcyjne. Wszystkie pola wymagane są wypełnione, a każdy test zmienia tylko to, co sprawdza.
_BAZOWA = UstalPolityke(
    od=date(2027, 1, 1),
    uchwala_data=date(2026, 12, 15),
    uchwala_oznaczenie="Uchwała testowa 1/2026",
    zalacznik_sprawozdania=ZalacznikSprawozdania.ZAL_1,
    wariant_rzis=WariantRzis.POROWNAWCZY,
    odroczony_podatek=False,
    amortyzacja_podatkowa=False,
    prog_rmk=Decimal("1000.00"),
    leasing_podatkowy=False,
    rachunek_przeplywow=False,
    bez_sprawozdania_z_dzialalnosci=False,
    konto_emerytalne=None,
    metoda_wyceny="Wycena według wartości godziwej",
    metoda_zapasow=MetodaZapasow.WARTOSCIOWA,
    rezygnacja_z_ostroznosci=False,
    eksploatacja_od=date(2026, 7, 14),
    ochrona_danych="Dane chronione zgodnie z zasadami testowymi",
)


def _ustal(**zmiany: object) -> UstalPolityke:
    return dataclasses.replace(_BAZOWA, **zmiany)


def _firma(cechy: Cechy) -> Firma:
    return Firma(id="firma-testowa", nazwa="Firma testowa", okresy=(OkresCech(okno=Okno(date(2026, 1, 1), None), cechy=cechy),))


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        kontekst = dataclasses.replace(kontekst_testowy(conn), firma=_firma(SPOLKA_ZOO), przepisy=PRZEPISY)
        usluga.otworz_okres(
            kontekst,
            OtworzOkres("2027", date(2027, 1, 1), date(2027, 12, 31), RodzajOkresu.ZWYKLY, None, None),
        )
        yield kontekst
    finally:
        conn.close()


def _zamknij_handlowe(conn: sqlite3.Connection, od: date, do: date) -> None:
    # Zamknięcie ksiąg wpisuje rdzeń. Tu wystarczy wiersz, bo usługa czyta tylko księgę i daty.
    conn.execute(
        "INSERT INTO zamkniecie (ksiega, od, \"do\", utworzono) VALUES ('handlowe', ?, ?, '2027-12-31T00:00:00.000Z')",
        (od.isoformat(), do.isoformat()),
    )


def test_7_10_zoo_z_amortyzacja_podatkowa_odmawia_uproszczenia_formy(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.ustal_polityke(k, _ustal(amortyzacja_podatkowa=True))
    assert blad.value.kod == "ksiegi.uproszczenie_formy"
    assert blad.value.pole == "amortyzacja_podatkowa"


def test_7_10_zoo_bez_amortyzacji_podatkowej_zapisuje_polityke(k: Kontekst) -> None:
    polityka = usluga.ustal_polityke(k, _ustal(amortyzacja_podatkowa=False))
    assert polityka.amortyzacja_podatkowa is False


def test_7_11_jdg_z_amortyzacja_podatkowa_dozwolona(k: Kontekst) -> None:
    jdg_k = dataclasses.replace(k, firma=_firma(JDG))
    polityka = usluga.ustal_polityke(jdg_k, _ustal(amortyzacja_podatkowa=True))
    assert polityka.amortyzacja_podatkowa is True


def test_7_12_osoby_od_dat_osoba_a_do_31_05_b_od_1_06(k: Kontekst) -> None:
    usluga.ustaw_osobe(k, UstawOsobe(osoba="Anna Testowa", od=date(2027, 1, 1)))
    usluga.ustaw_osobe(k, UstawOsobe(osoba="Bartosz Przykładowy", od=date(2027, 6, 1)))

    assert usluga.osoba_odpowiedzialna(k, date(2027, 5, 31)) == "Anna Testowa"
    assert usluga.osoba_odpowiedzialna(k, date(2027, 6, 1)) == "Bartosz Przykładowy"
    assert usluga.osoba_odpowiedzialna(k, date(2026, 12, 31)) is None


def test_osoba_pusta_odmawia_bez_zapisu(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.ustaw_osobe(k, UstawOsobe(osoba="   ", od=date(2027, 1, 1)))
    assert blad.value.kod == "ksiegi.osoba_pusta"
    assert blad.value.pole == "osoba"
    assert usluga.osoba_odpowiedzialna(k, date(2027, 1, 1)) is None


def test_brak_polityki_na_dzien_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.polityka_na_dzien(k, date(2027, 5, 5))
    assert blad.value.kod == "ksiegi.brak_polityki"
    assert blad.value.komunikat == "Nie ma polityki rachunkowości na 05.05.2027."


def test_pusta_metoda_wyceny_odmawia_polityka_niepelna(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.ustal_polityke(k, _ustal(metoda_wyceny="   "))
    assert blad.value.kod == "ksiegi.polityka_niepelna"
    assert blad.value.pole == "metoda_wyceny"


def test_prog_rmk_ujemny_odmawia_bez_zapisu(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.ustal_polityke(k, _ustal(prog_rmk=Decimal("-1.00")))
    assert blad.value.kod == "ksiegi.prog_rmk_zla_kwota"
    assert blad.value.pole == "prog_rmk"


def test_zmiana_w_zamknietym_roku_odmawia(k: Kontekst) -> None:
    _zamknij_handlowe(k.conn, date(2027, 1, 1), date(2027, 12, 31))
    with pytest.raises(Odmowa) as blad:
        usluga.ustal_polityke(k, _ustal())
    assert blad.value.kod == "baza.okres_zamkniety"


def test_zapis_polityki_wchodzi_i_wraca_z_bazy(k: Kontekst) -> None:
    usluga.ustal_polityke(k, _ustal(prog_rmk=Decimal("1000.00")))

    polityka = usluga.polityka_na_dzien(k, date(2027, 3, 1))
    assert polityka.okno.od == date(2027, 1, 1)
    assert polityka.okno.do is None
    assert polityka.prog_rmk == Decimal("1000.00")
    assert polityka.metoda_zapasow is MetodaZapasow.WARTOSCIOWA


def test_nowa_polityka_domyka_poprzednia_dniem_przed_zmiana(k: Kontekst) -> None:
    usluga.otworz_okres(
        k,
        OtworzOkres("2028", date(2028, 1, 1), date(2028, 12, 31), RodzajOkresu.ZWYKLY, None, None),
    )
    usluga.ustal_polityke(k, _ustal())
    usluga.ustal_polityke(k, _ustal(od=date(2028, 1, 1), prog_rmk=Decimal("2000.00")))

    # Stara wersja zostaje w bazie i obowiązuje do dnia przed zmianą, żeby zamknięte lata liczyły się jak wtedy.
    assert usluga.polityka_na_dzien(k, date(2027, 12, 31)).prog_rmk == Decimal("1000.00")
    assert usluga.polityka_na_dzien(k, date(2028, 1, 1)).prog_rmk == Decimal("2000.00")


def test_podglad_zmiany_samego_progu_wymienia_jedno_pole(k: Kontekst) -> None:
    usluga.ustal_polityke(k, _ustal())

    podglad = usluga.podglad_ustal_polityke(k, _ustal(prog_rmk=Decimal("2000.00")))

    assert podglad.zmienione == ("próg RMK",)
    assert podglad.od == date(2027, 1, 1)
    assert "W informacji dodatkowej opisz przyczynę zmiany i jej wpływ na wynik." in podglad.skutki


def test_podglad_bez_poprzedniej_polityki_nie_dodaje_zdania_o_informacji(k: Kontekst) -> None:
    podglad = usluga.podglad_ustal_polityke(k, _ustal())

    assert "W informacji dodatkowej opisz przyczynę zmiany i jej wpływ na wynik." not in podglad.skutki


def test_podglad_uchwaly_po_poczatku_roku_podaje_skutek(k: Kontekst) -> None:
    podglad = usluga.podglad_ustal_polityke(k, _ustal(uchwala_data=date(2027, 5, 20)))

    assert any("zmiana działa od 01.01.2027" in skutek for skutek in podglad.skutki)


def test_karta_pokazuje_polityke_i_osobe(k: Kontekst) -> None:
    usluga.ustal_polityke(k, _ustal())
    usluga.ustaw_osobe(k, UstawOsobe(osoba="Anna Testowa", od=date(2027, 1, 1)))

    karta = usluga.pokaz_polityke(k, PokazPolityke(dzien=date(2027, 3, 1)))

    assert karta.polityka.okno.od == date(2027, 1, 1)
    assert karta.osoba == "Anna Testowa"


def test_dokument_oznacza_brakujace_wartosci_i_wpisuje_je_do_listy_brakow(k: Kontekst) -> None:
    # Wiersz przeniesiony nie ma metody wyceny, więc dokument ma go zgłosić, a nie pominąć.
    k.conn.execute(
        'INSERT INTO polityka_rachunkowosci (od, "do", uchwala_data, uchwala_oznaczenie, zalacznik_sprawozdania, '
        "wariant_rzis, odroczony_podatek, amortyzacja_podatkowa, prog_rmk_gr, leasing_podatkowy, rachunek_przeplywow, "
        "bez_sprawozdania_z_dzialalnosci, konto_emerytalne, metoda_wyceny, metoda_zapasow, rezygnacja_z_ostroznosci, "
        "eksploatacja_od, ochrona_danych, utworzono) "
        "VALUES ('2027-01-01', NULL, '2026-12-15', 'Uchwała przeniesiona', 'ZAL_1', 'POROWNAWCZY', 0, 0, 100000, 0, 0, 0, "
        "NULL, NULL, NULL, 0, NULL, 'Dane chronione', '2027-01-01T00:00:00.000Z')"
    )

    plik = usluga.dokumentacja_polityki(k, DokumentacjaPolityki(dzien=date(2027, 5, 5)))

    tresc = plik.tresc.decode("utf-8")
    assert plik.typ_mime == "text/html"
    assert "<li>metoda wyceny</li>" in tresc
    assert "DO UZUPEŁNIENIA" in tresc


def test_dokument_podaje_okresy_i_wpisuje_braki_klasyfikacji(k: Kontekst) -> None:
    # Art. 10 ust. 1 pkt 1 i pkt 3 lit. a: dokumentacja podaje rok z okresami sprawozdawczymi i zasady klasyfikacji.
    # Czego program nie ma, drukuje się jako DO UZUPEŁNIENIA i wpisuje do listy braków, a nie pomija.
    usluga.ustal_polityke(k, _ustal())

    plik = usluga.dokumentacja_polityki(k, DokumentacjaPolityki(dzien=date(2027, 5, 5)))

    tresc = plik.tresc.decode("utf-8")
    assert "Okresy sprawozdawcze</th><td>miesiące: 01.2027, 02.2027" in tresc
    assert "12.2027</td>" in tresc
    assert "Brak braków." not in tresc
    assert "<li>zasady klasyfikacji zdarzeń</li>" in tresc
    assert "<li>zasady prowadzenia kont ksiąg pomocniczych</li>" in tresc
    assert "<li>metody zabezpieczenia dostępu do danych</li>" in tresc


def test_polityka_od_1_01_2026_zapisuje_sie_w_roku_2026(k: Kontekst) -> None:
    # Przypadek z recenzji: rok 2026 zaczyna się przed 26.03.2026, więc polityka na ten rok nie może dostać brak_reguly.
    usluga.otworz_okres(
        k,
        OtworzOkres("2026", date(2026, 1, 1), date(2026, 12, 31), RodzajOkresu.ZWYKLY, None, None),
    )
    usluga.ustal_polityke(k, _ustal(od=date(2026, 1, 1), uchwala_data=date(2025, 12, 15)))

    polityka = usluga.polityka_na_dzien(k, date(2026, 6, 30))
    assert polityka.okno.od == date(2026, 1, 1)
