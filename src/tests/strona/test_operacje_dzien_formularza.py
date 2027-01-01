"""Dzień formularza: czyta się z pola daty, a bez wpisanej daty jest dzisiejszy. Dane fikcyjne."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.strona import operacje
from eliczydlo.strona.ekrany import StanEkranu

ID = "0123456789abcdef0123456789abcdef"
DZIS = date(2027, 1, 1)
JDG_VAT = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_ZWOLNIONY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)


@dataclass(frozen=True, slots=True)
class Zdarzenie:
    dzien: date
    rodzaj: str
    kwota_vat: Decimal | None


def _wybory_roku(k: object, dzien: date) -> tuple[tuple[str, str], ...]:
    # Lista wyborów liczy się z dnia formularza, a nie z dzisiejszego
    return (("rok", f"{dzien.year}"),)


ZDARZENIE = Operacja(
    klucz="bank.zdarzenie_dzien",
    nazwa="Zdarzenie testowe",
    opis="Dane wyłącznie testowe.",
    skutek=Skutek.ZAPIS,
    polecenie=Zdarzenie,
    wykonaj=lambda k, d: None,
    pola=(
        PoleWejscia("dzien", "Dzień"),
        PoleWejscia("rodzaj", "Rodzaj", wybory=_wybory_roku),
        PoleWejscia("kwota_vat", "Kwota VAT", gdy=Gdy(vat=(StatusVat.CZYNNY,))),
    ),
    wynik=WynikKarta(lambda w: "Gotowe."),
    cofniecie="Testowy zapis zostaje w bazie.",
    dzien=lambda d: d.dzien,
)


def _k(dzis: date = DZIS) -> object:
    def na_dzien(dzien: date) -> Cechy:
        return JDG_VAT if dzien.year == 2026 else JDG_ZWOLNIONY

    return SimpleNamespace(zegar=SimpleNamespace(dzis=lambda: dzis), firma=SimpleNamespace(na_dzien=na_dzien))


def _stan(wartosci: dict[str, str]) -> StanEkranu:
    return StanEkranu(
        parametry=(),
        miesiac=Okres.miesiac(2026, 12),
        wartosci=tuple(wartosci.items()),
        odmowy=(),
        id_polecenia=ID,
        komunikat=None,
        firmy=(),
        rejestr=Rejestr(moduly=(SimpleNamespace(OPERACJE=(ZDARZENIE,)),)),
        ekrany=(),
    )


def _klucze(formularz: object) -> set[str]:
    czesci = cast("tuple[object, ...]", getattr(formularz, "czesci"))
    return {pole.klucz for czesc in czesci for pole in getattr(czesc, "pola")}


def _pole(formularz: object, klucz: str) -> object:
    czesci = cast("tuple[object, ...]", getattr(formularz, "czesci"))
    return next(pole for czesc in czesci for pole in getattr(czesc, "pola") if pole.klucz == klucz)


def test_wpisana_data_daje_dzien_gdy_reszta_pusta() -> None:
    assert operacje.dzien_formularza(_k(), ZDARZENIE, {"dzien": "15.10.2026"}) == date(2026, 10, 15)


def test_brak_daty_daje_dzisiejszy_dzien_nawet_gdy_inne_pola_wpisane() -> None:
    assert operacje.dzien_formularza(_k(), ZDARZENIE, {"rodzaj": "x", "kwota_vat": "10"}) == DZIS


def test_zla_data_daje_dzisiejszy_dzien_a_odmowa_przy_polu_dzien() -> None:
    # Zła data nie zatrzymuje formularza: liczy się na dziś, a błąd wraca przy polu daty
    assert operacje.dzien_formularza(_k(), ZDARZENIE, {"dzien": "31.02.2026"}) == DZIS
    odmowy = operacje._odmowy_dnia(_k(), ZDARZENIE, {"dzien": "31.02.2026"})
    assert [opis.pole for opis in odmowy] == ["dzien"]


def test_inny_blad_w_funkcji_dnia_wychodzi_na_zewnatrz() -> None:
    def dzien_bledny(d: object) -> date:
        raise RuntimeError("błąd deklaracji")

    operacja = dataclasses.replace(ZDARZENIE, dzien=dzien_bledny)
    with pytest.raises(RuntimeError):
        operacje.dzien_formularza(_k(), operacja, {"dzien": "15.10.2026"})


def test_pole_spoza_deklaracji_wychodzi_na_zewnatrz_a_nie_jest_dniem_dzisiejszym() -> None:
    operacja = dataclasses.replace(ZDARZENIE, dzien=lambda d: d.nieistniejace)
    with pytest.raises(AttributeError):
        operacje.dzien_formularza(_k(), operacja, {})


def test_wybory_i_pola_gdy_liczą_sie_z_wpisanej_daty_gdy_reszta_pusta() -> None:
    # Data z 2026 ma firmę VAT czynną, dzisiaj zwolnioną. Reszta pusta, więc jedynym źródłem dnia jest data.
    formularz = operacje.formularz_operacji(_k(), ZDARZENIE, _stan({"dzien": "15.10.2026"}))
    assert _pole(formularz, "rodzaj").wybory == (("rok", "2026"),)
    assert "kwota_vat" in _klucze(formularz)


def test_bez_daty_wybory_i_pola_gdy_sa_z_dzisiaj() -> None:
    formularz = operacje.formularz_operacji(_k(), ZDARZENIE, _stan({"rodzaj": ""}))
    assert _pole(formularz, "rodzaj").wybory == (("rok", "2027"),)
    assert "kwota_vat" not in _klucze(formularz)
