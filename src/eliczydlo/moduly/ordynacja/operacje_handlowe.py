"""Operacje transakcji handlowych: odsetki handlowe i rekompensata. Tylko odczyt, bez zapisu i bez sieci."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_handlowe as usluga
from eliczydlo.moduly.ordynacja.dane_handlowe import DlugHandlowy, PoliczDlugHandlowy, RodzajDluznika
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class WynikDlugHandlowego:
    odsetki: Decimal
    rekompensata: Decimal
    dzien_kursu: date
    uwagi: tuple[str, ...]


def _uwagi(ob: Obliczenie) -> tuple[str, ...]:
    # Uwagi są ustaleniami z tekstem, a daty i flagi innych ustaleń nie trafiają do zdania.
    return tuple(
        ustalenie.wartosc
        for ustalenie in ob.ustalenia
        if ustalenie.klucz.startswith("uwaga.") and isinstance(ustalenie.wartosc, str)
    )


def _dlug_handlowy(k: Kontekst, p: PoliczDlugHandlowy) -> WynikDlugHandlowego:
    wynik: DlugHandlowy = usluga.dlug_handlowy(k, p)
    return WynikDlugHandlowego(
        odsetki=wynik.odsetki.kwota("odsetki").wartosc,
        rekompensata=wynik.rekompensata.kwota("rekompensata").wartosc,
        dzien_kursu=wynik.dzien_kursu,
        uwagi=(*_uwagi(wynik.odsetki), *_uwagi(wynik.rekompensata)),
    )


def _zdanie(w: WynikDlugHandlowego) -> str:
    return " ".join(
        (
            f"Odsetki handlowe: {kwota_tekst(w.odsetki)} zł.",
            f"Rekompensata: {kwota_tekst(w.rekompensata)} zł, kurs euro z dnia {w.dzien_kursu:%d.%m.%Y}.",
            *w.uwagi,
        )
    )


def _dzien(p: PoliczDlugHandlowy) -> date:
    return p.wymagalne_od


# Bez jawnego typu mypy nie wnioskuje typu tuple przy jednej operacji z generycznym wynikiem.
type OperacjaHandlowe = Operacja[PoliczDlugHandlowy, WynikDlugHandlowego, Never, Never]

OPERACJE_HANDLOWE: tuple[OperacjaHandlowe, ...] = (
    Operacja(
        klucz="ordynacja.dlug_handlowy",
        nazwa="Odsetki i rekompensata w transakcji handlowej",
        opis=(
            "Liczy odsetki handlowe za opóźnienie między firmami i rekompensatę za koszty odzyskiwania. "
            "Niczego nie zapisuje."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=PoliczDlugHandlowy,
        wykonaj=_dlug_handlowy,
        pola=(
            PoleWejscia(nazwa="faktura_id", etykieta="Numer faktury w programie, jeśli dług z niej wynika"),
            PoleWejscia(
                nazwa="swiadczenie",
                etykieta="Wartość świadczenia brutto w złotych z groszami",
                podpowiedz="Dla umówionej części wpisz kwotę tej części.",
            ),
            PoleWejscia(
                nazwa="wymagalne_od",
                etykieta="Pierwszy dzień opóźnienia",
                podpowiedz="Dzień po ostatnim dniu na zapłatę według umowy.",
            ),
            PoleWejscia(nazwa="zaplacono", etykieta="Dzień zapłaty całości albo dzień, na który liczysz odsetki"),
            PoleWejscia(
                nazwa="wplaty",
                etykieta="Wpłaty dłużnika",
                podpowiedz="Wpłaty z datą i kwotą, albo nic",
                nieobowiazkowe=True,
                pozycje=(
                    PoleWejscia(nazwa="dzien", etykieta="Dzień wpłaty"),
                    PoleWejscia(nazwa="kwota", etykieta="Kwota wpłaty w złotych z groszami"),
                ),
            ),
            PoleWejscia(
                nazwa="dluznik",
                etykieta="Kto jest dłużnikiem",
                nazwy=(
                    (RodzajDluznika.NIEPUBLICZNY, "Firma, osoba wolnego zawodu albo prywatny podmiot leczniczy"),
                    (RodzajDluznika.PUBLICZNY, "Podmiot publiczny inny niż leczniczy"),
                    (RodzajDluznika.PUBLICZNY_LECZNICZY, "Publiczny podmiot leczniczy"),
                ),
            ),
            PoleWejscia(nazwa="spelniono_swiadczenie", etykieta="Wierzyciel spełnił swoje świadczenie"),
            PoleWejscia(
                nazwa="obie_strony_objete",
                etykieta="Obie strony to przedsiębiorcy, osoby wolnego zawodu, podmioty publiczne albo oddziały",
            ),
            PoleWejscia(
                nazwa="upadlosc_lub_restrukturyzacja", etykieta="Dług objęty upadłością albo restrukturyzacją"
            ),
            PoleWejscia(nazwa="wyzsza_stopa_umowna", etykieta="Umowa ustala wyższe odsetki niż ustawowe"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        dzien=_dzien,
    ),
)
