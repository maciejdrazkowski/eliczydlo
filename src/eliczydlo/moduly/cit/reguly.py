"""Wybory i kody odmów modułu cit: składa wybory z plików tematycznych, a ten plik tylko je zbiera."""

from __future__ import annotations

from eliczydlo.moduly.cit.dane import DaneRokPodatkowy, DaneTerminuZeznania
from eliczydlo.moduly.cit.dane_roznice import DaneKategorii, DaneRoznicOkresu, DaneRoznicyAmortyzacji
from eliczydlo.moduly.cit.dane_samochody import (
    DaneOplatySamochodu,
    DaneSamochodOdpis,
    DaneUbezpieczeniaSamochodu,
    DaneUzywaniaSamochodu,
)
from eliczydlo.moduly.cit.dane_wartosc_poczatkowa import DaneKwalifikacjiCit, DaneUlepszeniaCit, DaneWartosciCit
from eliczydlo.moduly.cit.dane_stawka import DaneMalyPodatnik, DaneStawka
from eliczydlo.moduly.cit.dane_amortyzacja import (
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
    DanePrzychodowPasywnych,
    DaneSkladnika,
    DaneSwiadczenia,
    DaneTerminu,
    DaneUtraty,
    DaneWarunkowFormalnych,
    DaneWydatku,
    DaneWylaczen,
    DaneWynagrodzeniaWspolnika,
    DaneZatrudnienia,
    DaneZmianyWartosci,
)
from eliczydlo.moduly.cit.dane_uproszczenia_tp import DanePozyczkiTp, DaneUslugNiskiejWartosci
from eliczydlo.moduly.cit.reguly_estonski_dochod import KODY_ODMOW as KODY_ODMOW_ESTONSKI_DOCHOD
from eliczydlo.moduly.cit.reguly_estonski_dochod import WYBORY as WYBORY_ESTONSKI_DOCHOD
from eliczydlo.moduly.cit.reguly_estonski_kapital import KODY_ODMOW as KODY_ODMOW_ESTONSKI_KAPITAL
from eliczydlo.moduly.cit.reguly_estonski_kapital import WYBORY as WYBORY_ESTONSKI_KAPITAL
from eliczydlo.moduly.cit.reguly_estonski_prawo import KODY_ODMOW as KODY_ODMOW_ESTONSKI_PRAWO
from eliczydlo.moduly.cit.reguly_estonski_prawo import WYBORY as WYBORY_ESTONSKI_PRAWO
from eliczydlo.moduly.cit.reguly_estonski_terminy import WYBORY as WYBORY_ESTONSKI_TERMIN
from eliczydlo.moduly.cit.reguly_estonski_warunki import KODY_ODMOW as KODY_ODMOW_ESTONSKI_WARUNKI
from eliczydlo.moduly.cit.reguly_estonski_warunki import WYBORY as WYBORY_ESTONSKI_WARUNKI
from eliczydlo.moduly.cit.reguly_rok import KODY_ODMOW as KODY_ODMOW_ROK
from eliczydlo.moduly.cit.reguly_rok import WYBORY as WYBORY_ROK
from eliczydlo.moduly.cit.reguly_stawka import KODY_ODMOW as KODY_ODMOW_STAWKA
from eliczydlo.moduly.cit.reguly_stawka import WYBORY as WYBORY_STAWKA
from eliczydlo.moduly.cit.reguly_uproszczenia_tp import WYBOR_POZYCZKI, WYBOR_USLUGI
from eliczydlo.moduly.cit.reguly_wartosc_poczatkowa import KODY_ODMOW as KODY_ODMOW_WARTOSC
from eliczydlo.moduly.cit.reguly_wartosc_poczatkowa import WYBORY as WYBORY_WARTOSC
from eliczydlo.moduly.cit.reguly_stawki_amortyzacji import KODY_ODMOW as KODY_ODMOW_AMORTYZACJA
from eliczydlo.moduly.cit.reguly_stawki_amortyzacji import WYBORY as WYBORY_AMORTYZACJA
from eliczydlo.moduly.cit.reguly_roznice import KODY_ODMOW as KODY_ODMOW_ROZNICE
from eliczydlo.moduly.cit.reguly_roznice import WYBORY as WYBORY_ROZNICE
from eliczydlo.moduly.cit.reguly_samochody import KODY_ODMOW as KODY_ODMOW_SAMOCHOD
from eliczydlo.moduly.cit.reguly_samochody import WYBORY as WYBORY_SAMOCHOD
from eliczydlo.moduly.cit.reguly_zeznanie import WYBORY as WYBORY_ZEZNANIE
from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[
    Wybor[DaneUslugNiskiejWartosci]
    | Wybor[DanePozyczkiTp]
    | Wybor[DaneRokPodatkowy]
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
    | Wybor[DaneSamochodOdpis]
    | Wybor[DaneUbezpieczeniaSamochodu]
    | Wybor[DaneOplatySamochodu]
    | Wybor[DaneUzywaniaSamochodu]
    | Wybor[DaneOkresu]
    | Wybor[DaneWylaczen]
    | Wybor[DaneUtraty]
    | Wybor[DanePonownegoWyboru]
    | Wybor[DaneOswiadczeniaWspolnika]
    | Wybor[DaneKwalifikacjiCit]
    | Wybor[DaneWartosciCit]
    | Wybor[DaneUlepszeniaCit], ...
] = (
    WYBOR_USLUGI,
    WYBOR_POZYCZKI,
    *WYBORY_ROK,
    *WYBORY_ESTONSKI_TERMIN,
    *WYBORY_ESTONSKI_DOCHOD,
    *WYBORY_ESTONSKI_KAPITAL,
    *WYBORY_ESTONSKI_WARUNKI,
    *WYBORY_ESTONSKI_PRAWO,
    *WYBORY_ZEZNANIE,
    *WYBORY_STAWKA,
    *WYBORY_AMORTYZACJA,
    *WYBORY_WARTOSC,
    *WYBORY_ROZNICE,
    *WYBORY_SAMOCHOD,
)

# Odmowy uproszczeń cen transferowych zapisane są w regułach, więc ich kody trzymamy razem z nimi.
KODY_ODMOW: tuple[str, ...] = (
    *KODY_ODMOW_ROZNICE,
    "cit.tp_brak_kraju",
    "cit.tp_uslugi_brak_wartosci",
    "cit.tp_pozyczka_brak_stopy",
    *KODY_ODMOW_ROK,
    *KODY_ODMOW_AMORTYZACJA,
    *KODY_ODMOW_WARTOSC,
    *KODY_ODMOW_STAWKA,
    *KODY_ODMOW_ESTONSKI_DOCHOD,
    *KODY_ODMOW_ESTONSKI_KAPITAL,
    *KODY_ODMOW_ESTONSKI_WARUNKI,
    *KODY_ODMOW_ESTONSKI_PRAWO,
    *KODY_ODMOW_SAMOCHOD,
)
