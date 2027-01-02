"""Zapis jednostki prawa, np. `art. 87(1) § 1 pkt 1` albo `zał. 1 cz. IV`.

Walidacja danych, wycinanie brzmień i podział zbioru czytają zapis tą samą gramatyką,
więc żadne z nich nie ma własnej.
"""

import re

# Numer z literą albo literami, np. `146ef`, `3za`, `1ł`. Polskie litery są w tekście ustaw, więc zapis je przyjmuje.
# Zakresów, słowa „i” i `zd.` zapis nie ma.
_NUMER = r"[0-9]+[a-ząćęłńóśźż]*"
# Indeks górny stoi w nawiasie, np. `94(3a)`, `270 pkt 2(1)`.
_X = rf"{_NUMER}(?:\({_NUMER}\))?"
_LITERA = r"[a-z]+"
_RZYMSKA = r"[IVXLCDM]+"

# Każda forma zaczyna się od własnego słowa, więc alternatywa nie ma dwuznacznych dopasowań.
_FORMY = (
    rf"art\. {_X}(?: § {_X})?(?: ust\. {_X})?(?: pkt {_X})?(?: lit\. {_LITERA})?(?: tiret {_NUMER})?",
    rf"§ {_X}(?: ust\. {_X})?(?: pkt {_X})?(?: lit\. {_LITERA})?(?: zał\. {_NUMER})?",
    rf"pkt {_NUMER}(?: lit\. {_LITERA})?",
    rf"poz\. {_NUMER}",
    rf"zał\. {_NUMER}(?: cz\. {_RZYMSKA})?(?: poz\. {_X})?",
)

JEDNOSTKA: re.Pattern[str] = re.compile("|".join(f"(?:{forma})" for forma in _FORMY))


def sprawdz_jednostke(eli: str, jednostka: str) -> None:
    """Rzuca `ValueError`, gdy zapis nie pasuje do gramatyki. `eli` mówi, w którym akcie zapis leży."""
    if JEDNOSTKA.fullmatch(jednostka) is None:
        raise ValueError(f"zapis jednostki {jednostka!r} w akcie {eli} nie pasuje do gramatyki")
