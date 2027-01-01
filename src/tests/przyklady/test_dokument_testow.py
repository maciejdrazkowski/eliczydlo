"""Rozdziały o wzorze kroku nowego modułu i usunięciu starego modułu w `docs/reguly/testy-i-kontrola-jakosci.md`.

Test sprawdza treść dokumentu, którą wykonawca kroku przepisuje do pracy: kolejność
sesji, wzór `opis.toml` i zlecenia ról. Zielony przykład PCC i porównanie z liczbami
sprawdza się osobno, na uruchomionym module.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DOKUMENT = REPO / "docs" / "reguly" / "testy-i-kontrola-jakosci.md"
ROZDZIAL_1 = "## 1. Wzór kroku nowego modułu"
ROZDZIAL_2 = "## 2. Usunięcie starego modułu"
KROKI_KOLEJNOSCI = (
    "1. Planista modułu pisze",
    "2. Autor A pisze",
    "3. Czytelnik starych testów",
    "4. Sprawdzający B pisze",
    "5. Autor kodu C pisze",
    "6. Porównanie silników",
)
DZIEN_JAK_W_CZYTAJ_NA = {
    "dzien_zdarzenia",
    "koniec_okresu",
    "poczatek_roku_podatkowego",
    "koniec_roku_podatkowego",
    "poczatek_roku_obrotowego",
    "dzien_bilansowy",
}
POLECENIE_USUN = "python scripts/los_testow.py usun --modul M"
ODMOWY_USUN = (
    "- moduł nie ma żadnego wiersza w `LOS.tsv`;",
    "- wiersz modułu ma los `DO_DECYZJI` albo stan `CZEKA`;",
    "- wiersz ma następcę, a jego stan nie jest `ZASTAPIONY`;",
    "- plik modułu ma też wiersze innego modułu albo losu `ZOSTAJE`",
)


def _tekst() -> str:
    return DOKUMENT.read_text(encoding="utf-8")


def _wiersz_tabeli(tekst: str, poczatek: str) -> list[str]:
    """Komórki wiersza tabeli zaczynającego się od `poczatek`, bez brzegowych pustych pól."""
    wiersze = [linia for linia in tekst.splitlines() if linia.startswith(f"| {poczatek}")]
    assert len(wiersze) == 1, f"wiersz {poczatek!r} tabeli: {len(wiersze)} zamiast 1"
    return [komorka.strip() for komorka in wiersze[0].strip().strip("|").split("|")]


def test_dokument_ma_rozdzialy_1_i_2_w_tej_kolejnosci() -> None:
    tekst = _tekst()
    assert tekst.count(ROZDZIAL_1) == 1
    assert tekst.count(ROZDZIAL_2) == 1
    assert tekst.index(ROZDZIAL_1) < tekst.index(ROZDZIAL_2)


def test_kolejnosc_pracy_ma_sesje_w_porzadku_z_kontraktu() -> None:
    tekst = _tekst()
    pozycje = [tekst.index(krok) for krok in KROKI_KOLEJNOSCI]
    assert all(poprzednia < nastepna for poprzednia, nastepna in zip(pozycje, pozycje[1:]))


def test_wzor_opis_toml_sie_parsuje_i_ma_tabele_z_kontraktu() -> None:
    tekst = _tekst()
    poczatek = tekst.index("### Wzór `opis.toml`")
    blok = tekst.index("```toml\n", poczatek) + len("```toml\n")
    koniec = tekst.index("```", blok)
    dane = tomllib.loads(tekst[blok:koniec])
    assert {"pytanie", "dzien", "pola", "kwoty", "ustalenia", "odmowy"} <= set(dane)
    assert dane["dzien"] in DZIEN_JAK_W_CZYTAJ_NA
    assert all("." in kod for kod in dane["odmowy"])


def test_zlecenie_a_nie_dostaje_kodu_regul() -> None:
    komorki = _wiersz_tabeli(_tekst(), "A, autor przykładów")
    assert "`reguly.py`" in komorki[2]
    assert "stare testy" in komorki[2]


def test_zlecenie_b_nie_dostaje_repozytorium_ani_jednostek_a() -> None:
    komorki = _wiersz_tabeli(_tekst(), "B, sprawdzający")
    assert "repozytorium" in komorki[2]
    assert "jednostki wybrane przez A" in komorki[2]


def test_zlecenie_c_nie_zmienia_przykladow() -> None:
    komorki = _wiersz_tabeli(_tekst(), "C, autor kodu")
    assert "`src/przyklady/`" in komorki[2]


def test_polecenie_usun_opisuje_odmowy_i_brak_kasowania() -> None:
    tekst = _tekst()
    poczatek = tekst.index(ROZDZIAL_2)
    rozdzial = tekst[poczatek:]
    assert POLECENIE_USUN in rozdzial
    for odmowa in ODMOWY_USUN:
        assert odmowa in rozdzial
    assert "Polecenie niczego nie kasuje." in rozdzial


def test_dokument_bez_pauz_i_polpauz() -> None:
    tekst = _tekst()
    assert "\u2014" not in tekst
    assert "\u2013" not in tekst
