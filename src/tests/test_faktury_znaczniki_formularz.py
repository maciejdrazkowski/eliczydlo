"""Pytanie o znaczniki JST i GV w formularzu faktury: odpowiedź wymagana, Podmiot3 tylko przy „tak”.

Dane są fikcyjne. Pozycja 1000,00 zł netto, VAT 23 %: podstawa 1000,00 zł, a Podmiot3 to tylko NIP i nazwa.
"""

from decimal import Decimal

import pytest

from eliczydlo.bledy import BladFormularzaFakturyError
from eliczydlo.faktury.model import PodmiotTrzeci, PozycjaFaktury
from eliczydlo.klienci.formularze_faktury import PolaFaktury, przygotuj_dane_faktury


def _pola(**nadpisania: object) -> PolaFaktury:
    domyslne: dict[str, object] = {
        "data_wystawienia": "2026-08-25",
        "data_sprzedazy": "2026-08-25",
        "miejsce_wystawienia": "Warszawa",
        "sprzedawca_nip": "1122003017",
        "sprzedawca_nazwa": "Sprzedawca Testowy",
        "sprzedawca_adres_l1": "ul. Testowa 1",
        "sprzedawca_adres_l2": "00-001 Warszawa",
        "nabywca_nip": "1234563218",
        "nabywca_nazwa": "Nabywca Testowy",
        "nabywca_adres_l1": "ul. Nabywcy 2",
        "nabywca_adres_l2": "00-002 Warszawa",
        "tryb_vat": "vat",
        "jst": "nie",
        "gv": "nie",
    }
    domyslne.update(nadpisania)
    return PolaFaktury(**domyslne)  # type: ignore[arg-type]


_POZYCJE = (
    PozycjaFaktury(nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="23"),
)


def test_bez_odpowiedzi_na_jst_formularz_odmawia_przed_numerem():
    with pytest.raises(BladFormularzaFakturyError) as blad:
        przygotuj_dane_faktury(_pola(jst=None), _POZYCJE, rok_rozpoczecia_dzialalnosci=2020)
    assert blad.value.pole == "znacznik JST"


def test_jst_tak_bez_nip_podmiotu_odmawia():
    with pytest.raises(BladFormularzaFakturyError) as blad:
        przygotuj_dane_faktury(
            _pola(jst="tak", jst_nazwa="Gmina Testowa"), _POZYCJE, rok_rozpoczecia_dzialalnosci=2020
        )
    assert blad.value.pole == "NIP podmiotu trzeciego (JST)"


def test_jst_tak_z_nip_daje_podmiot3_rola_8():
    zbuduj = przygotuj_dane_faktury(
        _pola(jst="tak", jst_nip="1234563218", jst_nazwa="Gmina Testowa"),
        _POZYCJE,
        rok_rozpoczecia_dzialalnosci=2020,
    )
    dane = zbuduj("FV/2026/1")
    assert (dane.jst, dane.gv) == (True, False)
    assert dane.podmiot3 == (PodmiotTrzeci(rola=8, nip="1234563218", nazwa="Gmina Testowa"),)


def test_gv_nie_z_podanym_nip_odmawia():
    with pytest.raises(BladFormularzaFakturyError) as blad:
        przygotuj_dane_faktury(
            _pola(gv="nie", gv_nip="1234563218"), _POZYCJE, rok_rozpoczecia_dzialalnosci=2020
        )
    assert blad.value.pole == "podmiot trzeci (GV)"


def test_gv_tak_z_nipem_nabywcy_odmawia_przed_numerem():
    # Domyślny nabywca ma NIP 1234563218, czyli ten sam co członek: przy GV nabywcą jest grupa, więc odmowa.
    with pytest.raises(BladFormularzaFakturyError) as blad:
        przygotuj_dane_faktury(
            _pola(gv="tak", gv_nip="1234563218", gv_nazwa="Członek Testowy"), _POZYCJE, rok_rozpoczecia_dzialalnosci=2020
        )
    assert blad.value.pole == "podmiot trzeci (GV)"


def test_gv_tak_z_nipem_czlonka_daje_podmiot3_rola_10():
    zbuduj = przygotuj_dane_faktury(
        _pola(nabywca_nip="1111111111", gv="tak", gv_nip="1234563218", gv_nazwa="Członek Testowy"),
        _POZYCJE,
        rok_rozpoczecia_dzialalnosci=2020,
    )
    dane = zbuduj("FV/2026/1")
    assert (dane.jst, dane.gv) == (False, True)
    assert dane.podmiot3 == (PodmiotTrzeci(rola=10, nip="1234563218", nazwa="Członek Testowy"),)
