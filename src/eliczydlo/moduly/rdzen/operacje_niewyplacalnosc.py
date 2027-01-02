"""Operacje niewypłacalności i odpowiedzialności zarządu: sprawdzenia, ostrzeżenie i jego koniec.

Żadnych reguł, SQL ani sieci. Każda operacja wywołuje funkcję z `usluga_niewyplacalnosc`.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_niewyplacalnosc
from eliczydlo.moduly.rdzen.dane_niewyplacalnosc import (
    KoniecOstrzezenia,
    RodzajDlugu,
    SprawdzNiewyplacalnosc,
    SprawdzOdpowiedzialnosc,
    SprawdzTerminDecyzji,
    ZamknijOstrzezenie,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_SPOSOBU = (
    (KoniecOstrzezenia.WNIOSEK_ZLOZONY, "Wniosek o upadłość złożony"),
    (KoniecOstrzezenia.STAN_USTAL, "Ustało, bo obowiązek już nie istnieje"),
)


def _zdanie_ostrzezenia(_: int) -> str:
    return "Zapisano ostrzeżenie o niewypłacalności."


def _zdanie_zamkniecia(_: None) -> str:
    return "Ostrzeżenie zamknięto."


def _zdanie_niewyplacalnosci(o: Obliczenie) -> str:
    if not _bool(o, "niewyplacalny"):
        return "Na ten dzień nie ma podstawy do wniosku o ogłoszenie upadłości."
    czesci: list[str] = []
    podstawa = _data(o, "podstawa_od")
    if podstawa is not None:
        czesci.append(f"Podstawa od {podstawa:%d.%m.%Y}.")
    termin = o.termin("rdzen.termin_wniosku_o_upadlosc")
    if termin is not None:
        czesci.append(f"Wniosek składa się do {termin.dzien:%d.%m.%Y}.")
    return " ".join(czesci)


def _zdanie_odpowiedzialnosci(o: Obliczenie) -> str:
    if not _bool(o, "solidarnie"):
        return "Członek zarządu za tę zaległość nie odpowiada."
    return f"Do zapłaty {kwota_tekst(o.kwota('do_zaplaty').wartosc)} zł, solidarnie z członkami zarządu."


def _zdanie_decyzji(o: Obliczenie) -> str:
    zaleglosc = _data(o, "zaleglosc")
    decyzja = _data(o, "decyzja_najpozniej")
    if zaleglosc is None or decyzja is None:
        raise ValueError("Obliczenie terminu decyzji nie ma dat, to błąd programu.")
    return f"Zaległość powstaje {zaleglosc:%d.%m.%Y}, a decyzję wydaje się najpóźniej do {decyzja:%d.%m.%Y}."


def _dzien_badania(p: SprawdzNiewyplacalnosc) -> date:
    return p.dzien


def _bool(o: Obliczenie, klucz: str) -> bool:
    wartosc = o.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} nie jest prawdą ani fałszem, to błąd programu.")
    return wartosc


def _data(o: Obliczenie, klucz: str) -> date | None:
    wartosc = o.ustalenie(klucz).wartosc
    return wartosc if isinstance(wartosc, date) else None


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaNiewyplacalnosci = (
    Operacja[SprawdzNiewyplacalnosc, Obliczenie, Never, Never]
    | Operacja[SprawdzNiewyplacalnosc, int, Never, Never]
    | Operacja[SprawdzOdpowiedzialnosc, Obliczenie, Never, Never]
    | Operacja[SprawdzTerminDecyzji, Obliczenie, Never, Never]
    | Operacja[ZamknijOstrzezenie, None, Never, Never]
)

OPERACJE_NIEWYPLACALNOSCI: tuple[OperacjaNiewyplacalnosci, ...] = (
    Operacja(
        klucz="rdzen.niewyplacalnosc_sprawdz",
        nazwa="Niewypłacalność dłużnika",
        opis="Sprawdza, czy dłużnik jest niewypłacalny i od kiedy biegnie termin wniosku o upadłość. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzNiewyplacalnosc,
        wykonaj=usluga_niewyplacalnosc.sprawdz_niewyplacalnosc,
        pola=(
            PoleWejscia("dzien", "Dzień badania"),
            PoleWejscia("najstarszy_termin", "Najstarszy niezapłacony termin", nieobowiazkowe=True),
            PoleWejscia("utrata_zdolnosci", "Dzień utraty zdolności do płacenia", nieobowiazkowe=True),
            PoleWejscia("dlugi", "Długi w złotych", nieobowiazkowe=True),
            PoleWejscia("majatek", "Majątek w złotych", nieobowiazkowe=True),
            PoleWejscia(
                "przewaga_od",
                "Od kiedy długi przewyższają majątek",
                "Bez zobowiązań przyszłych i pożyczek od wspólników.",
                nieobowiazkowe=True,
            ),
        ),
        dzien=_dzien_badania,
        wynik=WynikKarta(zdanie=_zdanie_niewyplacalnosci),
    ),
    Operacja(
        klucz="rdzen.niewyplacalnosc_zapisz",
        nazwa="Zapisz ostrzeżenie o niewypłacalności",
        opis="Zapisuje ostrzeżenie, gdy z danych wynika obowiązek wniosku o upadłość. Bez tego obowiązku nic nie zapisuje.",
        skutek=Skutek.ZAPIS,
        polecenie=SprawdzNiewyplacalnosc,
        wykonaj=usluga_niewyplacalnosc.zapisz_ostrzezenie,
        pola=(
            PoleWejscia("dzien", "Dzień badania"),
            PoleWejscia("najstarszy_termin", "Najstarszy niezapłacony termin", nieobowiazkowe=True),
            PoleWejscia("utrata_zdolnosci", "Dzień utraty zdolności do płacenia", nieobowiazkowe=True),
            PoleWejscia("dlugi", "Długi w złotych", nieobowiazkowe=True),
            PoleWejscia("majatek", "Majątek w złotych", nieobowiazkowe=True),
            PoleWejscia(
                "przewaga_od",
                "Od kiedy długi przewyższają majątek",
                "Bez zobowiązań przyszłych i pożyczek od wspólników.",
                nieobowiazkowe=True,
            ),
        ),
        dzien=_dzien_badania,
        wynik=WynikKarta(zdanie=_zdanie_ostrzezenia),
        cofniecie="Zamknij ostrzeżenie jako nieaktualne.",
    ),
    Operacja(
        klucz="rdzen.odpowiedzialnosc_sprawdz",
        nazwa="Odpowiedzialność członków zarządu",
        opis="Sprawdza, czy członkowie zarządu spółki z o.o. odpowiadają za zaległość przy bezskutecznej egzekucji. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzOdpowiedzialnosc,
        wykonaj=usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc,
        pola=(
            PoleWejscia("dzien", "Dzień stwierdzenia bezskutecznej egzekucji"),
            PoleWejscia(
                "rodzaj",
                "Rodzaj długu",
                nazwy=((RodzajDlugu.CYWILNY, "Cywilny"), (RodzajDlugu.PODATKOWY, "Podatkowy")),
            ),
            PoleWejscia("kwota", "Zaległość w złotych"),
            PoleWejscia("egzekucja_bezskuteczna", "Egzekucja z majątku spółki była bezskuteczna"),
            PoleWejscia(
                "w_kadencji",
                "Dług przypada na czas pełnienia funkcji członka zarządu",
                "Podatkowy: termin płatności upływał w tym czasie. Cywilny: zobowiązanie spółki istniało w tym czasie.",
            ),
            PoleWejscia("wniosek_albo_restrukturyzacja_w_czasie", "Wniosek zgłoszono w czasie albo otwarto restrukturyzację"),
            PoleWejscia("bez_winy", "Niezgłoszenie wniosku nastąpiło bez winy"),
            PoleWejscia("bez_szkody", "Wierzyciel nie poniósł szkody"),
            PoleWejscia("wskazano_mienie", "Wskazano mienie spółki"),
            PoleWejscia("egzekucja_przez_zarzad", "Egzekucja przez zarząd przymusowy"),
            PoleWejscia("byly_czlonek", "Były członek zarządu"),
            PoleWejscia("postepowanie_po_odejsciu", "Postępowanie ruszyło po odejściu z zarządu"),
            PoleWejscia("dlug_nie_istnieje", "Wierzytelność nie istnieje"),
        ),
        dzien=lambda p: p.dzien,
        wynik=WynikKarta(zdanie=_zdanie_odpowiedzialnosci),
    ),
    Operacja(
        klucz="rdzen.decyzja_termin",
        nazwa="Termin decyzji o odpowiedzialności osoby trzeciej",
        opis="Pokazuje, do kiedy można wydać decyzję o odpowiedzialności osoby trzeciej za zaległość. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzTerminDecyzji,
        wykonaj=usluga_niewyplacalnosc.sprawdz_termin_decyzji,
        pola=(PoleWejscia("termin_platnosci", "Termin płatności zaległości"),),
        dzien=lambda p: p.termin_platnosci,
        wynik=WynikKarta(zdanie=_zdanie_decyzji),
    ),
    Operacja(
        klucz="rdzen.niewyplacalnosc_zamknij",
        nazwa="Zamknij ostrzeżenie o niewypłacalności",
        opis="Zamyka ostrzeżenie złożeniem wniosku o upadłość albo stwierdzeniem, że obowiązek ustał.",
        skutek=Skutek.ZAPIS,
        polecenie=ZamknijOstrzezenie,
        wykonaj=usluga_niewyplacalnosc.zamknij_ostrzezenie,
        pola=(
            PoleWejscia("obliczenie_id", "Numer ostrzeżenia"),
            PoleWejscia("sposob", "Sposób zamknięcia", nazwy=_NAZWY_SPOSOBU),
            PoleWejscia("dzien", "Dzień złożenia albo ustania"),
        ),
        dzien=lambda p: p.dzien,
        wynik=WynikKarta(zdanie=_zdanie_zamkniecia),
        cofniecie="Cofnij złożenie albo wpis na liście i zamknij ponownie.",
    ),
)
