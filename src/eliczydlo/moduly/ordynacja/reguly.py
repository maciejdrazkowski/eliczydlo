"""Reguły ordynacji podatkowej: składa wybory z plików tematycznych."""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.dane_nadplata import DaneKorekty, DaneUrzeduOkresu, DaneZwrotu
from eliczydlo.moduly.ordynacja.dane_naleznosci import DaneEgzekucji, DaneOdsetekStalych, DaneOdsetekUstawowych
from eliczydlo.moduly.ordynacja.dane_korekta import DaneKorekty81b
from eliczydlo.moduly.ordynacja.dane_ulgi import DaneProlongacyjnej, DaneRodzajuStawki, DaneUmorzenia
from eliczydlo.moduly.ordynacja.dane_odsetki import DaneOdsetek
from eliczydlo.moduly.ordynacja.dane_pismo_termin import DanePisma
from eliczydlo.moduly.ordynacja.dane_sprawozdanie import DaneSprawozdania
from eliczydlo.moduly.ordynacja.dane_zaliczenie import DaneFormyZaplaty, DaneZaliczenia
from eliczydlo.moduly.ordynacja.reguly_nadplata import KODY_ODMOW as KODY_ODMOW_NADPLATA
from eliczydlo.moduly.ordynacja.reguly_nadplata import WYBORY as WYBORY_NADPLATA
from eliczydlo.moduly.ordynacja.reguly_naleznosci import KOSZTY_EGZEKUCJI, ODSETKI_STALE, ODSETKI_USTAWOWE
from eliczydlo.moduly.ordynacja.reguly_pismo_termin import KODY_ODMOW as KODY_ODMOW_PISMO_TERMIN
from eliczydlo.moduly.ordynacja.reguly_pismo_termin import ZACHOWANIE_TERMINU
from eliczydlo.moduly.ordynacja.reguly_korekta import KODY_ODMOW as KODY_ODMOW_KOREKTA
from eliczydlo.moduly.ordynacja.reguly_korekta import PRAWO_DO_KOREKTY
from eliczydlo.moduly.ordynacja.reguly_odsetki import KODY_ODMOW as KODY_ODMOW_ODSETKI
from eliczydlo.moduly.ordynacja.reguly_odsetki import ODSETKI
from eliczydlo.moduly.ordynacja.reguly_sprawozdanie import KODY_ODMOW as KODY_ODMOW_SPRAWOZDANIA
from eliczydlo.moduly.ordynacja.reguly_sprawozdanie import SPRAWOZDANIE
from eliczydlo.moduly.ordynacja.reguly_termin_zaplaty import KODY_ODMOW as KODY_ODMOW_TERMIN_ZAPLATY
from eliczydlo.moduly.ordynacja.reguly_ulgi import KODY_ODMOW as KODY_ODMOW_ULGI
from eliczydlo.moduly.ordynacja.reguly_ulgi import WYBORY as WYBORY_ULGI
from eliczydlo.moduly.ordynacja.reguly_zaliczenie import KODY_ODMOW as KODY_ODMOW_ZALICZENIA
from eliczydlo.moduly.ordynacja.reguly_zaliczenie import WYBORY as WYBORY_ZALICZENIA
from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[
    Wybor[DaneOdsetekUstawowych]
    | Wybor[DaneOdsetekStalych]
    | Wybor[DaneEgzekucji]
    | Wybor[DaneOdsetek]
    | Wybor[DaneSprawozdania]
    | Wybor[DaneZaliczenia]
    | Wybor[DaneFormyZaplaty]
    | Wybor[DaneKorekty]
    | Wybor[DaneUrzeduOkresu]
    | Wybor[DaneZwrotu]
    | Wybor[DanePisma]
    | Wybor[DaneKorekty81b]
    | Wybor[DaneRodzajuStawki]
    | Wybor[DaneProlongacyjnej]
    | Wybor[DaneUmorzenia],
    ...
] = (
    ODSETKI_USTAWOWE,
    ODSETKI_STALE,
    KOSZTY_EGZEKUCJI,
    ODSETKI,
    SPRAWOZDANIE,
    *WYBORY_ZALICZENIA,
    *WYBORY_NADPLATA,
    ZACHOWANIE_TERMINU,
    PRAWO_DO_KOREKTY,
    *WYBORY_ULGI,
)

KODY_ODMOW: tuple[str, ...] = (
    *KODY_ODMOW_ODSETKI,
    *KODY_ODMOW_SPRAWOZDANIA,
    *KODY_ODMOW_TERMIN_ZAPLATY,
    *KODY_ODMOW_ZALICZENIA,
    *KODY_ODMOW_NADPLATA,
    *KODY_ODMOW_PISMO_TERMIN,
    *KODY_ODMOW_KOREKTA,
    *KODY_ODMOW_ULGI,
)
