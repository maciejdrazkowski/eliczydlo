"""Wzór CIT-8 per rok: schemat za 2026 jest w repo i ładuje się bez sieci,
a rok bez wzoru daje odmowę, nie najbliższy wzór."""

from __future__ import annotations

from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.bledy import PodatkiError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.podatki import wzory_cit8
from tests.test_core_xsd_offline import zablokuj_siec  # noqa: F401 — autouse: blokada sieci dla obu referencji `urlopen`

KATALOG_XSD = Path(eliczydlo.__file__).resolve().parent / "core" / "schematy_xsd"


def test_wzor_2026_wskazuje_schemat_z_repo_o_tej_samej_przestrzeni_nazw():
    wzor = wzory_cit8.wzor_dla_roku(2026)

    assert wzor.plik_xsd == "CIT-8(35)_v1-0E_schemat.xsd"
    assert (KATALOG_XSD / wzor.plik_xsd).is_file()
    walidator = WalidatorXSD(KATALOG_XSD / wzor.plik_xsd)
    # Przestrzeń nazw schematu musi być tą, którą generator wpisze do XML,
    # inaczej każdy plik odpadnie przy walidacji już na korzeniu.
    assert walidator.target_namespace == wzor.przestrzen_nazw
    assert walidator._schema.warnings == []


@pytest.mark.parametrize("rok", [2025, 2027])
def test_rok_bez_wzoru_daje_odmowe_zamiast_najblizszego(rok):
    with pytest.raises(PodatkiError) as odmowa:
        wzory_cit8.wzor_dla_roku(rok)

    assert odmowa.value.kod == "podatki.brak_wzoru_dla_roku"
    assert str(rok) in str(odmowa.value)
