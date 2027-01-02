"""Operacje zawieszenia działalności: lista okresów, zawieszenie, wznowienie i wycofanie wpisu."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_dzialalnosc
from eliczydlo.moduly.rdzen.dane_dzialalnosc import (
    ListaZawieszen,
    PodgladZawieszenia,
    PokazZawieszenia,
    Wznow,
    WierszZawieszenia,
    WycofajZawieszenie,
    Zatrudnienie,
    Zawies,
    ZapisaneZawieszenie,
)
from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Nazwy,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.wybor import Gdy

_NAZWY_ZATRUDNIENIA: Nazwy = (
    (Zatrudnienie.BRAK, "Brak pracowników"),
    (Zatrudnienie.TYLKO_NA_URLOPACH, "Pracownicy tylko na urlopach rodzicielskich"),
    (Zatrudnienie.PRACUJACY, "Są pracownicy"),
)

# Bez jawnego typu mypy nie wnioskuje typu operacji, których R albo P zostaje Never.
type OperacjaZawieszen = (
    Operacja[PokazZawieszenia, ListaZawieszen, Never, Never]
    | Operacja[Zawies, ZapisaneZawieszenie, Never, PodgladZawieszenia]
    | Operacja[Wznow, ZapisaneZawieszenie, Never, Never]
    | Operacja[WycofajZawieszenie, None, Never, PodgladZawieszenia]
)


def _zdanie(w: ZapisaneZawieszenie) -> str:
    koniec = "bez końca" if w.ostatni_dzien is None else f"do {w.ostatni_dzien:%d.%m.%Y}"
    return " ".join((f"Zawieszenie od {w.od:%d.%m.%Y} {koniec}.", *w.uwagi))


OPERACJE_DZIALALNOSCI: tuple[OperacjaZawieszen, ...] = (
    Operacja(
        klucz="rdzen.zawieszenia",
        nazwa="Zawieszenia działalności",
        opis="Okresy zawieszenia działalności, które nie zostały wycofane.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZawieszenia,
        wykonaj=usluga_dzialalnosc.lista_zawieszen,
        pola=(),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("id", "Numer"),
                KolumnaWyniku("od", "Od"),
                KolumnaWyniku("ostatni_dzien", "Ostatni dzień", brak="bez końca"),
                KolumnaWyniku("dzien_wniosku", "Wniosek"),
                KolumnaWyniku("przychody_kasowo", "Przychody kasowo", brak="brak odpowiedzi"),
            ),
            pusto="Nie ma zawieszeń działalności.",
            czynnosci=(
                CzynnoscWiersza("rdzen.wznow", (("zawieszenie_id", "id"),), lambda _wiersz: ""),
                CzynnoscWiersza("rdzen.zawieszenie_wycofaj", (("zawieszenie_id", "id"),), lambda _wiersz: ""),
            ),
        ),
        menu=Menu("Firma", 30),
    ),
    Operacja(
        klucz="rdzen.zawies",
        nazwa="Zawieszenie działalności",
        opis="Zapisuje okres zawieszenia działalności. Program nie wysyła wniosku.",
        skutek=Skutek.ZAPIS,
        polecenie=Zawies,
        wykonaj=usluga_dzialalnosc.zawies,
        pola=(
            PoleWejscia("od", "Pierwszy dzień zawieszenia"),
            PoleWejscia("zatrudnienie", "Pracownicy w firmie", nazwy=_NAZWY_ZATRUDNIENIA),
            PoleWejscia("dzien_wznowienia", "Pierwszy dzień działania po przerwie", nieobowiazkowe=True),
            PoleWejscia(
                "dzien_wniosku",
                "Dzień złożenia wniosku do KRS",
                gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                "wszyscy_wspolnicy",
                "Czy zawieszają wszyscy wspólnicy",
                gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)),
                nieobowiazkowe=True,
            ),
            PoleWejscia("opieka", "Zawieszenie na opiekę nad dzieckiem"),
            PoleWejscia(
                "przychody_kasowo",
                "Czy przychody z czasu zawieszenia rozliczasz metodą kasową?",
                gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wycofaj okres na liście zawieszeń.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_dzialalnosc.podglad_zawies,
            pytanie=lambda p: f"Zawiesić działalność od {p.od:%d.%m.%Y}?",
            dane=(
                KolumnaWyniku("od", "Od"),
                KolumnaWyniku("ostatni_dzien", "Ostatni dzień", brak="bez końca"),
            ),
            przycisk="Zawieś działalność",
        ),
        dzien=lambda p: p.od,
    ),
    Operacja(
        klucz="rdzen.wznow",
        nazwa="Wznowienie działalności",
        opis="Wpisuje dzień wznowienia w zapisanym zawieszeniu.",
        skutek=Skutek.ZAPIS,
        polecenie=Wznow,
        wykonaj=usluga_dzialalnosc.wznow,
        pola=(
            PoleWejscia("zawieszenie_id", "Numer zawieszenia"),
            PoleWejscia("dzien_wznowienia", "Pierwszy dzień działania po wznowieniu"),
            PoleWejscia(
                "dzien_wniosku",
                "Dzień złożenia wniosku o wznowienie do KRS",
                gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Podaj właściwy dzień wznowienia jeszcze raz.",
        dzien=lambda p: p.dzien_wznowienia,
    ),
    Operacja(
        klucz="rdzen.zawieszenie_wycofaj",
        nazwa="Wycofaj zawieszenie",
        opis="Wycofuje zapisany okres zawieszenia. Powód zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajZawieszenie,
        wykonaj=usluga_dzialalnosc.wycofaj_zawieszenie,
        pola=(
            PoleWejscia("zawieszenie_id", "Numer zawieszenia"),
            PoleWejscia("powod", "Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zawieszenie zostało wycofane."),
        cofniecie="Wpisz okres jeszcze raz.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_dzialalnosc.podglad_wycofaj_zawieszenie,
            pytanie=lambda p: f"Wycofać zawieszenie od {p.od:%d.%m.%Y}?",
            dane=(
                KolumnaWyniku("od", "Od"),
                KolumnaWyniku("ostatni_dzien", "Ostatni dzień", brak="bez końca"),
            ),
            przycisk="Wycofaj zawieszenie",
        ),
    ),
)
