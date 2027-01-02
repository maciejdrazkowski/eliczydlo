"""Zapłata i deklaracja PCC: usługa zapłaty, raty, oznaczenie złożenia i zobowiązania.

Wartości liczone ręcznie z opisu kroku N10-2-9: zakup 4000 zł daje 80 zł, 5000 zł daje 100 zł, 6000 zł daje 120 zł,
termin czynności to 14 dni po dniu czynności, a zbiorcza deklaracja za marzec ma termin 7.04.2027.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.ordynacja import usluga_decyzja
from eliczydlo.moduly.pcc import usluga, usluga_zaplata
from eliczydlo.moduly.pcc.dane import CofnijZbiorcza, Rodzaj, WybierzZbiorcza, WycofajCzynnosc, ZapiszCzynnosc
from eliczydlo.moduly.pcc.dane_zaplata import (
    CofnijDeklaracjePcc,
    CofnijZaplatePcc,
    CzescZaplaty,
    ZapiszDeklaracjePcc,
    ZapiszZaplatePcc,
)
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.silnik.zobowiazanie import PodatekPrzedawnienia
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
WARSZAWA = ZoneInfo("Europe/Warsaw")
MARZEC = Okres.miesiac(2027, 3)
KWIECIEN = Okres.miesiac(2027, 4)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "zaplata.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    zegar = Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA))
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, zegar=zegar)


def _zapis(k: Kontekst, dzien: date, wartosc: str) -> int:
    wynik = usluga.zapisz_czynnosc(k, ZapiszCzynnosc(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, dzien, Decimal(wartosc)))
    return wynik.czynnosc.id


def _trzy_zakupy(k: Kontekst) -> tuple[int, int, int]:
    return (
        _zapis(k, date(2027, 3, 1), "4000.00"),
        _zapis(k, date(2027, 3, 5), "5000.00"),
        _zapis(k, date(2027, 3, 10), "6000.00"),
    )


def _zaplac(k: Kontekst, dzien: date, *czesci: tuple[int, str]) -> None:
    polecenie = ZapiszZaplatePcc(
        data=dzien,
        czesci=tuple(CzescZaplaty(czynnosc_id, Decimal(kwota)) for czynnosc_id, kwota in czesci),
        wspolnik_id=None,
        uwagi=None,
    )
    usluga_zaplata.zapisz_zaplate(k, polecenie)


# Przyjęcie 1: zapłata idzie przez rdzen jako wpłata `pcc:<czynność>` i zdejmuje resztę.
def test_zaplata_idzie_do_wplat_czynnosci_i_zdejmuje_reszte(k: Kontekst) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")
    _zaplac(k, date(2027, 3, 10), (czynnosc, "80.00"))
    wplaty = usluga_zapisy.wplaty(k, f"pcc:{czynnosc}", 2027)
    assert [(w.kwota, w.okres, w.osoba_id) for w in wplaty] == [(Decimal("80.00"), "2027-03", None)]
    stan = usluga_zaplata.stan(k, czynnosc)
    assert stan.podatek == Decimal("80.00")
    assert stan.zaplacono == Decimal("80.00")
    assert stan.zostalo == Decimal(0)
    assert stan.ostatnia_wplata == date(2027, 3, 10)


# Przyjęcie 1: ta sama czynność dwa razy w jednym poleceniu to odmowa, a nic nie zostaje zapisane.
def test_ta_sama_czynnosc_dwa_razy_to_odmowa_bez_zapisu(k: Kontekst) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")
    with pytest.raises(Odmowa) as blad:
        _zaplac(k, date(2027, 3, 10), (czynnosc, "40.00"), (czynnosc, "40.00"))
    assert (blad.value.kod, blad.value.pole) == ("pcc.czynnosc_powtorzona", "czesci.1.czynnosc_id")
    assert usluga_zapisy.wplaty(k, f"pcc:{czynnosc}", 2027) == ()


# Przyjęcie 2: wspólnik w zapłacie tam, gdzie płatnik nie jest wspólnikiem, to pcc.pole_nie_dotyczy.
def test_wspolnik_przy_zwyklej_czynnosci_to_pole_nie_dotyczy(k: Kontekst) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")
    polecenie = ZapiszZaplatePcc(
        data=date(2027, 3, 10),
        czesci=(CzescZaplaty(czynnosc, Decimal("80.00")),),
        wspolnik_id="1",
        uwagi=None,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_zaplata.zapisz_zaplate(k, polecenie)
    assert (blad.value.kod, blad.value.pole) == ("pcc.pole_nie_dotyczy", "wspolnik_id")


# Przyjęcie 2: gdy płatnik to wspólnicy solidarnie, wspólnik jest wymagany. Płatnika podmieniamy, bo fixture nie ma spółki.
def test_brak_wspolnika_przy_wspolnikach_solidarnie_to_odmowa(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")
    monkeypatch.setattr(usluga_zaplata, "_platnik_wspolnicy", lambda _czynnosc: True)
    polecenie = ZapiszZaplatePcc(
        data=date(2027, 3, 10),
        czesci=(CzescZaplaty(czynnosc, Decimal("80.00")),),
        wspolnik_id=None,
        uwagi=None,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_zaplata.zapisz_zaplate(k, polecenie)
    assert (blad.value.kod, blad.value.pole) == ("pcc.brak_wspolnika_zaplaty", "wspolnik_id")


# Przyjęcie 3: cofnięcie zapłaty zdejmuje wpłatę z reszty; drugie cofnięcie i obca wpłata to pcc.brak_zaplaty.
def test_cofniecie_zaplaty_wraca_reszte_i_odmawia_drugi_raz(k: Kontekst) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")
    _zaplac(k, date(2027, 3, 10), (czynnosc, "80.00"))
    [wplata] = usluga_zapisy.wplaty(k, f"pcc:{czynnosc}", 2027)
    usluga_zaplata.cofnij_zaplate(k, CofnijZaplatePcc(wplata.id, "pomyłka w dniu"))
    stan = usluga_zaplata.stan(k, czynnosc)
    assert stan.zaplacono == Decimal(0)
    assert stan.zostalo == Decimal("80.00")
    with pytest.raises(Odmowa) as drugi:
        usluga_zaplata.cofnij_zaplate(k, CofnijZaplatePcc(wplata.id, "jeszcze raz"))
    assert drugi.value.kod == "pcc.brak_zaplaty"
    with pytest.raises(Odmowa) as obca:
        usluga_zaplata.cofnij_zaplate(k, CofnijZaplatePcc(999_999, "nie ma takiej"))
    assert obca.value.kod == "pcc.brak_zaplaty"


# Przyjęcie 4a: raty z decyzji odejmują się od podatku przed resztą; nadpłata liczy się z tej obniżonej kwoty.
def test_raty_obnizaja_podatek_i_nadplata_liczy_sie_z_reszty(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")
    monkeypatch.setattr(usluga_decyzja, "objete_decyzja", lambda *_a, **_k: Decimal("30.00"))
    assert usluga_zaplata.stan(k, czynnosc).zostalo == Decimal("50.00")
    with pytest.raises(Odmowa) as nadplata:
        _zaplac(k, date(2027, 3, 10), (czynnosc, "60.00"))
    assert nadplata.value.kod == "pcc.nadplata"
    _zaplac(k, date(2027, 3, 10), (czynnosc, "50.00"))
    assert usluga_zaplata.stan(k, czynnosc).zostalo == Decimal(0)


# Przyjęcie 4a: gdy raty pokrywają cały podatek, reszta wynosi 0 i nie ma wpłat.
def test_raty_pokrywaja_caly_podatek(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")
    monkeypatch.setattr(usluga_decyzja, "objete_decyzja", lambda *_a, **_k: Decimal("80.00"))
    stan = usluga_zaplata.stan(k, czynnosc)
    assert stan.zostalo == Decimal(0)
    assert stan.zaplacono == Decimal(0)


# Przyjęcie 4a: rozbicie rat nieznane to pozycja bez kwoty i z powodem, a nie błąd listy.
def test_podzial_raty_nieznany_daje_pozycje_bez_kwoty(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")

    def nieznany(*_a: object, **_k: object) -> Decimal:
        raise Odmowa("ordynacja.podzial_raty_nieznany", "Nie wiadomo, ile w racie jest podatku.", "Uzupełnij decyzję.")

    monkeypatch.setattr(usluga_decyzja, "objete_decyzja", nieznany)
    stan = usluga_zaplata.stan(k, czynnosc)
    assert stan.podatek == Decimal("80.00")
    assert stan.zostalo is None
    [pozycja] = usluga.zobowiazania(k, MARZEC)
    assert pozycja.kwota is None
    assert pozycja.zostalo is None
    assert pozycja.powod_braku_kwoty is not None
    assert pozycja.powod_braku_kwoty.kod == "ordynacja.podzial_raty_nieznany"


# Przyjęcie 5: dwa pola naraz albo żadne to pcc.deklaracja_jedno_pole.
def test_deklaracja_wymaga_dokladnie_jednego_pola(k: Kontekst) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")
    dzien = date(2027, 3, 20)
    for polecenie in (
        ZapiszDeklaracjePcc(czynnosc_id=czynnosc, miesiac=MARZEC, dzien_zlozenia=dzien),
        ZapiszDeklaracjePcc(czynnosc_id=None, miesiac=None, dzien_zlozenia=dzien),
    ):
        with pytest.raises(Odmowa) as blad:
            usluga_zaplata.zapisz_deklaracje(k, polecenie)
        assert blad.value.kod == "pcc.deklaracja_jedno_pole"


# Przyjęcie 5: deklaracja za czynność zapisuje się pod jej dniem, a za miesiąc bez wyboru zbiorczej to odmowa.
def test_deklaracja_za_czynnosc_i_za_miesiac_bez_wyboru(k: Kontekst) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")
    usluga_zaplata.zapisz_deklaracje(k, ZapiszDeklaracjePcc(czynnosc, None, date(2027, 3, 20)))
    assert usluga_zaplata.stan(k, czynnosc).deklaracja == date(2027, 3, 20)
    with pytest.raises(Odmowa) as bez_wyboru:
        usluga_zaplata.zapisz_deklaracje(k, ZapiszDeklaracjePcc(None, MARZEC, date(2027, 4, 5)))
    assert bez_wyboru.value.kod == "pcc.zbiorcza_nie_wybrana"


# Przyjęcie 5: czynność w zbiorczej nie dostaje osobnej deklaracji, a zbiorczą składa się za miesiąc.
def test_czynnosc_w_zbiorczej_nie_dostaje_osobnej_deklaracji(k: Kontekst) -> None:
    pierwszy, _srodkowy, _ostatni = _trzy_zakupy(k)
    usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    with pytest.raises(Odmowa) as w_zbiorczej:
        usluga_zaplata.zapisz_deklaracje(k, ZapiszDeklaracjePcc(pierwszy, None, date(2027, 4, 5)))
    assert (w_zbiorczej.value.kod, w_zbiorczej.value.pole) == ("pcc.w_zbiorczej", "czynnosc_id")
    usluga_zaplata.zapisz_deklaracje(k, ZapiszDeklaracjePcc(None, MARZEC, date(2027, 4, 5)))


# Przyjęcie 6: cofnięcie oznaczenia, którego nie ma, to pcc.brak_deklaracji; pole zależy od tego, co wpisano.
def test_cofniecie_deklaracji_bez_oznaczenia_to_odmowa(k: Kontekst) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")
    with pytest.raises(Odmowa) as czynnosc_blad:
        usluga_zaplata.cofnij_deklaracje(k, CofnijDeklaracjePcc(czynnosc, None, "pomyłka"))
    assert (czynnosc_blad.value.kod, czynnosc_blad.value.pole) == ("pcc.brak_deklaracji", "czynnosc_id")
    with pytest.raises(Odmowa) as miesiac_blad:
        usluga_zaplata.cofnij_deklaracje(k, CofnijDeklaracjePcc(None, MARZEC, "pomyłka"))
    assert (miesiac_blad.value.kod, miesiac_blad.value.pole) == ("pcc.brak_deklaracji", "miesiac")


# Przyjęcie 7: po zapłacie i deklaracji pozycja zostaje, ma zostało 0 i zalatwiono z późniejszego z tych dni.
def test_pozycja_po_zaplacie_zostaje_z_zalatwiono(k: Kontekst) -> None:
    czynnosc = _zapis(k, date(2027, 3, 1), "4000.00")
    usluga_zaplata.zapisz_deklaracje(k, ZapiszDeklaracjePcc(czynnosc, None, date(2027, 3, 20)))
    _zaplac(k, date(2027, 3, 10), (czynnosc, "80.00"))
    [pozycja] = usluga.zobowiazania(k, MARZEC)
    assert pozycja.kwota == Decimal("80.00")
    assert pozycja.zostalo == Decimal(0)
    assert pozycja.zalatwiono == date(2027, 3, 20)


# Przyjęcie 7: przy podatku 0 zł z terminem wystarcza deklaracja; kwota zostaje pusta.
def test_podatek_zero_wystarcza_deklaracja(k: Kontekst) -> None:
    czynnosc_id = _zapis(k, date(2027, 3, 1), "4000.00")
    usluga_zaplata.zapisz_deklaracje(k, ZapiszDeklaracjePcc(czynnosc_id, None, date(2027, 3, 20)))
    czynnosc = usluga.czynnosc_po_numerze(k, czynnosc_id)
    assert czynnosc is not None and czynnosc.termin is not None
    # Podatek 0 zł nie da się zapisać przy zakupie, więc pozycję liczymy dla czynności z podatkiem podmienionym na 0.
    zerowa = replace(czynnosc, podatek=Decimal(0))
    pozycja = usluga._pozycja_czynnosci(k, zerowa, czynnosc.termin, Decimal(0), k.zegar.dzis())
    assert pozycja.kwota is None
    assert pozycja.zostalo == Decimal(0)
    assert pozycja.zalatwiono == date(2027, 3, 20)


# Przyjęcie 7: zbiorcza ma sumę podatków i sumę reszt, a po złożeniu za miesiąc i zapłacie całości jest załatwiona.
def test_zbiorcza_suma_reszt_i_zalatwiono_po_zaplacie_calosci(k: Kontekst) -> None:
    pierwszy, srodkowy, ostatni = _trzy_zakupy(k)
    usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    usluga_zaplata.zapisz_deklaracje(k, ZapiszDeklaracjePcc(None, MARZEC, date(2027, 4, 5)))
    [pozycja] = usluga.zobowiazania(k, KWIECIEN)
    assert pozycja.kwota == Decimal("300.00")
    assert pozycja.zostalo == Decimal("300.00")
    assert pozycja.zalatwiono is None
    _zaplac(k, date(2027, 4, 6), (pierwszy, "80.00"), (srodkowy, "100.00"), (ostatni, "120.00"))
    [po_zaplacie] = usluga.zobowiazania(k, KWIECIEN)
    assert po_zaplacie.zostalo == Decimal(0)
    assert po_zaplacie.zalatwiono == date(2027, 4, 6)


# Przyjęcie 8: wycofanie czynności z zapłatą i cofnięcie zbiorczej po złożeniu za miesiąc to odmowy.
def test_wycofanie_z_zaplata_i_cofniecie_zlozonej_zbiorczej_odmawiaja(k: Kontekst) -> None:
    pierwszy, _srodkowy, _ostatni = _trzy_zakupy(k)
    usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    _zaplac(k, date(2027, 3, 12), (pierwszy, "80.00"))
    with pytest.raises(Odmowa) as ma_zaplate:
        usluga.wycofaj_czynnosc(k, WycofajCzynnosc(pierwszy, "pomyłka"))
    assert ma_zaplate.value.kod == "pcc.ma_zaplate"
    usluga_zaplata.zapisz_deklaracje(k, ZapiszDeklaracjePcc(None, MARZEC, date(2027, 4, 5)))
    with pytest.raises(Odmowa) as zlozona:
        usluga.cofnij_zbiorcza(k, CofnijZbiorcza(2027, 3, "zmiana planu"))
    assert zlozona.value.kod == "pcc.zbiorcza_zlozona"


# Przyjęcie 9: termin PCC to najpóźniejszy termin czynności z okresu; przy zbiorczej jej termin; inny podatek to None.
def test_termin_platnosci_pcc(k: Kontekst) -> None:
    _trzy_zakupy(k)
    assert usluga_zaplata.termin_platnosci(k, PodatekPrzedawnienia.PCC, MARZEC) == date(2027, 3, 24)
    usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    assert usluga_zaplata.termin_platnosci(k, PodatekPrzedawnienia.PCC, MARZEC) == date(2027, 4, 7)
    assert usluga_zaplata.termin_platnosci(k, PodatekPrzedawnienia.ZALICZKA_PIT, MARZEC) is None
    assert usluga_zaplata.termin_platnosci(k, PodatekPrzedawnienia.PCC, KWIECIEN) is None
