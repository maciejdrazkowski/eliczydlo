"""Operacje reorganizacji spółki: odczyt planu przekształcenia, połączenia, podziału i odpowiedzialności. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_reorganizacja
from eliczydlo.moduly.rdzen.dane_reorganizacja import (
    DaneOdpowiedzialnosci,
    DanePodzialuSpolki,
    DanePolaczenia,
    DanePrzeksztalceniaSpolki,
    RodzajPodzialu,
    SprawdzWarunkiJdg,
    SpolkaDocelowa,
    TrybPolaczenia,
    WynikPlanu,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_DOCELOWEJ = (
    (SpolkaDocelowa.KAPITALOWA, "Spółka kapitałowa"),
    (SpolkaDocelowa.OSOBOWA, "Spółka osobowa"),
)
_NAZWY_TRYBU = (
    (TrybPolaczenia.ZWYKLY, "Zwykłe połączenie"),
    (TrybPolaczenia.MALE_SPOLKI_OSOB_FIZYCZNYCH, "Mała spółka osób fizycznych"),
    (TrybPolaczenia.INNY_UPROSZCZONY, "Inne uproszczone połączenie"),
)
_NAZWY_RODZAJU_PODZIALU = (
    (RodzajPodzialu.PRZEJECIE, "Przejęcie"),
    (RodzajPodzialu.NOWE_SPOLKI, "Zawiązanie nowych spółek"),
    (RodzajPodzialu.PRZEJECIE_I_NOWA_SPOLKA, "Przejęcie i nowa spółka"),
    (RodzajPodzialu.WYDZIELENIE, "Wydzielenie"),
    (RodzajPodzialu.WYODREBNIENIE, "Wyodrębnienie"),
)


def _zdanie(w: WynikPlanu) -> str:
    return w.zdanie


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaReorganizacji = (
    Operacja[DanePrzeksztalceniaSpolki, WynikPlanu, Never, Never]
    | Operacja[SprawdzWarunkiJdg, WynikPlanu, Never, Never]
    | Operacja[DaneOdpowiedzialnosci, WynikPlanu, Never, Never]
    | Operacja[DanePolaczenia, WynikPlanu, Never, Never]
    | Operacja[DanePodzialuSpolki, WynikPlanu, Never, Never]
)

OPERACJE_REORGANIZACJI: tuple[OperacjaReorganizacji, ...] = (
    Operacja(
        klucz="rdzen.przeksztalcenie_plan",
        nazwa="Plan przekształcenia spółki",
        opis="Sprawdza zawiadomienia wspólników przed przekształceniem w inną spółkę. Niczego nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=DanePrzeksztalceniaSpolki,
        wykonaj=usluga_reorganizacja.przeksztalcenie_plan,
        pola=(
            PoleWejscia(nazwa="uchwala", etykieta="Dzień uchwały o przekształceniu"),
            PoleWejscia(
                nazwa="pierwsze",
                etykieta="Dzień pierwszego zawiadomienia wspólników",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="drugie",
                etykieta="Dzień drugiego zawiadomienia wspólników",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="dzieli_majatek_w_likwidacji",
                etykieta="Spółka zaczęła podział majątku w likwidacji",
            ),
            PoleWejscia(nazwa="w_upadlosci", etykieta="Spółka jest w upadłości"),
            PoleWejscia(
                nazwa="wszyscy_prowadza_sprawy",
                etykieta="Czy wszyscy wspólnicy prowadzą sprawy spółki, tylko w spółce cywilnej",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
    Operacja(
        klucz="rdzen.warunki_przeksztalcenia_jdg",
        nazwa="Warunki przekształcenia działalności",
        opis="Sprawdza warunki przekształcenia jednoosobowej działalności w spółkę kapitałową. Niczego nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzWarunkiJdg,
        wykonaj=usluga_reorganizacja.warunki_przeksztalcenia_jdg,
        pola=(
            PoleWejscia(nazwa="plan", etykieta="Jest plan przekształcenia"),
            PoleWejscia(nazwa="opinia_bieglego", etykieta="Jest opinia biegłego"),
            PoleWejscia(nazwa="oswiadczenie", etykieta="Jest oświadczenie o przekształceniu"),
            PoleWejscia(nazwa="organy", etykieta="Powołano organy spółki"),
            PoleWejscia(nazwa="akt_zalozycielski", etykieta="Jest akt założycielski"),
            PoleWejscia(
                nazwa="planowany_wpis",
                etykieta="Dzień planowanego wpisu do rejestru",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
    Operacja(
        klucz="rdzen.odpowiedzialnosc_po_przeksztalceniu",
        nazwa="Odpowiedzialność wspólników po przekształceniu",
        opis="Pokazuje, do kiedy wspólnik odpowiada za zobowiązania spółki po przekształceniu. Niczego nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=DaneOdpowiedzialnosci,
        wykonaj=usluga_reorganizacja.odpowiedzialnosc_po_przeksztalceniu,
        pola=(
            PoleWejscia(nazwa="dzien_przeksztalcenia", etykieta="Dzień przekształcenia"),
            PoleWejscia(
                nazwa="docelowa",
                etykieta="Spółka, w którą przekształcasz",
                nazwy=_NAZWY_DOCELOWEJ,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
    Operacja(
        klucz="rdzen.polaczenie_plan",
        nazwa="Plan połączenia spółek",
        opis="Sprawdza ujawnienie planu połączenia i zawiadomienia przed zgromadzeniem. Niczego nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=DanePolaczenia,
        wykonaj=usluga_reorganizacja.polaczenie_plan,
        pola=(
            PoleWejscia(nazwa="tryb", etykieta="Rodzaj połączenia", nazwy=_NAZWY_TRYBU),
            PoleWejscia(nazwa="zgromadzenie", etykieta="Dzień zgromadzenia wspólników"),
            PoleWejscia(
                nazwa="sprzeciw_wspolnika",
                etykieta="Wspólnik zgłosił sprzeciw wobec połączenia",
            ),
            PoleWejscia(
                nazwa="plan_na_stronie",
                etykieta="Plan jest udostępniony na stronie internetowej, a nie ogłoszony",
            ),
            PoleWejscia(
                nazwa="plan_jawny_od",
                etykieta="Dzień ogłoszenia albo udostępnienia planu",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="pierwsze",
                etykieta="Dzień pierwszego zawiadomienia wspólników",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="drugie",
                etykieta="Dzień drugiego zawiadomienia wspólników",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
    Operacja(
        klucz="rdzen.podzial_spolki_plan",
        nazwa="Plan podziału spółki",
        opis="Sprawdza ujawnienie planu podziału i zawiadomienia przed uchwałą. Niczego nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=DanePodzialuSpolki,
        wykonaj=usluga_reorganizacja.podzial_spolki_plan,
        pola=(
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj podziału", nazwy=_NAZWY_RODZAJU_PODZIALU),
            PoleWejscia(nazwa="uchwala", etykieta="Dzień uchwały o podziale"),
            PoleWejscia(
                nazwa="plan_na_stronie",
                etykieta="Plan jest udostępniony na stronie internetowej, a nie ogłoszony",
            ),
            PoleWejscia(
                nazwa="plan_jawny_od",
                etykieta="Dzień ogłoszenia albo udostępnienia planu",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="pierwsze",
                etykieta="Dzień pierwszego zawiadomienia wspólników",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="drugie",
                etykieta="Dzień drugiego zawiadomienia wspólników",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
)
