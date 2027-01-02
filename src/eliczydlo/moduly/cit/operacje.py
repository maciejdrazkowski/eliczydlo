"""Operacje modułu cit: składa `OPERACJE` z plików tematycznych, rejestr czyta tylko ten plik."""

from __future__ import annotations

from eliczydlo.moduly.cit.operacje_amortyzacja import OPERACJE_AMORTYZACJA, OperacjaAmortyzacja
from eliczydlo.moduly.cit.operacje_budynki import OPERACJE_BUDYNKI, OperacjaBudynki
from eliczydlo.moduly.cit.operacje_cfc import OPERACJE_CFC, OperacjaCfc
from eliczydlo.moduly.cit.operacje_cfc_podatek import OPERACJE_CFC_PODATEK, OperacjaPodatkuCfc
from eliczydlo.moduly.cit.operacje_podatki_szczegolne import OPERACJE_PODATKI_SZCZEGOLNE, OperacjaPodatkuSzczegolnego
from eliczydlo.moduly.cit.operacje_darowizny import OPERACJE_DAROWIZN, OperacjaDarowizny
from eliczydlo.moduly.cit.operacje_dokumentacja_tp import OPERACJE_DOKUMENTACJI_TP, OperacjaDokumentacjiTp
from eliczydlo.moduly.cit.operacje_exit import OPERACJE_EXIT, OperacjaExit
from eliczydlo.moduly.cit.operacje_finansowanie_nkup import OPERACJE_FINANSOWANIE_NKUP, OperacjaFinansowanie
from eliczydlo.moduly.cit.operacje_kapital_wlasny import OPERACJE_KAPITAL_WLASNY, OperacjaKapital
from eliczydlo.moduly.cit.operacje_pozyczki import OPERACJE_POZYCZKI, OperacjaPozyczki
from eliczydlo.moduly.cit.operacje_raportowanie import OPERACJE_RAPORTOWANIA, OperacjaRaportowania
from eliczydlo.moduly.cit.operacje_zaklady import OPERACJE_ZAKLADY, OperacjaZaklady
from eliczydlo.moduly.cit.operacje_rok import OPERACJE_ROK, OperacjaRok
from eliczydlo.moduly.cit.operacje_roznice import OPERACJE_ROZNICE, OperacjaRoznice
from eliczydlo.moduly.cit.operacje_zle_dlugi import OPERACJE_ZLE_DLUGI, OperacjaZleDlugi
from eliczydlo.moduly.cit.operacje_roznice_plac import OPERACJE_ROZNICE_PLAC, OperacjaRoznicePlac
from eliczydlo.moduly.cit.operacje_zrodlo import OPERACJE_ZRODLA, OperacjaZrodla
from eliczydlo.moduly.cit.operacje_zrodlo_obowiazki import OPERACJE_ZRODLA_OBOWIAZKI, OperacjaZrodlaObowiazki
from eliczydlo.moduly.cit.operacje_tpr import OPERACJE_TPR, OperacjaTpr
from eliczydlo.moduly.cit.operacje_samochody import OPERACJE_SAMOCHOD, OperacjaSamochod
from eliczydlo.moduly.cit.operacje_stawka import OPERACJE_STAWKA, OperacjaStawka
from eliczydlo.moduly.cit.operacje_uproszczenia_tp import OPERACJE as OPERACJE_UPROSZCZEN_TP
from eliczydlo.moduly.cit.operacje_uproszczenia_tp import OperacjaUproszczen

OPERACJE: tuple[
    OperacjaPozyczki
    | OperacjaUproszczen
    | OperacjaRok
    | OperacjaStawka
    | OperacjaAmortyzacja
    | OperacjaRoznice
    | OperacjaZleDlugi
    | OperacjaRoznicePlac
    | OperacjaSamochod
    | OperacjaDokumentacjiTp
    | OperacjaBudynki
    | OperacjaZrodla
    | OperacjaZrodlaObowiazki
    | OperacjaTpr
    | OperacjaDarowizny
    | OperacjaCfc
    | OperacjaPodatkuCfc
    | OperacjaPodatkuSzczegolnego
    | OperacjaRaportowania
    | OperacjaZaklady
    | OperacjaExit
    | OperacjaFinansowanie
    | OperacjaKapital,
    ...,
] = (
    *OPERACJE_POZYCZKI,
    *OPERACJE_AMORTYZACJA,
    *OPERACJE_UPROSZCZEN_TP,
    *OPERACJE_ROK,
    *OPERACJE_STAWKA,
    *OPERACJE_ROZNICE,
    *OPERACJE_ZLE_DLUGI,
    *OPERACJE_ROZNICE_PLAC,
    *OPERACJE_SAMOCHOD,
    *OPERACJE_DOKUMENTACJI_TP,
    *OPERACJE_BUDYNKI,
    *OPERACJE_ZRODLA,
    *OPERACJE_ZRODLA_OBOWIAZKI,
    *OPERACJE_TPR,
    *OPERACJE_DAROWIZN,
    *OPERACJE_CFC,
    *OPERACJE_CFC_PODATEK,
    *OPERACJE_PODATKI_SZCZEGOLNE,
    *OPERACJE_RAPORTOWANIA,
    *OPERACJE_ZAKLADY,
    *OPERACJE_EXIT,
    *OPERACJE_FINANSOWANIE_NKUP,
    *OPERACJE_KAPITAL_WLASNY,
)
