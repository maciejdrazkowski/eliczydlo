"""Pole pliku w `z_tekstow`: rozszerzenie i limit bajtów z deklaracji, ta sama reguła dla CLI, zdalnego wejścia i strony. Dane fikcyjne."""

from __future__ import annotations

from dataclasses import dataclass

from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.operacje.wejscie_danych import z_tekstow
from eliczydlo.silnik.pliki import Plik


@dataclass(frozen=True, slots=True)
class Wyciag:
    nazwa: str
    plik: Plik


WYCIAG = Operacja(
    klucz="test.wyciag_plik",
    nazwa="Wyciąg testowy",
    opis="Dane wyłącznie testowe.",
    skutek=Skutek.ZAPIS,
    polecenie=Wyciag,
    wykonaj=lambda k, d: None,
    pola=(
        PoleWejscia("nazwa", "Nazwa"),
        PoleWejscia("plik", "Plik", limit_bajtow=10, rozszerzenia=(".csv",)),
    ),
    wynik=WynikKarta(lambda w: "Gotowe."),
    cofniecie="Testowy zapis zostaje w bazie.",
)


def _plik(nazwa: str, tresc: bytes) -> dict[str, Plik]:
    return {"plik": Plik(nazwa=nazwa, typ_mime="text/csv", tresc=tresc)}


def test_plik_z_dozwolonym_rozszerzeniem_w_limicie_przechodzi() -> None:
    wynik = z_tekstow(WYCIAG, {"nazwa": "maj"}, _plik("wyciag.csv", b"abc"))

    assert isinstance(wynik, Wyciag)
    assert wynik.plik.nazwa == "wyciag.csv"


def test_plik_o_rozmiarze_rownym_limitowi_przechodzi() -> None:
    wynik = z_tekstow(WYCIAG, {"nazwa": "maj"}, _plik("wyciag.csv", b"0123456789"))

    assert isinstance(wynik, Wyciag)


def test_zle_rozszerzenie_to_odmowa_z_polem_plik() -> None:
    wynik = z_tekstow(WYCIAG, {"nazwa": "maj"}, _plik("wyciag.pdf", b"abc"))

    assert isinstance(wynik, tuple)
    assert [opis.kod for opis in wynik] == ["operacje.zle_rozszerzenie"]
    assert wynik[0].pole == "plik"


def test_rozszerzenie_bez_wzgledu_na_wielkosc_liter_przechodzi() -> None:
    wynik = z_tekstow(WYCIAG, {"nazwa": "maj"}, _plik("WYCIAG.CSV", b"abc"))

    assert isinstance(wynik, Wyciag)


def test_plik_za_duzy_to_odmowa_z_polem_plik() -> None:
    wynik = z_tekstow(WYCIAG, {"nazwa": "maj"}, _plik("wyciag.csv", b"01234567890"))

    assert isinstance(wynik, tuple)
    assert [opis.kod for opis in wynik] == ["operacje.plik_za_duzy"]
    assert wynik[0].pole == "plik"


def test_zle_rozszerzenie_nie_dokłada_drugiej_odmowy_o_rozmiarze() -> None:
    # Jeden plik dostaje jedną odmowę: rozszerzenie sprawdza się pierwsze, więc rozmiar nie dokłada drugiego komunikatu
    wynik = z_tekstow(WYCIAG, {"nazwa": "maj"}, _plik("wyciag.pdf", b"0123456789012"))

    assert isinstance(wynik, tuple)
    assert [opis.kod for opis in wynik] == ["operacje.zle_rozszerzenie"]
