"""Usługa obowiązków rdzenia: zapis kwot roku, wpłaty, złożenie wykazu i pozycje zobowiązań (N10-2-2).

Scenariusz z opisu kroku jest w jednej bazie i w kolejności: 900 zł, wpłata 400 zł, wpłata 500 zł i złożenie.
Odsetki po terminie nie są tu sprawdzane, bo wymagają faktów odsetek, których atrapa nie ma.
Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_obowiazki, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_obowiazki import OplataRodzaju, RodzajKorzystania, SprawdzSrodowisko, ZapiszZlozenieSrodowiska
from eliczydlo.moduly.rdzen.dane_wplata_podatku import PodatekWplaty, ZapiszWplatePodatku
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata
from eliczydlo.moduly.rdzen.usluga_wplata_podatku import zapisz_wplate_podatku
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.silnik.zobowiazanie import Zobowiazanie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.moduly.obowiazki_przepisy import PrzepisyObowiazkow

GAZY = RodzajKorzystania.GAZY_I_PYLY
ODPADY = RodzajKorzystania.SKLADOWANIE_ODPADOW
MARZEC_2027 = Okres.miesiac(2027, 3)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "obowiazki_usluga.sqlite")
    # 31.03.2027 to termin opłaty za 2026 rok i dzień, na który liczy się dług bez odsetek.
    zegar = Zegar(datetime(2027, 3, 31, 12, 0, tzinfo=WARSZAWA))
    yield replace(kontekst_testowy(conn), przepisy=PrzepisyObowiazkow(), zegar=zegar)
    conn.close()


def _zapisz(k: Kontekst, rok: int, *oplaty: OplataRodzaju, prog: str | None = None) -> None:
    usluga_obowiazki.zapisz_srodowisko(
        k,
        SprawdzSrodowisko(rok=rok, oplaty=oplaty, prog_uchwaly=None if prog is None else Decimal(prog)),
    )


def _oplata(rodzaj: RodzajKorzystania, kwota: str) -> OplataRodzaju:
    return OplataRodzaju(rodzaj=rodzaj, kwota=Decimal(kwota))


def _wplata(k: Kontekst, dzien: date, kwota: str, rok: int = 2026) -> None:
    # Kolumna okresu w bazie przyjmuje tylko RRRR-MM, więc roczną opłatę wpisuje się na ostatni miesiąc roku.
    usluga_zapisy.zapisz_wplate(
        k,
        NowaWplata(rodzaj="srodowisko", data=dzien, okres=f"{rok}-12", kwota=Decimal(kwota)),
    )


def _zlozenie(k: Kontekst, dzien: date, rok: int = 2026) -> None:
    usluga_obowiazki.zapisz_zlozenie_srodowiska(k, ZapiszZlozenieSrodowiska(rok=rok, dzien_zlozenia=dzien))


def _pozycje(k: Kontekst) -> tuple[Zobowiazanie, ...]:
    return usluga_obowiazki.zobowiazania_srodowisko(k, MARZEC_2027)


def test_zapis_900_daje_pozycje_do_zaplaty_z_terminem_31_marca(k: Kontekst) -> None:
    _zapisz(k, 2026, _oplata(GAZY, "900"))
    (pozycja,) = _pozycje(k)
    assert pozycja.nazwa == "Opłata za środowisko za 2026"
    assert pozycja.kwota == Decimal("900")
    assert pozycja.zostalo == Decimal("900")
    assert pozycja.termin.dzien == date(2027, 3, 31)
    assert pozycja.encja_id == "2026"
    assert pozycja.zalatwiono is None


def test_wplata_400_zostawia_do_zaplaty_500(k: Kontekst) -> None:
    _zapisz(k, 2026, _oplata(GAZY, "900"))
    _wplata(k, date(2027, 3, 10), "400")
    (pozycja,) = _pozycje(k)
    assert pozycja.zostalo == Decimal("500")


def test_wplata_500_i_zlozenie_zamykaja_sprawe_z_data_wplaty(k: Kontekst) -> None:
    # Ciąg z opisu: 900 zł, potem wpłata 400 zł, a teraz wpłata 500 zł 30.03 i złożenie 29.03.
    _zapisz(k, 2026, _oplata(GAZY, "900"))
    _wplata(k, date(2027, 3, 10), "400")
    _wplata(k, date(2027, 3, 30), "500")
    _zlozenie(k, date(2027, 3, 29))
    (pozycja,) = _pozycje(k)
    assert pozycja.zostalo == Decimal("0")
    # Sprawa jest załatwiona dopiero po zapłacie i złożeniu, czyli w dniu późniejszym z nich.
    assert pozycja.zalatwiono == date(2027, 3, 30)


def test_zapis_500_daje_wykaz_bez_kwoty(k: Kontekst) -> None:
    _zapisz(k, 2026, _oplata(GAZY, "500"))
    (pozycja,) = _pozycje(k)
    assert pozycja.nazwa == "Wykaz opłat za środowisko za 2026"
    assert pozycja.kwota is None
    assert pozycja.zostalo is None


def test_zapis_50_nie_daje_pozycji(k: Kontekst) -> None:
    _zapisz(k, 2026, _oplata(GAZY, "50"))
    assert _pozycje(k) == ()


def test_ponowny_zapis_roku_zastepuje_poprzednie_kwoty(k: Kontekst) -> None:
    _zapisz(k, 2026, _oplata(GAZY, "900"))
    _zapisz(k, 2026, _oplata(GAZY, "500"))
    (pozycja,) = _pozycje(k)
    assert pozycja.kwota is None
    assert pozycja.nazwa == "Wykaz opłat za środowisko za 2026"


def test_zapis_roku_z_progiem_ponad_dozwolony_nie_zapisuje_nic(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, _oplata(GAZY, "1000"), _oplata(ODPADY, "100"), prog="1200.01")
    assert blad.value.kod == "rdzen.prog_srodowiska_za_wysoki"
    assert usluga_zapisy.kwoty_wpisane(k, "srodowisko", Okres.rok(2026)) == ()


def test_zapis_z_progiem_zero_nie_zapisuje_nic(k: Kontekst) -> None:
    # Przypadek z recenzji: uchwała z progiem 0 zł przy gazach 500 zł jest odmową przed zapisem.
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, _oplata(GAZY, "500"), prog="0")
    assert blad.value.kod == "rdzen.prog_srodowiska_za_niski"
    assert usluga_zapisy.kwoty_wpisane(k, "srodowisko", Okres.rok(2026)) == ()


def test_wplata_srodowiska_przez_operacje_zamyka_dlug(k: Kontekst) -> None:
    # Przypadek z recenzji: opłata 2026 za gazy 900 zł, przelew 900 zł z 20.03.2027 i wykaz złożony 20.03.2027.
    _zapisz(k, 2026, _oplata(GAZY, "900"))
    zapisz_wplate_podatku(
        k,
        ZapiszWplatePodatku(
            rodzaj=PodatekWplaty.SRODOWISKO,
            okres=Okres.rok(2026),
            data=date(2027, 3, 20),
            kwota=Decimal("900"),
            zwrot=False,
            wspolnik_id=None,
            uwagi=None,
        ),
    )
    _zlozenie(k, date(2027, 3, 20))
    (pozycja,) = _pozycje(k)
    assert pozycja.zostalo == Decimal("0")
    assert pozycja.zalatwiono == date(2027, 3, 20)


def test_odmowa_z_zapisanych_kwot_trafia_do_powodu_braku_kwoty(k: Kontekst) -> None:
    # Kwoty zapisane mimo złego progu (np. przed zmianą przepisu) nie dają kwoty, tylko odmowę z pozycji.
    usluga_zapisy.wpisz_kwote(k, "srodowisko", "gazy_i_pyly", Okres.rok(2026), Decimal("1000"), "użytkownik")
    usluga_zapisy.wpisz_kwote(k, "srodowisko", "prog_uchwaly", Okres.rok(2026), Decimal("1200.01"), "użytkownik")
    (pozycja,) = _pozycje(k)
    assert pozycja.kwota is None
    assert pozycja.zostalo is None
    assert pozycja.powod_braku_kwoty is not None
    assert pozycja.powod_braku_kwoty.kod == "rdzen.prog_srodowiska_za_wysoki"


def test_zlozenie_z_dniem_po_dzisiejszym_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa):
        _zlozenie(k, date(2027, 4, 1))


def test_pozycje_poza_okresem_terminu_nie_ma(k: Kontekst) -> None:
    _zapisz(k, 2026, _oplata(GAZY, "900"))
    assert usluga_obowiazki.zobowiazania_srodowisko(k, Okres.miesiac(2027, 4)) == ()
