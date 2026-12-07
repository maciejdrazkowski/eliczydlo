"""Jedno pytanie o zamknięcie miesiąca dla obu torów ksiąg.

JDG prowadzi KPiR: miesiąc jest zamknięty, gdy `zamkniecie_miesiaca` ma
wiersz dla niego (pieczęć `kpir.zamkniecie.zamknij_miesiac`). Spółka
pieczętuje OKRES OBROTOWY (`ksiegi.zamkniecie.zamknij_okres`), nie miesiąc:
miesiąc spółki jest zamknięty, gdy okres obrotowy, do którego należy, ma
status `zamkniety`. Miękkie domknięcie miesiąca spółki
(`uslugi.rozliczenie.domknij_miesiac`) zostawia ślad i miesiąca nie zamyka.

Predykat pracuje na miesiącu ('RRRR-MM'), nie na roku: okres obrotowy
spółki może nie pokrywać się z rokiem kalendarzowym.
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date

from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksiegi import model as ksiegi_model


def czy_miesiac_zamkniety(cfg: Konfiguracja, conn: sqlite3.Connection, miesiac: str) -> bool:
    """Czy miesiąc `miesiac` ('RRRR-MM') jest zamknięty dla tego podmiotu."""
    # Import leniwy: `uslugi.ksiegi_dokumenty` ciągnie za sobą `uslugi.faktury`,
    # a ten moduł jest importowany przez usługi, które same korzystają z tego
    # predykatu. Na górze pliku powstałby cykl (tak samo w `uslugi.eksport`).
    from eliczydlo.uslugi import ksiegi_dokumenty

    if not ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return kpir_model.czy_miesiac_zamkniety(conn, miesiac)
    okres = okres_obrotowy_miesiaca(conn, miesiac)
    return okres is not None and okres.status == "zamkniety"


def okres_obrotowy_miesiaca(
    conn: sqlite3.Connection, miesiac: str
) -> ksiegi_model.OkresObrotowy | None:
    """Okres obrotowy, do którego należy miesiąc `miesiac` — albo `None`.

    Pytany jest OSTATNI dzień miesiąca, a dopiero gdy ten wypadnie poza
    okresami — pierwszy. Kolejność nie jest obojętna: pierwszy okres
    obrotowy spółki wolno połączyć z rokiem następnym (`ksiegi.model
    .otworz_okres`, decyzja), więc miesiąc przecięty granicą okresów
    należy do tego, w którym się KOŃCZY — tam trafiają dekrety z jego
    końcówki i tam liczy się zaliczka narastająco.

    `None` znaczy „miesiąc poza wszystkimi okresami" i jest odpowiedzią
    PRAWDZIWĄ, nie brakiem: spółka bez otwartego okresu obrotowego nie ma
    czego domykać. Wołający ma to pokazać zdaniem, nie podstawić okres
    najbliższy."""
    rok = int(miesiac[:4])
    numer = int(miesiac[5:7])
    pierwszy = date(rok, numer, 1)
    ostatni = date(rok, numer, calendar.monthrange(rok, numer)[1])
    znaleziony = ksiegi_model.okres_dla_daty(conn, ostatni)
    if znaleziony is not None:
        return znaleziony
    return ksiegi_model.okres_dla_daty(conn, pierwszy)
