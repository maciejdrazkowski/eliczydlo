"""Numer rachunku: normalizacja i sprawdzenie IBAN z MOD 97. Numery są fikcyjne, a sumy kontrolne policzone ręcznie."""

from __future__ import annotations

import pytest

from eliczydlo.moduly.bank.numer import sprawdz_numer, znormalizuj
from eliczydlo.silnik.odmowa import Odmowa

# Fikcyjny polski numer z poprawną sumą kontrolną 19: IBAN PL19 1234 5678 1234 5678 9012 3456.
NRB_PL = "19123456781234567890123456"
# Fikcyjny niemiecki IBAN z poprawną sumą kontrolną 43.
IBAN_DE = "DE43123456789012345678"


def test_znormalizuj_usuwa_spacje_laczniki_i_kropki_oraz_wielkie_litery() -> None:
    assert znormalizuj("pl19 1234-5678.1234 5678 9012 3456") == NRB_PL


def test_znormalizuj_zdejmuje_tylko_poczatkowe_pl() -> None:
    assert znormalizuj("PL19PL") == "19PL"


def test_polski_numer_z_prefiksem_i_bez_daje_ten_sam_wynik() -> None:
    assert sprawdz_numer(f"PL{NRB_PL}") == NRB_PL
    assert sprawdz_numer(NRB_PL) == NRB_PL


def test_zagraniczny_iban_z_zgodna_suma_przechodzi() -> None:
    assert sprawdz_numer("DE43 1234 5678 9012 3456 78") == IBAN_DE


def test_zla_suma_kontrolna_odmawia_z_kodem_zly_numer() -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_numer("19123456781234567890123457")
    assert blad.value.kod == "bank.zly_numer"
    assert blad.value.komunikat == "Numer rachunku jest niepoprawny."


def test_zagraniczny_iban_z_zla_suma_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_numer("DE43123456789012345670")
    assert blad.value.kod == "bank.zly_numer"


@pytest.mark.parametrize(
    "numer",
    [
        "1912345678123456789012345",  # 25 cyfr
        "191234567812345678901234567",  # 27 cyfr
        "1912345678123456789012345A",  # litera w polskim numerze
        "DE4312345",  # za krótki zagraniczny wzór
    ],
)
def test_zly_wzor_odmawia(numer: str) -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_numer(numer)
    assert blad.value.kod == "bank.zly_numer"
