"""Operacje korekty rocznej VAT i sprzedaży środka trwałego: liczenie, zapis wpisów i sprzedaż. Żadnych reguł ani SQL."""

from __future__ import annotations

from decimal import Decimal
from typing import Never

from eliczydlo.moduly.vat import usluga_korekta_roczna as usluga
from eliczydlo.moduly.vat.dane_korekta_roczna import KorektaRoczna, SprzedajSrodek
from eliczydlo.moduly.vat.dane_wpis import ZapisanyWpis
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.slad import Obliczenie

_POLA_KOREKTY = (
    PoleWejscia(nazwa="rok", etykieta="Rok, za który liczy się korekta"),
    PoleWejscia(nazwa="rezygnacja", etykieta="Rezygnacja z korekty (tylko sprzedaż)"),
)

_POLA_SPRZEDAZY = (
    PoleWejscia(nazwa="srodek_id", etykieta="Numer środka trwałego"),
    PoleWejscia(nazwa="dzien", etykieta="Dzień sprzedaży"),
    PoleWejscia(nazwa="opodatkowana", etykieta="Czy sprzedaż była opodatkowana", nieobowiazkowe=True),
)


def _zdanie_policz(wyniki: tuple[Obliczenie, ...]) -> str:
    pozostale = sum((o.kwota("korekta_pozostale").wartosc for o in wyniki), Decimal(0))
    srodki = sum((o.kwota("korekta_srodki").wartosc for o in wyniki), Decimal(0))
    return (
        f"Korekta pozostałych zakupów: {wartosc_tekst(pozostale, Jednostka.ZL)}; "
        f"środków trwałych: {wartosc_tekst(srodki, Jednostka.ZL)}."
    )


def _zdanie_zapisu(wpisy: tuple[ZapisanyWpis, ...]) -> str:
    if not wpisy:
        return "Korekta roczna wyniosła zero, nic nie zapisano."
    return f"Zapisano {len(wpisy)} wpis(y) korekty rocznej."


def _zdanie_sprzedazy(wpis: ZapisanyWpis | None) -> str:
    if wpis is None:
        return "Sprzedaż środka zapisana, korekta wyniosła zero."
    return "Sprzedaż środka zapisana z korektą VAT."


def _policz(k: Kontekst, p: KorektaRoczna) -> tuple[Obliczenie, ...]:
    return usluga.policz_korekte_roczna(k, p)


def _zapisz(k: Kontekst, p: KorektaRoczna) -> tuple[ZapisanyWpis, ...]:
    return usluga.korekta_roczna(k, p)


def _sprzedaj(k: Kontekst, p: SprzedajSrodek) -> ZapisanyWpis | None:
    return usluga.sprzedaz_srodka(k, p)


type OperacjaKorekty = (
    Operacja[KorektaRoczna, tuple[Obliczenie, ...], Never, Never]
    | Operacja[KorektaRoczna, tuple[ZapisanyWpis, ...], Never, Never]
    | Operacja[SprzedajSrodek, ZapisanyWpis | None, Never, Never]
)

OPERACJE: tuple[OperacjaKorekty, ...] = (
    Operacja(
        klucz="vat.korekta_roczna_policz",
        nazwa="Policz korektę roczną",
        opis="Liczy korektę roczną za rok bez zapisu. Wynik jest taki, jaki zapisze zapis.",
        skutek=Skutek.ODCZYT,
        polecenie=KorektaRoczna,
        wykonaj=_policz,
        pola=_POLA_KOREKTY,
        wynik=WynikKarta(zdanie=_zdanie_policz),
    ),
    Operacja(
        klucz="vat.korekta_roczna_zapisz",
        nazwa="Zapisz korektę roczną",
        opis="Zapisuje korektę roczną do ewidencji VAT w miesiącu jej ujęcia.",
        skutek=Skutek.ZAPIS,
        polecenie=KorektaRoczna,
        wykonaj=_zapisz,
        pola=_POLA_KOREKTY,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Wycofaj wpisy korekty w ewidencji VAT.",
    ),
    Operacja(
        klucz="vat.srodek_sprzedaj",
        nazwa="Zapisz sprzedaż środka trwałego",
        opis="Zapisuje, że środek trwały został sprzedany, i korektę przy sprzedaży.",
        skutek=Skutek.ZAPIS,
        polecenie=SprzedajSrodek,
        wykonaj=_sprzedaj,
        pola=_POLA_SPRZEDAZY,
        wynik=WynikKarta(zdanie=_zdanie_sprzedazy),
        cofniecie="Wycofaj wpis VAT i cofnij oświadczenie o sprzedaży.",
    ),
)
