"""Terminy z zapisanych wypłat wspólników w terminach spółki (Skrzynka, Pulpit, kalendarz).

Ręcznie: dywidenda wypłacona 10.03.2027. Zryczałtowany podatek idzie do 20.04.2027 (wtorek, bez przesunięcia).
Roczny PIT-8AR nie powstaje tutaj, tylko w `_terminy_pit8ar_roczne`, który widzi złożenie w rejestrze
(`test_uslugi_skrzynka_przeglad_terminow.py`). Dwa źródła dawałyby dwie pozycje.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka


def test_wyplata_dywidendy_daje_sama_wplate_podatku_w_terminach(monkeypatch):
    monkeypatch.setattr(
        uslugi_dywidenda,
        "wyplaty_wspolnikow_miedzy",
        lambda cfg, conn, od, do: (
            uslugi_dywidenda.WyplataWspolnika(
                rodzaj="dywidenda",
                wspolnik="Anna Testowa",
                data_wyplaty=date(2027, 3, 10),
                kwota=Decimal("10000"),
                pit=Decimal("1900"),
            ),
        ),
    )

    terminy = uslugi_skrzynka._terminy_wyplat_wspolnikow(None, None, date(2027, 1, 1))

    assert [t.data for t in terminy] == [date(2027, 4, 20)]
    assert terminy[0].opis.startswith("Wpłata zryczałtowanego podatku od dywidend i odsetek wypłaconych w 03.2027")


def test_wyplata_bez_pobranego_pit_nie_ma_terminu_wplaty(monkeypatch):
    # Art. 42 ust. 1 ustawy o PIT: płatnik przekazuje podatek pobrany. PIT 0 zł nie daje czego wpłacać.
    monkeypatch.setattr(
        uslugi_dywidenda,
        "wyplaty_wspolnikow_miedzy",
        lambda cfg, conn, od, do: (
            uslugi_dywidenda.WyplataWspolnika(
                rodzaj="dywidenda",
                wspolnik="Anna Testowa",
                data_wyplaty=date(2027, 3, 10),
                kwota=Decimal("10000"),
                pit=Decimal("0"),
            ),
        ),
    )

    assert uslugi_skrzynka._terminy_wyplat_wspolnikow(None, None, date(2027, 1, 1)) == []


def test_bez_wyplaty_nie_ma_terminu_wplaty(monkeypatch):
    monkeypatch.setattr(uslugi_dywidenda, "wyplaty_wspolnikow_miedzy", lambda cfg, conn, od, do: ())

    assert uslugi_skrzynka._terminy_wyplat_wspolnikow(None, None, date(2027, 1, 1)) == []


def test_przesuniety_termin_wplaty_ma_w_data_ustawowa_dzien_ustawowy(monkeypatch):
    # Ręcznie: wypłata w maju 2027 daje termin wpłaty na 20.06.2027, czyli niedzielę. Przesuwa się na
    # poniedziałek 21.06.2027. Termin ustawowy ma zostać 20.06.2027, a nie przesunięta data.
    monkeypatch.setattr(
        uslugi_dywidenda,
        "wyplaty_wspolnikow_miedzy",
        lambda cfg, conn, od, do: (
            uslugi_dywidenda.WyplataWspolnika(
                rodzaj="dywidenda",
                wspolnik="Anna Testowa",
                data_wyplaty=date(2027, 5, 10),
                kwota=Decimal("10000"),
                pit=Decimal("1900"),
            ),
        ),
    )

    terminy = uslugi_skrzynka._terminy_wyplat_wspolnikow(None, None, date(2027, 1, 1))

    wplata = terminy[0]
    assert (wplata.data, wplata.data_ustawowa) == (date(2027, 6, 21), date(2027, 6, 20))
