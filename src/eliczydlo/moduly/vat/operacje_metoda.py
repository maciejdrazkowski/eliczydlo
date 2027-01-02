"""Operacje metody kasowej VAT: zapis wyboru albo rezygnacji i odczyt utraty limitu. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.vat import usluga_metoda
from eliczydlo.moduly.vat.dane import PodgladMetody, SprawdzUtrate, UstawMetode, WynikMetody
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie


def _zdanie_ustawienia(w: WynikMetody) -> str:
    zawiadomienie = f"{w.zawiadomienie_do:%d.%m.%Y}"
    if w.stosowana:
        return f"Zapisano metodę kasową od {w.od:%d.%m.%Y}. Zawiadomienie do {zawiadomienie}."
    return f"Zapisano rezygnację z metody kasowej od {w.od:%d.%m.%Y}. Zawiadomienie do {zawiadomienie}."


def _pytanie_ustawienia(p: PodgladMetody) -> str:
    co = "Zapisać metodę kasową" if p.stosowana else "Zapisać rezygnację z metody kasowej"
    pytanie = f"{co} od {p.od:%d.%m.%Y}?"
    if p.po_terminie:
        return f"{pytanie} Termin zawiadomienia minął. Zapisz metodę tylko wtedy, gdy zawiadomienie złożono na czas."
    return pytanie


def _zdanie_utraty(o: Obliczenie) -> str:
    if o.ustalenie("utrata").wartosc is not True:
        return "Sprzedaż nie przekroczyła limitu metody kasowej."
    dzien = o.ustalenie("dzien_przekroczenia").wartosc
    utrata_od = o.ustalenie("utrata_od").wartosc
    if not isinstance(dzien, date) or not isinstance(utrata_od, date):
        raise ValueError("Utrata metody kasowej bez dat to błąd programu.")
    return (
        f"Sprzedaż przekroczyła limit. Miesiąc przekroczenia, ostatni dzień: {dzien:%d.%m.%Y}. "
        f"Metodę kasową wyłącz od {utrata_od:%d.%m.%Y}, operacją „Ustaw metodę kasową”."
    )


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaMetody = (
    Operacja[UstawMetode, WynikMetody, Never, PodgladMetody] | Operacja[SprawdzUtrate, Obliczenie, Never, Never]
)

OPERACJE: tuple[OperacjaMetody, ...] = (
    Operacja(
        klucz="vat.metoda_kasowa_ustaw",
        nazwa="Ustaw metodę kasową VAT",
        opis="Wybór metody kasowej albo rezygnacja z niej od wybranego dnia. Zapis zmienia profil VAT od tego dnia",
        skutek=Skutek.ZAPIS,
        polecenie=UstawMetode,
        wykonaj=usluga_metoda.ustaw_metode,
        pola=(
            PoleWejscia(nazwa="stosowana", etykieta="Stosuj metodę kasową"),
            PoleWejscia(nazwa="od", etykieta="Od dnia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_ustawienia),
        cofniecie="Ustaw poprzednią metodę od tego samego dnia.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_metoda.podglad_ustaw_metode,
            pytanie=_pytanie_ustawienia,
            dane=(KolumnaWyniku("od", "Od"), KolumnaWyniku("zawiadomienie_do", "Zawiadomienie do")),
            przycisk="Zapisz metodę",
        ),
        dzien=lambda polecenie: polecenie.od,
    ),
    Operacja(
        klucz="vat.kasowa_sprawdz",
        nazwa="Sprawdź limit metody kasowej",
        opis="Czy sprzedaż roku przekroczyła limit metody kasowej i od kiedy ją wyłączyć. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzUtrate,
        wykonaj=usluga_metoda.kasowa_sprawdz,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok"),),
        wynik=WynikKarta(zdanie=_zdanie_utraty),
    ),
)
