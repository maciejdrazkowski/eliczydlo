"""Różnice od płac i składek CIT na bazie z migracjami: przykłady SK-01 do SK-09 i SP-01 do SP-13 z N09-cit-2z4.przyklady.md.

Oczekiwane wartości są przepisane z przykładów kroku. Tam, gdzie przykład rozchodzi się z przepisami CIT, wpisano wartość z przepisów
i oznaczono to przy teście (SK-09). Listę płac podmienia się przez `place.usluga.pozycje_zatwierdzone`, bo zakładanie prawdziwej
listy należy do kroku N06-place-1-7.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.cit import baza_roznice
from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.cit.dane_roznice_plac import PodzialSkladek, PropozycjaRoznicPlac, WierszPlac
from eliczydlo.moduly.cit.usluga_roznice_plac import (
    miesiace_do_sprawdzenia,
    nkup_skladek,
    odswiez_po_wplacie,
    podglad_nkup_skladek,
)
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.place import usluga as place_usluga
from eliczydlo.moduly.place.dane_lista import PozycjaZatwierdzona
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, RodzajWplaty
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
RYCZALT_SPOLKI = Cechy(Forma.SPOLKA_ZOO, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)

MAJ = Okres.miesiac(2026, 5)
CZERWIEC = Okres.miesiac(2026, 6)
GRUDZIEN = Okres.miesiac(2026, 12)
STYCZEN = Okres.miesiac(2027, 1)


def _pozycja(
    *,
    pozycja_id: int,
    naleznosc: Okres,
    wyplata: date,
    rodzaj: RodzajUmowy = RodzajUmowy.UMOWA_O_PRACE,
    brutto: Decimal = Decimal("0"),
    natura: Decimal | None = None,
    skladki: Decimal | None = Decimal("0"),
    wypadkowa: Decimal | None = Decimal("0"),
    ppk: Decimal | None = Decimal("0"),
    data_ppk: date | None = None,
) -> PozycjaZatwierdzona:
    # Pola składek, których przykład nie podaje, są zerem. `skladki` idzie do składki na ubezpieczenie emerytalne płatnika.
    return PozycjaZatwierdzona(
        lista_id=1,
        pozycja_id=pozycja_id,
        osoba_id=1,
        umowa_id=1,
        rodzaj_umowy=rodzaj,
        miesiac_naleznosci=naleznosc,
        data_wyplaty=wyplata,
        data_przekazania_ppk=data_ppk,
        kod_tytulu=None,
        kod_prawa=None,
        kod_niepelnosprawnosci=None,
        wymiar_licznik=None,
        wymiar_mianownik=None,
        kraj_rezydencji=None,
        rodzaj_podatku=None,
        punkt_zwolnienia=None,
        przekroczono_limit=None,
        zwolniona_fp=None,
        brutto=brutto,
        wynagrodzenie_razem=brutto,
        zmienne=None,
        ekwiwalent=None,
        wynagrodzenie_chorobowe=None,
        natura=natura,
        przychod_autorski=None,
        ppk_przychod=None,
        zasilki=None,
        podstawa_skladek=None,
        podstawa_er=None,
        podstawa_chorobowa=None,
        podstawa_wypadkowa=None,
        podstawa_zdrowotna=None,
        podstawa_do_progu=None,
        emerytalna_ubezpieczony=None,
        rentowa_ubezpieczony=None,
        chorobowa_ubezpieczony=None,
        skladki_ubezpieczonego=None,
        zdrowotna=None,
        emerytalna_platnik=skladki,
        rentowa_platnik=Decimal("0"),
        wypadkowa=wypadkowa,
        fp_fs=Decimal("0"),
        fgsp=Decimal("0"),
        fep=Decimal("0"),
        kup=None,
        kup_autorski=None,
        skladki_opodatkowane=None,
        skladki_zwolnione=None,
        zwolnione_wynagrodzenie=None,
        zwolniony_zasilek=None,
        dochod=None,
        dochod_bez_zwolnienia=None,
        pomniejszenie=None,
        podatek=None,
        ppk_uczestnik=None,
        ppk_pracodawca=ppk,
        netto=None,
        naleznosc_od_osoby=None,
        koszt_pracodawcy=None,
    )


def _otworz(k: Kontekst, nazwa: str, od: date, do: date) -> None:
    ksiegi_usluga.otworz_okres(k, OtworzOkres(nazwa, od, do, RodzajOkresu.ZWYKLY, None, None))


def _opisz(k: Kontekst, rok: int) -> None:
    usluga_rok.opisz_rok(
        k,
        OpiszRok(
            rok=date(rok, 6, 1),
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(rok, 1, 1),
            numer_roku=1,
        ),
    )


def _dzis(k: Kontekst, dzien: date) -> Kontekst:
    return replace(k, zegar=Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, 0, tzinfo=WARSZAWA)))


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "roznice_plac.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-plac",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=wczytaj_przepisy(),
        zegar=Zegar(datetime(2026, 7, 1, 12, 0, tzinfo=WARSZAWA)),
    )
    _otworz(kontekst, "2026", date(2026, 1, 1), date(2026, 12, 31))
    _otworz(kontekst, "2027", date(2027, 1, 1), date(2027, 12, 31))
    _opisz(kontekst, 2026)
    _opisz(kontekst, 2027)
    return kontekst


@pytest.fixture
def ustaw_listy(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    # Jak prawdziwa funkcja: pozycja należy do miesiąca, w którym wypadła jej wypłata.
    def ustaw(*pozycje: PozycjaZatwierdzona) -> None:
        def czytaj(_k: Kontekst, okres: Okres) -> tuple[PozycjaZatwierdzona, ...]:
            return tuple(p for p in pozycje if okres.od <= p.data_wyplaty <= okres.do)

        monkeypatch.setattr(place_usluga, "pozycje_zatwierdzone", czytaj)

    return ustaw


def _wplac(k: Kontekst, dzien: date, kwota: str, okres: str = "2026-05") -> int:
    return usluga_zapisy.zapisz_wplate(
        k,
        NowaWplata(rodzaj=RodzajWplaty.ZUS_PLATNIKA.value, data=dzien, okres=okres, kwota=Decimal(kwota)),
    )


def _opisy(wiersze: tuple[WierszPlac, ...]) -> list[tuple[date, date | None, Decimal, int | None, bool]]:
    return [(w.dzien_ksiag, w.dzien_kosztu, w.kwota, w.pozycja_placy_id, w.ppk) for w in wiersze]


def _nkupy(k: Kontekst, miesiac: Okres) -> list[tuple[date, Decimal, str | None]]:
    return [(n.data_ujecia, n.kwota, n.okres_dra) for n in baza_roznice.czynne_plac(k.conn, f"{miesiac.od:%Y-%m}")]


def _czesci_nkup(k: Kontekst, miesiac: Okres) -> list[tuple[date, Decimal]]:
    nkupy = baza_roznice.czynne_plac(k.conn, f"{miesiac.od:%Y-%m}")
    return [(c.data_ujecia, c.kwota) for n in nkupy for c in baza_roznice.czesci(k.conn, n.id)]


# SK-01 do SK-04: składki jednej grupy, bez podziału.
def test_sk_01_bez_wplat_nkup_z_dnia_ksiag(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    wynik = nkup_skladek(_dzis(k, date(2026, 7, 1)), PropozycjaRoznicPlac(MAJ))
    assert wynik.zapisane
    assert _nkupy(k, MAJ) == [(date(2026, 5, 31), Decimal("2000.00"), "2026-05")]
    assert _czesci_nkup(k, MAJ) == []


def test_sk_02_wplata_w_terminie_bez_wierszy(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    _wplac(k, date(2026, 6, 15), "2000")
    dzis = _dzis(k, date(2026, 7, 1))
    assert podglad_nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ)).wiersze == ()
    wynik = nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ))
    assert (wynik.zapisane, wynik.cofniete) == ((), ())
    assert _nkupy(k, MAJ) == []


def test_sk_03_wplata_po_terminie_czesc_w_dniu_zaplaty(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    _wplac(k, date(2026, 6, 16), "2000")
    dzis = _dzis(k, date(2026, 7, 1))
    assert _opisy(podglad_nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ)).wiersze) == [
        (date(2026, 5, 31), date(2026, 6, 16), Decimal("2000"), None, False),
    ]
    nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ))
    assert _nkupy(k, MAJ) == [(date(2026, 5, 31), Decimal("2000.00"), "2026-05")]
    assert _czesci_nkup(k, MAJ) == [(date(2026, 6, 16), Decimal("2000.00"))]


def test_sk_04_wplata_czesciowa_w_terminie_reszta_nkup(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    _wplac(k, date(2026, 6, 15), "1999")
    nkup_skladek(_dzis(k, date(2026, 7, 1)), PropozycjaRoznicPlac(MAJ))
    assert _nkupy(k, MAJ) == [(date(2026, 5, 31), Decimal("1.00"), "2026-05")]
    assert _czesci_nkup(k, MAJ) == []


# SK-05 i SK-06: dwie grupy, wpłata w terminie nie do pokrycia bez podziału.
def test_sk_05_dwie_grupy_bez_podzialu_odmowa(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(
        _pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("1200")),
        _pozycja(
            pozycja_id=2,
            naleznosc=MAJ,
            wyplata=date(2026, 5, 29),
            rodzaj=RodzajUmowy.UMOWA_ZLECENIA,
            skladki=Decimal("800"),
        ),
    )
    _wplac(k, date(2026, 6, 15), "1500")
    dzis = _dzis(k, date(2026, 7, 1))
    with pytest.raises(Odmowa) as blad:
        nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ))
    assert blad.value.kod == "cit.skladki_podzial"
    assert _nkupy(k, MAJ) == []


def test_sk_06_podzial_praca_oplacona_zlecenie_czesciowo(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(
        _pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("1200")),
        _pozycja(
            pozycja_id=2,
            naleznosc=MAJ,
            wyplata=date(2026, 5, 29),
            rodzaj=RodzajUmowy.UMOWA_ZLECENIA,
            skladki=Decimal("800"),
        ),
    )
    _wplac(k, date(2026, 6, 15), "1500")
    podzial = (
        PodzialSkladek(miesiac_naleznosci=MAJ, umowa_o_prace=True, oplacone_w_terminie=Decimal("1200")),
        PodzialSkladek(miesiac_naleznosci=MAJ, umowa_o_prace=False, oplacone_w_terminie=Decimal("300")),
    )
    dzis = _dzis(k, date(2026, 7, 1))
    nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ, podzial))
    assert _nkupy(k, MAJ) == [(date(2026, 5, 31), Decimal("800.00"), "2026-05")]
    assert _czesci_nkup(k, MAJ) == [(date(2026, 6, 15), Decimal("300.00"))]


# SK-07 do SK-09: wynagrodzenia z dniem kosztu w innym miesiącu i przełom roku.
def test_sk_07_zlecenie_platne_w_nastepnym_roku(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(
        _pozycja(
            pozycja_id=7,
            naleznosc=GRUDZIEN,
            wyplata=date(2027, 1, 8),
            rodzaj=RodzajUmowy.UMOWA_ZLECENIA,
            brutto=Decimal("5000"),
            skladki=Decimal("0"),
        ),
    )
    nkup_skladek(_dzis(k, date(2027, 3, 1)), PropozycjaRoznicPlac(STYCZEN))
    assert _nkupy(k, STYCZEN) == [(date(2026, 12, 31), Decimal("5000.00"), "2027-01")]
    nkup = baza_roznice.czynne_plac(k.conn, "2027-01")[0]
    czesci = baza_roznice.czesci(k.conn, nkup.id)
    assert [(c.data_ujecia, c.kwota, c.rok_ujecia_w_ksiegach) for c in czesci] == [
        (date(2027, 1, 8), Decimal("5000.00"), 2026),
    ]


def test_sk_08_etat_platny_po_terminie_wynagrodzenia(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    dzis = _dzis(k, date(2026, 7, 20))
    ustaw_listy(
        _pozycja(pozycja_id=8, naleznosc=MAJ, wyplata=date(2026, 6, 10), brutto=Decimal("4000")),
    )
    assert podglad_nkup_skladek(dzis, PropozycjaRoznicPlac(CZERWIEC)).wiersze == ()
    ustaw_listy(
        _pozycja(pozycja_id=8, naleznosc=MAJ, wyplata=date(2026, 6, 11), brutto=Decimal("4000")),
    )
    assert _opisy(podglad_nkup_skladek(dzis, PropozycjaRoznicPlac(CZERWIEC)).wiersze) == [
        (date(2026, 5, 31), date(2026, 6, 11), Decimal("4000"), 8, False),
    ]


# SK-09 (przelom roku): wartosci z przepisow CIT, nie z opisu planu. Rozbieznosc z planem jest w raporcie.
# Grudzien, zlecenie 1000,00, wyplata 10.01.2027. Dzien dowodu to 31.12.2026, a zaplata jest pozniej, wiec koszt
# przypada na 10.01.2027 (art. 15 ust. 4e ustawy o CIT, dzien dowodu; art. 16 ust. 1 pkt 57, niezaplacona
# naleznosc nie jest kosztem). Ksiegi maja 1000,00 z 31.12.2026, a czesc 1000,00 z 10.01.2027 ma rok ujecia
# 2026, bo koszt wypada w kolejnym roku podatkowym.
# Styczen, etat 1000,00, wyplata 29.01.2027. Termin wyplaty to 10.02.2027, wiec zaplata w terminie daje koszt
# w styczniu. Art. 15 ust. 4g: „należności z tytułów, o których mowa w art. 12 ust. 1 ... stanowią koszty uzyskania przychodów w miesiącu, za który są należne, pod warunkiem że zostały wypłacone ... w terminie wynikającym z przepisów prawa pracy” (DU/1992/86, tekst DU/2026/554).
# Bez wiersza, bo dzien kosztu to 31.01.2027, czyli ten sam miesiac co ksiegi.
def test_sk_09_przelom_roku_zlecenie_platne_w_styczniu(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(
        _pozycja(
            pozycja_id=9,
            naleznosc=GRUDZIEN,
            wyplata=date(2027, 1, 10),
            rodzaj=RodzajUmowy.UMOWA_ZLECENIA,
            brutto=Decimal("1000"),
        ),
        _pozycja(pozycja_id=10, naleznosc=STYCZEN, wyplata=date(2027, 1, 29), brutto=Decimal("1000")),
    )
    nkup_skladek(_dzis(k, date(2027, 3, 1)), PropozycjaRoznicPlac(STYCZEN))
    nkupy = baza_roznice.czynne_plac(k.conn, "2027-01")
    assert [(n.data_ujecia, n.kwota, n.pozycja_placy_id) for n in nkupy] == [(date(2026, 12, 31), Decimal("1000.00"), 9)]
    czesci = baza_roznice.czesci(k.conn, nkupy[0].id)
    assert [(c.data_ujecia, c.kwota, c.rok_ujecia_w_ksiegach) for c in czesci] == [
        (date(2027, 1, 10), Decimal("1000.00"), 2026),
    ]


def test_natura_z_listy_wchodzi_do_wynagrodzenia(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    # Wynagrodzenie to brutto z natura. Wyplata 11.06.2026 jest po terminie, wiec koszt to dzien zaplaty.
    ustaw_listy(
        _pozycja(
            pozycja_id=8,
            naleznosc=MAJ,
            wyplata=date(2026, 6, 11),
            brutto=Decimal("4000"),
            natura=Decimal("500"),
        ),
    )
    wiersze = podglad_nkup_skladek(_dzis(k, date(2026, 7, 20)), PropozycjaRoznicPlac(CZERWIEC)).wiersze
    assert _opisy(wiersze) == [(date(2026, 5, 31), date(2026, 6, 11), Decimal("4500"), 8, False)]


# SP-01 do SP-04: wpłaty po zapisie, odświeżenie po wpłacie i powtórny zapis.
def test_sp_01_wplaty_po_zapisie_daja_czesci(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    nkup_skladek(_dzis(k, date(2026, 7, 1)), PropozycjaRoznicPlac(MAJ))
    _wplac(k, date(2026, 7, 20), "700")
    odswiez_po_wplacie(_dzis(k, date(2026, 7, 20)), MAJ)
    _wplac(k, date(2026, 8, 5), "1300")
    odswiez_po_wplacie(_dzis(k, date(2026, 8, 5)), MAJ)
    assert _nkupy(k, MAJ) == [(date(2026, 5, 31), Decimal("2000.00"), "2026-05")]
    assert _czesci_nkup(k, MAJ) == [(date(2026, 7, 20), Decimal("700.00")), (date(2026, 8, 5), Decimal("1300.00"))]


def test_sp_02_cofniecie_wplaty_cofa_jej_czesc(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    nkup_skladek(_dzis(k, date(2026, 7, 1)), PropozycjaRoznicPlac(MAJ))
    _wplac(k, date(2026, 7, 20), "700")
    wplata_1300 = _wplac(k, date(2026, 8, 5), "1300")
    odswiez_po_wplacie(_dzis(k, date(2026, 8, 5)), MAJ)
    usluga_zapisy.cofnij_wplate(_dzis(k, date(2026, 8, 5)), wplata_1300, "Pomyłka w wpłacie.")
    odswiez_po_wplacie(_dzis(k, date(2026, 8, 5)), MAJ)
    assert _nkupy(k, MAJ) == [(date(2026, 5, 31), Decimal("2000.00"), "2026-05")]
    assert _czesci_nkup(k, MAJ) == [(date(2026, 7, 20), Decimal("700.00"))]


def test_sp_03_wplata_w_terminie_dopisana_po_czasie_cofa_nkup(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    nkup_skladek(_dzis(k, date(2026, 7, 1)), PropozycjaRoznicPlac(MAJ))
    _wplac(k, date(2026, 6, 15), "2000")
    odswiez_po_wplacie(_dzis(k, date(2026, 7, 1)), MAJ)
    assert _nkupy(k, MAJ) == []


def test_sp_04_zapis_dwa_razy_drugi_pusty(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    dzis = _dzis(k, date(2026, 7, 1))
    pierwszy = nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ))
    drugi = nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ))
    assert pierwszy.zapisane
    assert (drugi.zapisane, drugi.cofniete) == ((), ())


# SP-05 do SP-09: odmowy i ryczałt.
def test_sp_05_przed_terminem_odmowa_a_dzien_pozniej_zapis(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    with pytest.raises(Odmowa) as blad:
        nkup_skladek(_dzis(k, date(2026, 6, 15)), PropozycjaRoznicPlac(MAJ))
    assert blad.value.kod == "cit.skladki_przed_terminem"
    assert nkup_skladek(_dzis(k, date(2026, 6, 16)), PropozycjaRoznicPlac(MAJ)).zapisane


def test_sp_06_miesiac_bez_listy_odmowa(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy()
    with pytest.raises(Odmowa) as blad:
        nkup_skladek(_dzis(k, date(2026, 7, 1)), PropozycjaRoznicPlac(MAJ))
    assert blad.value.kod == "cit.skladki_brak_listy"


def test_sp_07_brak_wypadkowej_odmowa(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), wypadkowa=None))
    with pytest.raises(Odmowa) as blad:
        nkup_skladek(_dzis(k, date(2026, 7, 1)), PropozycjaRoznicPlac(MAJ))
    assert blad.value.kod == "cit.skladki_bez_kwoty"


def test_sp_08_wplata_bez_zapisanego_nkup_nic_nie_zapisuje(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    _wplac(k, date(2026, 7, 20), "700")
    wynik = odswiez_po_wplacie(_dzis(k, date(2026, 7, 20)), MAJ)
    assert (wynik.zapisane, wynik.cofniete) == ((), ())
    assert _nkupy(k, MAJ) == []


def test_sp_09_ryczalt_od_dochodow_spolek_pusty_wynik(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    ryczalt = replace(
        k,
        firma=Firma(
            id="spolka-ryczalt",
            nazwa="Spółka ryczałtowa",
            okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=RYCZALT_SPOLKI),),
        ),
    )
    dzis = _dzis(ryczalt, date(2026, 7, 1))
    assert nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ)).zapisane == ()
    assert podglad_nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ)).wiersze == ()


# SP-10 do SP-13: PPK pracodawcy.
def test_sp_10_ppk_przekazane_w_terminie_bez_wierszy(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(
        _pozycja(
            pozycja_id=1,
            naleznosc=MAJ,
            wyplata=date(2026, 5, 29),
            skladki=Decimal("2000"),
            ppk=Decimal("60"),
            data_ppk=date(2026, 6, 15),
        ),
    )
    _wplac(k, date(2026, 6, 15), "2000")
    assert podglad_nkup_skladek(_dzis(k, date(2026, 7, 1)), PropozycjaRoznicPlac(MAJ)).wiersze == ()


def test_sp_11_ppk_przekazane_po_terminie_czesc_ppk(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(
        _pozycja(
            pozycja_id=1,
            naleznosc=MAJ,
            wyplata=date(2026, 5, 29),
            skladki=Decimal("2000"),
            ppk=Decimal("60"),
            data_ppk=date(2026, 6, 16),
        ),
    )
    _wplac(k, date(2026, 6, 15), "2000")
    dzis = _dzis(k, date(2026, 7, 1))
    assert _opisy(podglad_nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ)).wiersze) == [
        (date(2026, 5, 31), date(2026, 6, 16), Decimal("60"), 1, True),
    ]
    nkup_skladek(dzis, PropozycjaRoznicPlac(MAJ))
    nkupy = baza_roznice.czynne_plac(k.conn, "2026-05")
    assert [(n.data_ujecia, n.kwota, n.ppk) for n in nkupy] == [(date(2026, 5, 31), Decimal("60.00"), True)]
    assert _czesci_nkup(k, MAJ) == [(date(2026, 6, 16), Decimal("60.00"))]


def test_sp_12_ppk_nieprzekazane_potem_przekazane_dopisuje_czesc(
    k: Kontekst, ustaw_listy: Callable[..., None]
) -> None:
    ustaw_listy(
        _pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000"), ppk=Decimal("60")),
    )
    _wplac(k, date(2026, 6, 15), "2000")
    nkup_skladek(_dzis(k, date(2026, 7, 1)), PropozycjaRoznicPlac(MAJ))
    nkupy = baza_roznice.czynne_plac(k.conn, "2026-05")
    assert [(n.data_ujecia, n.kwota, n.ppk) for n in nkupy] == [(date(2026, 5, 31), Decimal("60.00"), True)]
    # Przekazanie PPK zapisuje `place` i wywołuje odświeżenie; tu zmienia się tylko dane listy.
    ustaw_listy(
        _pozycja(
            pozycja_id=1,
            naleznosc=MAJ,
            wyplata=date(2026, 5, 29),
            skladki=Decimal("2000"),
            ppk=Decimal("60"),
            data_ppk=date(2026, 7, 20),
        ),
    )
    odswiez_po_wplacie(_dzis(k, date(2026, 7, 20)), MAJ)
    assert _czesci_nkup(k, MAJ) == [(date(2026, 7, 20), Decimal("60.00"))]


def test_sp_13_lista_bez_kwoty_ppk_uwaga_bez_wiersza(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(
        _pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000"), ppk=None),
    )
    _wplac(k, date(2026, 6, 15), "2000")
    wynik = podglad_nkup_skladek(_dzis(k, date(2026, 7, 1)), PropozycjaRoznicPlac(MAJ))
    assert wynik.wiersze == ()
    assert "Starsza lista nie ma kwoty PPK. Różnicę od PPK wpisz ręcznie." in wynik.skutki


def test_miesiac_z_roznica_po_terminie_trafia_do_listy(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))
    nkup_skladek(_dzis(k, date(2026, 7, 1)), PropozycjaRoznicPlac(MAJ))
    _wplac(k, date(2026, 7, 20), "700")
    assert miesiace_do_sprawdzenia(_dzis(k, date(2026, 8, 1)), Okres.rok(2026)) == (MAJ,)
