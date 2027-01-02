"""Ulga na ASI i terminal płatniczy: przykłady A1 do A17 i M1 do M18 z planu, odmowy usługi i zapis zgłoszeń.

Oczekiwane wartości są przepisane z tabel przykładów, a nie liczone funkcją testowaną.
Kwoty z reguły: `odliczenie`, `do_zapisu.0`, `doliczenie`, `reszta_roku.0`.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import baza, usluga_ulgi_firmy, usluga_ulgi_historia
from eliczydlo.moduly.pit.dane_ulgi import Ulga
from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    CelAsi,
    DaneAsi,
    DaneTerminal,
    DaneZbyciaAsi,
    NabycieAsi,
    RozliczenieVat,
    TytulTerminala,
    WczesniejszeUlgi,
    WpiszHistorie,
    ZbycieAsi,
    ZgloszenieAsi,
    ZgloszenieTerminal,
    ZgloszenieZbyciaAsi,
)
from eliczydlo.moduly.pit.reguly_ulgi_asi_terminal import DOLICZENIE_ASI, ULGA_ASI, ULGA_TERMINAL
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Rachunki liczone na koniec 2026 roku, kiedy obowiązuje stan z DU/2026/592.
DZIEN = date(2026, 12, 31)
DZIEN_DOLICZENIA = date(2028, 12, 31)

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY
)
UWAGA_RYCZALT = "Ustawa nie mówi, w którym zeznaniu ryczałtowiec wykazuje tę kwotę. Zapytaj doradcę."
NABYCIE_A = date(2026, 3, 10)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _nabycie(
    cel: CelAsi,
    wydatki: str,
    udzial: str | None = None,
    prog: date | None = None,
    warunki: tuple[bool, bool, bool] = (True, True, True),
    dzien: date = NABYCIE_A,
) -> NabycieAsi:
    return NabycieAsi(
        cel=cel,
        dzien_nabycia=dzien,
        wydatki=Decimal(wydatki),
        udzial_asi=None if udzial is None else Decimal(udzial),
        dzien_osiagniecia_progu=prog,
        srodki_europejskie=warunki[0],
        umowa_inwestycyjna=warunki[1],
        bez_powiazan_2_lata=warunki[2],
    )


def _dane_asi(*pozycje: NabycieAsi, dochod: str = "1000000") -> DaneAsi:
    return DaneAsi(pozycje=pozycje, dochod_dostepny=Decimal(dochod))


def _licz_asi(przepisy: Przepisy, dane: DaneAsi, cechy: Cechy = JDG_SKALA) -> Obliczenie:
    return policz(ULGA_ASI, dane, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)


def _zbycie(dzien_zbycia: date, odliczono: str = "50000", dzien_nabycia: date = NABYCIE_A) -> ZbycieAsi:
    return ZbycieAsi(dzien_nabycia=dzien_nabycia, dzien_zbycia=dzien_zbycia, odliczono_na_zbyte=Decimal(odliczono))


def _licz_zbycie(przepisy: Przepisy, *pozycje: ZbycieAsi, cechy: Cechy = JDG_SKALA) -> Obliczenie:
    return policz(
        DOLICZENIE_ASI, DaneZbyciaAsi(pozycje=pozycje), cechy=cechy, na_dzien=DZIEN_DOLICZENIA, przepisy=przepisy
    )


# A1 do A11, A15, A17: połowa wydatków, limit 250 000 zł, próg 5 % albo 90 dni i warunki z ust. 2.
PRZYKLADY_ASI = [
    pytest.param(_dane_asi(_nabycie(CelAsi.SPOLKA_ASI, "300000")), "150000", "150000", id="A1"),
    pytest.param(_dane_asi(_nabycie(CelAsi.SPOLKA_ASI, "600000")), "250000", "250000", id="A2"),
    pytest.param(_dane_asi(_nabycie(CelAsi.SPOLKA_KAPITALOWA, "100000", "0.05")), "50000", "50000", id="A3"),
    pytest.param(_dane_asi(_nabycie(CelAsi.SPOLKA_KAPITALOWA, "100000", "0.04")), "0", "0", id="A4"),
    pytest.param(_dane_asi(_nabycie(CelAsi.SPOLKA_KAPITALOWA, "100000", "0.06")), "50000", "50000", id="A5"),
    pytest.param(
        _dane_asi(_nabycie(CelAsi.SPOLKA_KAPITALOWA, "100000", "0.04", date(2026, 6, 8))), "50000", "50000", id="A6"
    ),
    pytest.param(
        _dane_asi(_nabycie(CelAsi.SPOLKA_KAPITALOWA, "100000", "0.04", date(2026, 6, 7))), "50000", "50000", id="A7"
    ),
    pytest.param(
        _dane_asi(_nabycie(CelAsi.SPOLKA_KAPITALOWA, "100000", "0.04", date(2026, 6, 9))), "0", "0", id="A8"
    ),
    pytest.param(
        _dane_asi(_nabycie(CelAsi.SPOLKA_ASI, "300000", warunki=(False, True, True))), "0", "0", id="A9-bez-srodkow"
    ),
    pytest.param(
        _dane_asi(_nabycie(CelAsi.SPOLKA_ASI, "300000", warunki=(True, False, True))), "0", "0", id="A10-bez-umowy"
    ),
    pytest.param(
        _dane_asi(_nabycie(CelAsi.SPOLKA_ASI, "300000", warunki=(True, True, False))), "0", "0", id="A11-powiazanie"
    ),
    pytest.param(_dane_asi(_nabycie(CelAsi.SPOLKA_ASI, "100.01")), "50.01", "50.01", id="A15-zaokraglenie"),
    pytest.param(_dane_asi(_nabycie(CelAsi.SPOLKA_ASI, "300000"), dochod="40000"), "40000", "40000", id="A17"),
]


@pytest.mark.parametrize(("dane", "odliczenie", "zapis"), PRZYKLADY_ASI)
def test_przyklady_ulgi_asi(przepisy: Przepisy, dane: DaneAsi, odliczenie: str, zapis: str) -> None:
    wynik = _licz_asi(przepisy, dane)
    assert wynik.kwota("odliczenie").wartosc == Decimal(odliczenie)
    assert wynik.kwota("do_zapisu.0").wartosc == Decimal(zapis)


# A12 do A14: 24 miesiące od 10.03.2026 kończą się 10.03.2028; zbycie w tym dniu jeszcze nie spełnia warunku.
@pytest.mark.parametrize(
    ("zbycie", "doliczenie"),
    [
        pytest.param(date(2028, 3, 9), "50000", id="A12"),
        pytest.param(date(2028, 3, 10), "50000", id="A13"),
        pytest.param(date(2028, 3, 11), "0", id="A14"),
    ],
)
def test_przyklady_doliczenia_asi(przepisy: Przepisy, zbycie: date, doliczenie: str) -> None:
    wynik = _licz_zbycie(przepisy, _zbycie(zbycie))
    assert wynik.kwota("doliczenie").wartosc == Decimal(doliczenie)


# A16: na ryczałcie doliczenie liczy się tak samo i dostaje uwagę o zeznaniu.
def test_a16_ryczalt_dolicza_i_dodaje_uwage(przepisy: Przepisy) -> None:
    wynik = _licz_zbycie(przepisy, _zbycie(date(2028, 3, 9)), cechy=JDG_RYCZALT)
    assert wynik.kwota("doliczenie").wartosc == Decimal("50000")
    assert wynik.ustalenie("uwaga_ryczalt").wartosc == UWAGA_RYCZALT


def test_doliczenie_bez_ryczaltu_nie_ma_uwagi(przepisy: Przepisy) -> None:
    wynik = _licz_zbycie(przepisy, _zbycie(date(2028, 3, 9)))
    assert not any(ustalenie.klucz == "uwaga_ryczalt" for ustalenie in wynik.ustalenia)


# O29: nabycie w 2025 r., zbycie w 2026 r. przed końcem 24 miesięcy, odliczono 50 000 zł.
def test_o29_zbycie_przed_24_miesiacami_dolicza(przepisy: Przepisy) -> None:
    wynik = _licz_zbycie(przepisy, _zbycie(date(2026, 5, 9), dzien_nabycia=date(2025, 3, 10)))
    assert wynik.kwota("doliczenie").wartosc == Decimal("50000")


def test_ulga_asi_na_ryczalcie_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_asi(przepisy, _dane_asi(_nabycie(CelAsi.SPOLKA_ASI, "300000")), cechy=JDG_RYCZALT)
    assert blad.value.kod == "pit.ulga_nie_na_ryczalcie"


def _terminal(
    *,
    tytul: TytulTerminala = TytulTerminala.ROZPOCZECIE,
    wydatki: str = "3000",
    dzien_poczatku: date | None = date(2026, 5, 10),
    zwolniony_z_kasy: bool = True,
    terminal_w_12_miesiacach: bool = False,
    maly_podatnik: bool = False,
    rozliczenie_vat: RozliczenieVat | None = None,
    okresy_zwrotu: int | None = None,
    dochod: str = "1000000",
    udzial_licznik: int = 1,
    udzial_mianownik: int = 1,
) -> DaneTerminal:
    return DaneTerminal(
        tytul=tytul,
        wydatki=Decimal(wydatki),
        dzien_poczatku=dzien_poczatku,
        zwolniony_z_kasy=zwolniony_z_kasy,
        terminal_w_12_miesiacach=terminal_w_12_miesiacach,
        maly_podatnik=maly_podatnik,
        rozliczenie_vat=rozliczenie_vat,
        okresy_zwrotu=okresy_zwrotu,
        udzial_licznik=udzial_licznik,
        udzial_mianownik=udzial_mianownik,
        dochod_dostepny=Decimal(dochod),
        dochod_z_dzialalnosci=Decimal(dochod),
        reszty=(),
    )


def _zwrot(
    *,
    wydatki: str = "900",
    okresy: int = 7,
    rozliczenie: RozliczenieVat = RozliczenieVat.MIESIECZNE,
    maly_podatnik: bool = True,
) -> DaneTerminal:
    return _terminal(
        tytul=TytulTerminala.ZWROT_VAT,
        wydatki=wydatki,
        dzien_poczatku=None,
        maly_podatnik=maly_podatnik,
        rozliczenie_vat=rozliczenie,
        okresy_zwrotu=okresy,
    )


# M1 do M15: tytuły programu, zwrot VAT, progi okresów i reszta z art. 26hd. Zapis to `do_zapisu.0`.
PRZYKLADY_TERMINAL = [
    pytest.param(_terminal(), "2500", "2500", id="M1"),
    pytest.param(_terminal(zwolniony_z_kasy=False), "1000", "1000", id="M2"),
    pytest.param(
        _terminal(dzien_poczatku=date(2025, 5, 10), wydatki="800", zwolniony_z_kasy=False), "800", "800", id="M3"
    ),
    pytest.param(_terminal(dzien_poczatku=date(2024, 5, 10), wydatki="800"), "0", "0", id="M4"),
    pytest.param(_terminal(terminal_w_12_miesiacach=True), "0", "0", id="M5"),
    pytest.param(
        _terminal(
            tytul=TytulTerminala.PO_PROGRAMIE,
            dzien_poczatku=date(2026, 6, 30),
            wydatki="700",
            zwolniony_z_kasy=False,
        ),
        "700",
        "700",
        id="M6",
    ),
    pytest.param(_zwrot(), "1800", "1800", id="M7"),
    pytest.param(_zwrot(wydatki="1200"), "2000", "2000", id="M8"),
    pytest.param(_zwrot(okresy=6), "0", "0", id="M9"),
    pytest.param(_zwrot(okresy=8), "1800", "1800", id="M10"),
    pytest.param(_zwrot(rozliczenie=RozliczenieVat.KWARTALNE, okresy=1), "0", "0", id="M11"),
    pytest.param(_zwrot(rozliczenie=RozliczenieVat.KWARTALNE, okresy=2), "1800", "1800", id="M12"),
    pytest.param(_zwrot(rozliczenie=RozliczenieVat.KWARTALNE, okresy=3), "1800", "1800", id="M13"),
    pytest.param(_zwrot(maly_podatnik=False), "0", "0", id="M14"),
    pytest.param(_terminal(dochod="1500"), "1500", "2500", id="M15"),
]


@pytest.mark.parametrize(("dane", "odliczenie", "zapis"), PRZYKLADY_TERMINAL)
def test_przyklady_terminal(przepisy: Przepisy, dane: DaneTerminal, odliczenie: str, zapis: str) -> None:
    wynik = policz(ULGA_TERMINAL, dane, cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert wynik.kwota("odliczenie").wartosc == Decimal(odliczenie)
    assert wynik.kwota("do_zapisu.0").wartosc == Decimal(zapis)


# M15: z kwoty roku 2500 zł odlicza się 1500 zł, a 1000 zł przechodzi na kolejne lata.
def test_m15_reszta_przechodzi_na_kolejne_lata(przepisy: Przepisy) -> None:
    wynik = policz(ULGA_TERMINAL, _terminal(dochod="1500"), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert wynik.kwota("reszta_roku.0").wartosc == Decimal("1000")


# M16: na ryczałcie limit to przychód, a podstawą jest art. 11 ust. 3a ustawy o ryczałcie.
def test_m16_ryczalt_limit_z_przychodu(przepisy: Przepisy) -> None:
    dane = _terminal(dochod="50000")
    wynik = policz(ULGA_TERMINAL, dane, cechy=JDG_RYCZALT, na_dzien=DZIEN, przepisy=przepisy)
    assert wynik.kwota("odliczenie").wartosc == Decimal("2500")
    assert "art. 11 ust. 3a" in {podstawa.jednostka for podstawa in wynik.kwota("limit").przepisy}


# M17 i M18: udział wspólnika mnoży wydatki przed zaokrągleniem do groszy.
@pytest.mark.parametrize(
    ("licznik", "mianownik", "odliczenie"),
    [pytest.param(1, 2, "50.01", id="M17"), pytest.param(2, 5, "40.00", id="M18")],
)
def test_m17_m18_udzial_i_zaokraglenie(przepisy: Przepisy, licznik: int, mianownik: int, odliczenie: str) -> None:
    dane = _terminal(wydatki="100.01", zwolniony_z_kasy=False, udzial_licznik=licznik, udzial_mianownik=mianownik)
    wynik = policz(ULGA_TERMINAL, dane, cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert wynik.kwota("odliczenie").wartosc == Decimal(odliczenie)


# ---- Usługa: odmowy i zapis zgłoszeń. Zgłoszenie przechodzi przez tę samą tabelę wyboru i kontrolę pól.


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zgloszenia_asi_terminal.sqlite")
    # Osoby testowe nie mają wierszy w tabeli osoba, więc klucz obcy tylko zapisuje numer.
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234567890', '2020-01-01', '')")
    conn.commit()
    katalog = tmp_path / "pliki"
    katalog.mkdir()
    yield replace(kontekst_testowy(conn), katalog_plikow=katalog)
    conn.close()


def _jdg(k: Kontekst) -> Kontekst:
    cechy = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _zgloszenie_terminal(
    *,
    tytul: TytulTerminala = TytulTerminala.ROZPOCZECIE,
    dzien_poczatku: date | None = date(2026, 5, 10),
    maly_podatnik: bool = False,
    rozliczenie_vat: RozliczenieVat | None = None,
    okresy_zwrotu: int | None = None,
) -> ZgloszenieTerminal:
    return ZgloszenieTerminal(
        rok=2026,
        wspolnik_id=None,
        tytul=tytul,
        wydatki=Decimal("3000"),
        dzien_poczatku=dzien_poczatku,
        zwolniony_z_kasy=True,
        terminal_w_12_miesiacach=False,
        maly_podatnik=maly_podatnik,
        rozliczenie_vat=rozliczenie_vat,
        okresy_zwrotu=okresy_zwrotu,
        udzial_licznik=None,
        udzial_mianownik=None,
    )


def _nabycie_zgloszenia(cel: CelAsi, udzial: str | None) -> ZgloszenieAsi:
    return ZgloszenieAsi(
        rok=2026,
        wspolnik_id=None,
        pozycje=(_nabycie(cel, "100000", udzial),),
    )


def _historia_asi(k: Kontekst, kwota: str, odliczono: str) -> None:
    # Wpis sprzed programu z roku 2025; odliczenie trafia na rok powstania.
    usluga_ulgi_historia.wpisz_historie(
        k,
        WpiszHistorie(
            ulga=Ulga.ASI,
            rok_powstania=2025,
            rok_pierwszego_wydatku=None,
            wspolnik_id=None,
            kwota=Decimal(kwota),
            odliczono=Decimal(odliczono),
        ),
    )


def _zbycie_2026(odliczono: str) -> ZgloszenieZbyciaAsi:
    return ZgloszenieZbyciaAsi(
        rok=2026,
        wspolnik_id=None,
        wczesniejsze=WczesniejszeUlgi.WPISANE,
        pozycje=(_zbycie(date(2026, 5, 9), odliczono, dzien_nabycia=date(2025, 3, 10)),),
    )


def test_zgloszenie_terminal_zapisuje_sie(k: Kontekst) -> None:
    k = _jdg(k)
    wynik = usluga_ulgi_firmy.zglos_ulge(k, _zgloszenie_terminal())
    assert wynik.zdanie == "Zgłoszenie zapisano."
    assert baza.zgloszenie_czynne(k.conn, wynik.id)


def test_terminal_bez_dnia_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _zgloszenie_terminal(dzien_poczatku=None))
    assert blad.value.kod == "pit.terminal_brak_dnia"
    assert blad.value.pole == "dzien_poczatku"


def test_zwrot_vat_bez_okresow_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    zgloszenie = _zgloszenie_terminal(
        tytul=TytulTerminala.ZWROT_VAT,
        dzien_poczatku=None,
        maly_podatnik=True,
        rozliczenie_vat=RozliczenieVat.MIESIECZNE,
        okresy_zwrotu=None,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, zgloszenie)
    assert blad.value.kod == "pit.terminal_brak_okresow"
    assert blad.value.pole == "okresy_zwrotu"


def test_zwrot_vat_bez_rozliczenia_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    zgloszenie = _zgloszenie_terminal(
        tytul=TytulTerminala.ZWROT_VAT,
        dzien_poczatku=None,
        maly_podatnik=True,
        rozliczenie_vat=None,
        okresy_zwrotu=7,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, zgloszenie)
    assert blad.value.kod == "pit.terminal_brak_rozliczenia"


def test_asi_spolka_kapitalowa_bez_udzialu_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _nabycie_zgloszenia(CelAsi.SPOLKA_KAPITALOWA, None))
    assert blad.value.kod == "pit.asi_brak_udzialu"
    assert blad.value.pole == "pozycje.0.udzial_asi"


def test_asi_zapisuje_sie_z_udzialem(k: Kontekst) -> None:
    k = _jdg(k)
    wynik = usluga_ulgi_firmy.zglos_ulge(k, _nabycie_zgloszenia(CelAsi.SPOLKA_KAPITALOWA, "0.05"))
    assert wynik.zdanie == "Zgłoszenie zapisano."


def test_doliczenie_asi_wpisane_bez_historii_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _zbycie_2026("50000"))
    assert blad.value.kod == "pit.ulga_brak_historii"


# O29: historia ASI z 2025 r. (kwota 50 000 zł, odliczono 50 000 zł) pozwala zgłosić zbycie z tą samą kwotą.
def test_o29_zbycie_zgodne_z_historia_przechodzi(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_asi(k, "50000", "50000")
    wynik = usluga_ulgi_firmy.zglos_ulge(k, _zbycie_2026("50000"))
    assert wynik.zdanie == "Zgłoszenie zapisano."


# O30: kwota zbycia 50 000,01 zł przekracza odliczenie 50 000 zł z roku nabycia, więc usługa odmawia.
def test_o30_zbycie_za_duze_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    _historia_asi(k, "50000", "50000")
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _zbycie_2026("50000.01"))
    assert blad.value.kod == "pit.asi_za_duzo"
    assert blad.value.pole == "pozycje"


def test_asi_za_duzo_liczy_zbycia_z_czynnych_zgloszen(k: Kontekst) -> None:
    # Drugie zbycie z tego samego roku nabycia dosumowuje się do pierwszego, więc przekracza odliczenie.
    k = _jdg(k)
    _historia_asi(k, "50000", "50000")
    usluga_ulgi_firmy.zglos_ulge(k, _zbycie_2026("30000"))
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _zbycie_2026("20000.01"))
    assert blad.value.kod == "pit.asi_za_duzo"
