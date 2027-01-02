"""Ekran „Koszty samochodu” w menu CIT: formularz kosztu i formularz dowodu emisji.

Ekran niczego nie liczy. Koszt i nadwyżkę ponad limit liczy `cit.samochod_koszt_dodaj`, a dowód zapisuje
`cit.samochod_dowod_zapisz`. Obie operacje mają warunek spółki w `dostepnosc`, więc ekran nie ma własnego.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu
    from eliczydlo.strona.widok import Formularz, Komunikat

ADRES = "/cit/samochod"
OPERACJA_KOSZTU = "cit.samochod_koszt_dodaj"
OPERACJA_DOWODU = "cit.samochod_dowod_zapisz"


@dataclass(frozen=True, slots=True)
class EkranSamochod:
    # Dane szablonu `ekrany/cit_samochod.html`; `baza.html` czyta `komunikat`
    tytul: str
    zdanie: str
    koszt: Formularz
    dowod: Formularz
    komunikat: Komunikat | None


def _widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op_kosztu = stan.rejestr.operacja(OPERACJA_KOSZTU)
    koszt = formularz_operacji(k, op_kosztu, stan)
    dowod = formularz_operacji(k, stan.rejestr.operacja(OPERACJA_DOWODU), stan)
    komunikat = stan.komunikat
    # Odmowa trafia do pól tego formularza, którego są w niej pola; komunikat bierze się z pierwszego wywołania
    if stan.odmowy:
        koszt, komunikat = formularz_z_odmowa(koszt, stan.odmowy)
        dowod, _ = formularz_z_odmowa(dowod, stan.odmowy)
    return WidokEkranu(
        szablon="ekrany/cit_samochod.html",
        dane=EkranSamochod(
            tytul=op_kosztu.nazwa,
            zdanie=op_kosztu.opis,
            koszt=koszt,
            dowod=dowod,
            komunikat=komunikat,
        ),
    )


EKRAN = Ekran(
    adres=ADRES,
    nazwa="Koszty samochodu",
    operacje=(OPERACJA_KOSZTU, OPERACJA_DOWODU),
    widok=_widok,
    menu=Menu("CIT", 33),
)
