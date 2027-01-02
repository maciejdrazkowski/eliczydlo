"""Zgłoszenia WOT i robotyzacji w usłudze: odmowy z planu N02-4-5 (B6 i zły PESEL) oraz zapis poprawnego zgłoszenia."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_ulgi_firmy
from eliczydlo.moduly.pit.dane_ulgi_firmy import ZgloszenieRobotyzacja, ZgloszenieWot, Wielkosc, Zolnierz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zgloszenia.sqlite")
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


# PESEL z poprawną sumą kontrolną i zły, z cyfrą kontrolną, która się nie zgadza.
PESEL_DOBRY = "44051401458"
PESEL_ZLY = "12345678901"


def _robotyzacja(rok: int, koszty_wylaczone: str) -> ZgloszenieRobotyzacja:
    return ZgloszenieRobotyzacja(
        rok=rok,
        wspolnik_id=None,
        koszty=Decimal("200000"),
        koszty_wylaczone=Decimal(koszty_wylaczone),
        zwrocone_lub_odliczone=Decimal("0"),
        w_dochodzie_zwolnionym=Decimal("0"),
        udzial_licznik=None,
        udzial_mianownik=None,
    )


def _wot(pesel: str) -> ZgloszenieWot:
    zolnierz = Zolnierz(
        pesel=pesel,
        sluzba_od=date(2023, 12, 31),
        sluzba_do=None,
        zatrudniony_od=date(2026, 1, 1),
        zatrudniony_do=None,
        placa_co_najmniej_minimalna=True,
        wspolnik_spolki=False,
    )
    return ZgloszenieWot(
        rok=2026,
        wspolnik_id=None,
        wielkosc=Wielkosc.INNA,
        pozycje=(zolnierz,),
        udzial_licznik=None,
        udzial_mianownik=None,
    )


# B6: od 2027 r. nie ma wyłączeń, więc niezerowe koszty bez prawa do ulgi odmawiają.
def test_b6_robotyzacja_2027_z_wylaczeniami_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _robotyzacja(2027, "50000"))
    assert blad.value.kod == "pit.robotyzacja_bez_wylaczen"
    assert blad.value.pole == "koszty_wylaczone"


def test_robotyzacja_2027_z_zerem_zapisuje_sie(k: Kontekst) -> None:
    k = _jdg(k)
    assert usluga_ulgi_firmy.zglos_ulge(k, _robotyzacja(2027, "0")).id > 0


def test_robotyzacja_2026_z_wylaczeniami_zapisuje_sie(k: Kontekst) -> None:
    k = _jdg(k)
    assert usluga_ulgi_firmy.zglos_ulge(k, _robotyzacja(2026, "50000")).id > 0


def test_wot_zly_pesel_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _wot(PESEL_ZLY))
    assert blad.value.kod == "pit.wot_zly_pesel"
    assert blad.value.pole == "pozycje.0.pesel"


def test_wot_dobry_pesel_zapisuje_sie(k: Kontekst) -> None:
    k = _jdg(k)
    assert usluga_ulgi_firmy.zglos_ulge(k, _wot(PESEL_DOBRY)).id > 0
