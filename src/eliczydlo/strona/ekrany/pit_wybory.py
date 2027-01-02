"""Ekran wyborów do zeznania PIT: formularz `pit.zeznanie_wybory_zapisz` z zapisanymi wyborami roku.

Prawo do rozliczenia, odpowiedzi do ulgi abolicyjnej i rachunek zwrotu rysują się jako rozwinięte pola. Bez wpisanych
wartości formularz pokazuje zapisane wybory, a po odmowie zostaje to, co wpisano. Ekran niczego nie liczy. Zapis idzie
tą samą operacją co CLI.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from eliczydlo.moduly.pit.usluga_zeznanie_wybory import wybory_zeznania
from eliczydlo.operacje.wejscie_danych import na_teksty
from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.operacje.rejestr import OperacjaRejestru
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

ADRES = "/pit/wybory"
OPERACJA = "pit.zeznanie_wybory_zapisz"


def _rok(k: Kontekst, stan: StanEkranu) -> int:
    # Rok z adresu albo z formularza, a bez żadnego rok bieżący
    surowy = (dict(stan.parametry) | dict(stan.wartosci)).get("rok", "")
    return int(surowy) if surowy.isdigit() else k.zegar.dzis().year


def _z_zapisanymi(k: Kontekst, stan: StanEkranu, op: OperacjaRejestru) -> StanEkranu:
    # Formularz z samym adresem pokazuje zapisane wybory roku. Wpisane wartości, także po odmowie, mają pierwszeństwo.
    if stan.wartosci:
        return stan
    zapisane = wybory_zeznania(k, _rok(k, stan), dict(stan.parametry).get("wspolnik_id") or None)
    if zapisane is None:
        return stan
    return dataclasses.replace(stan, wartosci=na_teksty(op, zapisane))


def _widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(OPERACJA)
    stan = _z_zapisanymi(k, stan, op)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
    )


EKRAN = Ekran(adres=ADRES, nazwa="Wybory do zeznania", operacje=(OPERACJA,), widok=_widok)
