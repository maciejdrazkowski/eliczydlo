"""Liczby przepisowe na stronie czytane z rejestru reguł.

Trasa bierze wartość z `podatki/rejestr_regul.py` i podaje szablonowi gotowy napis,
więc zmiana reguły w rejestrze zmienia tekst na stronie. Test podmienia regułę przez
`monkeypatch` i sprawdza HTML: liczba z rejestru jest w odpowiedzi, stara nie.

MUTACJA-DOWOD: wpisanie na stałe `9%` w `web/trasy/cit.py::_brak_profilu` czerwieni
`test_strona_cit_bez_kartoteki_podaje_stawke_z_rejestru` po podmianie reguły.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal

import pytest

from eliczydlo.core.kwoty import liczba_przepisowa, procent_przepisowy
from eliczydlo.podatki import rejestr_regul
from tests.web.pomocnicze import zaloguj
from tests.web.test_web_cit import SPOLKA


def _podmien(monkeypatch: pytest.MonkeyPatch, klucz: str, wartosc: Decimal) -> None:
    """Ta sama wartość we wszystkich oknach dat klucza; daty zostają, więc odczyt idzie tą samą drogą."""
    reguly = tuple(dataclasses.replace(r, wartosc=wartosc) if r.klucz == klucz else r for r in rejestr_regul.REGULY)
    monkeypatch.setattr(rejestr_regul, "REGULY", reguly)


def test_procent_przepisowy_bez_zer_i_z_przecinkiem() -> None:
    assert procent_przepisowy(Decimal("0.09")) == "9"
    assert procent_przepisowy(Decimal("0.5")) == "50"
    assert procent_przepisowy(Decimal("0.815")) == "81,5"


def test_liczba_przepisowa_z_odstepem_tysiecy_i_odmowa_dla_ulamka() -> None:
    assert liczba_przepisowa(Decimal("225000")) == "225\u202f000"
    assert liczba_przepisowa(33) == "33"
    with pytest.raises(ValueError):
        liczba_przepisowa(Decimal("1.5"))


@SPOLKA
def test_strona_cit_bez_kartoteki_podaje_stawke_z_rejestru(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    _podmien(monkeypatch, rejestr_regul.CIT_STAWKA_OBNIZONA, Decimal("0.12"))
    zaloguj(klient, zegar)
    odp = klient.get("/cit")
    assert odp.status_code == 200
    # Komunikat o braku kartoteki: obie stawki z rejestru, bez stałej „9%”.
    assert "stawką 12% czy 19%" in odp.text
    assert "stawką 9%" not in odp.text


def test_zakup_pokazuje_stawke_5_z_rejestru(klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch):
    _podmien(monkeypatch, rejestr_regul.VAT_STAWKA_OBNIZONA_5, Decimal("0.06"))
    zaloguj(klient, zegar)
    odp = klient.get("/faktury-zakup")
    assert odp.status_code == 200
    assert '<option value="5">6%</option>' in odp.text
    assert '<option value="5">5%</option>' not in odp.text


def test_srodki_trwale_pokazuje_limit_kategorii_z_rejestru(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    _podmien(monkeypatch, rejestr_regul.SAMOCHOD_LIMIT_KAT_A, Decimal("300000"))
    zaloguj(klient, zegar)
    odp = klient.get("/srodki-trwale")
    assert odp.status_code == 200
    assert "300\u202f000 zł" in odp.text
    assert "225\u202f000 zł" not in odp.text
