"""Rozliczenie ulg roku w bazie SQLite: liczenie z resztami, doliczenia, zapis i cofnięcie rozliczenia.

Wartości są przepisane z tabeli przykładów planu N02-ryczalt-ulgi-4z4 (O1 do O6, O10, O12 do O15, O17, O20, O23, O24, O32).
Przykład O1 i O3 z planu liczy ulgę B+R, której nie ma w tym kroku; tu ten sam przebieg idzie na prototypie z innymi kwotami.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import baza, usluga_ulgi_firmy, usluga_ulgi_historia, usluga_ulgi_rozliczenie
from eliczydlo.moduly.pit.dane_rozliczenie_ulg import (
    CofnijRozliczenieUlg,
    PozycjaUlgi,
    PytanieDoliczen,
    PytanieUlgi,
    RozliczenieUlg,
)
from eliczydlo.moduly.pit.dane_ulgi import Ulga
from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    PozycjaDoliczeniaTermo,
    RodzajUlgi,
    WczesniejszeUlgi,
    WpiszHistorie,
    WydatekTermo,
    ZgloszenieDoliczeniaTermo,
    ZgloszenieEkspansja,
    ZgloszeniePrototyp,
    ZgloszenieTermo,
    ZgloszenieWzrostu,
)
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "rozliczenie.sqlite")
    # Osoby testowe nie mają wierszy w tabeli osoba, więc klucz obcy tylko zapisuje numer.
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234567890', '2020-01-01', '')")
    conn.commit()
    katalog = tmp_path / "pliki"
    katalog.mkdir()
    yield replace(kontekst_testowy(conn), katalog_plikow=katalog)
    conn.close()


def _cechy(opodatkowanie: Opodatkowanie) -> Cechy:
    return Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=opodatkowanie, vat=StatusVat.ZWOLNIONY)


def _jdg(k: Kontekst) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=_cechy(Opodatkowanie.SKALA)),),
    )
    return replace(k, firma=firma)


def _jdg_zmiana_na_ryczalt(k: Kontekst) -> Kontekst:
    # Liniowy w 2026 r., od 2027 r. ryczałt: ulgi zwiększenia przychodów zostają, a wzrost i reszty liczą się dalej.
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(
            OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 12, 31)), cechy=_cechy(Opodatkowanie.LINIOWY)),
            OkresCech(okno=Okno(od=date(2027, 1, 1), do=None), cechy=_cechy(Opodatkowanie.RYCZALT)),
        ),
    )
    return replace(k, firma=firma)


def _prototyp(rok: int, koszty_produkcji: str) -> ZgloszeniePrototyp:
    return ZgloszeniePrototyp(
        rok=rok,
        wspolnik_id=None,
        koszty_produkcji=Decimal(koszty_produkcji),
        koszty_wprowadzenia=Decimal(0),
        zwrocone_lub_odliczone=Decimal(0),
        w_dochodzie_zwolnionym=Decimal(0),
        produkt_z_prac_br=True,
        udzial_licznik=1,
        udzial_mianownik=1,
    )


def _pozycja(rodzaj: RodzajUlgi, dochod: str, dochod_z: str | None = None) -> PozycjaUlgi:
    return PozycjaUlgi(rodzaj=rodzaj, dochod_dostepny=Decimal(dochod), dochod_z_dzialalnosci=Decimal(dochod_z or dochod))


def _historia_termo(k: Kontekst, rok_powstania: int, kwota: str, odliczono: str) -> None:
    usluga_ulgi_historia.wpisz_historie(
        k,
        WpiszHistorie(
            ulga=Ulga.TERMOMODERNIZACJA,
            rok_powstania=rok_powstania,
            rok_pierwszego_wydatku=rok_powstania,
            wspolnik_id=None,
            kwota=Decimal(kwota),
            odliczono=Decimal(odliczono),
        ),
    )


def _doliczenie_termo(rok: int, koniec: date, zwrot: str, dzien: date | None, prace: bool = False) -> ZgloszenieDoliczeniaTermo:
    return ZgloszenieDoliczeniaTermo(
        rok=rok,
        wspolnik_id=None,
        wczesniejsze=WczesniejszeUlgi.NIE_BYLO,
        pozycje=(
            PozycjaDoliczeniaTermo(
                koniec_roku_pierwszego_wydatku=koniec,
                zwrot_w_roku=Decimal(zwrot),
                prace_trwaja=prace,
                dzien_zakonczenia=dzien,
                doliczono_poza_programem=Decimal(0),
            ),
        ),
    )


def _odliczenie(obliczenie_wartosc: Decimal | None) -> Decimal | None:
    return obliczenie_wartosc


# O5: bez zgłoszenia i bez reszt ulga nie ma wyniku.
def test_o5_bez_zgloszenia_i_reszt_daje_none(k: Kontekst) -> None:
    k = _jdg(k)
    assert usluga_ulgi_rozliczenie.policz_ulge(k, PytanieUlgi(RodzajUlgi.PROTOTYP, 2026, None, Decimal(100000), Decimal(100000))) is None


# O6: ujemny dochód do ulgi to odmowa z polem dochod_dostepny.
def test_o6_ujemny_dochod_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_rozliczenie.policz_ulge(k, PytanieUlgi(RodzajUlgi.PROTOTYP, 2026, None, Decimal(-1), Decimal(0)))
    assert blad.value.kod == "pit.ulga_dochod_ujemny"
    assert blad.value.pole == "dochod_dostepny"


# O1: prototyp 2026 z kosztami 300 000 zł (kwota 90 000 zł) i dochodem 80 000 zł: limit 10 % daje 8 000 zł, reszta 82 000 zł.
# Dochód 400 000 zł w 2027 r. daje limit 40 000 zł, więc w 2027 r. odlicza się 40 000 zł z reszty.
def test_o1_reszta_odliczona_w_nastepnym_roku(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(k, _prototyp(2026, "300000"))
    wynik_2026 = usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(
        k, RozliczenieUlg(2026, None, (_pozycja(RodzajUlgi.PROTOTYP, "80000"),))
    )
    assert wynik_2026[0].odliczenie == Decimal("8000")
    wynik_2027 = usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(
        k, RozliczenieUlg(2027, None, (_pozycja(RodzajUlgi.PROTOTYP, "400000"),))
    )
    assert wynik_2027[0].odliczenie == Decimal("40000")


# O2: po odliczeniu reszty w 2027 r. zapis 2026 odmawia, bo reszta jest już w późniejszym zeznaniu.
def test_o2_zapis_roku_po_pozniejszym_odliczeniu_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(k, _prototyp(2026, "300000"))
    usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(k, RozliczenieUlg(2026, None, (_pozycja(RodzajUlgi.PROTOTYP, "80000"),)))
    usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(k, RozliczenieUlg(2027, None, (_pozycja(RodzajUlgi.PROTOTYP, "400000"),)))
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(k, RozliczenieUlg(2026, None, (_pozycja(RodzajUlgi.PROTOTYP, "80000"),)))
    assert blad.value.kod == "pit.ulga_uzyta_pozniej"


# O3: dwa zapisy tego samego roku dają ten sam wynik, a czynna kwota jest jedna.
def test_o3_dwa_zapisy_roku_daja_jedna_czynna_kwote(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(k, _prototyp(2026, "300000"))
    pozycje = (_pozycja(RodzajUlgi.PROTOTYP, "80000"),)
    assert usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(k, RozliczenieUlg(2026, None, pozycje))[0].odliczenie == Decimal("8000")
    assert usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(k, RozliczenieUlg(2026, None, pozycje))[0].odliczenie == Decimal("8000")
    assert len(baza.czynne_kwoty_ulgi(k.conn, Ulga.PROTOTYP.value, None, "rok_powstania", 2026)) == 1


# O4: pusta krotka po zapisie cofa rozliczenie roku: nie ma czynnej kwoty ani odliczeń.
def test_o4_pusta_krotka_cofa_rozliczenie_roku(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(k, _prototyp(2026, "300000"))
    usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(k, RozliczenieUlg(2026, None, (_pozycja(RodzajUlgi.PROTOTYP, "80000"),)))
    assert usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(k, RozliczenieUlg(2026, None, ())) == ()
    assert baza.czynne_kwoty_ulgi(k.conn, Ulga.PROTOTYP.value, None, "rok_powstania", 2026) == ()
    assert baza.odliczenia_ulgi_roku(k.conn, Ulga.PROTOTYP.value, 2026, None) == ()


# O10: po odliczeniu reszty w 2027 r. cofnięcie rozliczenia 2027 otwiera ponowny zapis 2026.
def test_o10_cofniecie_roku_pozniejszego_otwiera_zapis_wczesniejszego(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(k, _prototyp(2026, "300000"))
    usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(k, RozliczenieUlg(2026, None, (_pozycja(RodzajUlgi.PROTOTYP, "80000"),)))
    usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(k, RozliczenieUlg(2027, None, (_pozycja(RodzajUlgi.PROTOTYP, "400000"),)))
    usluga_ulgi_rozliczenie.cofnij_rozliczenie_ulg(k, CofnijRozliczenieUlg(2027, None, "Korekta rozliczenia."))
    wynik = usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(
        k, RozliczenieUlg(2026, None, (_pozycja(RodzajUlgi.PROTOTYP, "80000"),))
    )
    assert wynik[0].odliczenie == Decimal("8000")


# O12: historia z odliczeniem 30 000 zł i przedsięwzięciem z pracami trwającymi w 2026 r. daje doliczenie 30 000 zł
# i nie daje odliczenia, bo przedsięwzięcie nie zdążyło w terminie.
def test_o12_prace_trwaja_daja_doliczenie_i_brak_odliczenia(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_termo(k, 2023, "50000", "30000")
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_termo(2026, date(2023, 12, 31), "0", None, prace=True))
    assert usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.TERMOMODERNIZACJA, 2026, None, Decimal(100000), Decimal(100000))
    ) is None
    doliczenia = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2026, None))
    assert len(doliczenia) == 1
    assert doliczenia[0].kwota("doliczenie").wartosc == Decimal("30000")


# O13: to samo przedsięwzięcie zakończone 1.12.2026 r. daje odliczenie 20 000 zł z reszty i zero doliczenia.
def test_o13_zakonczone_w_terminie_daje_reszte_i_zero_doliczenia(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_termo(k, 2023, "50000", "30000")
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_termo(2026, date(2023, 12, 31), "0", date(2026, 12, 1)))
    wynik = usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.TERMOMODERNIZACJA, 2026, None, Decimal(100000), Decimal(100000))
    )
    assert wynik is not None
    assert wynik.kwota("odliczenie").wartosc == Decimal("20000")
    doliczenia = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2026, None))
    assert doliczenia[0].kwota("doliczenie").wartosc == Decimal("0")


# O14: bez pozycji o zakończeniu przedsięwzięcie po terminie nie ma odpowiedzi, więc liczenie odmawia.
def test_o14_brak_pozycji_o_zakonczeniu_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_termo(k, 2023, "50000", "30000")
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_rozliczenie.policz_ulge(
            k, PytanieUlgi(RodzajUlgi.TERMOMODERNIZACJA, 2026, None, Decimal(100000), Decimal(100000))
        )
    assert blad.value.kod == "pit.termo_brak_zakonczenia"


# O15: termomodernizacja 40 000 zł z 2025 r. odliczona w całości (zgłoszono 40 000 zł), w 2026 r. wydatki 20 000 zł:
# limit 53 000 zł minus 40 000 zł daje 13 000 zł. Przyjęto, że historia ma odliczenie 40 000 zł, bo przykład tego nie podaje.
def test_o15_limit_termo_liczy_kwote_zgloszona_wczesniej(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_termo(k, 2025, "40000", "40000")
    usluga_ulgi_firmy.zglos_ulge(
        k,
        ZgloszenieTermo(
            rok=2026,
            wspolnik_id=None,
            wczesniejsze=WczesniejszeUlgi.NIE_BYLO,
            pozycje=(
                WydatekTermo(
                    koniec_roku_pierwszego_wydatku=date(2026, 12, 31),
                    wydatki=Decimal(20000),
                    vat_odliczony=Decimal(0),
                    dofinansowanie_i_zwroty=Decimal(0),
                    ujete_gdzie_indziej=Decimal(0),
                ),
            ),
        ),
    )
    wynik = usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.TERMOMODERNIZACJA, 2026, None, Decimal(100000), Decimal(100000))
    )
    assert wynik is not None
    assert wynik.kwota("odliczenie").wartosc == Decimal("13000")


# O17: ekspansja 600 000 zł w 2026 r., od 2027 r. ryczałt, sprzedaż bez wzrostu: doliczenie 600 000 zł, bez odmowy.
def test_o17_brak_wzrostu_po_ekspansji_daje_doliczenie_bez_odmowy(k: Kontekst) -> None:
    k = _jdg_zmiana_na_ryczalt(k)
    usluga_ulgi_firmy.zglos_ulge(
        k,
        ZgloszenieEkspansja(
            rok=2026,
            wspolnik_id=None,
            koszty=Decimal(600000),
            zwrocone_lub_odliczone=Decimal(0),
            w_dochodzie_zwolnionym=Decimal(0),
            udzial_licznik=None,
            udzial_mianownik=None,
        ),
    )
    usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(
        k, RozliczenieUlg(2026, None, (_pozycja(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, "1000000"),))
    )
    usluga_ulgi_firmy.zglos_ulge(
        k,
        ZgloszenieWzrostu(
            rok=2027,
            wspolnik_id=None,
            wczesniejsze=WczesniejszeUlgi.NIE_BYLO,
            przychody_bazowe=Decimal(100000),
            przychody_rok_pierwszy=Decimal(100000),
            przychody_rok_drugi=Decimal(100000),
            nowe_produkty_rok_pierwszy=False,
            nowe_produkty_rok_drugi=False,
        ),
    )
    doliczenia = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2027, None))
    assert len(doliczenia) == 1
    assert doliczenia[0].kwota("doliczenie").wartosc == Decimal("600000")
    assert usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, 2027, None, Decimal(500000), Decimal(500000))
    ) is None


# O20: prototyp z udziałem 1/1, koszty 100 000 zł i dochód 500 000 zł: 30 % kosztów to 30 000 zł, limit 50 000 zł.
# Zmiana udziału z O19 (odmowa bez wpisanego udziału) leży w zgłoszeniu N02-4-1, tu sprawdzam tylko rachunek.
def test_o20_prototyp_z_udzialem_1_1_daje_30000(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(k, _prototyp(2026, "100000"))
    wynik = usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.PROTOTYP, 2026, None, Decimal(500000), Decimal(500000))
    )
    assert wynik is not None
    assert wynik.kwota("odliczenie").wartosc == Decimal("30000")


# O23: dochód z działalności 33 333,3333 zł obcięty do 33 333,33 zł. Odliczenie 33 333,33 zł, reszta 16 666,67 zł przechodzi dalej.
def test_o23_dochod_obciety_do_grosza_i_reszta_ekspansji(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(
        k,
        ZgloszenieEkspansja(
            rok=2026,
            wspolnik_id=None,
            koszty=Decimal(50000),
            zwrocone_lub_odliczone=Decimal(0),
            w_dochodzie_zwolnionym=Decimal(0),
            udzial_licznik=None,
            udzial_mianownik=None,
        ),
    )
    wynik = usluga_ulgi_rozliczenie.policz_ulge(
        k,
        PytanieUlgi(
            RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, 2026, None, Decimal("33333.3333"), Decimal("33333.3333")
        ),
    )
    assert wynik is not None
    assert wynik.kwota("dochod_dostepny").wartosc == Decimal("33333.33")
    assert wynik.kwota("odliczenie").wartosc == Decimal("33333.33")
    assert wynik.kwota("do_przeniesienia.0").wartosc == Decimal("16666.67")


# O24: dwa zwroty termomodernizacji po 4 000 zł, w 2026 i 2027 r., pierwszy wydatek 2025, odliczono 30 000 zł.
# Doliczenie 4 000 zł w każdym roku: w 2027 r. 4 000 zł z 2026 r. już doliczono, a zwrot 4 000 zł mieści się w pozostałych 26 000 zł.
def test_o24_dwa_zwroty_daja_doliczenie_4000_w_kazdym_roku(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_termo(k, 2025, "50000", "30000")
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_termo(2026, date(2025, 12, 31), "4000", date(2026, 6, 1)))
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_termo(2027, date(2025, 12, 31), "4000", date(2027, 6, 1)))
    w_2026 = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2026, None))
    w_2027 = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2027, None))
    assert w_2026[0].kwota("doliczenie").wartosc == Decimal("4000")
    assert w_2027[0].kwota("doliczenie").wartosc == Decimal("4000")


# O32: ekspansja 2026 z resztą 200 000 zł, warunek wzrostu niespełniony za 2027 r.: w 2027 i 2028 r. odliczenie None.
def test_o32_niespelniony_wzrost_zdejmuje_reszte_w_kolejnych_latach(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(
        k,
        ZgloszenieEkspansja(
            rok=2026,
            wspolnik_id=None,
            koszty=Decimal(400000),
            zwrocone_lub_odliczone=Decimal(0),
            w_dochodzie_zwolnionym=Decimal(0),
            udzial_licznik=None,
            udzial_mianownik=None,
        ),
    )
    usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(
        k, RozliczenieUlg(2026, None, (_pozycja(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, "200000"),))
    )
    usluga_ulgi_firmy.zglos_ulge(
        k,
        ZgloszenieWzrostu(
            rok=2027,
            wspolnik_id=None,
            wczesniejsze=WczesniejszeUlgi.NIE_BYLO,
            przychody_bazowe=Decimal(100000),
            przychody_rok_pierwszy=Decimal(100000),
            przychody_rok_drugi=Decimal(100000),
            nowe_produkty_rok_pierwszy=False,
            nowe_produkty_rok_drugi=False,
        ),
    )
    assert usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, 2027, None, Decimal(500000), Decimal(500000))
    ) is None
    assert usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, 2028, None, Decimal(500000), Decimal(500000))
    ) is None


# Ta sama ulga dwa razy w jednym rozliczeniu to błąd programu, nie odmowa użytkownika.
def test_powtorzony_rodzaj_w_rozliczeniu_to_blad_programu(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(ValueError):
        usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(
            k,
            RozliczenieUlg(
                2026,
                None,
                (_pozycja(RodzajUlgi.PROTOTYP, "80000"), _pozycja(RodzajUlgi.PROTOTYP, "80000")),
            ),
        )
