"""Ekran ręcznego dekretu w księgach: formularz `ksiegi.dekret_zapisz` z sumami Wn i Ma pod pozycjami.

Ekran to adres GET z widokiem. Zapis idzie na trasę operacji, a po odmowie ta trasa woła ten sam widok
z wartościami. Sumy liczy usługa z wartości, które użytkownik wpisał, bez zapisu do bazy.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_dekret import PozycjaDekretu, Strona
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.silnik.kwoty import kwota_tekst, kwota_z_tekstu
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "ksiegi.dekret_zapisz"
_STRONA_POLA = re.compile(r"pozycje\.\d+\.strona")


def _pozycje(wartosci: dict[str, str]) -> tuple[PozycjaDekretu, ...]:
    # Pozycja bez strony albo z kwotą, której nie da się odczytać, nie wchodzi do sum. Odmowę zgłosi zapis.
    wynik: list[PozycjaDekretu] = []
    for klucz, strona in wartosci.items():
        if _STRONA_POLA.fullmatch(klucz) is None or strona not in ("WN", "MA"):
            continue
        kwota_klucz = klucz.removesuffix(".strona") + ".kwota"
        try:
            kwota = kwota_z_tekstu(wartosci.get(kwota_klucz, ""))
        except Odmowa:
            continue
        wynik.append(PozycjaDekretu(konto="", strona=Strona[strona], kwota=kwota))
    return tuple(wynik)


def _widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(OPERACJA)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    podglad = usluga.podglad_pozycji(_pozycje(dict(stan.wartosci)))
    zdanie = (
        f"Suma Wn {kwota_tekst(podglad.suma_wn)} zł, suma Ma {kwota_tekst(podglad.suma_ma)} zł, "
        f"różnica {kwota_tekst(podglad.roznica)} zł."
    )
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=zdanie, formularz=formularz, komunikat=komunikat),
    )


EKRAN = Ekran(
    adres="/ksiegi/dekret/nowy",
    nazwa="Dekret",
    # Bilans otwarcia idzie tym samym ekranem w trybie BO, więc jest drugi w spisie operacji
    operacje=(OPERACJA, "ksiegi.bilans_otwarcia"),
    widok=_widok,
    menu=Menu("Księgi", 40),
)
