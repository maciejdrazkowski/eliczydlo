"""Usługi modułu cit: kody odmów z tematów i eksport usług uproszczeń cen transferowych."""

from __future__ import annotations

from eliczydlo.moduly.cit.odpowiedzi import czesciowe, odpowiedzi, zapisz_odpowiedzi
from eliczydlo.moduly.cit.reguly_zrodlo import KODY_ODMOW as KODY_ODMOW_ZRODLA
from eliczydlo.moduly.cit.reguly_zrodlo_obowiazki import KODY_ODMOW as KODY_ODMOW_ZRODLA_OBOWIAZKI
from eliczydlo.moduly.cit.reguly_tpr import KODY_ODMOW as KODY_ODMOW_TPR
from eliczydlo.moduly.cit.usluga_budynki import KODY_ODMOW as KODY_ODMOW_BUDYNKI
from eliczydlo.moduly.cit.usluga_zaklady import KODY_ODMOW as KODY_ODMOW_ZAKLADY
from eliczydlo.moduly.cit.usluga_pozyczki import KODY_ODMOW as KODY_ODMOW_POZYCZKI
from eliczydlo.moduly.cit.usluga_raportowanie import informacja_o_grupie, schemat_podatkowy
from eliczydlo.moduly.cit.usluga_rezydencja import rezydencja_osoby
from eliczydlo.moduly.cit.usluga_rok import KODY_ODMOW as KODY_ODMOW_ROK
from eliczydlo.moduly.cit.usluga_roznice import KODY_ODMOW as KODY_ODMOW_ROZNICE
from eliczydlo.moduly.cit.usluga_zle_dlugi import KODY_ODMOW as KODY_ODMOW_ZLE_DLUGI
from eliczydlo.moduly.cit.usluga_roznice_plac import KODY_ODMOW as KODY_ODMOW_ROZNICE_PLAC
from eliczydlo.moduly.cit.usluga_propozycja_nkup import (
    KODY_ODMOW as KODY_ODMOW_PROPOZYCJA_NKUP,
    adres_pozycji,
    cofnij_pozycje,
    pozycje_miesiaca,
    przyjmij_pozycje,
    skutek_trwa,
)
from eliczydlo.moduly.cit.usluga_finansowanie_nkup import KODY_ODMOW as KODY_ODMOW_FINANSOWANIE
from eliczydlo.moduly.cit.usluga_kapital_wlasny import KODY_ODMOW as KODY_ODMOW_KAPITAL_WLASNY
from eliczydlo.moduly.cit.usluga_samochody import KODY_ODMOW as KODY_ODMOW_SAMOCHOD
from eliczydlo.moduly.cit.usluga_rok import (
    data_zlozenia_zeznania,
    daty_zeznan,
    profil,
    rok_numer,
    rok_podatkowy,
    sprawdz_jeden_rok_w_roku,
    sprawdz_podatnika,
    termin_zeznania,
)
from eliczydlo.moduly.cit.usluga_stawka import KODY_ODMOW as KODY_ODMOW_STAWKA
from eliczydlo.moduly.cit.usluga_stawka import sprawdz_malego
from eliczydlo.moduly.cit.usluga_podatki_szczegolne import KODY_ODMOW as KODY_ODMOW_PODATKI_SZCZEGOLNE
from eliczydlo.moduly.cit.usluga_terminy import termin_platnosci, zobowiazania
from eliczydlo.moduly.cit.usluga_uproszczenia_tp import pozyczka_uproszczona, uslugi_niskiej_wartosci

KODY_ODMOW: tuple[str, ...] = (
    *KODY_ODMOW_POZYCZKI,
    *KODY_ODMOW_ROK,
    *KODY_ODMOW_ZLE_DLUGI,
    *KODY_ODMOW_STAWKA,
    *KODY_ODMOW_ROZNICE,
    *KODY_ODMOW_ROZNICE_PLAC,
    *KODY_ODMOW_PROPOZYCJA_NKUP,
    *KODY_ODMOW_SAMOCHOD,
    *KODY_ODMOW_BUDYNKI,
    *KODY_ODMOW_ZRODLA,
    *KODY_ODMOW_ZRODLA_OBOWIAZKI,
    *KODY_ODMOW_ZAKLADY,
    *KODY_ODMOW_FINANSOWANIE,
    *KODY_ODMOW_KAPITAL_WLASNY,
    *KODY_ODMOW_TPR,
    *KODY_ODMOW_PODATKI_SZCZEGOLNE,
)

__all__ = [
    "KODY_ODMOW",
    "czesciowe",
    "data_zlozenia_zeznania",
    "daty_zeznan",
    "informacja_o_grupie",
    "odpowiedzi",
    "pozyczka_uproszczona",
    "profil",
    "rezydencja_osoby",
    "rok_numer",
    "rok_podatkowy",
    "schemat_podatkowy",
    "sprawdz_jeden_rok_w_roku",
    "sprawdz_malego",
    "sprawdz_podatnika",
    "termin_platnosci",
    "termin_zeznania",
    "uslugi_niskiej_wartosci",
    "zapisz_odpowiedzi",
    "zobowiazania",
    "adres_pozycji",
    "cofnij_pozycje",
    "pozycje_miesiaca",
    "przyjmij_pozycje",
    "skutek_trwa",
]
