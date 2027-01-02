"""Usługa ordynacji podatkowej: składa funkcje z plików tematycznych."""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.reguly_korekta import KODY_ODMOW as KODY_ODMOW_KOREKTA
from eliczydlo.moduly.ordynacja.reguly_pismo_termin import KODY_ODMOW as KODY_ODMOW_PISMO_TERMIN
from eliczydlo.moduly.ordynacja.usluga_korekta import prawo_do_korekty as prawo_do_korekty
from eliczydlo.moduly.ordynacja.usluga_korekta import sprawdz_korekte as sprawdz_korekte
from eliczydlo.moduly.ordynacja.usluga_naleznosci import KODY_ODMOW as KODY_ODMOW_NALEZNOSCI
from eliczydlo.moduly.ordynacja.usluga_odsetki import KODY_ODMOW as KODY_ODMOW_ODSETKI
from eliczydlo.moduly.ordynacja.usluga_odsetki import odsetki_za_zwloke as odsetki_za_zwloke
from eliczydlo.moduly.ordynacja.usluga_naleznosci import koszty_egzekucji as koszty_egzekucji
from eliczydlo.moduly.ordynacja.usluga_naleznosci import odsetki_stale as odsetki_stale
from eliczydlo.moduly.ordynacja.usluga_naleznosci import odsetki_ustawowe as odsetki_ustawowe
from eliczydlo.moduly.ordynacja.usluga_pismo_termin import zachowanie_terminu as zachowanie_terminu
from eliczydlo.moduly.ordynacja.usluga_postepowania import KODY_ODMOW as KODY_ODMOW_POSTEPOWANIA
from eliczydlo.moduly.ordynacja.usluga_postepowania import lista_postepowan as lista_postepowan
from eliczydlo.moduly.ordynacja.usluga_postepowania import postepowania as postepowania
from eliczydlo.moduly.ordynacja.usluga_sprawozdanie import KODY_ODMOW as KODY_ODMOW_SPRAWOZDANIA
from eliczydlo.moduly.ordynacja.usluga_sprawozdanie import zobowiazania_sprawozdania as zobowiazania_sprawozdania
from eliczydlo.moduly.ordynacja.usluga_terminy import KODY_ODMOW as KODY_ODMOW_TERMINY
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import KODY_ODMOW as KODY_ODMOW_ZALICZENIA
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import forma_zaplaty as forma_zaplaty
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import stan_dlugu as stan_dlugu
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import zalicz_wplate as zalicz_wplate
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = (
    *KODY_ODMOW_NALEZNOSCI,
    *KODY_ODMOW_ODSETKI,
    *KODY_ODMOW_POSTEPOWANIA,
    *KODY_ODMOW_SPRAWOZDANIA,
    *KODY_ODMOW_TERMINY,
    *KODY_ODMOW_ZALICZENIA,
    *KODY_ODMOW_PISMO_TERMIN,
    *KODY_ODMOW_KOREKTA,
)


def zobowiazania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    # Każda część zobowiązań ma własny plik i własne źródło w spisie, więc ta funkcja tylko skleja części.
    return zobowiazania_sprawozdania(k, okres)
