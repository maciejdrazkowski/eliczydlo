"""Informacja o Małym ZUS Plus, termin informacji i ręczne składki: przykłady T-05, T-11, T-13 z kroku N07-1-7.

Oczekiwane wartości są przepisane z tabeli przykładów kroku, a nie liczone funkcjami testowanymi.
Dane są fikcyjne. Zegar testowy to 2.01.2027.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.zus.dane_kartoteka import RodzajSkladki
from eliczydlo.moduly.zus.usluga_reczna import ZapiszSkladkeReczna, podglad_zapisz_skladke_reczna
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "mzp_informacja.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma)
    conn.close()


# T-05: informacja za styczeń 2027, 20.02.2027 to sobota, więc termin przechodzi na 22.02.2027.
def test_t05_termin_informacji_za_styczen_przechodzi_na_poniedzialek(przepisy: ZbiorPrzepisow) -> None:
    assert przepisy.termin("zus.termin_informacji_mzp", date(2027, 1, 31)).dzien == date(2027, 2, 22)


# T-11: MZP od 05.2027, termin 20.06.2027 to niedziela, więc przechodzi na 21.06.2027.
def test_t11_termin_informacji_od_maja_przechodzi_na_poniedzialek(przepisy: ZbiorPrzepisow) -> None:
    assert przepisy.termin("zus.termin_informacji_mzp", date(2027, 5, 31)).dzien == date(2027, 6, 21)


# T-13: rodzaj FP_FS nie wpisuje się ręcznie, a to sprawdzenie idzie przed dostępem do bazy.
def test_t13_fp_fs_wpisany_recznie_to_odmowa(k: Kontekst) -> None:
    p = ZapiszSkladkeReczna(
        osoba_id=1, wspolnik_id=None, miesiac=Okres.miesiac(2027, 1), rodzaj=RodzajSkladki.FP_FS, kwota=_kwota(),
    )
    with pytest.raises(Odmowa) as blad:
        podglad_zapisz_skladke_reczna(k, p)
    assert blad.value.kod == "zus.reczna_fp_fs"


# T-13: osoba i wspólnik razem to odmowa, bo wpis ma jednego adresata.
def test_t13_osoba_i_wspolnik_razem_to_odmowa(k: Kontekst) -> None:
    p = ZapiszSkladkeReczna(
        osoba_id=1, wspolnik_id=2, miesiac=Okres.miesiac(2027, 1), rodzaj=RodzajSkladki.SPOLECZNE, kwota=_kwota(),
    )
    with pytest.raises(Odmowa) as blad:
        podglad_zapisz_skladke_reczna(k, p)
    assert blad.value.kod == "zus.reczna_czyja"


def _kwota() -> object:
    from decimal import Decimal

    return Decimal("100.00")
