"""Krok `ustal` zapisany w [ustalenia] jako napis porównuje się dokładnie, także gdy ma same cyfry."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from przyklady.format import wczytaj
from przyklady.kalkulator import sprawdz_rachunek

OPIS = """\
pytanie = "Jaki numer?"
dzien = "dzien_zdarzenia"

[pola]

[kwoty]
suma = "Suma"

[ustalenia]
numer = "Numer rachunku"
kwota = "Kwota"

[odmowy]
"""

PRZYKLAD = """\
opis = "Test napisowego ustalenia."
na_dzien = 2027-01-20
brak = []

[cechy]
forma = "JDG"
ksiega = "KPIR"
opodatkowanie = "SKALA"
vat = "CZYNNY"

[dane]

[[podstawa]]
eli = "DU/1997/926"
jednostka = "art. 61b § 2 pkt 3"
cytat = "numer porządkowy rachunku bankowego"

[[rachunek]]
krok = "numer"
dzialanie = "ustal"
z = ["na_dzien"]
wynik = "{numer_wynik}"
podstawy = [1]
{kwota_rachunek}
[ustalenia]
numer = "{numer_ustalenie}"
{kwota_ustalenie}
[autor]
sesja = "test"
dzien = 2027-01-02
"""


def _przyklad(tmp_path: Path, numer_wynik: str, numer_ustalenie: str, kwota: str | None = None) -> tuple[str, ...]:
    katalog = tmp_path / "ordynacja" / "wplata_test"
    katalog.mkdir(parents=True)
    (katalog / "opis.toml").write_text(OPIS, encoding="utf-8")
    kwota_rachunek = ""
    kwota_ustalenie = ""
    if kwota is not None:
        kwota_rachunek = (
            '\n[[rachunek]]\nkrok = "kwota"\ndzialanie = "ustal"\nz = ["na_dzien"]\n'
            f'wynik = "{kwota}"\npodstawy = [1]\n'
        )
        kwota_ustalenie = ""
    tresc = PRZYKLAD.format(
        numer_wynik=numer_wynik,
        numer_ustalenie=numer_ustalenie,
        kwota_rachunek=kwota_rachunek,
        kwota_ustalenie=kwota_ustalenie,
    )
    plik = katalog / "001.toml"
    plik.write_text(tresc, encoding="utf-8")
    return sprawdz_rachunek(wczytaj(plik))


def test_numer_z_zerem_na_poczatku_jest_zgodny(tmp_path: Path) -> None:
    assert _przyklad(tmp_path, "0012", "0012") == ()


def test_numer_rozny_o_jedna_cyfre_jest_odrzucony(tmp_path: Path) -> None:
    bledy = _przyklad(tmp_path, "0012", "0011")
    assert len(bledy) == 1
    assert "ustalenia.numer" in bledy[0]


def test_numer_bez_zera_na_poczatku_nie_jest_zgodny_z_zerem(tmp_path: Path) -> None:
    # Zamiana na liczbę zrównałaby "0012" z "12", a porównanie napisów nie.
    bledy = _przyklad(tmp_path, "0012", "12")
    assert len(bledy) >= 1
    assert any("ustalenia.numer" in b for b in bledy)


def test_kwota_w_ustal_zostaje_liczba(tmp_path: Path) -> None:
    katalog = tmp_path / "ordynacja" / "wplata_kwota"
    katalog.mkdir(parents=True)
    (katalog / "opis.toml").write_text(OPIS, encoding="utf-8")
    tresc = PRZYKLAD.format(
        numer_wynik="0012",
        numer_ustalenie="0012",
        kwota_rachunek='\n[[rachunek]]\nkrok = "kwota"\ndzialanie = "ustal"\nz = ["na_dzien"]\n'
        'wynik = "1230.00"\npodstawy = [1]\n',
        kwota_ustalenie="",
    )
    plik = katalog / "001.toml"
    plik.write_text(tresc, encoding="utf-8")
    przyklad = wczytaj(plik)
    wyniki = {krok.krok: krok.wynik for krok in przyklad.rachunek}
    assert wyniki["kwota"] == Decimal("1230.00")
    assert isinstance(wyniki["kwota"], Decimal)
    assert isinstance(wyniki["numer"], str)
