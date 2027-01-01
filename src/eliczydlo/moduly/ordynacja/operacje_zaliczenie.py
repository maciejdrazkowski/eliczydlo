"""Operacje zaliczenia wpłaty i formy zapłaty: dwa odczyty, bez zapisu i bez sieci."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_zaliczenie as usluga
from eliczydlo.moduly.ordynacja.dane_zaliczenie import (
    DaneFormyZaplaty,
    DaneZaliczenia,
    KanalZaplaty,
    PodatekWplaty,
    PolecenieFormyZaplaty,
    WynikZaliczenia,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_PODATKU = (
    (PodatekWplaty.VAT, "VAT"),
    (PodatekWplaty.PIT, "PIT"),
    (PodatekWplaty.PIT4, "PIT-4R"),
    (PodatekWplaty.PIT8AR, "PIT-8AR"),
    (PodatekWplaty.RYCZALT, "Ryczałt od przychodów ewidencjonowanych"),
    (PodatekWplaty.CIT, "CIT"),
    (PodatekWplaty.CIT_RYCZALT, "CIT ryczałtowy"),
    (PodatekWplaty.PCC, "PCC"),
    (PodatekWplaty.ZUS, "ZUS"),
    (PodatekWplaty.LOKALNY, "Podatek lokalny"),
    (PodatekWplaty.INNY, "Inny podatek"),
    (PodatekWplaty.VAT_IMPORT, "VAT z importu towarów"),
    (PodatekWplaty.AKCYZA_IMPORT, "Akcyza z importu towarów"),
    (PodatekWplaty.RYCZALT_ZAGRANICZNY, "Ryczałt od przychodów zagranicznych"),
)
_NAZWY_KANALU = (
    (KanalZaplaty.PRZELEW, "Przelew"),
    (KanalZaplaty.INSTRUMENT_E_URZAD, "Instrument płatniczy przez konto w e-Urzędzie Skarbowym"),
    (KanalZaplaty.INSTRUMENT_POZA_E_URZEDEM, "Instrument płatniczy poza e-Urzędem"),
    (KanalZaplaty.GOTOWKA, "Gotówka"),
)

_POLA_ZALICZENIA = (
    PoleWejscia(nazwa="wplata", etykieta="Kwota wpłaty, w złotych z groszami"),
    PoleWejscia(
        nazwa="dzien",
        etykieta="Dzień wpłaty",
        podpowiedz="Dzień, w którym pieniądze weszły na rachunek urzędu",
    ),
    PoleWejscia(
        nazwa="wskazany_podatek",
        etykieta="Podatek wskazany na przelewie",
        nazwy=_NAZWY_PODATKU,
        nieobowiazkowe=True,
    ),
    PoleWejscia(
        nazwa="koszty_upomnienia",
        etykieta="Koszty doręczonego upomnienia",
        podpowiedz="Zero, gdy upomnienia nie było",
    ),
    PoleWejscia(
        nazwa="dlugi",
        etykieta="Długi do zaliczenia",
        pozycje=(
            PoleWejscia(nazwa="id", etykieta="Identyfikator długu"),
            PoleWejscia(nazwa="podatek", etykieta="Podatek", nazwy=_NAZWY_PODATKU),
            PoleWejscia(nazwa="termin", etykieta="Termin płatności"),
            PoleWejscia(nazwa="kwota", etykieta="Niezapłacona należność w dniu wpłaty"),
            PoleWejscia(
                nazwa="odsetki",
                etykieta="Odsetki za zwłokę na dzień wpłaty",
                podpowiedz="Zero przed terminem",
            ),
        ),
    ),
)

_POLA_FORMY = (
    PoleWejscia(nazwa="dzien", etykieta="Dzień zapłaty", podpowiedz="Dzień, w którym zapłata ma być zrobiona"),
    PoleWejscia(nazwa="kanal", etykieta="Sposób zapłaty", nazwy=_NAZWY_KANALU),
    PoleWejscia(nazwa="mikroprzedsiebiorca", etykieta="Podatnik jest mikroprzedsiębiorcą"),
    PoleWejscia(nazwa="oplata_skarbowa", etykieta="Zapłata dotyczy opłaty skarbowej"),
    PoleWejscia(
        nazwa="zwiazany_z_dzialalnoscia",
        etykieta="Podatek wiąże się z prowadzoną działalnością",
    ),
)


def _zdanie_zaliczenia(w: WynikZaliczenia) -> str:
    naleznosc = sum((dlug.na_naleznosc for dlug in w.dlugi), Decimal(0))
    odsetki = sum((dlug.na_odsetki for dlug in w.dlugi), Decimal(0))
    return (
        f"Na należność zaliczono {kwota_tekst(naleznosc)} zł, na odsetki {kwota_tekst(odsetki)} zł, "
        f"na koszty upomnienia {kwota_tekst(w.na_koszty)} zł, nadpłata {kwota_tekst(w.nadwyzka)} zł."
    )


def _zdanie_formy(o: Obliczenie) -> str:
    if o.ustalenie("dozwolona").wartosc is True:
        # Numer mikrorachunku potrzebny przy przelewie, więc uwaga idzie przy każdej dozwolonej formie.
        return (
            "Forma zapłaty dozwolona. Numer mikrorachunku potwierdzisz w e-Urzędzie Skarbowym "
            "albo w urzędzie skarbowym."
        )
    return "Forma zapłaty niedozwolona dla tego podatku."


def _dzien_zaliczenia(d: DaneZaliczenia) -> date:
    return d.dzien


def _dzien_formy(p: PolecenieFormyZaplaty) -> date:
    return p.dzien


def _wykonaj_forme(k: Kontekst, p: PolecenieFormyZaplaty) -> Obliczenie:
    dane = DaneFormyZaplaty(
        kanal=p.kanal,
        mikroprzedsiebiorca=p.mikroprzedsiebiorca,
        oplata_skarbowa=p.oplata_skarbowa,
        zwiazany_z_dzialalnoscia=p.zwiazany_z_dzialalnoscia,
    )
    return usluga.forma_zaplaty(k, dane, p.dzien)


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaZaliczenia = Operacja[DaneZaliczenia, WynikZaliczenia, Never, Never]
type OperacjaFormyZaplaty = Operacja[PolecenieFormyZaplaty, Obliczenie, Never, Never]

OPERACJE_ZALICZENIA: tuple[OperacjaZaliczenia | OperacjaFormyZaplaty, ...] = (
    Operacja(
        klucz="ordynacja.zaliczenie",
        nazwa="Zaliczenie wpłaty",
        opis="Pokazuje, na który dług i odsetki zaliczy się wpłata oraz ile zostanie nadpłaty. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneZaliczenia,
        wykonaj=usluga.zalicz_wplate,
        pola=_POLA_ZALICZENIA,
        wynik=WynikKarta(zdanie=_zdanie_zaliczenia),
        dzien=_dzien_zaliczenia,
    ),
    Operacja(
        klucz="ordynacja.forma_zaplaty",
        nazwa="Forma zapłaty",
        opis="Sprawdza, czy wybrana forma zapłaty podatku jest dozwolona. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PolecenieFormyZaplaty,
        wykonaj=_wykonaj_forme,
        pola=_POLA_FORMY,
        wynik=WynikKarta(zdanie=_zdanie_formy),
        dzien=_dzien_formy,
    ),
)
