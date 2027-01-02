"""Wybory i kody odmów modułu cit: składa wybory z plików tematycznych, a ten plik tylko je zbiera."""

from __future__ import annotations

from eliczydlo.moduly.cit.dane import DaneRokPodatkowy, DaneTerminuZeznania
from eliczydlo.moduly.cit.dane_podatki_szczegolne import DanePrzerzuconych, DaneZbyciaUdzialow
from eliczydlo.moduly.cit.dane_darowizny import DaneDarowizn, DaneDarowiznOtrzymanych
from eliczydlo.moduly.cit.dane_raportowanie import DaneCbcr, DaneMdr
from eliczydlo.moduly.cit.dane_roznice import DaneKategorii, DaneRoznicOkresu, DaneRoznicyAmortyzacji
from eliczydlo.moduly.cit.dane_zle_dlugi import DaneZlychDlugow
from eliczydlo.moduly.cit.dane_samochody import (
    DaneOplatySamochodu,
    DaneSamochodOdpis,
    DaneUbezpieczeniaSamochodu,
    DaneUzywaniaSamochodu,
)
from eliczydlo.moduly.cit.dane_wartosc_poczatkowa import DaneKwalifikacjiCit, DaneUlepszeniaCit, DaneWartosciCit
from eliczydlo.moduly.cit.dane_stawka import DaneMalyPodatnik, DaneStawka
from eliczydlo.moduly.cit.dane_amortyzacja import (
    DaneOdpisuCit,
    DaneStawkiIndywidualnejCit,
    DaneStawkiWnip,
    DaneStawkiWykazu,
    DaneZmianyStawki,
)
from eliczydlo.moduly.cit.dane_estonski import (
    DaneKapitalu,
    DaneNieujawnionych,
    DaneOkresu,
    DaneOswiadczeniaWspolnika,
    DanePierwszegoRoku,
    DanePodzialu,
    DanePonownegoWyboru,
    DanePowiazania,
    DanePoWyjsciu,
    DanePrzejscia,
    DanePrzychodowPasywnych,
    DaneRozdysponowania,
    DaneRyczaltu,
    DaneSkladnika,
    DaneStawki,
    DaneStratyPrzedRyczaltem,
    DaneSwiadczenia,
    DaneTerminu,
    DaneUtraty,
    DaneWarunkowFormalnych,
    DaneWydatku,
    DaneWylaczen,
    DaneWynagrodzeniaWspolnika,
    DaneZatrudnienia,
    DaneZaplatyPrzejscia,
    DaneZmianyWartosci,
)
from eliczydlo.moduly.cit.dane_budynki import DaneBudynki
from eliczydlo.moduly.cit.dane_zaklady import DaneZaklady
from eliczydlo.moduly.cit.dane_exit import DaneExit
from eliczydlo.moduly.cit.dane_zrodlo import DaneCertyfikatu, DaneWyplatyZrodlo
from eliczydlo.moduly.cit.dane_zrodlo_obowiazki import DaneObowiazkowZrodla, DaneOpinii, DaneZwrotu
from eliczydlo.moduly.cit.dane_uproszczenia_tp import DanePozyczkiTp, DaneUslugNiskiejWartosci
from eliczydlo.moduly.cit.dane_cfc import DaneStatusuCfc, DaneTerminuRejestrowCfc
from eliczydlo.moduly.cit.dane_finansowanie_nkup import DaneDluguNaKapital, DaneOdpisuNaleznosci, DaneOdsetek
from eliczydlo.moduly.cit.reguly_budynki import KODY_ODMOW as KODY_ODMOW_BUDYNKI
from eliczydlo.moduly.cit.reguly_budynki import WYBORY as WYBORY_BUDYNKI
from eliczydlo.moduly.cit.reguly_estonski_dochod import KODY_ODMOW as KODY_ODMOW_ESTONSKI_DOCHOD
from eliczydlo.moduly.cit.reguly_estonski_dochod import WYBORY as WYBORY_ESTONSKI_DOCHOD
from eliczydlo.moduly.cit.reguly_estonski_kapital import KODY_ODMOW as KODY_ODMOW_ESTONSKI_KAPITAL
from eliczydlo.moduly.cit.reguly_estonski_kapital import WYBORY as WYBORY_ESTONSKI_KAPITAL
from eliczydlo.moduly.cit.reguly_estonski_prawo import KODY_ODMOW as KODY_ODMOW_ESTONSKI_PRAWO
from eliczydlo.moduly.cit.reguly_estonski_prawo import WYBORY as WYBORY_ESTONSKI_PRAWO
from eliczydlo.moduly.cit.reguly_estonski_przejscie import KODY_ODMOW as KODY_ODMOW_ESTONSKI_PRZEJSCIE
from eliczydlo.moduly.cit.reguly_estonski_przejscie import WYBORY as WYBORY_ESTONSKI_PRZEJSCIE
from eliczydlo.moduly.cit.reguly_estonski_ryczalt import KODY_ODMOW as KODY_ODMOW_ESTONSKI_RYCZALT
from eliczydlo.moduly.cit.reguly_estonski_ryczalt import WYBORY as WYBORY_ESTONSKI_RYCZALT
from eliczydlo.moduly.cit.reguly_estonski_terminy import WYBORY as WYBORY_ESTONSKI_TERMIN
from eliczydlo.moduly.cit.reguly_estonski_warunki import KODY_ODMOW as KODY_ODMOW_ESTONSKI_WARUNKI
from eliczydlo.moduly.cit.reguly_estonski_warunki import WYBORY as WYBORY_ESTONSKI_WARUNKI
from eliczydlo.moduly.cit.reguly_rok import KODY_ODMOW as KODY_ODMOW_ROK
from eliczydlo.moduly.cit.reguly_rok import WYBORY as WYBORY_ROK
from eliczydlo.moduly.cit.reguly_zle_dlugi import KODY_ODMOW as KODY_ODMOW_ZLE_DLUGI
from eliczydlo.moduly.cit.reguly_zle_dlugi import WYBORY as WYBORY_ZLE_DLUGI
from eliczydlo.moduly.cit.reguly_stawka import KODY_ODMOW as KODY_ODMOW_STAWKA
from eliczydlo.moduly.cit.reguly_stawka import WYBORY as WYBORY_STAWKA
from eliczydlo.moduly.cit.reguly_uproszczenia_tp import WYBOR_POZYCZKI, WYBOR_USLUGI
from eliczydlo.moduly.cit.reguly_wartosc_poczatkowa import KODY_ODMOW as KODY_ODMOW_WARTOSC
from eliczydlo.moduly.cit.reguly_wartosc_poczatkowa import WYBORY as WYBORY_WARTOSC
from eliczydlo.moduly.cit.reguly_amortyzacja import KODY_ODMOW as KODY_ODMOW_ODPIS
from eliczydlo.moduly.cit.reguly_amortyzacja import WYBORY as WYBORY_ODPIS
from eliczydlo.moduly.cit.reguly_stawki_amortyzacji import KODY_ODMOW as KODY_ODMOW_AMORTYZACJA
from eliczydlo.moduly.cit.reguly_stawki_amortyzacji import WYBORY as WYBORY_AMORTYZACJA
from eliczydlo.moduly.cit.reguly_darowizny import KODY_ODMOW as KODY_ODMOW_DAROWIZNY
from eliczydlo.moduly.cit.reguly_darowizny import WYBORY as WYBORY_DAROWIZN
from eliczydlo.moduly.cit.reguly_exit import KODY_ODMOW as KODY_ODMOW_EXIT
from eliczydlo.moduly.cit.reguly_exit import WYBORY as WYBORY_EXIT
from eliczydlo.moduly.cit.reguly_raportowanie import KODY_ODMOW as KODY_ODMOW_RAPORTOWANIA
from eliczydlo.moduly.cit.reguly_raportowanie import WYBORY_RAPORTOWANIA
from eliczydlo.moduly.cit.reguly_cfc import KODY_ODMOW as KODY_ODMOW_CFC
from eliczydlo.moduly.cit.reguly_cfc import WYBORY as WYBORY_CFC
from eliczydlo.moduly.cit.reguly_cfc_podatek import KODY_ODMOW as KODY_ODMOW_CFC_PODATEK
from eliczydlo.moduly.cit.reguly_cfc_podatek import WYBORY as WYBORY_CFC_PODATEK
from eliczydlo.moduly.cit.reguly_podatki_szczegolne import KODY_ODMOW as KODY_ODMOW_PODATKI_SZCZEGOLNE
from eliczydlo.moduly.cit.reguly_podatki_szczegolne import WYBORY as WYBORY_PODATKI_SZCZEGOLNE
from eliczydlo.moduly.cit.reguly_roznice import KODY_ODMOW as KODY_ODMOW_ROZNICE
from eliczydlo.moduly.cit.reguly_roznice import WYBORY as WYBORY_ROZNICE
from eliczydlo.moduly.cit.reguly_finansowanie_nkup import KODY_ODMOW as KODY_ODMOW_FINANSOWANIE
from eliczydlo.moduly.cit.reguly_finansowanie_nkup import WYBORY as WYBORY_FINANSOWANIE
from eliczydlo.moduly.cit.reguly_kapital_wlasny import KODY_ODMOW as KODY_ODMOW_KAPITAL_WLASNY
from eliczydlo.moduly.cit.reguly_kapital_wlasny import WYBORY as WYBORY_KAPITAL_WLASNY
from eliczydlo.moduly.cit.reguly_samochody import KODY_ODMOW as KODY_ODMOW_SAMOCHOD
from eliczydlo.moduly.cit.reguly_samochody import WYBORY as WYBORY_SAMOCHOD
from eliczydlo.moduly.cit.reguly_zeznanie import WYBORY as WYBORY_ZEZNANIE
from eliczydlo.moduly.cit.reguly_zaklady import WYBORY as WYBORY_ZAKLADY
from eliczydlo.moduly.cit.reguly_zrodlo import KODY_ODMOW as KODY_ODMOW_ZRODLA
from eliczydlo.moduly.cit.reguly_zrodlo import WYBORY_ZRODLA
from eliczydlo.moduly.cit.reguly_zrodlo_obowiazki import KODY_ODMOW as KODY_ODMOW_ZRODLA_OBOWIAZKI
from eliczydlo.moduly.cit.reguly_zrodlo_obowiazki import WYBORY_ZRODLA_OBOWIAZKI
from eliczydlo.moduly.cit.dane_kapital_wlasny import DaneKosztuKapitalu, DaneZwrotuDoplaty
from eliczydlo.moduly.cit.dane_tpr import DaneTpr
from eliczydlo.moduly.cit.reguly_tpr import KODY_ODMOW as KODY_ODMOW_TPR
from eliczydlo.moduly.cit.reguly_tpr import WYBOR_INFORMACJI_TPR
from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[
    Wybor[DaneUslugNiskiejWartosci]
    | Wybor[DanePozyczkiTp]
    | Wybor[DaneRokPodatkowy]
    | Wybor[DaneZlychDlugow]
    | Wybor[DaneTerminu]
    | Wybor[DanePierwszegoRoku]
    | Wybor[DaneKapitalu]
    | Wybor[DanePowiazania]
    | Wybor[DanePrzychodowPasywnych]
    | Wybor[DaneWarunkowFormalnych]
    | Wybor[DaneZatrudnienia]
    | Wybor[DanePodzialu]
    | Wybor[DaneSwiadczenia]
    | Wybor[DaneWynagrodzeniaWspolnika]
    | Wybor[DaneSkladnika]
    | Wybor[DaneWydatku]
    | Wybor[DaneZmianyWartosci]
    | Wybor[DaneNieujawnionych]
    | Wybor[DaneStawki]
    | Wybor[DaneRyczaltu]
    | Wybor[DaneRozdysponowania]
    | Wybor[DaneTerminuZeznania]
    | Wybor[DaneMalyPodatnik]
    | Wybor[DaneStawka]
    | Wybor[DaneStawkiWykazu]
    | Wybor[DaneStawkiIndywidualnejCit]
    | Wybor[DaneStawkiWnip]
    | Wybor[DaneZmianyStawki]
    | Wybor[DaneRoznicOkresu]
    | Wybor[DaneKategorii]
    | Wybor[DaneRoznicyAmortyzacji]
    | Wybor[DaneKosztuKapitalu]
    | Wybor[DaneZwrotuDoplaty]
    | Wybor[DaneSamochodOdpis]
    | Wybor[DaneUbezpieczeniaSamochodu]
    | Wybor[DaneOplatySamochodu]
    | Wybor[DaneUzywaniaSamochodu]
    | Wybor[DaneOkresu]
    | Wybor[DanePrzerzuconych]
    | Wybor[DaneZbyciaUdzialow]
    | Wybor[DaneWylaczen]
    | Wybor[DaneUtraty]
    | Wybor[DanePonownegoWyboru]
    | Wybor[DaneOswiadczeniaWspolnika]
    | Wybor[DaneKwalifikacjiCit]
    | Wybor[DaneWartosciCit]
    | Wybor[DaneUlepszeniaCit]
    | Wybor[DaneOdpisuCit]
    | Wybor[DanePrzejscia]
    | Wybor[DaneZaplatyPrzejscia]
    | Wybor[DaneStratyPrzedRyczaltem]
    | Wybor[DanePoWyjsciu]
    | Wybor[DaneBudynki]
    | Wybor[DaneWyplatyZrodlo]
    | Wybor[DaneCertyfikatu]
    | Wybor[DaneDarowizn]
    | Wybor[DaneDarowiznOtrzymanych]
    | Wybor[DaneStatusuCfc]
    | Wybor[DaneTerminuRejestrowCfc]
    | Wybor[DaneCbcr]
    | Wybor[DaneMdr]
    | Wybor[DaneExit]
    | Wybor[DaneZaklady]
    | Wybor[DaneObowiazkowZrodla]
    | Wybor[DaneOpinii]
    | Wybor[DaneZwrotu]
    | Wybor[DaneOdsetek]
    | Wybor[DaneDluguNaKapital]
    | Wybor[DaneOdpisuNaleznosci]
    | Wybor[DaneTpr], ...
] = (
    WYBOR_USLUGI,
    WYBOR_POZYCZKI,
    *WYBORY_ROK,
    *WYBORY_ZLE_DLUGI,
    *WYBORY_ESTONSKI_TERMIN,
    *WYBORY_ESTONSKI_DOCHOD,
    *WYBORY_ESTONSKI_KAPITAL,
    *WYBORY_ESTONSKI_WARUNKI,
    *WYBORY_ESTONSKI_PRAWO,
    *WYBORY_ESTONSKI_PRZEJSCIE,
    *WYBORY_ESTONSKI_RYCZALT,
    *WYBORY_ZEZNANIE,
    *WYBORY_STAWKA,
    *WYBORY_AMORTYZACJA,
    *WYBORY_ODPIS,
    *WYBORY_WARTOSC,
    *WYBORY_ROZNICE,
    *WYBORY_KAPITAL_WLASNY,
    *WYBORY_SAMOCHOD,
    *WYBORY_BUDYNKI,
    *WYBORY_ZRODLA,
    *WYBORY_DAROWIZN,
    *WYBORY_CFC,
    *WYBORY_CFC_PODATEK,
    *WYBORY_PODATKI_SZCZEGOLNE,
    *WYBORY_RAPORTOWANIA,
    *WYBORY_EXIT,
    *WYBORY_ZAKLADY,
    *WYBORY_ZRODLA_OBOWIAZKI,
    WYBOR_INFORMACJI_TPR,
    *WYBORY_FINANSOWANIE,
)

# Odmowy uproszczeń cen transferowych zapisane są w regułach, więc ich kody trzymamy razem z nimi.
KODY_ODMOW: tuple[str, ...] = (
    *KODY_ODMOW_ROZNICE,
    "cit.tp_brak_kraju",
    "cit.tp_uslugi_brak_wartosci",
    "cit.tp_pozyczka_brak_stopy",
    *KODY_ODMOW_ROK,
    *KODY_ODMOW_ZLE_DLUGI,
    *KODY_ODMOW_AMORTYZACJA,
    *KODY_ODMOW_ODPIS,
    *KODY_ODMOW_WARTOSC,
    *KODY_ODMOW_STAWKA,
    *KODY_ODMOW_ESTONSKI_DOCHOD,
    *KODY_ODMOW_ESTONSKI_KAPITAL,
    *KODY_ODMOW_ESTONSKI_WARUNKI,
    *KODY_ODMOW_ESTONSKI_PRAWO,
    *KODY_ODMOW_ESTONSKI_PRZEJSCIE,
    *KODY_ODMOW_ESTONSKI_RYCZALT,
    *KODY_ODMOW_SAMOCHOD,
    *KODY_ODMOW_BUDYNKI,
    *KODY_ODMOW_ZRODLA,
    *KODY_ODMOW_DAROWIZNY,
    *KODY_ODMOW_CFC,
    *KODY_ODMOW_CFC_PODATEK,
    *KODY_ODMOW_PODATKI_SZCZEGOLNE,
    *KODY_ODMOW_RAPORTOWANIA,
    *KODY_ODMOW_EXIT,
    *KODY_ODMOW_ZRODLA_OBOWIAZKI,
    *KODY_ODMOW_FINANSOWANIE,
    *KODY_ODMOW_KAPITAL_WLASNY,
    *KODY_ODMOW_TPR,
)
