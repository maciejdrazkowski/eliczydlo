"""Kwota ze starej bazy, zapisana jako tekst z kropką, na grosze nowego układu.

Napis z ułamkiem grosza nie mówi, jak go zaokrąglić, a program nie zgaduje, więc
taki napis odrzucamy zamiast zaokrąglać.
"""

import re

from eliczydlo.silnik.odmowa import Odmowa

_KWOTA = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")


def na_gr(tekst: str | None) -> int | None:
    """Zamienia kwotę z kropką na grosze ze znakiem. `None` zostaje `None`, bo brak kwoty to nie zero."""
    if tekst is None:
        return None
    if _KWOTA.fullmatch(tekst) is None:
        raise _nieczytelna(tekst)
    # Liczba składana z części całkowitej i dwóch cyfr ułamka, bez Decimal,
    # żeby długa kwota nie była cicho zaokrąglana przez kontekst arytmetyki.
    calosc, _, ulamek = tekst.lstrip("-").partition(".")
    if ulamek[2:].strip("0"):
        raise _nieczytelna(tekst)
    grosze = int(calosc) * 100 + int((ulamek + "00")[:2])
    return -grosze if tekst.startswith("-") else grosze


def _nieczytelna(tekst: str) -> Odmowa:
    return Odmowa(
        kod="przeniesienie.kwota_nieczytelna",
        komunikat=f"Kwota „{tekst}” nie jest liczbą w groszach.",
        co_dalej="Popraw kwotę w starym programie. Nowy program kwot nie zaokrągla.",
    )
