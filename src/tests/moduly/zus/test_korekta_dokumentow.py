"""Korekta dokumentów ZUS właściciela: czy korygować, czy z raportem i do kiedy.

Oczekiwane wartości są przepisane z przykładów C-01 do C-08, a nie liczone kodem testowanym.
Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.zus import usluga_korekta
from eliczydlo.moduly.zus.dane_korekta import DaneKorekty, PrzyczynaKorekty
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
TERMIN = "zus.termin_korekty"
TERMIN_PO_KONTROLI = "zus.termin_korekty_po_kontroli"


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "korekta.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2024, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(conn), firma=firma, przepisy=przepisy)
    conn.close()


def _dane(
    przyczyna: PrzyczynaKorekty = PrzyczynaKorekty.WLASNA,
    dzien: date = date(2027, 3, 3),
    roznica: Decimal | None = Decimal("2.21"),
    deklarowana: bool = False,
    obnizenie: bool = False,
    tylko_deklaracja: bool = False,
) -> DaneKorekty:
    return DaneKorekty(
        przyczyna=przyczyna,
        dzien=dzien,
        roznica_podstawy=roznica,
        podstawa_deklarowana=deklarowana,
        obnizenie_deklarowanej=obnizenie,
        tylko_deklaracja=tylko_deklaracja,
    )


def _dzien_terminu(wynik: Obliczenie, klucz: str) -> date:
    termin = wynik.termin(klucz)
    assert termin is not None
    return termin.dzien


# C-01: różnica w granicach 2,20 zł przy podstawie niezadeklarowanej nie wymaga korekty.
@pytest.mark.parametrize("roznica", [Decimal("2.19"), Decimal("2.20")])
def test_roznica_w_progu_nie_wymaga_korekty(k: Kontekst, roznica: Decimal) -> None:
    wynik = usluga_korekta.korekta_dokumentow(k, _dane(roznica=roznica))
    assert wynik.ustalenie("korekta_wymagana").wartosc is False
    assert wynik.termin(TERMIN) is None


# C-02: różnica 2,21 zł wymaga korekty z raportem, a termin to 7 dni od stwierdzenia.
def test_roznica_powyzej_progu_wymaga_korekty_z_raportem(k: Kontekst) -> None:
    wynik = usluga_korekta.korekta_dokumentow(k, _dane(roznica=Decimal("2.21")))
    assert wynik.ustalenie("korekta_wymagana").wartosc is True
    assert wynik.ustalenie("raport_korygujacy").wartosc is True
    assert _dzien_terminu(wynik, TERMIN) == date(2027, 3, 10)


# C-03: przy podstawie zadeklarowanej próg nie działa, więc nawet różnica 2,20 zł wymaga korekty.
def test_podstawa_zadeklarowana_wymaga_korekty_nawet_w_progu(k: Kontekst) -> None:
    wynik = usluga_korekta.korekta_dokumentow(k, _dane(roznica=Decimal("2.20"), deklarowana=True))
    assert wynik.ustalenie("korekta_wymagana").wartosc is True
    assert wynik.ustalenie("raport_korygujacy").wartosc is True
    assert _dzien_terminu(wynik, TERMIN) == date(2027, 3, 10)


# C-04: po kontroli termin to 30 dni od protokołu, a nie 7 dni.
def test_korekta_po_kontroli_ma_30_dni_od_protokolu(k: Kontekst) -> None:
    wynik = usluga_korekta.korekta_dokumentow(k, _dane(przyczyna=PrzyczynaKorekty.KONTROLA))
    assert _dzien_terminu(wynik, TERMIN_PO_KONTROLI) == date(2027, 4, 2)
    assert wynik.termin(TERMIN) is None


# C-05: prawomocna decyzja i zawiadomienie mają termin 7 dni od swojego dnia.
@pytest.mark.parametrize("przyczyna", [PrzyczynaKorekty.DECYZJA, PrzyczynaKorekty.ZAWIADOMIENIE])
def test_decyzja_i_zawiadomienie_maja_7_dni(k: Kontekst, przyczyna: PrzyczynaKorekty) -> None:
    wynik = usluga_korekta.korekta_dokumentow(k, _dane(przyczyna=przyczyna))
    assert _dzien_terminu(wynik, TERMIN) == date(2027, 3, 10)


# C-06: zmiana tylko w deklaracji przy niezmienionej podstawie wymaga korekty bez raportu.
def test_zmiana_tylko_w_deklaracji_bez_raportu(k: Kontekst) -> None:
    wynik = usluga_korekta.korekta_dokumentow(k, _dane(roznica=None, tylko_deklaracja=True))
    assert wynik.ustalenie("korekta_wymagana").wartosc is True
    assert wynik.ustalenie("raport_korygujacy").wartosc is False


# Bez zmiany podstawy nieprawidłowość dotyczy innych danych raportu (art. 41 ust. 6), więc powod to ta różnica.
def test_bez_zmiany_podstawy_powod_mowi_o_innych_danych(k: Kontekst) -> None:
    wynik = usluga_korekta.korekta_dokumentow(k, _dane(roznica=None))
    assert wynik.ustalenie("korekta_wymagana").wartosc is True
    assert wynik.ustalenie("korekta_wymagana").opis == "Nieprawidłowość dotyczy innych danych niż podstawa wymiaru."


# C-07: obniżenia zadeklarowanej podstawy nie da się skorygować, program odmawia z polem formularza.
def test_obnizenie_zadeklarowanej_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as odmowa:
        usluga_korekta.korekta_dokumentow(k, _dane(obnizenie=True, deklarowana=True))
    assert odmowa.value.kod == "zus.deklarowana_bez_korekty"
    assert odmowa.value.pole == "obnizenie_deklarowanej"


# C-08: najstarszy dzień w przepisach, różnica 100 zł, termin 7 dni.
def test_najstarszy_dzien_przepisow_ma_7_dni(k: Kontekst) -> None:
    wynik = usluga_korekta.korekta_dokumentow(k, _dane(dzien=date(2025, 2, 7), roznica=Decimal("100")))
    assert _dzien_terminu(wynik, TERMIN) == date(2025, 2, 14)


def test_znak_roznicy_nie_zmienia_wyniku(k: Kontekst) -> None:
    dodatnia = usluga_korekta.korekta_dokumentow(k, _dane(roznica=Decimal("2.21")))
    ujemna = usluga_korekta.korekta_dokumentow(k, _dane(roznica=Decimal("-2.21")))
    assert ujemna.ustalenie("korekta_wymagana").wartosc is dodatnia.ustalenie("korekta_wymagana").wartosc
    assert ujemna.ustalenie("raport_korygujacy").wartosc is dodatnia.ustalenie("raport_korygujacy").wartosc
    assert _dzien_terminu(ujemna, TERMIN) == _dzien_terminu(dodatnia, TERMIN) == date(2027, 3, 10)


# Terminy: ostatni dzień wypada w dzień wolny albo w sobotę, wtedy termin przechodzi na następny dzień roboczy
# (art. 57 § 4 KPA przez art. 123 SUS). Oczekiwane dni liczy się z kalendarza, nie z programu.
@pytest.mark.parametrize(
    ("dzien", "oczekiwany"),
    [
        # Ostatni dzień 7-dniowego terminu: 3.03.2027 plus 7 dni, wtorek 10.03.2027.
        (date(2027, 3, 3), date(2027, 3, 10)),
        # Dzień po nim: termin przesuwa się razem ze zdarzeniem, o jeden dzień.
        (date(2027, 3, 4), date(2027, 3, 11)),
        # Ostatni dzień wypada w sobotę 13.03.2027, termin przechodzi na poniedziałek 15.03.2027.
        (date(2027, 3, 6), date(2027, 3, 15)),
        # Ostatni dzień wypada w święto 3 maja 2027 (poniedziałek), termin przechodzi na wtorek 4.05.2027.
        (date(2027, 4, 26), date(2027, 5, 4)),
    ],
)
def test_termin_korekty_z_przesunieciem_na_dzien_roboczy(k: Kontekst, dzien: date, oczekiwany: date) -> None:
    wynik = usluga_korekta.korekta_dokumentow(k, _dane(dzien=dzien))
    assert _dzien_terminu(wynik, TERMIN) == oczekiwany


# Termin po kontroli: 30 dni od protokołu w niedzielę 4.04.2027 przechodzi na poniedziałek 5.04.2027 (art. 57 § 4 KPA).
def test_termin_po_kontroli_przesuwa_sie_z_niedzieli(k: Kontekst) -> None:
    wynik = usluga_korekta.korekta_dokumentow(k, _dane(przyczyna=PrzyczynaKorekty.KONTROLA, dzien=date(2027, 3, 5)))
    assert _dzien_terminu(wynik, TERMIN_PO_KONTROLI) == date(2027, 4, 5)


# Dni 10 i 11.10.2026 to sobota i niedziela, 7 dni wypada w weekend i przechodzi na poniedziałek 12.10.2026.
@pytest.mark.parametrize("dzien", [date(2026, 10, 3), date(2026, 10, 4)])
def test_termin_w_weekend_przechodzi_na_poniedzialek(k: Kontekst, dzien: date) -> None:
    wynik = usluga_korekta.korekta_dokumentow(k, _dane(dzien=dzien))
    assert _dzien_terminu(wynik, TERMIN) == date(2026, 10, 12)
