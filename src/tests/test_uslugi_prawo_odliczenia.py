"""Prawo do odliczenia z formularza (`uslugi.prawo_odliczenia`): pojazd-50 z proporcją art. 90.

Liczby policzone ręcznie: import usług, VAT 1 000 zł do samochodu. Połowa z art. 86a ust. 1
to 500 zł. Proporcja z art. 90 za rok wynosi 40 %, więc odliczenie to 1 000 × 0,5 × 0,4 = 200 zł,
czyli udział 0,2. Bez poprawki udział wychodził 0,5 (500 zł), bo proporcja była ignorowana.
Proporcję podstawiamy monkeypatchem `proporcja_roku`, bo jej liczenie ma własne testy.
"""

from decimal import Decimal
from types import SimpleNamespace

from eliczydlo.uslugi import korekty_vat, prawo_odliczenia


def _proporcja(monkeypatch, wartosc):
    monkeypatch.setattr(
        korekty_vat, "proporcja_roku", lambda conn, rok: SimpleNamespace(proporcja=wartosc)
    )


def test_pojazd_50_mnozy_polowe_przez_proporcje_art_90(monkeypatch):
    _proporcja(monkeypatch, Decimal("0.4"))

    assert prawo_odliczenia.prawo_do_odliczenia(None, "pojazd-50", 2026) == ("czesciowe", Decimal("0.2"))


def test_pojazd_50_bez_proporcji_zostaje_sama_polowa(monkeypatch):
    _proporcja(monkeypatch, None)

    assert prawo_odliczenia.prawo_do_odliczenia(None, "pojazd-50", 2026) == ("czesciowe", Decimal("0.5"))


def test_pojazd_50_przy_proporcji_zero_to_brak_odliczenia(monkeypatch):
    _proporcja(monkeypatch, Decimal("0"))

    assert prawo_odliczenia.prawo_do_odliczenia(None, "pojazd-50", 2026) == ("brak", None)
