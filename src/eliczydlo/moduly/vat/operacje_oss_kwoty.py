"""Operacje danych deklaracji OSS i IOSS: odczyt kwot do przepisania i wpis albo cofnięcie kursu EBC.

Żadnych reguł ani SQL, tylko deklaracja. Kwoty liczy usługa.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_oss_kwoty
from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.moduly.vat.dane_oss_kwoty import CofnijKursOss, DeklaracjaOss, PokazDaneOss, WpiszKursOss
from eliczydlo.moduly.vat.dane_sme import Procedura
from eliczydlo.operacje.deklaracja import Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst

# Wszystkie wartości, bo enum bez nazwy nie wczyta się. SME nie ma kwot OSS ani IOSS i usługa odrzuca ją kodem.
_NAZWY_PROCEDURY: Nazwy = (
    (Procedura.OSS, "OSS, sprzedaż na odległość w UE, deklaracja za kwartał"),
    (Procedura.IOSS, "IOSS, import małych przesyłek, deklaracja za miesiąc"),
    (Procedura.SME, "SME, zwolnienie w innym państwie UE, ma własną operację"),
)


def _zdanie_dane(d: DeklaracjaOss) -> str:
    zdanie = f"Do zapłaty {kwota_tekst(d.do_zaplaty_eur)} EUR, termin {d.termin:%d.%m.%Y}."
    if d.do_zaplaty_eur < 0:
        zdanie += " Nadpłatę zwraca państwo, którego dotyczy."
    for uwaga in d.uwagi:
        zdanie += f" {uwaga}"
    return zdanie


def _zdanie_zapisu(_wynik: Zapisane) -> str:
    return "Zapisano."


OPERACJE: tuple[
    Operacja[PokazDaneOss, DeklaracjaOss, Never, Never]
    | Operacja[WpiszKursOss, Zapisane, Never, Never]
    | Operacja[CofnijKursOss, Zapisane, Never, Never],
    ...,
] = (
    Operacja(
        klucz="vat.oss_dane",
        nazwa="Dane deklaracji OSS albo IOSS",
        opis="Kwoty okresu w euro do przepisania do formularza: państwo, stawka, podstawa, podatek, korekty, do zapłaty",
        skutek=Skutek.ODCZYT,
        polecenie=PokazDaneOss,
        wykonaj=usluga_oss_kwoty.pokaz_dane_oss,
        pola=(
            PoleWejscia("procedura", "Procedura", nazwy=_NAZWY_PROCEDURY),
            PoleWejscia("okres", "Okres, cały kwartał albo cały miesiąc"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dane),
    ),
    Operacja(
        klucz="vat.oss_kurs_wpisz",
        nazwa="Wpisz kurs EBC dla deklaracji OSS albo IOSS",
        opis="Kurs złotego do euro z ostatniego dnia okresu albo z pierwszego dnia publikacji po nim",
        skutek=Skutek.ZAPIS,
        polecenie=WpiszKursOss,
        wykonaj=usluga_oss_kwoty.wpisz_kurs_oss,
        pola=(
            PoleWejscia("okres", "Okres, cały kwartał albo cały miesiąc"),
            PoleWejscia("dzien_kursu", "Dzień, z którego pochodzi kurs"),
            PoleWejscia("kurs", "Kurs, złote za euro"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij kurs i wpisz go ponownie.",
    ),
    Operacja(
        klucz="vat.oss_kurs_cofnij",
        nazwa="Cofnij kurs EBC dla deklaracji OSS albo IOSS",
        opis="Cofa kurs zapisany za okres; bez kursu deklaracja z walutą złotą nie ma kwoty",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijKursOss,
        wykonaj=usluga_oss_kwoty.cofnij_kurs_oss,
        pola=(
            PoleWejscia("kurs_id", "Numer kursu"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Wpisz kurs ponownie.",
    ),
)
