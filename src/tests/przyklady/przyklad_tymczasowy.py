"""Plik przykładu w katalogu tymczasowym dla testów formatu, kalkulatora i sprawdzenia.

Reguła leży w `<katalog>/testmod/regula`, więc `wczytaj` czyta przykład tak jak przykład modułu. Opis podaje pola
i jeden kod odmowy. Test dokłada treść przykładu i, gdy trzeba, własną odmowę.
"""

from __future__ import annotations

from pathlib import Path

_OPIS = """pytanie = "Pytanie testowe?"
dzien = "koniec_roku_podatkowego"

[pola]
{pola}
[kwoty]

[ustalenia]

[odmowy]
"kod.x" = "Odmowa testowa."
"""

_NAGLOWEK = """opis = "Przykład testowy."
na_dzien = 2027-03-31

[cechy]
forma = "JDG"
ksiega = "KPIR"
opodatkowanie = "SKALA"
vat = "CZYNNY"

[[podstawa]]
eli = "DU/1991/350"
jednostka = "art. 1"
cytat = "przykładowy tekst"

"""

ODMOWA_DOMYSLNA = '[odmowa]\nkod = "kod.x"\nz = []\npodstawy = []\n'


def zapisz(katalog: Path, pola: tuple[str, ...], tresc: str, odmowa: str = ODMOWA_DOMYSLNA) -> Path:
    """Zapisuje opis i przykład `001` reguły testowej i zwraca ścieżkę przykładu."""
    regula = katalog / "testmod" / "regula"
    regula.mkdir(parents=True, exist_ok=True)
    linie = "".join(f'{pole} = "Pole testowe {pole}."\n' for pole in pola)
    (regula / "opis.toml").write_text(_OPIS.format(pola=linie), encoding="utf-8")
    plik = regula / "001.toml"
    plik.write_text(_NAGLOWEK + tresc + "\n" + odmowa, encoding="utf-8")
    return plik
