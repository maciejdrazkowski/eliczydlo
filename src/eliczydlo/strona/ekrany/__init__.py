"""Ekrany strony: zestawy operacji z własnym widokiem, bez liczenia w szablonie.

Ekran to adres GET z widokiem. Zapis idzie na trasę operacji, a po odmowie ta trasa
woła ten sam widok z wartościami i odmowami, więc ekran nie ma własnej trasy POST.
Każdy ekran z osobnym modułem dopisuje się do krotki `EKRANY` tutaj.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from eliczydlo.operacje.deklaracja import Menu
    from eliczydlo.operacje.rejestr import Rejestr
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.silnik.odmowa import OpisOdmowy
    from eliczydlo.silnik.okres import Okres
    from eliczydlo.silnik.rejestr_firm import WpisFirmy
    from eliczydlo.strona.widok import Komunikat


@dataclass(frozen=True, slots=True)
class StanEkranu:
    parametry: tuple[tuple[str, str], ...]
    miesiac: Okres
    wartosci: tuple[tuple[str, str], ...]
    odmowy: tuple[OpisOdmowy, ...]
    id_polecenia: str
    komunikat: Komunikat | None
    firmy: tuple[WpisFirmy, ...]
    rejestr: Rejestr
    ekrany: tuple[Ekran, ...]


@dataclass(frozen=True, slots=True)
class WidokEkranu:
    # Nazwa szablonu w `strona/szablony` i dataklasa, która w szablonie jest jako `e`
    szablon: str
    dane: object


@dataclass(frozen=True, slots=True)
class Ekran:
    adres: str
    nazwa: str
    # Pierwsza operacja jest główna: z jej `dostepnosc` menu bierze stan ekranu. Ekran bez operacji, np. wybór miesiąca, nie ma menu.
    operacje: tuple[str, ...]
    widok: Callable[[Kontekst, StanEkranu], WidokEkranu]
    menu: Menu | None = None

    def __post_init__(self) -> None:
        if self.menu is not None and not self.operacje:
            raise ValueError(f"Ekran {self.adres} ma menu, ale nie ma żadnej operacji")


# Import na końcu: ekran importuje `Ekran` i `WidokEkranu` z tego pakietu, więc muszą być już zdefiniowane
from eliczydlo.strona.ekrany.pcc_czynnosc import EKRAN as EKRAN_PCC_CZYNNOSC  # noqa: E402
from eliczydlo.strona.ekrany.ryczalt_przychod import EKRAN as EKRAN_RYCZALT_PRZYCHOD  # noqa: E402
from eliczydlo.strona.ekrany.ryczalt_zmniejszenie import EKRAN as EKRAN_RYCZALT_ZMNIEJSZENIE  # noqa: E402
from eliczydlo.strona.ekrany.ryczalt_roznica import EKRAN as EKRAN_RYCZALT_ROZNICA  # noqa: E402
from eliczydlo.strona.ekrany.ryczalt_zbycie import EKRAN as EKRAN_RYCZALT_ZBYCIE  # noqa: E402
from eliczydlo.strona.ekrany.firma_dane import EKRAN_FIRMA_DANE  # noqa: E402
from eliczydlo.strona.ekrany.wspolnicy import EKRAN_OSOBY, EKRAN_WSPOLNICY  # noqa: E402
from eliczydlo.strona.ekrany.wspolnik_wystapil import EKRAN as EKRAN_WSPOLNIK_WYSTAPIL  # noqa: E402
from eliczydlo.strona.ekrany.pit_darowizna import EKRAN as EKRAN_PIT_DAROWIZNA  # noqa: E402
from eliczydlo.strona.ekrany.pit_wybory import EKRAN as EKRAN_PIT_WYBORY  # noqa: E402
from eliczydlo.strona.ekrany.o_programie import EKRAN as EKRAN_O_PROGRAMIE  # noqa: E402
from eliczydlo.strona.ekrany.umowa_placowa import EKRAN as EKRAN_UMOWA_PLACOWA  # noqa: E402
from eliczydlo.strona.ekrany.ksiegi_dekret import EKRAN as EKRAN_KSIEGI_DEKRET  # noqa: E402
from eliczydlo.strona.ekrany.okres import EKRAN as EKRAN_OKRES  # noqa: E402
from eliczydlo.strona.ekrany.podatek_lokalny import EKRAN as EKRAN_PODATEK_LOKALNY  # noqa: E402
from eliczydlo.strona.ekrany.podatek_lokalny_licz import EKRAN as EKRAN_PODATEK_LOKALNY_LICZ  # noqa: E402
from eliczydlo.strona.ekrany.przeksztalcenie import EKRAN as EKRAN_PRZEKSZTALCENIA  # noqa: E402
from eliczydlo.strona.ekrany.doradca_zmiany import EKRAN as EKRAN_DORADCA_ZMIANY  # noqa: E402
from eliczydlo.strona.ekrany.doradca_pomysly import EKRAN as EKRAN_DORADCA_POMYSLY  # noqa: E402
from eliczydlo.strona.ekrany.faktury_oss import EKRAN as EKRAN_FAKTURY_OSS  # noqa: E402
from eliczydlo.strona.ekrany.ulgi import EKRANY_ULGI  # noqa: E402
from eliczydlo.strona.ekrany.zus_mzp import EKRAN as EKRAN_ZUS_MZP  # noqa: E402
from eliczydlo.strona.ekrany.zus_wspolnik import EKRAN as EKRAN_ZUS_WSPOLNIK  # noqa: E402
from eliczydlo.strona.ekrany.ordynacja_sprawy import EKRAN as EKRAN_SPRAWY_URZEDOWE  # noqa: E402
from eliczydlo.strona.ekrany.place_zgloszenie import EKRAN as EKRAN_PLACE_ZGLOSZENIE  # noqa: E402
from eliczydlo.strona.ekrany.cit_samochod import EKRAN as EKRAN_CIT_SAMOCHOD  # noqa: E402
from eliczydlo.strona.ekrany.cit_cfc import EKRAN as EKRAN_CIT_CFC  # noqa: E402
from eliczydlo.strona.ekrany.kpir_wpis import EKRAN as EKRAN_KPIR_WPIS  # noqa: E402
from eliczydlo.strona.ekrany.kpir_spis import EKRAN as EKRAN_KPIR_SPIS  # noqa: E402

EKRANY: tuple[Ekran, ...] = (
    EKRAN_PCC_CZYNNOSC,
    EKRAN_FAKTURY_OSS,
    EKRAN_RYCZALT_PRZYCHOD,
    EKRAN_RYCZALT_ZMNIEJSZENIE,
    EKRAN_RYCZALT_ROZNICA,
    EKRAN_RYCZALT_ZBYCIE,
    EKRAN_FIRMA_DANE,
    EKRAN_OSOBY,
    EKRAN_WSPOLNICY,
    EKRAN_WSPOLNIK_WYSTAPIL,
    EKRAN_ZUS_WSPOLNIK,
    EKRAN_PIT_DAROWIZNA,
    EKRAN_PIT_WYBORY,
    EKRAN_O_PROGRAMIE,
    EKRAN_UMOWA_PLACOWA,
    EKRAN_KSIEGI_DEKRET,
    EKRAN_OKRES,
    EKRAN_PODATEK_LOKALNY,
    EKRAN_PODATEK_LOKALNY_LICZ,
    EKRAN_PRZEKSZTALCENIA,
    EKRAN_DORADCA_ZMIANY,
    EKRAN_DORADCA_POMYSLY,
    EKRAN_SPRAWY_URZEDOWE,
    EKRAN_PLACE_ZGLOSZENIE,
    EKRAN_CIT_SAMOCHOD,
    EKRAN_CIT_CFC,
    EKRAN_KPIR_WPIS,
    EKRAN_KPIR_SPIS,
    *EKRANY_ULGI,
    EKRAN_ZUS_MZP,
)
