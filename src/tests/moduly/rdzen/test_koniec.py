"""Koniec działalności: przykłady 001-008 reguły sprzedaży po likwidacji oraz K-01 do K-16 usługi.

Wartości oczekiwane są przepisane z `N10-cykl-zycia-wspolnicy-1z4.przyklady.md`, sekcja N10-1-4.
Przykład 007 nie podaje dat, więc wzięto likwidację i sprzedaż w 2025 r., bo wcześniej reguły nie ma.
Dane są fikcyjne. Przykłady K-17 do K-20 czekają na teksty aktów w `akty.toml`, więc nie ma ich tutaj.
"""

from __future__ import annotations

import ast
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly import rdzen as pakiet_rdzen
from eliczydlo.moduly.rdzen import baza
from eliczydlo.moduly.rdzen.baza_dzialalnosc import zawieszenie_czynne
from eliczydlo.moduly.rdzen.dane_dzialalnosc import Zatrudnienie, Zawies
from eliczydlo.moduly.rdzen.dane_koniec import (
    CzynnoscKoncowa,
    PokazKoniec,
    PowodKonca,
    Przywroc,
    Zakoncz,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import NoweZdarzenie, RodzajZdarzenia
from eliczydlo.moduly.rdzen.usluga import (
    koniec_pokaz,
    lista_konca,
    podglad_zakoncz,
    przywroc,
    zakoncz,
    zakoncz_w_transakcji,
    zawieszenia,
    zawies,
    zbycie_po_likwidacji,
)
from eliczydlo.moduly.rdzen.usluga_dzialalnosc import dzien_zaprzestania
from eliczydlo.moduly.rdzen.usluga_zlozenia import zapisz_zdarzenie, zdarzenia
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSAW, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NIP = "1234567890"
ROZPOCZECIE = date(2010, 1, 1)
LIKWIDACJA_2019 = date(2019, 3, 15)

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_ZWOLNIONA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
# Przykład K-03 nie podaje statusu VAT. Wybrano zwolniony, żeby lista pokazała tylko rozliczenia i miejsce ksiąg.
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.ZWOLNIONY
)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "koniec.sqlite")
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


def _dzien(k: Kontekst, dzien: date) -> Kontekst:
    """Kontekst z zegarem ustawionym na godzinę 12 tego dnia, żeby sprawdzić dzisiejszą datę."""
    return replace(k, zegar=Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, tzinfo=WARSAW)))


def _zawies_od(od: date) -> Zawies:
    return Zawies(
        od=od,
        zatrudnienie=Zatrudnienie.BRAK,
        dzien_wznowienia=None,
        dzien_wniosku=None,
        wszyscy_wspolnicy=None,
        opieka=False,
        przychody_kasowo=None,
    )


def _czynnosci(k: Kontekst, dzien: date) -> tuple[CzynnoscKoncowa, ...]:
    return tuple(wiersz.czynnosc for wiersz in lista_konca(k, dzien).wiersze)


# Przykłady 001-008 reguły: (nr, cechy, dzień likwidacji, dzień sprzedaży, w działalności, wynik).
@pytest.mark.parametrize(
    ("cechy", "likwidacja", "sprzedaz", "w_dzialalnosci", "wynik"),
    [
        pytest.param(JDG, LIKWIDACJA_2019, date(2025, 3, 31), False, True, id="001"),
        pytest.param(JDG, LIKWIDACJA_2019, date(2025, 4, 1), False, True, id="002"),
        pytest.param(JDG, LIKWIDACJA_2019, date(2025, 4, 2), False, False, id="003"),
        pytest.param(JDG, LIKWIDACJA_2019, date(2025, 4, 2), True, True, id="004"),
        pytest.param(SPOLKA_CYWILNA, LIKWIDACJA_2019, date(2025, 4, 2), False, False, id="005"),
        pytest.param(JDG, date(2024, 12, 31), date(2025, 1, 10), False, True, id="008"),
    ],
)
def test_zbycie_po_likwidacji_przyklady(
    przepisy: ZbiorPrzepisow,
    conn: sqlite3.Connection,
    cechy: Cechy,
    likwidacja: date,
    sprzedaz: date,
    w_dzialalnosci: bool,
    wynik: bool,
) -> None:
    k = _kontekst(conn, przepisy, cechy)
    assert zbycie_po_likwidacji(k, likwidacja, sprzedaz, w_dzialalnosci) is wynik


def test_zbycie_po_likwidacji_dwa_dni_z_przykladu_k15(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    assert zbycie_po_likwidacji(k, LIKWIDACJA_2019, date(2025, 4, 1), False) is True
    assert zbycie_po_likwidacji(k, LIKWIDACJA_2019, date(2025, 4, 2), False) is False


def test_przyklad_006_spolka_zoo_nie_ma_zasady_zbycia(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_ZOO)
    with pytest.raises(Odmowa) as blad:
        zbycie_po_likwidacji(k, LIKWIDACJA_2019, date(2025, 4, 2), False)
    assert blad.value.kod == "rdzen.zbycie_nie_spolka"


def test_przyklad_007_sprzedaz_w_dniu_likwidacji_jest_odmowa(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection
) -> None:
    k = _kontekst(conn, przepisy, JDG)
    dzien = date(2025, 3, 15)
    with pytest.raises(Odmowa) as blad:
        zbycie_po_likwidacji(k, dzien, dzien, False)
    assert blad.value.kod == "rdzen.zbycie_przed_likwidacja"
    assert blad.value.pole == "dzien_zbycia"


def test_k01_jdg_z_kpir_i_vat_lista_czynnosci(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    assert _czynnosci(k, date(2026, 6, 30)) == (
        CzynnoscKoncowa.WNIOSEK_CEIDG,
        CzynnoscKoncowa.SPIS_KPIR,
        CzynnoscKoncowa.WYKAZ_MAJATKU,
        CzynnoscKoncowa.VAT,
        CzynnoscKoncowa.ZUS,
        CzynnoscKoncowa.OSTATNIE_ROZLICZENIA,
    )


def test_k02_jdg_zwolniona_nie_ma_vat(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG_ZWOLNIONA)
    assert CzynnoscKoncowa.VAT not in _czynnosci(k, date(2026, 6, 30))


def test_k03_spolka_zoo_lista_i_zdarzenie_wykreslenia(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_ZOO)
    wynik = zakoncz(k, Zakoncz(date(2026, 6, 30), PowodKonca.WYKRESLENIE_Z_KRS))
    assert tuple(w.czynnosc for w in wynik.wiersze) == (
        CzynnoscKoncowa.OSTATNIE_ROZLICZENIA,
        CzynnoscKoncowa.MIEJSCE_KSIAG,
    )
    assert wynik.wiersze[0].opis == "Rozlicz CIT i złóż ostatnie sprawozdanie."
    wykreslenia = zdarzenia(k, RodzajZdarzenia.WYKRESLENIE)
    assert [z.data for z in wykreslenia] == [date(2026, 6, 30)]


def test_k13_przywrocenie_cofa_wykreslenie(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_ZOO)
    zakoncz(k, Zakoncz(date(2026, 6, 30), PowodKonca.WYKRESLENIE_Z_KRS))
    przywroc(k, Przywroc("Wznowienie próbne"))
    assert zdarzenia(k, RodzajZdarzenia.WYKRESLENIE) == ()
    assert dzien_zaprzestania(k) is None


def test_k04_zawieszenie_przycina_sie_do_konca_bez_zmiany_wiersza(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection
) -> None:
    k = _kontekst(conn, przepisy, JDG)
    zapisane = zawies(k, _zawies_od(date(2026, 5, 1)))
    zakoncz(k, Zakoncz(date(2026, 6, 30), PowodKonca.ZAPRZESTANIE))
    assert zawieszenia(k, Okres(date(2026, 5, 1), date(2026, 12, 31))) == (
        Okno(date(2026, 5, 1), date(2026, 6, 30)),
    )
    wiersz = zawieszenie_czynne(k.conn, zapisane.id)
    assert wiersz is not None
    assert wiersz.do is None


def test_k08_przywrocenie_przywraca_zawieszenie_bezterminowe(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection
) -> None:
    k = _kontekst(conn, przepisy, JDG)
    zawies(k, _zawies_od(date(2026, 5, 1)))
    zakoncz(k, Zakoncz(date(2026, 6, 30), PowodKonca.ZAPRZESTANIE))
    przywroc(k, Przywroc("Wznowienie próbne"))
    assert zawieszenia(k, Okres(date(2026, 5, 1), date(2026, 12, 31))) == (Okno(date(2026, 5, 1), None),)


def test_k05_dzien_przed_poczatkiem_jest_odmowa(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    with pytest.raises(Odmowa) as blad:
        zakoncz(k, Zakoncz(date(2009, 12, 31), PowodKonca.ZAPRZESTANIE))
    assert blad.value.kod == "rdzen.koniec_przed_poczatkiem"


def test_k06_drugi_koniec_jest_odmowa(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    zakoncz(k, Zakoncz(date(2026, 6, 30), PowodKonca.ZAPRZESTANIE))
    with pytest.raises(Odmowa) as blad:
        zakoncz(k, Zakoncz(date(2026, 7, 1), PowodKonca.ZAPRZESTANIE))
    assert blad.value.kod == "rdzen.firma_zakonczona"


def test_k07_powod_nie_pasuje_do_formy(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    for powod in (PowodKonca.WYKRESLENIE_Z_KRS, PowodKonca.PRZEKSZTALCENIE):
        with pytest.raises(Odmowa) as blad:
            zakoncz(k, Zakoncz(date(2026, 6, 30), powod))
        assert blad.value.kod == "rdzen.koniec_zly_powod"


def test_k09_przywrocenie_dzialajacej_firmy(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    with pytest.raises(Odmowa) as blad:
        przywroc(k, Przywroc("Wznowienie próbne"))
    assert blad.value.kod == "rdzen.firma_dziala"


def test_k10_przywrocenie_po_przeksztalceniu_jest_odmowa(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection
) -> None:
    k = _kontekst(conn, przepisy, JDG)
    with transakcja(k.conn):
        zakoncz_w_transakcji(k, Zakoncz(date(2026, 6, 30), PowodKonca.PRZEKSZTALCENIE))
        zapisz_zdarzenie(k, NoweZdarzenie(RodzajZdarzenia.PRZEKSZTALCENIE, date(2026, 6, 30)))
    with pytest.raises(Odmowa) as blad:
        przywroc(k, Przywroc("Wznowienie próbne"))
    assert blad.value.kod == "rdzen.najpierw_cofnij_przeksztalcenie"


def test_k11_spolka_cywilna_z_kpir_lista(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_CYWILNA)
    lista = lista_konca(k, date(2026, 6, 30))
    assert tuple(w.czynnosc for w in lista.wiersze) == (
        CzynnoscKoncowa.WNIOSEK_CEIDG,
        CzynnoscKoncowa.SPIS_KPIR,
        CzynnoscKoncowa.WYKAZ_MAJATKU,
        CzynnoscKoncowa.VAT,
        CzynnoscKoncowa.ZUS,
        CzynnoscKoncowa.OSTATNIE_ROZLICZENIA,
        CzynnoscKoncowa.MIEJSCE_KSIAG,
    )
    opisy = {w.czynnosc: w.opis for w in lista.wiersze}
    assert opisy[CzynnoscKoncowa.OSTATNIE_ROZLICZENIA] == (
        "PIT za rok zakończenia rozliczają wspólnicy w swoich zeznaniach."
    )
    assert opisy[CzynnoscKoncowa.ZUS] == "Każdy wspólnik wyrejestrowuje siebie i zgłoszonych członków rodziny."
    operacje = {w.czynnosc: w.operacja for w in lista.wiersze}
    assert operacje[CzynnoscKoncowa.MIEJSCE_KSIAG] == "ordynacja.miejsce_ksiag"


def test_k12_koniec_w_przyszlosci_i_zapis_nastepnego_dnia(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection
) -> None:
    k = _kontekst(conn, przepisy, JDG)
    wczesniej = _dzien(k, date(2026, 6, 29))
    with pytest.raises(Odmowa) as blad:
        zakoncz(wczesniej, Zakoncz(date(2026, 6, 30), PowodKonca.ZAPRZESTANIE))
    assert blad.value.kod == "rdzen.koniec_w_przyszlosci"
    assert blad.value.pole == "dzien"
    zakoncz(_dzien(k, date(2026, 6, 30)), Zakoncz(date(2026, 6, 30), PowodKonca.ZAPRZESTANIE))
    assert dzien_zaprzestania(k) == date(2026, 6, 30)


def test_k14_zus_w_jdg_wymienia_czlonkow_rodziny(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    zus = [w for w in lista_konca(k, date(2026, 6, 30)).wiersze if w.czynnosc is CzynnoscKoncowa.ZUS]
    assert len(zus) == 1
    assert "członków rodziny" in zus[0].opis


def test_podglad_zakoncz_odmawia_tego_co_zapis(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    with pytest.raises(Odmowa) as blad:
        podglad_zakoncz(k, Zakoncz(date(2009, 12, 31), PowodKonca.ZAPRZESTANIE))
    assert blad.value.kod == "rdzen.koniec_przed_poczatkiem"
    assert dzien_zaprzestania(k) is None


def test_koniec_pokaz_firma_dziala(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    wynik = koniec_pokaz(k, PokazKoniec())
    assert wynik.dzien is None
    assert wynik.wiersze == ()
    assert wynik.uwagi == ("Firma działa. Końca nie zapisano.",)


def test_k16_przerwa_30_dni_od_pierwszego_dnia(przepisy: ZbiorPrzepisow) -> None:
    assert przepisy.termin("rdzen.termin_trzydziesci_dni_przerwa", date(2026, 3, 1)).dzien == date(2026, 3, 31)


def test_koniec_nie_importuje_modulow_podatkowych() -> None:
    """Rdzeń nie woła modułów podatkowych, także leniwym importem: sprawdza każdy import w plikach końca."""
    katalog = Path(pakiet_rdzen.__file__).parent
    pliki = ("dane_koniec", "podstawy_koniec", "reguly_koniec", "baza_koniec", "usluga_koniec", "operacje_koniec")
    for nazwa in pliki:
        drzewo = ast.parse((katalog / f"{nazwa}.py").read_text(encoding="utf-8"))
        for wezel in ast.walk(drzewo):
            if isinstance(wezel, ast.ImportFrom) and wezel.module is not None:
                cel = [wezel.module]
            elif isinstance(wezel, ast.Import):
                cel = [alias.name for alias in wezel.names]
            else:
                continue
            for modul in cel:
                assert not modul.startswith("eliczydlo.moduly.") or modul.startswith("eliczydlo.moduly.rdzen"), (
                    f"{nazwa} importuje {modul}"
                )
