"""Obciążenia udziałów: koniec zastawu, liczba ponad stan, nakładanie okien i zdanie na liście. Dane są fikcyjne.

Wartości oczekiwane są przepisane z opisu kroku, a nie liczone funkcjami testowanymi. Objęcie udziałów idzie
przed początkiem reguły struktury kapitału, więc test nie potrzebuje zapisanego kapitału.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_ksiega_udzialow import (
    DodajUdzialowca,
    ObejmijUdzialy,
    ObjecieUdzialow,
    PokazWspolnikow,
)
from eliczydlo.moduly.rdzen.dane_obciazenia import Obciazenie, ZakonczObciazenie, ZapiszObciazenie
from eliczydlo.moduly.rdzen.usluga_ksiega_udzialow import (
    dodaj_udzialowca,
    lista_wspolnikow,
    obejmij_udzialy,
)
from eliczydlo.moduly.rdzen.usluga_obciazenia import (
    obciazenia_na_dzien,
    zakoncz_obciazenie,
    zapisz_obciazenie,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

_CECHY_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.ZWOLNIONY,
)
# Przed początkiem reguły struktury kapitału, więc objęcie nie wymaga zapisanego kapitału.
_DAWNY_DZIEN = date(2023, 1, 1)
_OD = date(2027, 3, 1)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "obciazenia.sqlite")
    firma = Firma(
        id="firma-obciazenia",
        nazwa="Przykładowa spółka",
        okresy=(OkresCech(okno=Okno(od=date(2023, 1, 1), do=None), cechy=_CECHY_ZOO),),
    )
    zegar = Zegar(staly=datetime(2026, 7, 1, 12, 0, tzinfo=WARSZAWA))
    yield replace(kontekst_testowy(conn), przepisy=wczytaj(), firma=firma, zegar=zegar)
    conn.close()


def _wspolnik_z_udzialami(k: Kontekst, nazwa: str, liczba: int) -> int:
    udzialowiec_id = dodaj_udzialowca(
        k,
        DodajUdzialowca(nazwa=nazwa, osoba_fizyczna=False, osoba_id=None, adres="ul. Testowa 1"),
    )
    obejmij_udzialy(
        k,
        ObejmijUdzialy(
            dzien=_DAWNY_DZIEN,
            jeden_udzial_na_wspolnika=False,
            pozycje=(
                ObjecieUdzialow(
                    udzialowiec_id=udzialowiec_id,
                    liczba=liczba,
                    wartosc_nominalna=Decimal("50"),
                    cena_objecia=Decimal("50"),
                    glosow_na_udzial=1,
                    mnoznik_dywidendy=Decimal("1"),
                    uprzywilejowanie_likwidacja=False,
                ),
            ),
        ),
    )
    return udzialowiec_id


def _zastaw(udzialowiec_id: int, liczba: int, od: date = _OD) -> ZapiszObciazenie:
    return ZapiszObciazenie(
        udzialowiec_id=udzialowiec_id,
        rodzaj=Obciazenie.ZASTAW,
        na_rzecz="Bank Testowy",
        liczba=liczba,
        prawo_glosu=False,
        od=od,
    )


def test_koniec_zastawu_ostatnim_dniem_zostaje_w_oknie_a_nastepnego_dnia_go_nie_ma(k: Kontekst) -> None:
    wspolnik = _wspolnik_z_udzialami(k, "Anna Testowa", 60)
    zapisz_obciazenie(k, _zastaw(wspolnik, 10))
    (stan,) = obciazenia_na_dzien(k, _OD)

    zakoncz_obciazenie(k, ZakonczObciazenie(id=stan.id, ostatni_dzien=date(2027, 3, 31)))

    (po_koncu,) = obciazenia_na_dzien(k, date(2027, 3, 31))
    assert po_koncu.okno == Okno(od=date(2027, 3, 1), do=date(2027, 3, 31))
    assert obciazenia_na_dzien(k, date(2027, 4, 1)) == ()


def test_koniec_przed_poczatkiem_odmawia_a_dzien_poczatku_jest_dozwolony(k: Kontekst) -> None:
    wspolnik = _wspolnik_z_udzialami(k, "Anna Testowa", 60)
    zapisz_obciazenie(k, _zastaw(wspolnik, 10))
    (stan,) = obciazenia_na_dzien(k, _OD)

    with pytest.raises(Odmowa) as blad:
        zakoncz_obciazenie(k, ZakonczObciazenie(id=stan.id, ostatni_dzien=date(2027, 2, 28)))
    assert blad.value.kod == "rdzen.obciazenie_koniec_przed"

    zakoncz_obciazenie(k, ZakonczObciazenie(id=stan.id, ostatni_dzien=_OD))
    assert len(obciazenia_na_dzien(k, _OD)) == 1
    assert obciazenia_na_dzien(k, date(2027, 3, 2)) == ()


def test_zakonczone_obciazenie_nie_konczy_sie_drugi_raz(k: Kontekst) -> None:
    wspolnik = _wspolnik_z_udzialami(k, "Anna Testowa", 60)
    zapisz_obciazenie(k, _zastaw(wspolnik, 10))
    (stan,) = obciazenia_na_dzien(k, _OD)
    zakoncz_obciazenie(k, ZakonczObciazenie(id=stan.id, ostatni_dzien=date(2027, 3, 31)))

    with pytest.raises(Odmowa) as blad:
        zakoncz_obciazenie(k, ZakonczObciazenie(id=stan.id, ostatni_dzien=date(2027, 3, 20)))
    assert blad.value.kod == "rdzen.obciazenie_nie_ma"


@pytest.mark.parametrize(
    ("liczba", "od", "przechodzi"),
    [
        (60, _OD, True),
        (61, _OD, False),
        # Przed dniem objęcia wspólnik nie miał udziałów, więc każda liczba jest ponad stan.
        (10, date(2022, 12, 31), False),
    ],
)
def test_liczba_ponad_stan_odmawia(k: Kontekst, liczba: int, od: date, przechodzi: bool) -> None:
    wspolnik = _wspolnik_z_udzialami(k, "Anna Testowa", 60)
    zastaw = _zastaw(wspolnik, liczba, od)
    if przechodzi:
        zapisz_obciazenie(k, zastaw)
        assert len(obciazenia_na_dzien(k, od)) == 1
    else:
        with pytest.raises(Odmowa) as blad:
            zapisz_obciazenie(k, zastaw)
        assert blad.value.kod == "rdzen.za_malo_udzialow"
        assert obciazenia_na_dzien(k, od) == ()


def test_dwa_zastawy_tego_samego_banku_nie_moga_sie_nakladac(k: Kontekst) -> None:
    wspolnik = _wspolnik_z_udzialami(k, "Anna Testowa", 60)
    zapisz_obciazenie(k, _zastaw(wspolnik, 10))

    with pytest.raises(Odmowa) as blad:
        zapisz_obciazenie(k, _zastaw(wspolnik, 5, date(2027, 4, 1)))
    assert blad.value.kod == "baza.okno_naklada_sie"


def test_lista_wspolnikow_pokazuje_zdanie_o_zastawie(k: Kontekst) -> None:
    wspolnik = _wspolnik_z_udzialami(k, "Anna Testowa", 60)
    zapisz_obciazenie(k, _zastaw(wspolnik, 10))

    lista = lista_wspolnikow(k, PokazWspolnikow(dzien=date(2027, 3, 15)))

    assert lista.obciazenia == (
        "Anna Testowa: zastaw na 10 udziałach, odbiorca: Bank Testowy, od 01.03.2027.",
    )
