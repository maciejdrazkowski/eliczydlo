"""Ikony i czcionki wyglądu: 21 ikon w arkuszu, kopie czcionek bajt w bajt, stare pliki bez zmian."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import eliczydlo.strona as strona

STRONA = Path(strona.__file__).parent / "statyczne"
STARE_CZCIONKI = Path(__file__).resolve().parents[2] / "eliczydlo" / "faktury" / "czcionki"
IKONY_DZIALOW = {"dzis", "sprzedaz", "zakupy", "rozliczenie", "doradca", "bank", "znak"}
IKONY = {
    "menu",
    "zamknij",
    "w-lewo",
    "w-prawo",
    "w-dol",
    "szukaj",
    "plus",
    "usun",
    "kopiuj",
    "uwaga",
    "blad",
    "ok",
    "plik",
    "kalendarz",
} | IKONY_DZIALOW
SHA256 = {
    "IBMPlexSans-Italic.ttf": "a9c6ef9942c49e49d11e11a6dacc0b3a087978757e9b22a06b8ac22a6400fb15",
    "IBMPlexSans-Light.ttf": "2218b5f3f1fc9d3a793343f45c3be5ee7eae9584a7a52391bb8cf2d37622b3e0",
    "IBMPlexSans-Regular.ttf": "975dcda37d80f038dcd143c22e33ca2d97a0cc5a929aace1c749153b0fe1afa5",
    "IBMPlexSans-SemiBold.ttf": "a20caf8286023a6a7a85e40b1d2a4ae9fc3e3b1f9eda8f4c542dd4986af67bb1",
    "LICENSE-IBMPlexSans.txt": "7e6b2818edbd8f6a01ae80641cc8f16a51080d08fb4e532be3a0b6f74adb07da",
}


def _sha256(plik: Path) -> str:
    return hashlib.sha256(plik.read_bytes()).hexdigest()


def test_arkusz_ma_dwadziescia_jeden_ikon() -> None:
    nazwy = re.findall(r'<symbol id="([^"]+)"', (STRONA / "ikony.svg").read_text(encoding="utf-8"))
    assert len(nazwy) == 21
    assert set(nazwy) == IKONY


def test_siatka_symboli_zgodna_z_naglowkiem() -> None:
    tekst = (STRONA / "ikony.svg").read_text(encoding="utf-8")
    siatki = dict(re.findall(r'<symbol id="([^"]+)" viewBox="([^"]+)"', tekst))
    assert siatki.pop("znak") == "0 0 28 28"
    assert set(siatki.values()) == {"0 0 24 24"}


def test_stare_czcionki_maja_te_same_pliki() -> None:
    pliki = {plik.name: _sha256(plik) for plik in STARE_CZCIONKI.iterdir() if plik.is_file()}
    assert pliki == SHA256


def test_kopie_czcionek_maja_bajty_starych_plikow() -> None:
    kopie = {plik.name: _sha256(plik) for plik in (STRONA / "czcionki").iterdir()}
    assert kopie == {
        "IBMPlexSans-Regular.ttf": SHA256["IBMPlexSans-Regular.ttf"],
        "IBMPlexSans-SemiBold.ttf": SHA256["IBMPlexSans-SemiBold.ttf"],
        "LICENSE-IBMPlexSans.txt": SHA256["LICENSE-IBMPlexSans.txt"],
    }


def _deklaracje(selektor: str) -> dict[str, str]:
    # Deklaracje jednej reguły z arkusza składników, bez kaskady: test sprawdza, co reguła ustawia
    arkusz = (STRONA / "skladniki.css").read_text(encoding="utf-8")
    blok = re.search(re.escape(selektor) + r" \{([^}]*)\}", arkusz)
    assert blok is not None, selektor
    wynik: dict[str, str] = {}
    for deklaracja in blok.group(1).split(";"):
        if deklaracja.strip():
            wlasnosc, wartosc = deklaracja.split(":", 1)
            wynik[wlasnosc.strip()] = wartosc.strip()
    return wynik


def test_karta_logowania_jest_waska_i_na_srodku() -> None:
    # Szerokość karty jak w makiecie (680 px), a marginesy auto stawiają ją na środku
    reguly = _deklaracje(".karta-auth")
    assert reguly["max-width"] == "680px"
    assert reguly["margin-inline"] == "auto"


def test_pierwsza_droga_w_karcie_bez_podwojnego_odstepu_i_linii() -> None:
    # Odstęp pod nagłówkiem daje już gap karty, więc pierwsza droga nie dokłada marginesu, wypełnienia ani kreski
    assert _deklaracje(".karta-auth > .droga:first-of-type") == {
        "margin-top": "0",
        "padding-top": "0",
        "border-top": "0",
    }


def test_znak_na_logowaniu_ma_rozmiar_siatki_symbolu() -> None:
    # Znak stoi w treści bez opakowania, a jego rozmiar to siatka symbolu `znak` w arkuszu ikon
    tekst = (STRONA / "ikony.svg").read_text(encoding="utf-8")
    siatka = dict(re.findall(r'<symbol id="([^"]+)" viewBox="([^"]+)"', tekst))["znak"].split()[2]
    assert _deklaracje('#tresc > svg.ikona[role="img"]') == {"width": f"{siatka}px", "height": f"{siatka}px"}
