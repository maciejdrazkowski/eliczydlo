"""Odmowa kotwicy `DochodPodatkowy.sprawdz` w zestawieniu CIT-8 jest błędem programu, nie śladem stosu.

Przed poprawką `ewidencja_roczna` puszczała `AssertionError` wprost, a lokalny `except AssertionError`
w CLI był martwy. Test woła usługę na atrapach, bo sprawdzana jest tylko ścieżka odmowy, nie liczby."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import cit as podatki_cit


class _DochodNiezgodny:
    def sprawdz(self) -> None:
        raise AssertionError("Korekta „test” ma kwotę 0,00 zł. Kierunek korekty bierze się z jej rodzaju.")


def test_odmowa_kotwicy_wychodzi_jako_blad_programu_z_kodem(monkeypatch: pytest.MonkeyPatch) -> None:
    okres = SimpleNamespace(id=1, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    monkeypatch.setattr(podatki_cit, "_wymagaj_okresu_wplat_na_granicy", lambda *_a, **_k: None)
    monkeypatch.setattr(
        podatki_cit,
        "profil",
        lambda _conn, _dzien: SimpleNamespace(
            status_podatnika="pozostaly", czestotliwosc_zaliczek="miesieczna", podstawa="test"
        ),
    )
    monkeypatch.setattr(podatki_cit, "stawka_cit", lambda *_a, **_k: Decimal("0.19"))
    monkeypatch.setattr(podatki_cit, "dochod_podatkowy", lambda _conn, *, okres: _DochodNiezgodny())

    with pytest.raises(PodatkiError) as blad:
        podatki_cit.ewidencja_roczna(None, okres=okres, poczatek_dzialalnosci=None)

    assert blad.value.kod == "podatki.cit_kotwica_niezgodna"
    assert "ma kwotę 0,00 zł" in str(blad.value)
