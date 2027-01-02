"""Operacje kosztów samochodów CIT: koszt ubezpieczenia, opłat i używania oraz zapis dowodu emisji.

Żadnych reguł i SQL: to robi usługa. Nazwy wszystkich członków enumów są tu, bo rejestr tego wymaga.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.cit import usluga_samochody as usluga
from eliczydlo.moduly.cit.dane_samochody import (
    DodajKosztSamochodu,
    DowodEmisji,
    KategoriaSamochodu,
    RodzajKosztuSamochodu,
    RodzajUmowySamochodu,
    WynikKosztuSamochodu,
    ZapiszDowodSamochodu,
    ZapisanyDowodSamochodu,
)
from eliczydlo.moduly.cit.operacje_pozyczki import dostepnosc_spolki
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst

_NAZWY_RODZAJU = (
    (RodzajKosztuSamochodu.UBEZPIECZENIE, "Ubezpieczenie"),
    (RodzajKosztuSamochodu.OPLATA, "Opłaty leasingu albo najmu"),
    (RodzajKosztuSamochodu.UZYWANIE, "Używanie"),
)
_NAZWY_UMOWY = (
    (RodzajUmowySamochodu.LEASING, "Leasing"),
    (RodzajUmowySamochodu.NAJEM_LUB_PODOBNA, "Najem albo podobna"),
)
_NAZWY_KATEGORII = (
    (KategoriaSamochodu.ELEKTRYCZNY_WODOROWY, "Elektryczny albo wodorowy"),
    (KategoriaSamochodu.NISKOEMISYJNY, "Niskoemisyjny"),
    (KategoriaSamochodu.POZOSTALY, "Pozostały"),
)
_NAZWY_DOWODU = (
    (DowodEmisji.CEP, "Centralna ewidencja pojazdów"),
    (DowodEmisji.SWIADECTWO_ZGODNOSCI, "Świadectwo zgodności"),
    (DowodEmisji.INDYWIDUALNE_DOPUSZCZENIE, "Indywidualne dopuszczenie"),
    (DowodEmisji.DOKUMENT_TDT, "Dokument TDT"),
)
_PODPOWIEDZ_KWOTY = "Kwoty zawierają VAT nieodliczalny."
_PODPOWIEDZ_ZWOLNIONY = "Zwolnienie z art. 86a ust. 5 pkt 2 lit. a ustawy o VAT zaznacz jako „nie”."


def _zdanie_kosztu(w: WynikKosztuSamochodu) -> str:
    if w.roznica is None:
        return " ".join(w.uwagi)
    zdanie = f"Zapisano część niepodatkową {kwota_tekst(w.roznica.kwota)} zł jako różnicę."
    return " ".join((zdanie, *w.uwagi))


def _zdanie_dowodu(w: ZapisanyDowodSamochodu) -> str:
    return f"Zapisano dowód samochodu z dnia {w.dzien.day}.{w.dzien.month:02d}.{w.dzien.year}."


type OperacjaSamochod = (
    Operacja[DodajKosztSamochodu, WynikKosztuSamochodu, Never, Never]
    | Operacja[ZapiszDowodSamochodu, ZapisanyDowodSamochodu, Never, Never]
)

# Dzień warunku spółki: dzień ujęcia kosztu albo dzień wprowadzenia samochodu, którego dotyczy dowód.
def _dzien_ujecia(p: DodajKosztSamochodu) -> date:
    return p.data_ujecia


def _dzien_dowodu(p: ZapiszDowodSamochodu) -> date:
    return p.dzien


OPERACJE_SAMOCHOD: tuple[OperacjaSamochod, ...] = (
    Operacja(
        klucz="cit.samochod_koszt_dodaj",
        nazwa="Dodaj koszt samochodu osobowego",
        opis="Ubezpieczenie, opłaty albo używanie samochodu. Część ponad limit wraca jako różnica",
        skutek=Skutek.ZAPIS,
        polecenie=DodajKosztSamochodu,
        wykonaj=usluga.dodaj_koszt_samochodu,
        pola=(
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj kosztu", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="data_ujecia", etykieta="Dzień ujęcia"),
            PoleWejscia(nazwa="opis", etykieta="Opis"),
            PoleWejscia(nazwa="dekret_id", etykieta="Numer dekretu", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="skladka", etykieta="Składka w złotych z groszami, tylko ubezpieczenie",
                podpowiedz=_PODPOWIEDZ_KWOTY, nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wartosc_ubezpieczenia",
                etykieta="Wartość przyjęta do ubezpieczenia, ubezpieczenie albo najem krótszy niż 6 miesięcy",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="umowa", etykieta="Rodzaj umowy, tylko opłaty", nazwy=_NAZWY_UMOWY, nieobowiazkowe=True),
            PoleWejscia(
                nazwa="krocej_niz_6_miesiecy", etykieta="Umowa krótsza niż 6 miesięcy, tylko opłaty",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="kategoria_samochodu", etykieta="Kategoria samochodu, tylko opłaty",
                nazwy=_NAZWY_KATEGORII, nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="dowod_emisji", etykieta="Dowód emisji CO2, tylko opłaty",
                nazwy=_NAZWY_DOWODU, nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="splata_wartosci", etykieta="Spłata wartości samochodu, tylko opłaty",
                podpowiedz=_PODPOWIEDZ_KWOTY, nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="pozostala_oplata", etykieta="Pozostała opłata, odsetki albo czynsz, tylko opłaty",
                podpowiedz=_PODPOWIEDZ_KWOTY, nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="eksploatacja", etykieta="Eksploatacja, tylko opłaty",
                podpowiedz=_PODPOWIEDZ_KWOTY, nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wartosc_samochodu", etykieta="Wartość samochodu, tylko opłaty",
                podpowiedz="Wartość z umowy, faktury albo polisy.", nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="uzytek_mieszany", etykieta="Użytek mieszany, tylko opłaty", nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wydatki", etykieta="Wydatki na używanie, tylko używanie",
                podpowiedz=_PODPOWIEDZ_KWOTY, nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="tylko_firmowo", etykieta="Samochód tylko do firmy, tylko używanie", nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="ewidencja_vat", etykieta="Jest ewidencja przebiegu, tylko używanie", nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="zwolniony_z_ewidencji", etykieta="Zwolniony z ewidencji, tylko używanie",
                podpowiedz=_PODPOWIEDZ_ZWOLNIONY, nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_kosztu),
        cofniecie="Wpis cofniesz na liście różnic.",
        ekran="/cit/samochod",
        dzien=_dzien_ujecia,
        dostepnosc=dostepnosc_spolki,
    ),
    Operacja(
        klucz="cit.samochod_dowod_zapisz",
        nazwa="Zapisz dowód samochodu",
        opis="Dowód emisji CO2 i zgoda Komisji Europejskiej dla samochodu wprowadzonego w dniu podanym w polu",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszDowodSamochodu,
        wykonaj=usluga.zapisz_dowod_samochodu,
        pola=(
            PoleWejscia(nazwa="srodek_id", etykieta="Numer środka trwałego"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień wprowadzenia samochodu"),
            PoleWejscia(nazwa="dowod_emisji", etykieta="Dowód emisji CO2", nazwy=_NAZWY_DOWODU, nieobowiazkowe=True),
            PoleWejscia(
                nazwa="elektryczny_po_zgodzie_ke",
                etykieta="Oddany do używania po zgodzie Komisji Europejskiej",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dowodu),
        cofniecie="Zapisz odpowiedź jeszcze raz.",
        dzien=_dzien_dowodu,
        dostepnosc=dostepnosc_spolki,
    ),
)
