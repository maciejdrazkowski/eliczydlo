"""Reguły ordynacji podatkowej: składa wybory z plików tematycznych."""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.dane_nadplata import DaneKorekty, DaneUrzeduOkresu, DaneZwrotu
from eliczydlo.moduly.ordynacja.dane_naleznosci import DaneEgzekucji, DaneOdsetekStalych, DaneOdsetekUstawowych
from eliczydlo.moduly.ordynacja.dane_korekta import DaneKorekty81b
from eliczydlo.moduly.ordynacja.dane_kontrola_kas import DaneKorektyKas
from eliczydlo.moduly.ordynacja.dane_czynny_zal import DaneCzynnegoZalu, DaneProguKks, DaneWidelek
from eliczydlo.moduly.ordynacja.dane_decyzja import DanePodzialuRaty
from eliczydlo.moduly.ordynacja.dane_pelnomocnictwo import DanePelnomocnictwa, DaneZakonczenia
from eliczydlo.moduly.ordynacja.dane_raty import DaneRaty
from eliczydlo.moduly.ordynacja.dane_handlowe import DaneOdsetekHandlowych, DaneRekompensaty
from eliczydlo.moduly.ordynacja.dane_ulgi import DaneProlongacyjnej, DaneRodzajuStawki, DaneUmorzenia
from eliczydlo.moduly.ordynacja.dane_odsetki import DaneOdsetek
from eliczydlo.moduly.ordynacja.dane_termin_zaplaty import DaneTerminuZaplaty
from eliczydlo.moduly.ordynacja.dane_oprocentowanie import DaneOprocentowania
from eliczydlo.moduly.ordynacja.dane_pisma import (
    DaneDoreczeniaElektronicznego,
    DaneDoreczeniaPapierowego,
    DaneTerminuOdpowiedzi,
    DaneZlozeniaEus,
)
from eliczydlo.moduly.ordynacja.dane_e_us import (
    DaneKorektyOrganu,
    DanePismaAutomatycznego,
    DaneWplatyPoAkceptacji,
    DaneZadaniaJpk,
)
from eliczydlo.moduly.ordynacja.dane_pismo_termin import DanePisma
from eliczydlo.moduly.ordynacja.dane_sprawozdanie import DaneSprawozdania
from eliczydlo.moduly.ordynacja.dane_wplata import DaneWplaty, DaneWplatyZSymbolem
from eliczydlo.moduly.ordynacja.dane_zaliczenie import DaneFormyZaplaty, DaneZaliczenia
from eliczydlo.moduly.ordynacja.reguly_czynny_zal import KODY_ODMOW as KODY_ODMOW_CZYNNY_ZAL
from eliczydlo.moduly.ordynacja.reguly_czynny_zal import WYBORY as WYBORY_CZYNNY_ZAL
from eliczydlo.moduly.ordynacja.reguly_mdr import WYBORY_MDR
from eliczydlo.moduly.ordynacja.reguly_decyzja import WYBORY as WYBORY_DECYZJA
from eliczydlo.moduly.ordynacja.reguly_raty import WYBORY as WYBORY_RATY
from eliczydlo.moduly.ordynacja.dane_koszt_rat import DaneDziennegoKosztu, PlanRat
from eliczydlo.moduly.ordynacja.reguly_koszt_rat import KODY_ODMOW as KODY_ODMOW_KOSZT_RAT
from eliczydlo.moduly.ordynacja.reguly_koszt_rat import WYBORY_KOSZT_RAT
from eliczydlo.moduly.ordynacja.usluga_koszt_rat import KODY_ODMOW as KODY_ODMOW_USLUGA_KOSZT_RAT
from eliczydlo.moduly.ordynacja.dane_interpretacja import DaneMilczacej, DaneOchrony, DaneOplaty
from eliczydlo.moduly.ordynacja.reguly_e_us import KODY_ODMOW as KODY_ODMOW_E_US
from eliczydlo.moduly.ordynacja.reguly_e_us import WYBORY_E_US
from eliczydlo.moduly.ordynacja.reguly_handlowe import ODSETKI_HANDLOWE, REKOMPENSATA_HANDLOWA
from eliczydlo.moduly.ordynacja.reguly_interpretacja import KODY_ODMOW as KODY_ODMOW_INTERPRETACJA
from eliczydlo.moduly.ordynacja.reguly_interpretacja import WYBORY_INTERPRETACJA
from eliczydlo.moduly.ordynacja.reguly_pelnomocnictwo import KODY_ODMOW as KODY_ODMOW_PELNOMOCNICTWO
from eliczydlo.moduly.ordynacja.reguly_pelnomocnictwo import WYBORY_PELNOMOCNICTWA
from eliczydlo.moduly.ordynacja.usluga_interpretacja import KODY_ODMOW as KODY_ODMOW_USLUGA_INTERPRETACJA
from eliczydlo.moduly.ordynacja.usluga_raty import KODY_ODMOW as KODY_ODMOW_RATY
from eliczydlo.moduly.ordynacja.reguly_nadplata import KODY_ODMOW as KODY_ODMOW_NADPLATA
from eliczydlo.moduly.ordynacja.reguly_nadplata import WYBORY as WYBORY_NADPLATA
from eliczydlo.moduly.ordynacja.reguly_naleznosci import KOSZTY_EGZEKUCJI, ODSETKI_STALE, ODSETKI_USTAWOWE
from eliczydlo.moduly.ordynacja.reguly_pisma import DOREZENIE_ELEKTRONICZNE, DOREZENIE_PAPIEROWE, TERMIN_ODPOWIEDZI, ZLOZENIE_E_US
from eliczydlo.moduly.ordynacja.reguly_pisma import KODY_ODMOW as KODY_ODMOW_PISMA
from eliczydlo.moduly.ordynacja.reguly_pismo_termin import KODY_ODMOW as KODY_ODMOW_PISMO_TERMIN
from eliczydlo.moduly.ordynacja.reguly_pismo_termin import ZACHOWANIE_TERMINU
from eliczydlo.moduly.ordynacja.reguly_korekta import KODY_ODMOW as KODY_ODMOW_KOREKTA
from eliczydlo.moduly.ordynacja.reguly_korekta import PRAWO_DO_KOREKTY
from eliczydlo.moduly.ordynacja.reguly_kontrola_kas import KODY_ODMOW as KODY_ODMOW_KONTROLA_KAS
from eliczydlo.moduly.ordynacja.reguly_kontrola_kas import PRAWO_DO_KOREKTY_KAS
from eliczydlo.moduly.ordynacja.reguly_odsetki import KODY_ODMOW as KODY_ODMOW_ODSETKI
from eliczydlo.moduly.ordynacja.reguly_odsetki import ODSETKI
from eliczydlo.moduly.ordynacja.reguly_oprocentowanie import KODY_ODMOW as KODY_ODMOW_OPROCENTOWANIA
from eliczydlo.moduly.ordynacja.reguly_oprocentowanie import WYBORY as WYBORY_OPROCENTOWANIA
from eliczydlo.moduly.ordynacja.reguly_sprawozdanie import KODY_ODMOW as KODY_ODMOW_SPRAWOZDANIA
from eliczydlo.moduly.ordynacja.reguly_sprawozdanie import SPRAWOZDANIE
from eliczydlo.moduly.ordynacja.reguly_termin_zaplaty import KODY_ODMOW as KODY_ODMOW_TERMIN_ZAPLATY
from eliczydlo.moduly.ordynacja.reguly_termin_zaplaty import TERMIN_ZAPLATY_UMOWY
from eliczydlo.moduly.ordynacja.reguly_ulgi import KODY_ODMOW as KODY_ODMOW_ULGI
from eliczydlo.moduly.ordynacja.reguly_wplata import KODY_ODMOW as KODY_ODMOW_WPLATA
from eliczydlo.moduly.ordynacja.reguly_wplata import WYBORY_WPLATA
from eliczydlo.moduly.ordynacja.reguly_ulgi import WYBORY as WYBORY_ULGI
from eliczydlo.moduly.ordynacja.reguly_zaliczenie import KODY_ODMOW as KODY_ODMOW_ZALICZENIA
from eliczydlo.moduly.ordynacja.reguly_zaliczenie import WYBORY as WYBORY_ZALICZENIA
from eliczydlo.moduly.ordynacja.usluga_kalendarz import KODY_ODMOW as KODY_ODMOW_KALENDARZ
from eliczydlo.moduly.ordynacja.usluga_sprawy_roczne import KODY_ODMOW as KODY_ODMOW_SPRAWY_ROCZNE
from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[
    Wybor[DaneOdsetekUstawowych]
    | Wybor[DaneOdsetekStalych]
    | Wybor[DaneEgzekucji]
    | Wybor[DaneOdsetek]
    | Wybor[DaneTerminuZaplaty]
    | Wybor[DaneSprawozdania]
    | Wybor[DaneZaliczenia]
    | Wybor[DaneFormyZaplaty]
    | Wybor[DaneKorekty]
    | Wybor[DaneUrzeduOkresu]
    | Wybor[DaneZwrotu]
    | Wybor[DanePisma]
    | Wybor[DaneDoreczeniaElektronicznego]
    | Wybor[DaneDoreczeniaPapierowego]
    | Wybor[DaneTerminuOdpowiedzi]
    | Wybor[DaneZlozeniaEus]
    | Wybor[DaneKorekty81b]
    | Wybor[DaneKorektyKas]
    | Wybor[DaneRodzajuStawki]
    | Wybor[DaneProlongacyjnej]
    | Wybor[DaneUmorzenia]
    | Wybor[DaneWplaty]
    | Wybor[DaneWplatyZSymbolem]
    | Wybor[DanePodzialuRaty]
    | Wybor[DaneRaty]
    | Wybor[DaneOprocentowania]
    | Wybor[DaneOdsetekHandlowych]
    | Wybor[DaneRekompensaty]
    | Wybor[DaneCzynnegoZalu]
    | Wybor[DaneProguKks]
    | Wybor[DaneWidelek]
    | Wybor[DaneOplaty]
    | Wybor[DaneMilczacej]
    | Wybor[DaneOchrony]
    | Wybor[DanePismaAutomatycznego]
    | Wybor[DaneWplatyPoAkceptacji]
    | Wybor[DaneKorektyOrganu]
    | Wybor[DaneZadaniaJpk]
    | Wybor[PlanRat]
    | Wybor[DaneDziennegoKosztu]
    | Wybor[DanePelnomocnictwa]
    | Wybor[DaneZakonczenia],
    ...
] = (
    ODSETKI_USTAWOWE,
    ODSETKI_STALE,
    KOSZTY_EGZEKUCJI,
    ODSETKI,
    TERMIN_ZAPLATY_UMOWY,
    SPRAWOZDANIE,
    *WYBORY_ZALICZENIA,
    *WYBORY_NADPLATA,
    *WYBORY_OPROCENTOWANIA,
    ZACHOWANIE_TERMINU,
    DOREZENIE_ELEKTRONICZNE,
    DOREZENIE_PAPIEROWE,
    TERMIN_ODPOWIEDZI,
    ZLOZENIE_E_US,
    PRAWO_DO_KOREKTY,
    PRAWO_DO_KOREKTY_KAS,
    *WYBORY_ULGI,
    *WYBORY_WPLATA,
    *WYBORY_DECYZJA,
    *WYBORY_RATY,
    *WYBORY_KOSZT_RAT,
    ODSETKI_HANDLOWE,
    REKOMPENSATA_HANDLOWA,
    *WYBORY_CZYNNY_ZAL,
    *WYBORY_MDR,
    *WYBORY_INTERPRETACJA,
    *WYBORY_E_US,
    *WYBORY_PELNOMOCNICTWA,
)

KODY_ODMOW: tuple[str, ...] = (
    *KODY_ODMOW_ODSETKI,
    *KODY_ODMOW_SPRAWOZDANIA,
    *KODY_ODMOW_TERMIN_ZAPLATY,
    *KODY_ODMOW_ZALICZENIA,
    *KODY_ODMOW_NADPLATA,
    *KODY_ODMOW_OPROCENTOWANIA,
    *KODY_ODMOW_PISMO_TERMIN,
    *KODY_ODMOW_PISMA,
    *KODY_ODMOW_KOREKTA,
    *KODY_ODMOW_KONTROLA_KAS,
    *KODY_ODMOW_ULGI,
    *KODY_ODMOW_WPLATA,
    *KODY_ODMOW_CZYNNY_ZAL,
    *KODY_ODMOW_SPRAWY_ROCZNE,
    *KODY_ODMOW_INTERPRETACJA,
    *KODY_ODMOW_USLUGA_INTERPRETACJA,
    *KODY_ODMOW_KALENDARZ,
    *KODY_ODMOW_E_US,
    *KODY_ODMOW_RATY,
    *KODY_ODMOW_PELNOMOCNICTWO,
    *KODY_ODMOW_KOSZT_RAT,
    *KODY_ODMOW_USLUGA_KOSZT_RAT,
)
