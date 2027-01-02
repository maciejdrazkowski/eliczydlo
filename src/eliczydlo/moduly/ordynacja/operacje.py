"""Operacje ordynacji podatkowej: składa `OPERACJE` z plików tematycznych, rejestr czyta tylko ten plik."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ordynacja.dane_czynny_zal import DaneCzynnegoZalu, DaneProguKks, DaneWidelek
from eliczydlo.moduly.ordynacja.dane_pismo_termin import DanePisma
from eliczydlo.moduly.ordynacja.dane_termin_zaplaty import SprawdzTerminZaplaty, WynikTerminuZaplaty
from eliczydlo.moduly.ordynacja.operacje_czynny_zal import OPERACJE_CZYNNY_ZAL
from eliczydlo.moduly.ordynacja.operacje_decyzja import OPERACJE_DECYZJI, OperacjaDecyzji
from eliczydlo.moduly.ordynacja.operacje_handlowe import OPERACJE_HANDLOWE, OperacjaHandlowe
from eliczydlo.moduly.ordynacja.operacje_naleznosci import OPERACJE_NALEZNOSCI, OperacjaNaleznosci
from eliczydlo.moduly.ordynacja.operacje_odsetki import OPERACJE_ODSETKI, OperacjaOdsetki
from eliczydlo.moduly.ordynacja.operacje_oprocentowanie import OPERACJE_OPROCENTOWANIA, OperacjaOprocentowania
from eliczydlo.moduly.ordynacja.operacje_pisma import OPERACJE_PISMA, OperacjaPisma
from eliczydlo.moduly.ordynacja.operacje_pismo_termin import OPERACJE_PISMO_TERMIN
from eliczydlo.moduly.ordynacja.operacje_postepowania import OPERACJE as OPERACJE_POSTEPOWANIA
from eliczydlo.moduly.ordynacja.operacje_kontrola_kas import OPERACJE_KONTROLI_KAS, OperacjaKontroliKas
from eliczydlo.moduly.ordynacja.operacje_postepowania import OperacjaPostepowania
from eliczydlo.moduly.ordynacja.operacje_sprawy_roczne import OPERACJE as OPERACJE_SPRAWY_ROCZNE
from eliczydlo.moduly.ordynacja.operacje_sprawy_roczne import OperacjaSprawRocznych
from eliczydlo.moduly.ordynacja.operacje_sprawozdanie import OPERACJE as OPERACJE_SPRAWOZDANIA
from eliczydlo.moduly.ordynacja.operacje_sprawozdanie import OperacjaSprawozdania
from eliczydlo.moduly.ordynacja.operacje_termin_zaplaty import OPERACJE as OPERACJE_TERMIN_ZAPLATY
from eliczydlo.moduly.ordynacja.operacje_zaliczenie import OPERACJE_ZALICZENIA, OperacjaFormyZaplaty, OperacjaZaliczenia
from eliczydlo.moduly.ordynacja.operacje_terminy import OPERACJE as OPERACJE_TERMINOW
from eliczydlo.moduly.ordynacja.operacje_terminy import OperacjaTerminow
from eliczydlo.moduly.ordynacja.operacje_ulgi import OPERACJE_ULGI, OperacjaUlgi
from eliczydlo.moduly.ordynacja.operacje_wplata import OPERACJE_WPLATA, OperacjaWplaty, OperacjaZapisuWspolnika
from eliczydlo.operacje.deklaracja import Operacja
from eliczydlo.silnik.slad import Obliczenie

OPERACJE: tuple[
    OperacjaPostepowania
    | OperacjaOdsetki
    | OperacjaOprocentowania
    | OperacjaNaleznosci
    | OperacjaSprawozdania
    | OperacjaTerminow
    | Operacja[SprawdzTerminZaplaty, WynikTerminuZaplaty, Never, Never]
    | Operacja[DanePisma, Obliczenie, Never, Never]
    | OperacjaPisma
    | OperacjaZaliczenia
    | OperacjaFormyZaplaty
    | OperacjaUlgi
    | OperacjaWplaty
    | OperacjaZapisuWspolnika
    | OperacjaDecyzji
    | OperacjaKontroliKas
    | OperacjaHandlowe
    | Operacja[DaneCzynnegoZalu, Obliczenie, Never, Never]
    | Operacja[DaneProguKks, Obliczenie, Never, Never]
    | Operacja[DaneWidelek, Obliczenie, Never, Never]
    | OperacjaSprawRocznych,
    ...,
] = (
    *OPERACJE_POSTEPOWANIA,
    *OPERACJE_KONTROLI_KAS,
    *OPERACJE_ODSETKI,
    *OPERACJE_OPROCENTOWANIA,
    *OPERACJE_NALEZNOSCI,
    *OPERACJE_SPRAWOZDANIA,
    *OPERACJE_TERMINOW,
    *OPERACJE_TERMIN_ZAPLATY,
    *OPERACJE_ZALICZENIA,
    *OPERACJE_PISMO_TERMIN,
    *OPERACJE_PISMA,
    *OPERACJE_ULGI,
    *OPERACJE_WPLATA,
    *OPERACJE_DECYZJI,
    *OPERACJE_HANDLOWE,
    *OPERACJE_CZYNNY_ZAL,
    *OPERACJE_SPRAWY_ROCZNE,
)
