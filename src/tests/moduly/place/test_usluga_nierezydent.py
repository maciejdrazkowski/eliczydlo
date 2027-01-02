"""Usługi podatku od wypłat dla osób z zagranicy: przykłady 3-08 do 3-10 z opisu kroku N06-place-3-3.

Rezydencję podstawia się atrapą, bo jej właścicielem jest krok N09-3-11. Reszta liczy się na prawdziwym zbiorze przepisów.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.cit.dane_zrodlo import RezydencjaOsoby
from eliczydlo.moduly.place import usluga_nierezydent
from eliczydlo.moduly.place.usluga_nierezydent import ryczalt_nierezydenta_za
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

OSOBA_ID = 7
CERTYFIKAT_WYDANY = date(2026, 1, 10)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "nierezydent.sqlite")
    yield replace(kontekst_testowy(polaczenie), przepisy=zbior.wczytaj())
    polaczenie.close()


def _rezydencja(*, uwzgledniany: bool) -> RezydencjaOsoby:
    # Certyfikat bez daty końca, więc jego ważność ustala cit, nie ten krok.
    return RezydencjaOsoby(
        kraj="DE", certyfikat_od=CERTYFIKAT_WYDANY, certyfikat_do=None, certyfikat_uwzgledniany=uwzgledniany,
    )


def test_3_08_certyfikat_bez_daty_konca_uwzgledniany_w_dniu_wyplaty(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        usluga_nierezydent, "rezydencja_osoby", lambda _k, _osoba, _dzien: _rezydencja(uwzgledniany=True),
    )
    obliczenie = ryczalt_nierezydenta_za(
        k, OSOBA_ID, date(2027, 3, 15), Decimal("1000"), stawka_umowy=Decimal("0.05"),
    )
    assert obliczenie.kwota("podatek").wartosc == Decimal("50")


def test_3_09_certyfikat_po_dwunastu_miesiacach_nieuwzgledniany(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        usluga_nierezydent, "rezydencja_osoby", lambda _k, _osoba, _dzien: _rezydencja(uwzgledniany=False),
    )
    with pytest.raises(Odmowa) as blad:
        ryczalt_nierezydenta_za(k, OSOBA_ID, date(2027, 2, 15), Decimal("1000"), stawka_umowy=Decimal("0.05"))
    assert blad.value.kod == "place.brak_certyfikatu"


def test_3_10_rezydent_polski_to_odmowa(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usluga_nierezydent, "rezydencja_osoby", lambda _k, _osoba, _dzien: None)
    with pytest.raises(Odmowa) as blad:
        ryczalt_nierezydenta_za(k, OSOBA_ID, date(2027, 3, 15), Decimal("1000"))
    assert blad.value.kod == "place.rezydent"
    assert blad.value.pole == "osoba_id"
