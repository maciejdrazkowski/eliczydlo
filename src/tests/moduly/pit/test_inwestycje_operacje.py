"""Operacje inwestycji zwolnionych: klucze i skutki z opisu, cofnięcia, lista roku i zwolnienie na bazie SQLite."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import operacje_inwestycje
from eliczydlo.moduly.pit.operacje_inwestycje import OperacjaInwestycji
from eliczydlo.moduly.pit.dane_inwestycje import (
    CofnijKwoty,
    CofnijPomoc,
    DodajInwestycje,
    PodstawaZwolnienia,
    PokazInwestycje,
    PokazZwolnienie,
    RodzajPomocy,
    WycofajInwestycje,
    ZapiszKwoty,
    ZapiszPomoc,
)
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

_KLUCZE_Z_OPISU = {
    "pit.inwestycja_dodaj",
    "pit.inwestycja_zmien",
    "pit.inwestycja_wycofaj",
    "pit.inwestycja_kwota_zapisz",
    "pit.inwestycja_kwota_cofnij",
    "pit.inwestycja_pomoc_zapisz",
    "pit.inwestycja_pomoc_cofnij",
    "pit.inwestycja_lista",
    "pit.inwestycja_zwolnienie",
}
_ODCZYTY = {"pit.inwestycja_lista", "pit.inwestycja_zwolnienie"}


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "pit_inwestycje_operacje.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy)
    conn.close()


def _operacja(klucz: str) -> OperacjaInwestycji:
    for operacja in operacje_inwestycje.OPERACJE_INWESTYCJI:
        if operacja.klucz == klucz:
            return operacja
    raise AssertionError(f"Brak operacji {klucz}")


def _dodaj_sse_2026(k: Kontekst) -> int:
    wynik = operacje_inwestycje._dodaj(
        k,
        DodajInwestycje(
            podstawa=PodstawaZwolnienia.SSE,
            numer="SSE-1/2026",
            dzien_wszczecia=date(2026, 1, 10),
            dzien_wydania=date(2026, 2, 1),
            dzien_konca=date(2026, 3, 31),
            rodzaj_pomocy=RodzajPomocy.INWESTYCJA,
            dzien_startu_pomocy=None,
            max_pomoc=Decimal("1000000"),
        ),
    )
    return wynik.id


def _zapisz_miesiac(k: Kontekst, inwestycja_id: int, miesiac: str, przychod: str, koszty: str) -> int:
    wynik = operacje_inwestycje._kwota_zapisz(
        k,
        ZapiszKwoty(
            inwestycja_id=inwestycja_id,
            miesiac=miesiac,
            przychod=Decimal(przychod),
            koszty=Decimal(koszty),
            podatek_zwolniony=Decimal("0"),
            na_terenie_z_decyzji=True,
            obejscie_prawa=False,
        ),
    )
    return wynik.id


# Klucze operacji i ich skutki są takie jak w opisie: siedem zapisów i dwa odczyty.
def test_klucze_i_skutki_z_opisu() -> None:
    klucze = {operacja.klucz for operacja in operacje_inwestycje.OPERACJE_INWESTYCJI}
    assert klucze == _KLUCZE_Z_OPISU
    for operacja in operacje_inwestycje.OPERACJE_INWESTYCJI:
        oczekiwany = Skutek.ODCZYT if operacja.klucz in _ODCZYTY else Skutek.ZAPIS
        assert operacja.skutek is oczekiwany


# Przypadek z uwagi r033 W1: pola kwot mową o działalności z decyzji, a nie o całej firmie. Inaczej użytkownik
# wpisze przychód całej firmy i program zwolni za dużo.
def test_pola_kwot_mowia_o_dzialalnosci_z_decyzji() -> None:
    operacja = _operacja("pit.inwestycja_kwota_zapisz")
    pola = {pole.nazwa: pole for pole in operacja.pola}
    assert pola["przychod"].etykieta == "Przychód z działalności objętej decyzją w miesiącu, w złotych z groszami"
    assert pola["koszty"].etykieta == "Koszty z działalności objętej decyzją w miesiącu, w złotych z groszami"
    assert "Kwota całej firmy" not in pola["przychod"].podpowiedz
    assert "Kwoty są całej firmy" not in operacja.opis
    assert "Kwoty są tylko z tej działalności" in operacja.opis


# Lista roku stoi w menu PIT na pozycji 62, a zwolnienie za rok nie ma menu.
def test_lista_w_menu_pit_62_a_zwolnienie_bez_menu() -> None:
    lista = _operacja("pit.inwestycja_lista")
    zwolnienie = _operacja("pit.inwestycja_zwolnienie")
    assert lista.menu is not None
    assert lista.menu.grupa == "PIT"
    assert lista.menu.kolejnosc == 62
    assert zwolnienie.menu is None


# Każde cofnięcie ma operację, która je wykonuje, a zapis kwot i pomocy wskazuje właściwe cofnięcie.
def test_zapisy_maja_cofniecia_zgodne_z_opisem() -> None:
    for klucz, cofa in (
        ("pit.inwestycja_dodaj", "pit.inwestycja_wycofaj"),
        ("pit.inwestycja_kwota_zapisz", "pit.inwestycja_kwota_cofnij"),
        ("pit.inwestycja_pomoc_zapisz", "pit.inwestycja_pomoc_cofnij"),
    ):
        cofniecie = _operacja(klucz).cofa_operacja
        assert cofniecie is not None
        assert cofniecie.operacja == cofa
    assert _operacja("pit.inwestycja_zmien").cofniecie == "Zapisz poprzednie dane."
    assert _operacja("pit.inwestycja_wycofaj").cofniecie == "Dodaj inwestycję ponownie."
    assert _operacja("pit.inwestycja_kwota_zapisz").cofniecie == "Wpis cofniesz i wpiszesz od nowa."
    assert _operacja("pit.inwestycja_pomoc_zapisz").cofniecie == "Wpis cofniesz i wpiszesz od nowa."


# Dzień zwolnienia za rok to 31 grudnia, bo na ten dzień liczy się reguła roku.
def test_dzien_zwolnienia_to_31_grudnia() -> None:
    zwolnienie = _operacja("pit.inwestycja_zwolnienie")
    assert zwolnienie.dzien is not None
    assert zwolnienie.dzien(PokazZwolnienie(rok=2026)) == date(2026, 12, 31)


# Lista roku sumuje kwoty tylko za miesiące tego roku i pokazuje pomoc na 1 stycznia.
def test_lista_roku_sumuje_kwoty_i_pokazuje_pomoc(k: Kontekst) -> None:
    inwestycja_id = _dodaj_sse_2026(k)
    _zapisz_miesiac(k, inwestycja_id, "2026-02", "10000", "4000")
    _zapisz_miesiac(k, inwestycja_id, "2026-03", "10000", "4000")
    operacje_inwestycje._pomoc_zapisz(k, ZapiszPomoc(inwestycja_id=inwestycja_id, rok=2026, pozostalo=Decimal("50000")))
    lista = operacje_inwestycje._lista(k, PokazInwestycje(rok=2026))
    assert len(lista.wiersze) == 1
    wiersz = lista.wiersze[0]
    assert wiersz.miesiace == 2
    assert wiersz.przychod == Decimal("20000")
    assert wiersz.koszty == Decimal("8000")
    assert wiersz.pomoc == Decimal("50000")
    assert operacje_inwestycje._lista(k, PokazInwestycje(rok=2027)).wiersze[0].miesiace == 0


# Odczyt zwolnienia za rok pokazuje miesiące objęte decyzją i dochód zwolniony.
def test_zwolnienie_roku_pokazuje_miesiace_i_dochod(k: Kontekst) -> None:
    inwestycja_id = _dodaj_sse_2026(k)
    _zapisz_miesiac(k, inwestycja_id, "2026-02", "10000", "4000")
    _zapisz_miesiac(k, inwestycja_id, "2026-03", "10000", "4000")
    operacje_inwestycje._pomoc_zapisz(k, ZapiszPomoc(inwestycja_id=inwestycja_id, rok=2026, pozostalo=Decimal("50000")))
    wiersze = operacje_inwestycje._zwolnienie(k, PokazZwolnienie(rok=2026)).wiersze
    assert len(wiersze) == 1
    assert wiersze[0].miesiace == "2026-02, 2026-03"
    assert wiersze[0].dochod == Decimal("12000")


# Cofnięty miesiąc znika z listy, a zwolnienie za rok odmawia, bo decyzja nadal obejmuje ten miesiąc.
def test_cofniecie_kwot_zdejmuje_miesiac(k: Kontekst) -> None:
    inwestycja_id = _dodaj_sse_2026(k)
    luty = _zapisz_miesiac(k, inwestycja_id, "2026-02", "10000", "4000")
    _zapisz_miesiac(k, inwestycja_id, "2026-03", "10000", "4000")
    operacje_inwestycje._pomoc_zapisz(k, ZapiszPomoc(inwestycja_id=inwestycja_id, rok=2026, pozostalo=Decimal("50000")))
    operacje_inwestycje._kwota_cofnij(k, CofnijKwoty(kwota_id=luty, powod="Zły wpis."))
    assert operacje_inwestycje._lista(k, PokazInwestycje(rok=2026)).wiersze[0].miesiace == 1
    with pytest.raises(Odmowa) as blad:
        operacje_inwestycje._zwolnienie(k, PokazZwolnienie(rok=2026))
    assert blad.value.kod == "pit.zwolnienie_brak_kwot"


# Cofnięcie pomocy bez nowego wpisu zostawia zwolnienie bez pomocy, więc odczyt odmawia.
def test_cofniecie_pomocy_odmawia_brakiem_pomocy(k: Kontekst) -> None:
    inwestycja_id = _dodaj_sse_2026(k)
    _zapisz_miesiac(k, inwestycja_id, "2026-02", "10000", "4000")
    _zapisz_miesiac(k, inwestycja_id, "2026-03", "10000", "4000")
    pomoc = operacje_inwestycje._pomoc_zapisz(
        k, ZapiszPomoc(inwestycja_id=inwestycja_id, rok=2026, pozostalo=Decimal("50000"))
    )
    operacje_inwestycje._pomoc_cofnij(k, CofnijPomoc(pomoc_id=pomoc.id, powod="Zła pomoc."))
    with pytest.raises(Odmowa) as blad:
        operacje_inwestycje._zwolnienie(k, PokazZwolnienie(rok=2026))
    assert blad.value.kod == "pit.zwolnienie_brak_pomocy"


# Wycofana inwestycja znika z listy roku, a jej wpis zostaje w bazie.
def test_wycofanie_zdejmuje_inwestycje_z_listy(k: Kontekst) -> None:
    inwestycja_id = _dodaj_sse_2026(k)
    operacje_inwestycje._wycofaj(k, WycofajInwestycje(inwestycja_id=inwestycja_id))
    assert operacje_inwestycje._lista(k, PokazInwestycje(rok=2026)).wiersze == ()
