"""Rozliczenie ulg roku w bazie SQLite: liczenie z resztami, doliczenia, zapis i cofnięcie rozliczenia.

Wartości z tabeli przykładów planu N02-ryczalt-ulgi-4z4: O5, O6, O12, O13, O14, O17, O20, O23, O24, O32 i O33,
a także T19 z tabeli termomodernizacji i klucze doliczeń ASI oraz robotyzacji.
Przykłady O1 do O4, O10 i O11 liczą ulgę B+R, której nie ma w tym kroku (N02-3), więc ich tu nie ma.
Tam, gdzie tabela nie podaje danych wejściowych, przy teście stoi, jaką wartość przyjęto.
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
    CzescDoliczenia,
    KwotaUlgi,
    PozycjaUlgi,
    PytanieDoliczen,
    PytanieUlgi,
    RozliczenieUlg,
)
from eliczydlo.moduly.pit.dane_ulgi import Ulga
from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    DaneZbyciaAsi,
    DaneZbyciaRobota,
    PozycjaDoliczeniaTermo,
    RodzajUlgi,
    WczesniejszeUlgi,
    WpiszHistorie,
    ZgloszenieDoliczeniaTermo,
    ZgloszenieEkspansja,
    ZgloszeniePrototyp,
    ZbycieAsi,
    ZbycieRobota,
    ZgloszenieWzrostu,
)
from eliczydlo.moduly.pit.reguly_ulgi_asi_terminal import DOLICZENIE_ASI
from eliczydlo.moduly.pit.reguly_ulgi_wot_roboty import DOLICZENIE_ROBOTYZACJA
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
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
        okresy=(OkresCech(okno=Okno(od=date(2020, 1, 1), do=None), cechy=_cechy(Opodatkowanie.SKALA)),),
    )
    return replace(k, firma=firma)


def _liniowy_potem_ryczalt(k: Kontekst) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(
            OkresCech(okno=Okno(od=date(2020, 1, 1), do=date(2026, 12, 31)), cechy=_cechy(Opodatkowanie.LINIOWY)),
            OkresCech(okno=Okno(od=date(2027, 1, 1), do=None), cechy=_cechy(Opodatkowanie.RYCZALT)),
        ),
    )
    return replace(k, firma=firma)


def _zapisz(k: Kontekst, r: RozliczenieUlg) -> tuple[KwotaUlgi, ...]:
    # Zapis rozliczenia roku działa w transakcji wołającego, tak jak przy zeznaniu.
    with transakcja(k.conn):
        return usluga_ulgi_rozliczenie.zapisz_rozliczenie_ulg(k, r)


def _pozycja(rodzaj: RodzajUlgi, dochod: str) -> PozycjaUlgi:
    return PozycjaUlgi(rodzaj=rodzaj, dochod_dostepny=Decimal(dochod), dochod_z_dzialalnosci=Decimal(dochod))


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


def _ekspansja(rok: int, koszty: str) -> ZgloszenieEkspansja:
    return ZgloszenieEkspansja(
        rok=rok,
        wspolnik_id=None,
        koszty=Decimal(koszty),
        zwrocone_lub_odliczone=Decimal(0),
        w_dochodzie_zwolnionym=Decimal(0),
        udzial_licznik=None,
        udzial_mianownik=None,
    )


def _wzrost(rok: int) -> ZgloszenieWzrostu:
    # Przychody bez zmian i bez nowych produktów: warunek wzrostu nie jest spełniony.
    return ZgloszenieWzrostu(
        rok=rok,
        wspolnik_id=None,
        wczesniejsze=WczesniejszeUlgi.NIE_BYLO,
        przychody_bazowe=Decimal(100000),
        przychody_rok_pierwszy=Decimal(100000),
        przychody_rok_drugi=Decimal(100000),
        nowe_produkty_rok_pierwszy=False,
        nowe_produkty_rok_drugi=False,
    )


def _doliczenie_termo(
    rok: int, koniec: date, zwrot: str, dzien_zakonczenia: date | None, prace_trwaja: bool
) -> ZgloszenieDoliczeniaTermo:
    return ZgloszenieDoliczeniaTermo(
        rok=rok,
        wspolnik_id=None,
        wczesniejsze=WczesniejszeUlgi.NIE_BYLO,
        pozycje=(
            PozycjaDoliczeniaTermo(
                koniec_roku_pierwszego_wydatku=koniec,
                zwrot_w_roku=Decimal(zwrot),
                prace_trwaja=prace_trwaja,
                dzien_zakonczenia=dzien_zakonczenia,
                doliczono_poza_programem=Decimal(0),
            ),
        ),
    )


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


# O5: bez zgłoszenia i bez reszt ulga nie ma wyniku.
def test_o5_bez_zgloszenia_i_reszt_daje_none(k: Kontekst) -> None:
    k = _jdg(k)
    wynik = usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.PROTOTYP, 2026, None, Decimal(100000), Decimal(100000))
    )
    assert wynik is None


# O6: ujemny dochód do ulgi to odmowa z polem `dochod_dostepny`.
def test_o6_ujemny_dochod_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_rozliczenie.policz_ulge(k, PytanieUlgi(RodzajUlgi.PROTOTYP, 2026, None, Decimal(-1), Decimal(0)))
    assert blad.value.kod == "pit.ulga_dochod_ujemny"
    assert blad.value.pole == "dochod_dostepny"


# O12: historia z odliczeniem 30 000 zł, w 2026 r. pozycja „prace trwają”, dochód 100 000 zł.
# Przedsięwzięcie nie zdążyło w terminie, więc nie ma odliczenia, a doliczenie to całe odliczenie 30 000 zł.
def test_o12_prace_trwaja_daja_doliczenie_30000_i_brak_odliczenia(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_termo(k, 2023, "50000", "30000")
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_termo(2026, date(2023, 12, 31), "0", None, prace_trwaja=True))
    assert usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.TERMOMODERNIZACJA, 2026, None, Decimal(100000), Decimal(100000))
    ) is None
    doliczenia = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2026, None))
    assert len(doliczenia) == 1
    assert doliczenia[0].kwota("doliczenie").wartosc == Decimal(30000)


# O13: jak O12, ale przedsięwzięcie zakończono 1.12.2026 r., więc reszta 20 000 zł wchodzi w odliczenie bez doliczenia.
def test_o13_zakonczenie_w_terminie_daje_odliczenie_20000_i_zero_doliczenia(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_termo(k, 2023, "50000", "30000")
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_termo(2026, date(2023, 12, 31), "0", date(2026, 12, 1), False))
    wynik = usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.TERMOMODERNIZACJA, 2026, None, Decimal(100000), Decimal(100000))
    )
    assert wynik is not None
    assert wynik.kwota("odliczenie").wartosc == Decimal(20000)
    doliczenia = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2026, None))
    assert doliczenia[0].kwota("doliczenie").wartosc == Decimal(0)


# O14: bez pozycji o zakończeniu przedsięwzięcie nie ma odpowiedzi, więc liczenie ulgi odmawia.
def test_o14_brak_pozycji_o_zakonczeniu_odmawia_przy_liczeniu(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_termo(k, 2023, "50000", "30000")
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_rozliczenie.policz_ulge(
            k, PytanieUlgi(RodzajUlgi.TERMOMODERNIZACJA, 2026, None, Decimal(100000), Decimal(100000))
        )
    assert blad.value.kod == "pit.termo_brak_zakonczenia"


# Ta sama odmowa z tabeli planu w roku, w którym mija termin: doliczenia też odmawiają bez pozycji.
def test_policz_doliczenia_w_roku_terminu_bez_pozycji_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_termo(k, 2023, "50000", "30000")
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2026, None))
    assert blad.value.kod == "pit.termo_brak_zakonczenia"


# O17: ekspansja 600 000 zł w 2026 r. (liniowy), od 2027 r. ryczałt, sprzedaż bez wzrostu: doliczenie 600 000 zł, bez odmowy.
# Dochód w tabeli nie podano; przyjęto 600 000 zł, żeby cała kwota weszła w odliczenie w 2026 r.
def test_o17_brak_wzrostu_daje_doliczenie_600000_bez_odmowy(k: Kontekst) -> None:
    k = _liniowy_potem_ryczalt(k)
    usluga_ulgi_firmy.zglos_ulge(k, _ekspansja(2026, "600000"))
    _zapisz(k, RozliczenieUlg(2026, None, (_pozycja(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, "600000"),)))
    usluga_ulgi_firmy.zglos_ulge(k, _wzrost(2027))
    doliczenia = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2027, None))
    assert len(doliczenia) == 1
    assert doliczenia[0].kwota("doliczenie").wartosc == Decimal(600000)
    # Doliczenie wraca w roku kosztów, czyli 2026, a nie w roku wzrostu.
    assert usluga_ulgi_rozliczenie.czesci_doliczen(doliczenia) == (
        CzescDoliczenia(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, 2026, Decimal(600000), False),
    )
    assert usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, 2027, None, Decimal(500000), Decimal(500000))
    ) is None


# O20: prototyp z udziałem 1/1, koszty 100 000 zł, dochód 500 000 zł: 30 % kosztów, czyli 30 000 zł.
def test_o20_prototyp_z_udzialem_1_1_daje_odliczenie_30000(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(k, _prototyp(2026, "100000"))
    wynik = usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.PROTOTYP, 2026, None, Decimal(500000), Decimal(500000))
    )
    assert wynik is not None
    assert wynik.kwota("odliczenie").wartosc == Decimal(30000)


# O23: dochód 33 333,3333 zł obcięty do 33 333,33 zł. Odliczenie 33 333,33 zł, dalej 16 666,67 zł z ekspansji 50 000 zł.
def test_o23_dochod_obciety_do_grosza_i_reszta_ekspansji(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(k, _ekspansja(2026, "50000"))
    wynik = usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, 2026, None, Decimal("33333.3333"), Decimal("33333.3333"))
    )
    assert wynik is not None
    assert wynik.kwota("dochod_dostepny").wartosc == Decimal("33333.33")
    assert wynik.kwota("odliczenie").wartosc == Decimal("33333.33")
    assert wynik.kwota("do_przeniesienia.0").wartosc == Decimal("16666.67")


# O24: dwa zwroty termomodernizacji po 4 000 zł, w 2026 i 2027 r., pierwszy wydatek 2025 r., odliczono 30 000 zł.
# Kwota wpisu nie jest w tabeli; przyjęto 30 000 zł (równa odliczonej), doliczenie od niej nie zależy.
def test_o24_dwa_zwroty_daja_doliczenie_4000_w_kazdym_roku(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_termo(k, 2025, "30000", "30000")
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_termo(2026, date(2025, 12, 31), "4000", None, prace_trwaja=True))
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_termo(2027, date(2025, 12, 31), "4000", None, prace_trwaja=True))
    w_2026 = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2026, None))
    w_2027 = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2027, None))
    assert w_2026[0].kwota("doliczenie").wartosc == Decimal(4000)
    assert w_2027[0].kwota("doliczenie").wartosc == Decimal(4000)
    assert usluga_ulgi_rozliczenie.czesci_doliczen(w_2026) == (
        CzescDoliczenia(RodzajUlgi.TERMOMODERNIZACJA, 2025, Decimal(4000), False),
    )
    assert usluga_ulgi_rozliczenie.czesci_doliczen(w_2027) == (
        CzescDoliczenia(RodzajUlgi.TERMOMODERNIZACJA, 2025, Decimal(4000), False),
    )


# O32: ekspansja 2026 z resztą 200 000 zł, warunek wzrostu niespełniony za 2027 r.: w 2027 i 2028 r. odliczenie None.
# Dochód w 2026 r. nie jest w tabeli; przyjęto 0, więc cała kwota roku zostaje resztą.
def test_o32_niespelniony_wzrost_zdejmuje_reszte_w_2027_i_2028(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(k, _ekspansja(2026, "200000"))
    _zapisz(k, RozliczenieUlg(2026, None, (_pozycja(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, "0"),)))
    # Bez zgłoszenia wzrostu za 2027 r. reszta z 2026 r. nie ma podstawy do odliczenia.
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_rozliczenie.policz_ulge(
            k, PytanieUlgi(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, 2027, None, Decimal(500000), Decimal(500000))
        )
    assert blad.value.kod == "pit.ekspansja_brak_wzrostu"
    usluga_ulgi_firmy.zglos_ulge(k, _wzrost(2027))
    assert usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, 2027, None, Decimal(500000), Decimal(500000))
    ) is None
    assert usluga_ulgi_rozliczenie.policz_ulge(
        k, PytanieUlgi(RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, 2028, None, Decimal(500000), Decimal(500000))
    ) is None


# Cofnięcie rozliczenia zdejmuje kwoty roku i oddaje uwagę o ponownym zapisie zeznania.
def test_cofniecie_rozliczenia_zdejmuje_kwoty_roku_i_podaje_uwage(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(k, _prototyp(2026, "100000"))
    _zapisz(k, RozliczenieUlg(2026, None, (_pozycja(RodzajUlgi.PROTOTYP, "500000"),)))
    assert len(baza.czynne_kwoty_ulgi(k.conn, Ulga.PROTOTYP.value, None, "rok_powstania", 2026)) == 1
    wynik = usluga_ulgi_rozliczenie.cofnij_rozliczenie_ulg(k, CofnijRozliczenieUlg(2026, None, "Korekta kosztów."))
    assert baza.czynne_kwoty_ulgi(k.conn, Ulga.PROTOTYP.value, None, "rok_powstania", 2026) == ()
    assert wynik.uwagi == ("Zeznanie za 2026 zapisz ponownie, żeby wróciły w nim ulgi.",)


# Ta sama ulga dwa razy w rozliczeniu roku to błąd programu, więc sprawdza się przed zapisem.
def test_powtorzony_rodzaj_w_rozliczeniu_to_blad_programu(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(ValueError):
        _zapisz(
            k,
            RozliczenieUlg(
                2026,
                None,
                (_pozycja(RodzajUlgi.PROTOTYP, "80000"), _pozycja(RodzajUlgi.PROTOTYP, "80000")),
            ),
        )


def _doliczenie_termo_t11_i_t19() -> ZgloszenieDoliczeniaTermo:
    # T11: pierwszy wydatek 2023 r., bez dnia zakończenia, więc po terminie.
    # T19: pierwszy wydatek 2024 r., zwrot 8 000 zł.
    return ZgloszenieDoliczeniaTermo(
        rok=2026,
        wspolnik_id=None,
        wczesniejsze=WczesniejszeUlgi.NIE_BYLO,
        pozycje=(
            PozycjaDoliczeniaTermo(
                koniec_roku_pierwszego_wydatku=date(2023, 12, 31),
                zwrot_w_roku=Decimal(0),
                prace_trwaja=True,
                dzien_zakonczenia=None,
                doliczono_poza_programem=Decimal(0),
            ),
            PozycjaDoliczeniaTermo(
                koniec_roku_pierwszego_wydatku=date(2024, 12, 31),
                zwrot_w_roku=Decimal(8000),
                prace_trwaja=True,
                dzien_zakonczenia=None,
                doliczono_poza_programem=Decimal(0),
            ),
        ),
    )


def _t19_do_2025(k: Kontekst, z_t11: bool) -> tuple[KwotaUlgi, ...]:
    # T19: pierwszy wydatek 2024 r., w 2024 r. odliczono 10 000 zł poza programem.
    # W 2025 r. odlicza się resztę 20 000 zł i doliczono 4 000 zł z odliczenia 2024 r.
    # Gdy `z_t11`, dochodzi T11: pierwszy wydatek 2023 r., 30 000 zł w 2025 r.
    _historia_termo(k, 2024, "30000", "10000")
    if z_t11:
        _historia_termo(k, 2023, "30000", "0")
    wynik = _zapisz(k, RozliczenieUlg(2025, None, (_pozycja(RodzajUlgi.TERMOMODERNIZACJA, "100000"),)))
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_termo(2025, date(2024, 12, 31), "4000", None, prace_trwaja=True))
    return wynik


# T19: w 2026 r. zwrot 8 000 zł wraca najpierw z 2024 r. (6 000 zł po doliczeniu 4 000 zł),
# potem z 2025 r. (2 000 zł).
def test_t19_zwrot_dzieli_sie_na_lata_odliczenia(k: Kontekst) -> None:
    k = _jdg(k)
    wynik = _t19_do_2025(k, z_t11=False)
    assert wynik[0].odliczenie == Decimal(20000)
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_termo(2026, date(2024, 12, 31), "8000", None, prace_trwaja=True))
    doliczenia = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2026, None))
    assert len(doliczenia) == 1
    assert doliczenia[0].kwota("doliczenie").wartosc == Decimal(8000)
    assert usluga_ulgi_rozliczenie.czesci_doliczen(doliczenia) == (
        CzescDoliczenia(RodzajUlgi.TERMOMODERNIZACJA, 2024, Decimal(6000), False),
        CzescDoliczenia(RodzajUlgi.TERMOMODERNIZACJA, 2025, Decimal(2000), False),
    )


# O33: `czesci_doliczen` dla T11 (2023, po terminie, odliczone w 2025) i T19 w jednym zgłoszeniu za 2026 r.
def test_o33_czesci_doliczen_dla_t11_i_t19(k: Kontekst) -> None:
    k = _jdg(k)
    wynik = _t19_do_2025(k, z_t11=True)
    assert wynik[0].odliczenie == Decimal(50000)
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_termo_t11_i_t19())
    doliczenia = usluga_ulgi_rozliczenie.policz_doliczenia(k, PytanieDoliczen(2026, None))
    assert usluga_ulgi_rozliczenie.czesci_doliczen(doliczenia) == (
        CzescDoliczenia(RodzajUlgi.TERMOMODERNIZACJA, 2025, Decimal(30000), True),
        CzescDoliczenia(RodzajUlgi.TERMOMODERNIZACJA, 2024, Decimal(6000), False),
        CzescDoliczenia(RodzajUlgi.TERMOMODERNIZACJA, 2025, Decimal(2000), False),
    )


# Doliczenie ASI wraca w roku nabycia 2025 r., a nie w roku zbycia 2026 r. (zbycie przed końcem 24 miesięcy, jak O29).
def test_doliczenie_asi_ma_rok_nabycia(k: Kontekst) -> None:
    dane = DaneZbyciaAsi(
        pozycje=(
            ZbycieAsi(
                dzien_nabycia=date(2025, 3, 10),
                dzien_zbycia=date(2026, 5, 9),
                odliczono_na_zbyte=Decimal(50000),
            ),
        )
    )
    wynik = policz(
        DOLICZENIE_ASI, dane, cechy=_cechy(Opodatkowanie.SKALA), na_dzien=date(2026, 12, 31), przepisy=k.przepisy
    )
    assert wynik.kwota("doliczenie").wartosc == Decimal(50000)
    assert usluga_ulgi_rozliczenie.czesci_doliczen((wynik,)) == (
        CzescDoliczenia(RodzajUlgi.ASI, 2025, Decimal(50000), False),
    )


# Doliczenie robotyzacji wraca w roku odliczenia z pozycji zbycia. Zbycie po końcu amortyzacji nic nie dolicza,
# więc jego rok nie dostaje klucza, a reguła nie zwraca zer.
def test_doliczenie_robotyzacji_ma_rok_odliczenia_i_pomija_zera(k: Kontekst) -> None:
    dane = DaneZbyciaRobota(
        pozycje=(
            ZbycieRobota(
                dzien_zbycia=date(2028, 6, 29),
                koniec_amortyzacji=date(2028, 6, 30),
                rok_odliczenia=2026,
                odliczono_od_skladnika=Decimal(10000),
            ),
            ZbycieRobota(
                dzien_zbycia=date(2028, 7, 1),
                koniec_amortyzacji=date(2028, 6, 30),
                rok_odliczenia=2027,
                odliczono_od_skladnika=Decimal(5000),
            ),
        )
    )
    wynik = policz(
        DOLICZENIE_ROBOTYZACJA, dane, cechy=_cechy(Opodatkowanie.SKALA), na_dzien=date(2028, 12, 31),
        przepisy=k.przepisy,
    )
    assert wynik.kwota("doliczenie").wartosc == Decimal(10000)
    assert usluga_ulgi_rozliczenie.czesci_doliczen((wynik,)) == (
        CzescDoliczenia(RodzajUlgi.ROBOTYZACJA, 2026, Decimal(10000), False),
    )
