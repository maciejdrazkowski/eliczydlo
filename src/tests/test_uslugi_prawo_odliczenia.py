"""Prawo do odliczenia z formularza (`uslugi.prawo_odliczenia`): pojazd-50 z proporcją art. 90.

Liczby policzone ręcznie: import usług, VAT 1 000 zł do samochodu. Połowa z art. 86a ust. 1
to 500 zł. Proporcja z art. 90 za rok wynosi 40 %, więc odliczenie to 1 000 × 0,5 × 0,4 = 200 zł,
czyli udział 0,2. Bez poprawki udział wychodził 0,5 (500 zł), bo proporcja była ignorowana.
Proporcję podstawiamy monkeypatchem `proporcja_roku`, bo jej liczenie ma własne testy.
"""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.rejestr_vat import model as rv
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


# Proporcja szacunkowa (art. 90 ust. 8): podatnik bez obrotu roku poprzedniego podaje ją sam.
# Liczby: WNT z VAT 1 000 zł, szacunek 60 %. Odliczenie 1 000 × 0,6 = 600 zł, nieodliczone 400 zł.
# Bez poprawki (brak parametru) ta funkcja odmawiała i nie dało się wybrać 60 %.


def test_proporcja_art90_bez_historii_bierze_szacunkowa_od_czlowieka(monkeypatch):
    _proporcja(monkeypatch, None)

    prawo, proporcja = prawo_odliczenia.prawo_do_odliczenia(
        None, "proporcja-art90", 2026, proporcja_szacunkowa=Decimal("0.6")
    )

    assert (prawo, proporcja) == ("czesciowe", Decimal("0.6"))
    assert rv.vat_nieodliczony(Decimal("1000.00"), prawo, proporcja) == Decimal("400.00")


def test_proporcja_art90_bez_historii_bez_szacunkowej_odmawia_z_wyborem(monkeypatch):
    _proporcja(monkeypatch, None)

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(None, "proporcja-art90", 2026)

    assert blad.value.kod == "rejestr_vat.nabycie_proporcja"
    assert "proporcję szacunkową" in str(blad.value)
    assert "prewspółczynnik" not in str(blad.value)


def test_proporcja_szacunkowa_przy_znanej_proporcji_odmawia(monkeypatch):
    _proporcja(monkeypatch, Decimal("0.4"))

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(
            None, "proporcja-art90", 2026, proporcja_szacunkowa=Decimal("0.6")
        )

    assert blad.value.kod == "rejestr_vat.proporcja_szacunkowa_zbedna"


def test_proporcja_szacunkowa_poza_zakresem_odmawia(monkeypatch):
    _proporcja(monkeypatch, None)

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(
            None, "proporcja-art90", 2026, proporcja_szacunkowa=Decimal("1.2")
        )

    assert blad.value.kod == "rejestr_vat.proporcja_szacunkowa_zakres"


def test_proporcja_szacunkowa_przy_innym_prawie_odmawia(monkeypatch):
    _proporcja(monkeypatch, None)

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(
            None, "pojazd-50", 2026, proporcja_szacunkowa=Decimal("0.6")
        )

    assert blad.value.kod == "rejestr_vat.proporcja_szacunkowa_bez_art90"
