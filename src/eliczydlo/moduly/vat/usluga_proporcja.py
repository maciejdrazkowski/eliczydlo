"""Usługa proporcji VAT: liczenie bez zapisu, zapis za rok, odczyt zapisanej proporcji i związek proporcji."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat import baza_proporcja
from eliczydlo.moduly.vat.dane_proporcja import CelProporcji, DaneProporcji, RodzajProporcji
from eliczydlo.moduly.vat.reguly_proporcja import WYBOR_PROPORCJA
from eliczydlo.silnik.baza.obliczenie import wczytaj_obliczenie, zapisz_obliczenie
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja


# Kody odmów zgłaszane w tym pliku. Brak proporcji za rok to odmowa usługi, bo zapis i związek zależą od zapisów.
KODY_ODMOW: tuple[str, ...] = ("vat.tylko_czynny", "vat.brak_proporcji")


def ostatni_dzien_czynnej(k: Kontekst, rok: int) -> date:
    # Proporcja za rok liczy się na ostatni dzień roku, w którym firma była czynnym podatnikiem VAT.
    czesci = sorted(k.firma.podziel(Okres.rok(rok)), key=lambda czesc: czesc.okno.od)
    for czesc in reversed(czesci):
        if czesc.cechy.vat is StatusVat.CZYNNY:
            dzien = czesc.okno.do
            if dzien is None:
                raise ValueError("Część roku po przycięciu do roku nie ma końca, to błąd programu.")
            return dzien
    raise Odmowa(
        "vat.tylko_czynny",
        "Ta czynność dotyczy tylko czynnego podatnika VAT.",
        "Sprawdź status VAT firmy na ten dzień.",
    )


def proporcja(k: Kontekst, d: DaneProporcji, dzien: date) -> Obliczenie:
    # Bez zapisu: wynik to ślad liczenia, który podgląd i zapis pokazują tak samo.
    return policz(WYBOR_PROPORCJA, d, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def zapisz_proporcje(k: Kontekst, rok: int, d: DaneProporcji) -> int:
    o = proporcja(k, d, ostatni_dzien_czynnej(k, rok))
    with transakcja(k.conn):
        return zapisz_obliczenie(
            k.conn,
            o,
            rodzaj=baza_proporcja.rodzaj_zapisu(d.rodzaj, d.cel),
            okres=Okres.rok(rok),
            teraz=k.zegar.teraz(),
        )


def zapisana_proporcja(k: Kontekst, rok: int, rodzaj: RodzajProporcji, cel: CelProporcji) -> Decimal | None:
    numer = baza_proporcja.ostatni_zapis(k.conn, baza_proporcja.rodzaj_zapisu(rodzaj, cel), Okres.rok(rok))
    if numer is None:
        return None
    o = wczytaj_obliczenie(k.conn, numer)
    if o is None:
        # Zapis z pochodzeniem silnik zawsze ma ślad, więc brak śladu to błąd programu.
        raise ValueError(f"Zapis proporcji {numer} nie ma śladu, to błąd programu.")
    return o.kwota("proporcja").wartosc


def zwiazek(k: Kontekst, rok: int) -> Decimal:
    # Iloczyn proporcji wstępnych obu rodzajów: z zapisanych liczy się tylko te, które istnieją.
    zapisane = [
        proporcja_zapisana
        for proporcja_zapisana in (
            zapisana_proporcja(k, rok, RodzajProporcji.SPRZEDAZ, CelProporcji.WSTEPNA),
            zapisana_proporcja(k, rok, RodzajProporcji.DZIALALNOSC, CelProporcji.WSTEPNA),
        )
        if proporcja_zapisana is not None
    ]
    if not zapisane:
        raise Odmowa(
            "vat.brak_proporcji",
            f"Nie zapisano proporcji za {rok}.",
            "Policz i zapisz proporcję.",
            pole="rok",
        )
    wynik = Decimal(1)
    for proporcja_zapisana in zapisane:
        wynik *= proporcja_zapisana
    return wynik
