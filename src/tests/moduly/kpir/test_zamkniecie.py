"""Zamknięcie i otwarcie miesiąca KPiR (N03-1-3): przykłady U3-1 do U3-6 z opisu kroku.

Każdy przykład ma osobny test z kodem odmowy z opisu. Zegar ustawia dzień testu, bo zamknięcie wymaga,
żeby miesiąc się skończył. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.kpir import usluga_ksiega, usluga_spis, usluga_wpis
from eliczydlo.moduly.kpir.dane_ksiega import OtworzMiesiac, ZamknijMiesiac
from eliczydlo.moduly.kpir.dane_spis import RodzajSpisu, ZapiszSpis
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.moduly.kpir.dane_wpis import KolumnaKpir, KwotaWpisu, OznaczenieWpisu, RodzajDowodu, ZapiszWpis, ZrodloWpisu
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    # Firma od 1.01.2027, żeby styczeń był pierwszym miesiącem KPiR. Inaczej zamknięcie odmawiałoby grudnia 2026.
    conn = baza_testowa(tmp_path / "zamkniecie.sqlite")
    yield replace(_firma_od(kontekst_testowy(conn), date(2027, 1, 1)), przepisy=wczytaj())
    conn.close()


def _o_dniu(k: Kontekst, dzien: date) -> Kontekst:
    """Ten sam kontekst, ale z zegarem ustawionym na południe podanego dnia."""
    return replace(k, zegar=Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, tzinfo=UTC)))


def _firma_od(k: Kontekst, od: date) -> Kontekst:
    """Kontekst firmy, która prowadzi KPiR dopiero od dnia `od`."""
    cechy = Cechy(
        forma=Forma.JDG,
        ksiega=Ksiega.KPIR,
        opodatkowanie=Opodatkowanie.SKALA,
        vat=StatusVat.ZWOLNIONY,
    )
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=od, do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _zamknij(k: Kontekst, rok: int, miesiac: int) -> int:
    with transakcja(k.conn):
        return usluga_ksiega.zamknij_miesiac(k, ZamknijMiesiac(Okres.miesiac(rok, miesiac)))


def _otworz(k: Kontekst, rok: int, miesiac: int) -> int:
    with transakcja(k.conn):
        return usluga_ksiega.otworz_miesiac(k, OtworzMiesiac(Okres.miesiac(rok, miesiac), "Poprawka po kontroli"))


def _spis_otwierajacy(k: Kontekst, dzien: date, rodzaj: RodzajSpisu = RodzajSpisu.POCZATEK_ROKU) -> None:
    """Spis pusty, który otwiera rok albo firmę. Bez niego zamknięcie pierwszego miesiąca odmawia."""
    with transakcja(k.conn):
        usluga_spis.zapisz_spis(
            k,
            ZapiszSpis(
                rodzaj=rodzaj,
                dzien=dzien,
                zakonczono=dzien,
                po_cenach_nabycia=False,
                pozycje=(),
                spis_pusty=True,
                pomniejszenie_22p=Decimal(0),
                pomniejszenie_niezaplacone=Decimal(0),
                koryguje_id=None,
                powod=None,
            ),
        )


def _wpis(dzien: date) -> ZapiszWpis:
    return ZapiszWpis(
        data_ujecia=dzien,
        opis="Zakup blachy",
        kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("100.00")),),
        numer_ksef=None,
        numer_dowodu="FV 1/2027",
        kontrahent_identyfikator="PL1234567890",
        kontrahent_nazwa=None,
        kontrahent_adres=None,
        w_tym_natura=None,
        opis_br=None,
        uwagi=None,
        oznaczenie=OznaczenieWpisu.ZWYKLY,
        rodzaj_dowodu=RodzajDowodu.FAKTURA,
        zrodlo=ZrodloWpisu.RECZNY,
        zrodlo_id=None,
    )


def _odmowa_przy(funkcja: Callable[[], object]) -> str:
    """Kod odmowy, jaki zgłasza wywołanie, które ma się nie udać."""
    with pytest.raises(Odmowa) as blad:
        funkcja()
    return blad.value.kod


def test_u3_1_zapis_w_zamknietym_styczniu_odmawia_okresem_zamknietym(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 2, 15))
    _spis_otwierajacy(k, date(2027, 1, 1))
    _zamknij(k, 2027, 1)
    with pytest.raises(Odmowa) as blad:
        with transakcja(k.conn):
            usluga_wpis.dopisz_wpis(k, _wpis(date(2027, 1, 15)))
    assert blad.value.kod == "baza.okres_zamkniety"


def test_u3_2_firma_od_maja_zamknieta_do_grudnia_nie_ma_zaleglych_miesiecy(k: Kontekst) -> None:
    k = _o_dniu(_firma_od(k, date(2027, 5, 1)), date(2028, 1, 10))
    _spis_otwierajacy(k, date(2027, 5, 1), RodzajSpisu.ROZPOCZECIE)
    for miesiac in range(5, 13):
        _zamknij(k, 2027, miesiac)
    assert usluga_ksiega.miesiace_niezamkniete(k, 2027) == ()


def test_u3_3_zamkniecie_marca_przy_otwartym_lutym_odmawia_poprzednim(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 4, 5))
    assert _odmowa_przy(lambda: _zamknij(k, 2027, 3)) == "kpir.poprzedni_otwarty"


def test_u3_4_otwarcie_stycznia_przy_zamknietym_lutym_odmawia_pozniejszym(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 3, 5))
    _spis_otwierajacy(k, date(2027, 1, 1))
    _zamknij(k, 2027, 1)
    _zamknij(k, 2027, 2)
    assert _odmowa_przy(lambda: _otworz(k, 2027, 1)) == "kpir.pozniejszy_zamkniety"


def test_u3_5_zamkniecie_biezacego_miesiaca_odmawia_trwaniem(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 1, 15))
    assert _odmowa_przy(lambda: _zamknij(k, 2027, 1)) == "kpir.miesiac_trwa"


def test_u3_6_drugie_zamkniecie_otwarcie_otwartego_i_miesiac_przed_startem(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 2, 10))
    _spis_otwierajacy(k, date(2027, 1, 1))
    _zamknij(k, 2027, 1)
    assert _odmowa_przy(lambda: _zamknij(k, 2027, 1)) == "kpir.miesiac_juz_zamkniety"
    assert _odmowa_przy(lambda: _otworz(k, 2027, 2)) == "kpir.miesiac_nie_zamkniety"
    przed_startem = _o_dniu(_firma_od(k, date(2027, 5, 1)), date(2027, 6, 10))
    assert _odmowa_przy(lambda: _zamknij(przed_startem, 2027, 1)) == "kpir.miesiac_bez_ksiegi"


def test_bez_spisu_poczatkowego_zamkniecie_odmawia_czytelnie(k: Kontekst) -> None:
    # Księga bez spisu otwierającego rok, na przykład przeniesiona bez spisu, nie zamyka stycznia.
    # Odmowa mówi, co zrobić, a po zapisaniu spisu z wartością zero zamknięcie przechodzi.
    k = _o_dniu(k, date(2027, 2, 10))
    with pytest.raises(Odmowa) as blad:
        _zamknij(k, 2027, 1)
    assert blad.value.kod == "kpir.brak_spisu_poczatkowego"
    assert blad.value.co_dalej == "Zapisz go, także gdy wartość to zero."
    _spis_otwierajacy(k, date(2027, 1, 1))
    assert _zamknij(k, 2027, 1) > 0
