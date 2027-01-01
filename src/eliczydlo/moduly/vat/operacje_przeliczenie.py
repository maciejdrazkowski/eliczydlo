"""Operacje przeliczenia kwoty z waluty na złote. Żadnych reguł, SQL ani sieci: tylko opis pól i wynik."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_przeliczenie
from eliczydlo.moduly.vat.dane_przeliczenie import PrzeliczKwote, Przeliczenie, Przeznaczenie, ZrodloKursu
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPrzeliczenia = Operacja[PrzeliczKwote, Przeliczenie, Never, Never]

_NAZWY_ZRODLA = ((ZrodloKursu.NBP, "Kurs NBP"), (ZrodloKursu.EBC, "Kurs EBC"))
_NAZWY_PRZEZNACZENIA = (
    (Przeznaczenie.PODSTAWA, "Podstawa opodatkowania"),
    (Przeznaczenie.PODATEK_FAKTURY, "Podatek wykazany na fakturze"),
)


def _zdanie(w: Przeliczenie) -> str:
    return f"Kwota w złotych: {kwota_tekst(w.kwota_zl)} zł."


OPERACJE: tuple[OperacjaPrzeliczenia, ...] = (
    Operacja(
        klucz="vat.waluta_przelicz",
        nazwa="Przelicz kwotę z waluty",
        opis="Kwota w złotych z kursu NBP albo EBC na dzień powstania obowiązku. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=PrzeliczKwote,
        wykonaj=usluga_przeliczenie.przelicz,
        pola=(
            PoleWejscia(nazwa="kwota", etykieta="Kwota w walucie"),
            PoleWejscia(nazwa="waluta", etykieta="Kod waluty, na przykład EUR"),
            PoleWejscia(nazwa="zrodlo", etykieta="Z którego kursu", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(nazwa="dzien_odniesienia", etykieta="Dzień powstania obowiązku"),
            PoleWejscia(nazwa="przeznaczenie", etykieta="Do czego przeliczasz", nazwy=_NAZWY_PRZEZNACZENIA),
            PoleWejscia(
                nazwa="kurs_ebc",
                etykieta="Kurs EBC w złotych za jednostkę waluty, tylko przy kursie EBC",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="dzien_kursu_ebc",
                etykieta="Dzień ostatniego kursu EBC, tylko przy kursie EBC",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(
            zdanie=_zdanie,
            pola=(
                KolumnaWyniku(nazwa="kwota_zl", naglowek="Kwota w złotych"),
                KolumnaWyniku(nazwa="kurs", naglowek="Kurs"),
                KolumnaWyniku(nazwa="dzien_kursu", naglowek="Dzień kursu"),
            ),
        ),
    ),
)
