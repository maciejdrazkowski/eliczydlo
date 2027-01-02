"""Przykłady operacji „Sprawdź pomysł” dla wspólnego testu wejść.

Dzień jest podany wprost: 1990 r. jest przed cechami firmy, więc lista idzie ścieżką „forma nieznana”
i nie zależy od zegara. Zastrzeżenie bierze stan prawny z `przepisy/akty.toml`, czyli zbioru, który czyta program.
Szukana fraza nie pasuje do żadnego sposobu, więc późniejsze dane sposobów nie zmienią tych przykładów.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.doradca.dane_pomysly import WynikPomyslow
from eliczydlo.moduly.doradca.usluga_pomysly import ZDANIE_PUSTO
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.zastrzezenie import tekst_zastrzezenia
from tests.operacje.przyklad import PrzykladOperacji

# Stan prawny zbioru z `przepisy/akty.toml`, w którym stoi `stan_prawny = 2026-12-15`.
STAN_PRAWNY = date(2026, 12, 15)


def _bez_stanu(k: Kontekst) -> None:
    """Lista i szczegóły tylko czytają, więc przykład nie przygotowuje stanu."""


def _pusta_lista() -> WynikPomyslow:
    return WynikPomyslow(
        wiersze=(),
        ile_mozna=0,
        ile_uwazaj=0,
        ile_innych=0,
        zdanie=ZDANIE_PUSTO,
        sprawdzono_od=None,
        forma_nieznana=True,
        zastrzezenie=tekst_zastrzezenia(STAN_PRAWNY),
    )


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="doradca.pomysly",
        opis="Fraza bez trafienia przed cechami firmy: lista jest pusta, a zdanie mówi, że brak wpisu nie znaczy zakazu.",
        przygotuj=_bez_stanu,
        teksty=(("szukaj", "zzz bez trafienia"), ("wszystkie", "nie"), ("dzien", "1990-01-01")),
        wynik=_pusta_lista(),
    ),
    PrzykladOperacji(
        klucz="doradca.pomysly",
        opis="Ta sama fraza z zakładką Uważaj i pokazaniem wszystkich: zdanie o pustym spisie zostaje.",
        przygotuj=_bez_stanu,
        teksty=(("szukaj", "zzz bez trafienia"), ("zakladka", "UWAZAJ"), ("wszystkie", "tak"), ("dzien", "1990-01-01")),
        wynik=_pusta_lista(),
    ),
    PrzykladOperacji(
        klucz="doradca.pomysl",
        opis="Kod, którego nie ma w spisie: szczegóły odmawiają, a odmowa wskazuje pole kod.",
        przygotuj=_bez_stanu,
        teksty=(("kod", "G999"), ("dzien", "1990-01-01")),
        wynik=None,
        kod_odmowy="doradca.pomysl_nieznany",
    ),
)
