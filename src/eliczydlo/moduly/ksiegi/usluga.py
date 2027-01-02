"""Publiczne funkcje modułu ksiąg. Wołający importują je stąd, a nie z plików tematycznych."""

from __future__ import annotations

from eliczydlo.moduly.ksiegi.usluga_okres import (
    miesiac_zamkniety,
    okres_obrotowy,
    okres_obrotowy_na_dzien,
    okresy_obrotowe,
    otworz_okres,
    otworz_okres_w_transakcji,
    podglad_usun_okres,
    podglad_zakoncz_okres,
    poczatek_okresu,
    pokaz_okresy,
    proponuj_okres,
    usun_okres,
    usun_okres_w_transakcji,
    wymagaj_ksiag,
    zakoncz_okres,
    zakoncz_okres_w_transakcji,
)
from eliczydlo.moduly.ksiegi.usluga_konto import (
    dodaj_konto,
    konta,
    konto,
    konto_analityczne_w_transakcji,
    pokaz_konta,
    wczytaj_plan_wzorcowy,
    zmien_konto,
)

# Kody odmów, które moduł zgłasza sam. Kod z bazy (`baza.okres_zamkniety`) należy do silnika bazy.
KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.okres_pola",
    "ksiegi.zle_granice_roku",
    "ksiegi.rok_nie_kalendarzowy",
    "ksiegi.laczenie_tylko_kalendarzowy",
    "ksiegi.nie_druga_polowa",
    "ksiegi.okres_nie_przylega",
    "ksiegi.brak_okresu_obrotowego",
    "ksiegi.dekrety_po_koncu",
    "ksiegi.okres_nie_do_usuniecia",
    "ksiegi.okres_nie_ostatni",
    "ksiegi.nie_prowadzi_ksiag",
    "ksiegi.plan_juz_jest",
    "ksiegi.zly_numer_konta",
    "ksiegi.konto_juz_jest",
    "ksiegi.brak_konta",
    "ksiegi.konto_pola",
)

__all__ = [
    "KODY_ODMOW",
    "dodaj_konto",
    "konta",
    "konto",
    "konto_analityczne_w_transakcji",
    "miesiac_zamkniety",
    "okres_obrotowy",
    "okres_obrotowy_na_dzien",
    "okresy_obrotowe",
    "otworz_okres",
    "otworz_okres_w_transakcji",
    "podglad_usun_okres",
    "podglad_zakoncz_okres",
    "poczatek_okresu",
    "pokaz_konta",
    "pokaz_okresy",
    "proponuj_okres",
    "usun_okres",
    "usun_okres_w_transakcji",
    "wczytaj_plan_wzorcowy",
    "wymagaj_ksiag",
    "zakoncz_okres",
    "zakoncz_okres_w_transakcji",
    "zmien_konto",
]
