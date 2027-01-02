"""Sprawdzanie kontrahenta w wykazie VAT i w VIES: przyjęcia 2-01 do 2-13 z przykładów kroku N17-1-2.

Porty są atrapami, więc żaden test nie łączy się z siecią. NIP firmy podstawia monkeypatch,
bo pełna kartoteka firmy wymaga danych, których ten test nie buduje.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.moduly.bank import usluga_odczyt, usluga_sprawdzenie
from eliczydlo.moduly.bank.dane_sprawdzenie import (
    PokazSprawdzenia,
    RodzajSprawdzenia,
    SprawdzKontrahenta,
    SprawdzVies,
    WynikSprawdzenia,
)
from eliczydlo.moduly.bank.operacje import OPERACJE
from eliczydlo.moduly.rdzen import usluga_firma
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import BladPortu, OdpowiedzRachunku, OdpowiedzVies, OdpowiedzWykazu
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import AtrapaVies, AtrapaWykazVat, atrapy_portow

_NIP = "5260250274"
_NIP_ZLY = "5260250275"
_NIP_FIRMY = "1234563218"
_RACHUNEK = "61109010140000071219812874"
_DZIEN = date(2026, 9, 10)
_BLAD_SPRAWDZENIA = "Nie udało się sprawdzić. Spróbuj ponownie."


def _kontekst(tmp_path: Path, wykaz: AtrapaWykazVat | None = None, vies: AtrapaVies | None = None) -> Kontekst:
    k = kontekst_testowy(baza_testowa(tmp_path / "sprawdzenia.sqlite"))
    # Dzień wykazu czyta regułę `vat.wykaz_dzien` z prawdziwych przepisów, bo testowy zbiór jej nie ma.
    return replace(k, porty=atrapy_portow(wykaz_vat=wykaz, vies=vies), przepisy=zbior.wczytaj())


def _nip_firmy(monkeypatch: pytest.MonkeyPatch, nip: str) -> None:
    monkeypatch.setattr(usluga_firma, "dane_firmy", lambda _k, _dzien: SimpleNamespace(nip=nip))


def _czynny(rachunki: tuple[str, ...] = (_RACHUNEK,)) -> OdpowiedzWykazu:
    return OdpowiedzWykazu(
        znaleziono=True,
        czynny=True,
        nazwa="Dostawca testowy",
        adres="ul. Testowa 1, 00-001 Warszawa",
        rachunki=rachunki,
        id_zapytania="ZAP-1",
        chwila="2026-09-10T08:00:00.000Z",
    )


def _przypisany(przypisany: bool = True) -> OdpowiedzRachunku:
    return OdpowiedzRachunku(przypisany=przypisany, id_zapytania="ZAP-2", chwila=None)


def _sprawdz(
    k: Kontekst, nip: str = _NIP, dzien: date = _DZIEN, rachunek: str | None = _RACHUNEK
) -> WynikSprawdzenia:
    return usluga_sprawdzenie.sprawdz_kontrahenta(k, SprawdzKontrahenta(nip, dzien, rachunek, None))


def test_czynny_z_przypisanym_rachunkiem_daje_dwa_wiersze(tmp_path: Path) -> None:
    wykaz = AtrapaWykazVat(podmioty=[_czynny()], rachunki=[_przypisany(True)])
    k = _kontekst(tmp_path, wykaz)
    wynik = usluga_sprawdzenie.sprawdz_kontrahenta(k, SprawdzKontrahenta(_NIP, _DZIEN, _RACHUNEK, None))
    assert (wynik.vat_czynny, wynik.w_wykazie) == (True, True)
    assert len(usluga_odczyt.historia_sprawdzen(k, _NIP)) == 2


def test_rachunek_nieprzypisany_daje_falsz_w_wykazie(tmp_path: Path) -> None:
    wykaz = AtrapaWykazVat(podmioty=[_czynny()], rachunki=[_przypisany(False)])
    k = _kontekst(tmp_path, wykaz)
    wynik = usluga_sprawdzenie.sprawdz_kontrahenta(k, SprawdzKontrahenta(_NIP, _DZIEN, _RACHUNEK, None))
    assert (wynik.vat_czynny, wynik.w_wykazie) == (True, False)
    assert wynik.zdanie == "Rachunku nie ma w wykazie na 10.09.2026."


def test_podmiotu_nie_ma_w_wykazie_daje_falsz_vat(tmp_path: Path) -> None:
    brak = OdpowiedzWykazu(
        znaleziono=False, czynny=False, nazwa=None, adres=None, rachunki=(), id_zapytania=None, chwila=None
    )
    wykaz = AtrapaWykazVat(podmioty=[brak])
    k = _kontekst(tmp_path, wykaz)
    wynik = usluga_sprawdzenie.sprawdz_kontrahenta(k, SprawdzKontrahenta(_NIP, _DZIEN, None, None))
    assert wynik.vat_czynny is False
    assert wynik.zdanie == "Nie jest czynnym podatnikiem VAT na 10.09.2026."
    assert len(usluga_odczyt.historia_sprawdzen(k, _NIP)) == 1


def test_blad_rachunku_zostaje_w_wierszu_a_vat_jest_prawda(tmp_path: Path) -> None:
    wykaz = AtrapaWykazVat(podmioty=[_czynny()], rachunki=[BladPortu("Nie udało się połączyć z wykazem.")])
    k = _kontekst(tmp_path, wykaz)
    wynik = usluga_sprawdzenie.sprawdz_kontrahenta(k, SprawdzKontrahenta(_NIP, _DZIEN, _RACHUNEK, None))
    assert (wynik.vat_czynny, wynik.w_wykazie) == (True, None)
    assert wynik.zdanie == _BLAD_SPRAWDZENIA
    najnowszy = usluga_odczyt.historia_sprawdzen(k, _NIP)[0]
    assert (najnowszy.rodzaj, najnowszy.blad) == (RodzajSprawdzenia.RACHUNEK, "Nie udało się połączyć z wykazem.")


def test_zly_nip_odmawia_przed_siecia(tmp_path: Path) -> None:
    wykaz = AtrapaWykazVat()
    k = _kontekst(tmp_path, wykaz)
    with pytest.raises(Odmowa) as blad:
        _sprawdz(k, nip=_NIP_ZLY)
    assert (blad.value.kod, blad.value.pole) == ("bank.zly_nip", "nip")
    assert wykaz.zapytania_podmiotu == []


def test_dzien_jutrzejszy_odmawia_przed_siecia(tmp_path: Path) -> None:
    wykaz = AtrapaWykazVat()
    k = _kontekst(tmp_path, wykaz)
    with pytest.raises(Odmowa) as blad:
        _sprawdz(k, dzien=date(2027, 1, 1))
    assert blad.value.kod == "bank.dzien_z_przyszlosci"
    assert wykaz.zapytania_podmiotu == []


def test_wynik_z_innego_dnia_nie_jest_odpowiedzia(tmp_path: Path) -> None:
    wykaz = AtrapaWykazVat(podmioty=[_czynny()])
    k = _kontekst(tmp_path, wykaz)
    _sprawdz(k, rachunek=None)
    assert usluga_odczyt.status_vat_na_dzien(k, _NIP, _DZIEN) is True
    assert usluga_odczyt.status_vat_na_dzien(k, _NIP, date(2026, 9, 11)) is None


def test_blad_zapytania_nie_zostaje_odpowiedzia_na_dzien(tmp_path: Path) -> None:
    wykaz = AtrapaWykazVat(podmioty=[BladPortu("Nie udało się połączyć z wykazem."), _czynny()])
    k = _kontekst(tmp_path, wykaz)
    _sprawdz(k, rachunek=None)
    assert usluga_odczyt.status_vat_na_dzien(k, _NIP, _DZIEN) is None
    _sprawdz(k, rachunek=None)
    assert usluga_odczyt.status_vat_na_dzien(k, _NIP, _DZIEN) is True


def test_vies_wazny_zapisuje_wynik_na_dzis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _nip_firmy(monkeypatch, _NIP_FIRMY)
    vies = AtrapaVies(odpowiedzi=[OdpowiedzVies(wazny=True, nazwa="Kontrahent DE", adres=None, id_zapytania="V-1")])
    k = _kontekst(tmp_path, vies=vies)
    wynik = usluga_sprawdzenie.sprawdz_vies(k, SprawdzVies("DE123456789"))
    assert wynik.wazny is True
    assert wynik.dzien == k.zegar.dzis()
    assert usluga_odczyt.vies_na_dzien(k, "DE123456789", k.zegar.dzis()) is True
    assert vies.zapytania == [("DE", "123456789", _NIP_FIRMY)]


def test_vies_bez_odpowiedzi_to_nie_niewazny(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _nip_firmy(monkeypatch, _NIP_FIRMY)
    vies = AtrapaVies(odpowiedzi=[BladPortu("VIES nie podał wyniku dla tego numeru. Spróbuj ponownie.")])
    k = _kontekst(tmp_path, vies=vies)
    wynik = usluga_sprawdzenie.sprawdz_vies(k, SprawdzVies("DE123456789"))
    assert wynik.wazny is None
    assert wynik.zdanie == _BLAD_SPRAWDZENIA
    assert usluga_odczyt.vies_na_dzien(k, "DE123456789", k.zegar.dzis()) is None


def test_vies_bez_kodu_kraju_odmawia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _nip_firmy(monkeypatch, _NIP_FIRMY)
    vies = AtrapaVies()
    k = _kontekst(tmp_path, vies=vies)
    with pytest.raises(Odmowa) as blad:
        usluga_sprawdzenie.sprawdz_vies(k, SprawdzVies("123456789"))
    assert (blad.value.kod, blad.value.pole) == ("bank.zly_numer_ue", "numer")
    assert vies.zapytania == []


def test_vies_bez_nip_firmy_odmawia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _nip_firmy(monkeypatch, "")
    vies = AtrapaVies()
    k = _kontekst(tmp_path, vies=vies)
    with pytest.raises(Odmowa) as blad:
        usluga_sprawdzenie.sprawdz_vies(k, SprawdzVies("DE123456789"))
    assert blad.value.kod == "bank.brak_nip_firmy"
    assert vies.zapytania == []


def test_historia_od_najnowszego_po_dwoch_sprawdzeniach(tmp_path: Path) -> None:
    wykaz = AtrapaWykazVat(
        podmioty=[_czynny(), _czynny()],
        rachunki=[_przypisany(True), BladPortu("Nie udało się połączyć z wykazem.")],
    )
    k = _kontekst(tmp_path, wykaz)
    _sprawdz(k)
    _sprawdz(k)
    historia = usluga_sprawdzenie.pokaz_sprawdzenia(k, PokazSprawdzenia(_NIP)).wiersze
    assert [w.rodzaj for w in historia] == [
        RodzajSprawdzenia.RACHUNEK,
        RodzajSprawdzenia.STATUS_VAT,
        RodzajSprawdzenia.RACHUNEK,
        RodzajSprawdzenia.STATUS_VAT,
    ]
    assert historia[0].blad is not None
    assert historia[2].blad is None


def test_historia_bez_zapytan_ma_uwage(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    wynik = usluga_sprawdzenie.pokaz_sprawdzenia(k, PokazSprawdzenia(_NIP))
    assert wynik.wiersze == ()
    assert wynik.uwagi == ("Tego kontrahenta jeszcze nie sprawdzano.",)


def test_operacje_sprawdzenia_korzystaja_z_sieci_tylko_przy_zapytaniach() -> None:
    skutki = {operacja.klucz: operacja.skutek.name for operacja in OPERACJE if operacja.klucz.startswith("bank.")}
    assert skutki["bank.kontrahent_sprawdz"] == "SIEC"
    assert skutki["bank.vies_sprawdz"] == "SIEC"
    assert skutki["bank.sprawdzenia"] == "ODCZYT"
