"""Operacje odsetek, długu na kapitał i odpisu należności CIT: cztery polecenia ZAPIS.

Żadnych reguł i SQL: to robi usługa. Nazwy wszystkich członków enumów są tu, bo rejestr tego wymaga.
Cofnięcie każdej różnicy jest w `cit.roznica_cofnij` z N09-2-1.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.cit import usluga_finansowanie_nkup as usluga
from eliczydlo.moduly.cit.dane_finansowanie_nkup import (
    CelDlugu,
    PrzeslankaNiesciagalnosci,
    UjmijDlugNaKapital,
    UjmijOdpisNaleznosci,
    UjmijOdsetki,
    ZaplacOdsetki,
)
from eliczydlo.moduly.cit.dane_roznice import ZapisanaRoznica, ZrodloPrzychodow
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst

_NAZWY_ZRODLA = (
    (ZrodloPrzychodow.INNE, "Inne źródła"),
    (ZrodloPrzychodow.KAPITALOWE, "Zyski kapitałowe"),
)
_NAZWY_CELU = (
    (CelDlugu.NABYCIE_SPOLKI, "Nabycie spółki"),
    (CelDlugu.TRANSAKCJA_KAPITALOWA, "Transakcja kapitałowa"),
)
_NAZWY_PRZESLANKI = (
    (PrzeslankaNiesciagalnosci.DLUZNIK_ZMARL_LIKWIDACJA_UPADLOSC, "Dłużnik zmarł, likwidacja albo upadłość"),
    (PrzeslankaNiesciagalnosci.RESTRUKTURYZACJA, "Postępowanie restrukturyzacyjne"),
    (PrzeslankaNiesciagalnosci.WYROK_I_EGZEKUCJA, "Wyrok i bezskuteczna egzekucja"),
    (PrzeslankaNiesciagalnosci.SPOR_SADOWY, "Spór sądowy"),
    (PrzeslankaNiesciagalnosci.INNA_UPRAWDOPODOBNIONA, "Inna, z uzasadnieniem"),
    (PrzeslankaNiesciagalnosci.BRAK, "Brak przesłanki"),
)


def _data(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w zdaniach dla użytkownika: 3.11.2026.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _zdanie_zapisu(wyniki: tuple[ZapisanaRoznica, ...]) -> str:
    if not wyniki:
        return "Nie dodano różnicy, bo koszt niepodatkowy wynosi zero."
    zdania = [f"Zapisano różnicę z {_data(w.data_ujecia)} na {kwota_tekst(w.kwota)} zł." for w in wyniki]
    uwagi = [uwaga for w in wyniki for uwaga in w.uwagi]
    return " ".join((*zdania, *uwagi))


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaFinansowanie = (
    Operacja[UjmijOdsetki, tuple[ZapisanaRoznica, ...], Never, Never]
    | Operacja[ZaplacOdsetki, tuple[ZapisanaRoznica, ...], Never, Never]
    | Operacja[UjmijDlugNaKapital, tuple[ZapisanaRoznica, ...], Never, Never]
    | Operacja[UjmijOdpisNaleznosci, tuple[ZapisanaRoznica, ...], Never, Never]
)

_COFNIECIE = "Cofnij różnicę na liście różnic."

OPERACJE_FINANSOWANIE_NKUP: tuple[OperacjaFinansowanie, ...] = (
    Operacja(
        klucz="cit.odsetki_ujmij",
        nazwa="Odsetki niezapłacone",
        opis="Odsetki naliczone i niezapłacone albo umorzone. Część do uznania przy zapłacie, część trwała",
        skutek=Skutek.ZAPIS,
        polecenie=UjmijOdsetki,
        wykonaj=usluga.ujmij_odsetki,
        pola=(
            PoleWejscia(nazwa="naliczone", etykieta="Odsetki naliczone w złotych z groszami"),
            PoleWejscia(nazwa="zaplacone", etykieta="Odsetki zapłacone w złotych z groszami"),
            PoleWejscia(nazwa="umorzone", etykieta="Odsetki umorzone w złotych z groszami"),
            PoleWejscia(nazwa="od_wlasnego_kapitalu", etykieta="Odsetki od własnego kapitału"),
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło przychodów", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(nazwa="dzien", etykieta="Dzień naliczenia"),
            PoleWejscia(nazwa="opis", etykieta="Opis"),
            PoleWejscia(nazwa="dekret_id", etykieta="Numer dekretu", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie=_COFNIECIE,
    ),
    Operacja(
        klucz="cit.odsetki_zaplac",
        nazwa="Zapłać odsetki",
        opis="Zapłata odsetek, które wcześniej weszły do kosztów niepodatkowych. Liczy się w dniu zapłaty",
        skutek=Skutek.ZAPIS,
        polecenie=ZaplacOdsetki,
        wykonaj=usluga.zaplac_odsetki,
        pola=(
            PoleWejscia(nazwa="roznica_id", etykieta="Numer różnicy z odsetkami do uznania"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień zapłaty"),
            PoleWejscia(nazwa="kwota", etykieta="Zapłacona kwota w złotych z groszami"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie=_COFNIECIE,
    ),
    Operacja(
        klucz="cit.dlug_na_kapital_ujmij",
        nazwa="Koszt długu na kapitał",
        opis="Koszt finansowania długiem na nabycie spółki albo na transakcję kapitałową, w udziale kapitału na cel",
        skutek=Skutek.ZAPIS,
        polecenie=UjmijDlugNaKapital,
        wykonaj=usluga.ujmij_dlug_na_kapital,
        pola=(
            PoleWejscia(nazwa="koszty", etykieta="Koszty finansowania dłużnego w złotych z groszami"),
            PoleWejscia(nazwa="cel", etykieta="Cel długu", nazwy=_NAZWY_CELU),
            PoleWejscia(nazwa="kapital_calkowity", etykieta="Całkowity kapitał finansowania"),
            PoleWejscia(nazwa="kapital_na_cel", etykieta="Kapitał przeznaczony na cel"),
            PoleWejscia(
                nazwa="od_powiazanego",
                etykieta="Dług od podmiotu powiązanego, tylko transakcja kapitałowa",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="od_banku_ue", etykieta="Dług od banku z UE albo SKOK z UE"),
            PoleWejscia(nazwa="nabycie_niepowiazanego", etykieta="Nabycie udziałów w podmiocie niepowiązanym"),
            PoleWejscia(
                nazwa="kontynuacja_dzialalnosci",
                etykieta="Kontynuacja działalności spółki, tylko nabycie spółki",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="kolejne_finansowanie", etykieta="Kolejne finansowanie długu"),
            PoleWejscia(
                nazwa="niesplacony_pierwotny",
                etykieta="Niespłacona kwota pierwotnego długu, tylko kolejne finansowanie",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło przychodów", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(nazwa="dzien", etykieta="Dzień naliczenia, koniec roku albo dzień finansowania"),
            PoleWejscia(nazwa="opis", etykieta="Opis"),
            PoleWejscia(nazwa="dekret_id", etykieta="Numer dekretu", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie=_COFNIECIE,
    ),
    Operacja(
        klucz="cit.odpis_naleznosci_ujmij",
        nazwa="Odpis należności",
        opis="Odpis należności z przesłanką nieściągalności. Koszt niepodatkowy to część ponad przychód należny",
        skutek=Skutek.ZAPIS,
        polecenie=UjmijOdpisNaleznosci,
        wykonaj=usluga.ujmij_odpis_naleznosci,
        pola=(
            PoleWejscia(nazwa="odpis", etykieta="Odpis w złotych z groszami"),
            PoleWejscia(nazwa="naleznosc", etykieta="Należność w złotych z groszami"),
            PoleWejscia(
                nazwa="w_przychodach_naleznych",
                etykieta="Część należności ujęta w przychodach należnych",
            ),
            PoleWejscia(nazwa="przeslanka", etykieta="Przesłanka nieściągalności", nazwy=_NAZWY_PRZESLANKI),
            PoleWejscia(
                nazwa="uzasadnienie",
                etykieta="Uzasadnienie, wymagane przy innej przesłance",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło przychodów", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(nazwa="dzien", etykieta="Dzień odpisu"),
            PoleWejscia(nazwa="opis", etykieta="Opis"),
            PoleWejscia(nazwa="dekret_id", etykieta="Numer dekretu", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie=_COFNIECIE,
    ),
)
