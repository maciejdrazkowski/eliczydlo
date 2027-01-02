"""Interpretacja indywidualna: opłata, termin wydania z milczeniem organu i okres ochrony. Oczekiwane wartości są z przykładów 6-01 do 6-16 w N11-2-6, nie z kodu."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja import baza_interpretacja as baza
from eliczydlo.moduly.ordynacja import usluga_interpretacja as usluga
from eliczydlo.moduly.ordynacja.dane_interpretacja import (
    DaneMilczacej,
    DaneOchrony,
    DaneOplaty,
    DodajInterpretacje,
    Rozliczenie,
    UzupelnijInterpretacje,
    WycofajInterpretacje,
    ZamkniecieWniosku,
    ZamknijInterpretacje,
)
from eliczydlo.moduly.ordynacja.operacje_interpretacja import OPERACJE_INTERPRETACJI
from eliczydlo.moduly.ordynacja.reguly_interpretacja import MILCZACA, OCHRONA, OPLATA
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, firma_testowa
from tests.atrapy.porty import atrapy_portow

PRZEPISY = wczytaj()
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)


def _d(dzien: str) -> date:
    """Data z przykładów w postaci `dd.mm.rrrr`."""
    dd, mm, rrrr = dzien.split(".")
    return date(int(rrrr), int(mm), int(dd))


def _oplata(zlozono: str, stany: int) -> Obliczenie:
    return policz(
        OPLATA, DaneOplaty(zlozono=_d(zlozono), stany_faktyczne=stany),
        cechy=JDG, na_dzien=_d(zlozono), przepisy=PRZEPISY,
    )


def _milczaca(otrzymano: str, dni: int, wydano: str | None) -> Obliczenie:
    dane = DaneMilczacej(otrzymano=_d(otrzymano), dni_wylaczone=dni, wydano=None if wydano is None else _d(wydano))
    return policz(MILCZACA, dane, cechy=JDG, na_dzien=_d(otrzymano), przepisy=PRZEPISY)


def _ochrona(doreczono: str, rozliczenie: Rozliczenie, koniec_roku: str | None = None) -> date:
    dzien = _d(doreczono)
    dane = DaneOchrony(
        doreczono_zmiane=dzien,
        rozliczenie=rozliczenie,
        koniec_roku_podatkowego=_d(koniec_roku) if koniec_roku else date(dzien.year, 12, 31),
    )
    wynik = policz(OCHRONA, dane, cechy=JDG, na_dzien=dzien, przepisy=PRZEPISY)
    wartosc = wynik.ustalenie("chroni_do").wartosc
    assert isinstance(wartosc, date)
    return wartosc


def _milczaca_od(o: Obliczenie) -> date | None:
    if o.ustalenie("milczaca").wartosc is not True:
        return None
    wartosc = o.ustalenie("milczaca_od").wartosc
    assert isinstance(wartosc, date)
    return wartosc


def _wydac_do(o: Obliczenie) -> date:
    wartosc = o.ustalenie("wydac_do").wartosc
    assert isinstance(wartosc, date)
    return wartosc


def _kod(wywolanie: Callable[[], object]) -> str:
    with pytest.raises(Odmowa) as blad:
        wywolanie()
    return blad.value.kod


def _kontekst(sciezka: Path, dzis: datetime) -> Kontekst:
    return Kontekst(
        conn=baza_testowa(sciezka),
        zegar=Zegar(dzis),
        przepisy=PRZEPISY,
        firma=firma_testowa(),
        wykonawca=Wykonawca(osoba="Osoba testowa", wejscie=Wejscie.CLI),
        porty=atrapy_portow(),
        config=Path("firma-testowa.toml"),
        katalog_plikow=Path("pliki-firmy-testowej"),
        zrodla_zobowiazan=(),
        zrodla_terminow=(),
        zrodla_spraw=(),
        id_polecenia=ID_POLECENIA_TESTOWY,
        potwierdzony_podglad=None,
    )


# 6-01, 6-02, 6-13: opłata za wniosek.
def test_oplata_dwa_stany_to_80_zl_do_17_09_2026() -> None:
    o = _oplata("10.09.2026", 2)
    assert o.kwota("oplata_razem").wartosc == Decimal("80")
    termin = o.termin("ordynacja.interpretacja_oplata_termin")
    assert termin is not None
    assert termin.dzien == date(2026, 9, 17)


def test_oplata_jeden_stan_to_40_zl() -> None:
    assert _oplata("10.09.2026", 1).kwota("oplata_razem").wartosc == Decimal("40")


def test_oplata_zero_stanow_to_odmowa_brak_stanow() -> None:
    assert _kod(lambda: _oplata("10.09.2026", 0)) == "ordynacja.brak_stanow"


def test_oplata_wniosek_z_20_04_2026_przed_reguła() -> None:
    assert _kod(lambda: _oplata("20.04.2026", 1)) == "przepisy.brak_reguly"


def test_oplata_wniosek_z_21_04_2026_do_28_04_2026() -> None:
    o = _oplata("21.04.2026", 1)
    assert o.kwota("oplata_razem").wartosc == Decimal("40")
    termin = o.termin("ordynacja.interpretacja_oplata_termin")
    assert termin is not None
    assert termin.dzien == date(2026, 4, 28)


# 6-03: termin wydania i przekroczenie o jeden dzień.
@pytest.mark.parametrize(
    ("wydano", "milczaca", "od"),
    [
        ("9.12.2026", False, None),
        ("10.12.2026", False, None),
        ("11.12.2026", True, date(2026, 12, 11)),
    ],
)
def test_termin_wydania_10_12_przekroczenie_o_jeden_dzien(
    wydano: str, milczaca: bool, od: date | None
) -> None:
    o = _milczaca("10.09.2026", 0, wydano)
    assert _wydac_do(o) == date(2026, 12, 10)
    assert (_milczaca_od(o) is not None) is milczaca
    assert _milczaca_od(o) == od


# 6-04: dni wyłączone przesuwają termin, bez wydania milczenie od 31.12.2026.
def test_termin_z_20_dniami_wylaczonymi_to_30_12_2026() -> None:
    o = _milczaca("10.09.2026", 20, None)
    assert _wydac_do(o) == date(2026, 12, 30)
    assert _milczaca_od(o) == date(2026, 12, 31)


# 6-05: koniec w sobotę i dzień wolny przesuwają termin na następny dzień roboczy.
def test_termin_w_sobote_2_01_2027_przesuwa_sie_na_4_01() -> None:
    o = _milczaca("2.10.2026", 0, None)
    assert _wydac_do(o) == date(2027, 1, 4)
    assert _milczaca_od(o) == date(2027, 1, 5)


# 6-11: zakres dni wyłączonych jest sprawdzany w usłudze, reguła przyjmuje 366.
def test_dni_wylaczone_366_przyjete() -> None:
    # 10.12.2026 plus 366 dni to sobota 11.12.2027, więc termin przechodzi na poniedziałek 13.12.2027.
    assert _wydac_do(_milczaca("10.09.2026", 366, None)) == date(2027, 12, 13)


# 6-06 do 6-10, 6-12, 6-16: okres ochrony po zmianie interpretacji.
def test_ochrona_miesieczne_15_03_2027_do_30_04_2027() -> None:
    assert _ochrona("15.03.2027", Rozliczenie.MIESIECZNE) == date(2027, 4, 30)


def test_ochrona_kwartalne_15_03_2027_do_30_06_2027() -> None:
    assert _ochrona("15.03.2027", Rozliczenie.KWARTALNE) == date(2027, 6, 30)


def test_ochrona_roczne_koniec_roku_z_danych() -> None:
    assert _ochrona("15.03.2027", Rozliczenie.ROCZNE, "31.12.2027") == date(2027, 12, 31)
    assert _ochrona("15.03.2027", Rozliczenie.ROCZNE, "30.06.2027") == date(2027, 6, 30)


def test_ochrona_miesieczne_31_03_i_1_04_2027() -> None:
    assert _ochrona("31.03.2027", Rozliczenie.MIESIECZNE) == date(2027, 4, 30)
    assert _ochrona("1.04.2027", Rozliczenie.MIESIECZNE) == date(2027, 5, 31)


def test_ochrona_kwartalne_31_03_i_1_04_2027() -> None:
    assert _ochrona("31.03.2027", Rozliczenie.KWARTALNE) == date(2027, 6, 30)
    assert _ochrona("1.04.2027", Rozliczenie.KWARTALNE) == date(2027, 9, 30)


def test_ochrona_miesieczne_1_01_2025_do_28_02_2025() -> None:
    assert _ochrona("1.01.2025", Rozliczenie.MIESIECZNE) == date(2025, 2, 28)


def test_ochrona_najstarsza_7_11_2023_do_31_12_2023() -> None:
    assert _ochrona("7.11.2023", Rozliczenie.MIESIECZNE) == date(2023, 12, 31)


def test_operacje_interpretacji_maja_kontrakt_nazw() -> None:
    klucze = {operacja.klucz for operacja in OPERACJE_INTERPRETACJI}
    assert klucze == {
        "ordynacja.interpretacje",
        "ordynacja.interpretacja_dodaj",
        "ordynacja.interpretacja_uzupelnij",
        "ordynacja.interpretacja_zamknij",
        "ordynacja.interpretacja_wycofaj",
    }


# 6-14, 6-15, 6-11 w usłudze: stan wniosku zależy od dnia, a zapisy sprawdzają daty i zakres.
def test_usluga_czekamy_do_dnia_wydania_potem_milczenie(tmp_path: Path) -> None:
    dodany = usluga.dodaj_interpretacje(
        _kontekst(tmp_path / "a.sqlite", datetime(2026, 12, 30, 12, tzinfo=UTC)),
        DodajInterpretacje(
            znak="IPPB1.2026", zakres="Wynagrodzenie", zlozono=date(2026, 9, 10),
            otrzymano=date(2026, 9, 10), stany_faktyczne=1, dni_wylaczone=20,
        ),
    )
    assert dodany.wydac_do == date(2026, 12, 30)
    assert dodany.opis == "Czekamy na interpretację."
    assert dodany.milczaca_od == date(2026, 12, 31)

    k = _kontekst(tmp_path / "b.sqlite", datetime(2026, 12, 31, 12, tzinfo=UTC))
    dodany = usluga.dodaj_interpretacje(
        k,
        DodajInterpretacje(
            znak="IPPB2.2026", zakres="Wynagrodzenie", zlozono=date(2026, 9, 10),
            otrzymano=date(2026, 9, 10), stany_faktyczne=1, dni_wylaczone=20,
        ),
    )
    assert dodany.opis == "Interpretacja milcząca od 31.12.2026."


def test_usluga_dni_wylaczone_367_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "c.sqlite", datetime(2026, 12, 30, 12, tzinfo=UTC))
    dane = DodajInterpretacje(
        znak="IPPB3.2026", zakres="Wynagrodzenie", zlozono=date(2026, 9, 10),
        otrzymano=None, stany_faktyczne=1, dni_wylaczone=367,
    )
    assert _kod(lambda: usluga.dodaj_interpretacje(k, dane)) == "ordynacja.dni_wylaczone_zakres"


def test_usluga_doreczenie_przed_zlozeniem_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "d.sqlite", datetime(2026, 12, 30, 12, tzinfo=UTC))
    dodany = usluga.dodaj_interpretacje(
        k,
        DodajInterpretacje(
            znak="IPPB4.2026", zakres="Wynagrodzenie", zlozono=date(2026, 9, 10),
            otrzymano=None, stany_faktyczne=1, dni_wylaczone=0,
        ),
    )
    uzupelnij = UzupelnijInterpretacje(
        id=dodany.id, dni_wylaczone=0, otrzymano=None, wydano=None,
        doreczono=date(2026, 9, 9), zmieniono=None, rozliczenie=None,
    )
    assert _kod(lambda: usluga.uzupelnij_interpretacje(k, uzupelnij)) == "ordynacja.interpretacja_daty"


def test_usluga_wniosek_przed_nowelizacja_zostaje_na_liscie(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "e.sqlite", datetime(2026, 12, 30, 12, tzinfo=UTC))
    dodany = usluga.dodaj_interpretacje(
        k,
        DodajInterpretacje(
            znak="IPPB5.2026", zakres="Stary wniosek", zlozono=date(2026, 4, 20),
            otrzymano=None, stany_faktyczne=1, dni_wylaczone=0,
        ),
    )
    assert dodany.oplata is None
    assert dodany.wydac_do is None
    assert dodany.opis
    lista = usluga.interpretacje(k)
    assert [w.id for w in lista] == [dodany.id]


def test_usluga_przesuniecie_ochrony_po_zmianie_przepisu(tmp_path: Path) -> None:
    # Zmiana doręczona 15.03.2027 przy rozliczeniu miesięcznym chroni do 30.04.2027, a 1.05.2027 ochrony już nie ma.
    k = _kontekst(tmp_path / "f.sqlite", datetime(2027, 5, 1, 12, tzinfo=UTC))
    dodany = usluga.dodaj_interpretacje(
        k,
        DodajInterpretacje(
            znak="IPPB6.2027", zakres="Zmiana", zlozono=date(2027, 1, 10),
            otrzymano=None, stany_faktyczne=1, dni_wylaczone=0,
        ),
    )
    uzupelnij = UzupelnijInterpretacje(
        id=dodany.id, dni_wylaczone=0, otrzymano=None, wydano=date(2027, 2, 1),
        doreczono=None, zmieniono=date(2027, 3, 15), rozliczenie=Rozliczenie.MIESIECZNE,
    )
    stan = usluga.uzupelnij_interpretacje(k, uzupelnij)
    assert stan.chroni_do == date(2027, 4, 30)
    assert stan.chroni_do is not None
    assert stan.chroni_do < k.zegar.dzis()


def test_usluga_zamkniecie_wycofanie_i_powod(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "g.sqlite", datetime(2026, 12, 30, 12, tzinfo=UTC))
    dodany = usluga.dodaj_interpretacje(
        k,
        DodajInterpretacje(
            znak="IPPB7.2026", zakres="Zamknięcie", zlozono=date(2026, 9, 10),
            otrzymano=None, stany_faktyczne=1, dni_wylaczone=0,
        ),
    )
    zamkniety = usluga.zamknij_interpretacje(
        k, ZamknijInterpretacje(id=dodany.id, zamkniecie=ZamkniecieWniosku.PRZYJETA_MILCZACA, dzien=date(2026, 12, 31)),
    )
    assert zamkniety.opis.startswith("Stanowisko przyjęto z mocy prawa")
    assert _kod(lambda: usluga.wycofaj_interpretacje(k, WycofajInterpretacje(id=dodany.id, powod=" "))) == "ordynacja.brak_powodu"
    usluga.wycofaj_interpretacje(k, WycofajInterpretacje(id=dodany.id, powod="Pomyłka"))
    assert usluga.interpretacje(k) == ()
    assert _kod(lambda: usluga.wycofaj_interpretacje(k, WycofajInterpretacje(id=dodany.id, powod="Pomyłka"))) == (
        "ordynacja.interpretacja_nieznana"
    )


def _dodaj_wniosek(k: Kontekst, znak: str) -> int:
    dodany = usluga.dodaj_interpretacje(
        k,
        DodajInterpretacje(
            znak=znak, zakres="Wynagrodzenie", zlozono=date(2026, 9, 10),
            otrzymano=None, stany_faktyczne=1, dni_wylaczone=0,
        ),
    )
    return dodany.id


# Wniosek z 10.09.2026 ma termin 10.12.2026 (dni wyłączone 0). Przykład z recenzji: drugie uzupełnienie bez dat
# nie kasuje wydania ani doręczenia z pierwszego.
def test_uzupelnij_puste_pole_nie_kasuje_zapisanych_dat(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "h.sqlite", datetime(2026, 12, 2, 12, tzinfo=UTC))
    id_ = _dodaj_wniosek(k, "IPPB8.2026")
    usluga.uzupelnij_interpretacje(
        k,
        UzupelnijInterpretacje(
            id=id_, dni_wylaczone=0, otrzymano=None, wydano=date(2026, 12, 1),
            doreczono=date(2026, 12, 8), zmieniono=None, rozliczenie=None,
        ),
    )
    stan = usluga.uzupelnij_interpretacje(
        k,
        UzupelnijInterpretacje(
            id=id_, dni_wylaczone=0, otrzymano=None, wydano=None, doreczono=None,
            zmieniono=date(2027, 3, 15), rozliczenie=Rozliczenie.MIESIECZNE,
        ),
    )
    wiersz = baza.wiersz(k.conn, id_)
    assert wiersz is not None
    assert wiersz.wydano == date(2026, 12, 1)
    assert wiersz.doreczono == date(2026, 12, 8)
    assert stan.opis == "Wydano interpretację."


# Przykład z recenzji: samo doręczenie po terminie nie daje milczenia, bo termin liczy się od wydania.
def test_uzupelnij_doreczenie_bez_wydania_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "i.sqlite", datetime(2026, 12, 15, 12, tzinfo=UTC))
    id_ = _dodaj_wniosek(k, "IPPB9.2026")
    bez_wydania = UzupelnijInterpretacje(
        id=id_, dni_wylaczone=0, otrzymano=None, wydano=None,
        doreczono=date(2026, 12, 14), zmieniono=None, rozliczenie=None,
    )
    with pytest.raises(Odmowa) as blad:
        usluga.uzupelnij_interpretacje(k, bez_wydania)
    assert blad.value.kod == "ordynacja.interpretacja_daty"
    assert blad.value.pole == "wydano"
    wiersz = baza.wiersz(k.conn, id_)
    assert wiersz is not None
    assert wiersz.doreczono is None

    z_wydaniem = UzupelnijInterpretacje(
        id=id_, dni_wylaczone=0, otrzymano=None, wydano=date(2026, 12, 4),
        doreczono=date(2026, 12, 14), zmieniono=None, rozliczenie=None,
    )
    stan = usluga.uzupelnij_interpretacje(k, z_wydaniem)
    assert stan.opis == "Wydano interpretację."

    przed_wydaniem = UzupelnijInterpretacje(
        id=id_, dni_wylaczone=0, otrzymano=None, wydano=date(2026, 12, 15),
        doreczono=date(2026, 12, 14), zmieniono=None, rozliczenie=None,
    )
    with pytest.raises(Odmowa) as blad_daty:
        usluga.uzupelnij_interpretacje(k, przed_wydaniem)
    assert blad_daty.value.kod == "ordynacja.interpretacja_daty"
    assert blad_daty.value.pole == "doreczono"


# Dziennik ma surowe daty przed i po, żeby wydanie dało się odtworzyć z wpisu.
def test_uzupelnij_dziennik_zapisuje_daty_przed_i_po(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "j.sqlite", datetime(2026, 12, 9, 12, tzinfo=UTC))
    id_ = _dodaj_wniosek(k, "IPPB10.2026")
    usluga.uzupelnij_interpretacje(
        k,
        UzupelnijInterpretacje(
            id=id_, dni_wylaczone=0, otrzymano=None, wydano=date(2026, 12, 1),
            doreczono=None, zmieniono=None, rozliczenie=None,
        ),
    )
    usluga.uzupelnij_interpretacje(
        k,
        UzupelnijInterpretacje(
            id=id_, dni_wylaczone=0, otrzymano=None, wydano=None,
            doreczono=date(2026, 12, 8), zmieniono=None, rozliczenie=None,
        ),
    )
    ostatni = dziennik.wpisy_wiersza(k.conn, "interpretacja_indywidualna", id_)[-1]
    assert ostatni.przed_json is not None
    assert ostatni.po_json is not None
    assert "2026-12-01" in ostatni.przed_json
    assert "2026-12-01" in ostatni.po_json
    assert "2026-12-08" not in ostatni.przed_json
    assert "2026-12-08" in ostatni.po_json
