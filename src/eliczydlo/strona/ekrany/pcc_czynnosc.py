"""Ekran czynności PCC: formularz `pcc.czynnosc_zapisz` z polami wybranej czynności.

Zestaw pól bierze się z `pola_pytane`, czyli z tej samej funkcji co zapis (`pola_przyjmowane`), więc formularz i zapis
nie mogą się rozjechać. Strona tylko odkłada pola spoza zestawu. Rodzaj, forma umowy i rodzaj zmiany odwieżają
formularz przy zmianie, a pola wybórów nie są w podmienianym fragmencie. Bez JavaScriptu zmiana idzie przyciskiem
„Pokaż pola tej czynności”, który wysyła formularz na przeliczenie bez zapisu.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from eliczydlo.moduly.pcc.dane import FormaUmowy, Rodzaj, RodzajZmiany
from eliczydlo.moduly.pcc.usluga import pola_pytane
from eliczydlo.operacje.wejscie_danych import FormyDaty, data_z_tekstu
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.widok import Formularz, Pole, Sekcja

if TYPE_CHECKING:
    from enum import Enum

    from eliczydlo.silnik.firma import Forma
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "pcc.czynnosc_zapisz"
# Pola, po których zmiana odwieża formularz. Stoją przed podmienianym fragmentem, więc nie giną przy zmianie.
POLA_ODSWIEZAJACE = frozenset({"rodzaj", "forma_umowy", "rodzaj_zmiany"})
# Bloki formularza w kolejności na ekranie. Blok bez widocznego pola znika. Pole operacji spoza mapy to błąd,
# bo cicho zgubiłoby pole na ekranie.
BLOKI: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Czynność", ("rodzaj", "dzien", "wartosc")),
    (
        "Kto pożycza",
        (
            "pozyczkodawca",
            "oprocentowana",
            "dzien_umowy",
            "wczesniej_od_tej_osoby",
            "akt_notarialny",
            "osoba_z_art_4a",
            "pieniadze_na_rachunek",
            "deklaracja",
            "podatek_zaplacony",
        ),
    ),
    ("Umowa spółki", ("forma_umowy", "oplaty", "rodzaj_zmiany", "czesc_zwolniona", "przewidziane_w_umowie")),
    ("Używanie rzeczy", ("czas_uzywania",)),
)


def _wybor[T: Enum](typ: type[T], tekst: str) -> T | None:
    return typ[tekst] if tekst in typ.__members__ else None


def _forma_na_dzien(k: Kontekst, wartosci: dict[str, str]) -> Forma:
    # Zapis czyta formę firmy z dnia czynności, więc ekran zestawia pola z tego samego dnia. Bez poprawnej daty w formularzu jest dziś.
    dzien = data_z_tekstu(wartosci.get("dzien", ""), FormyDaty.KALENDARZ)
    return k.firma.na_dzien(k.zegar.dzis() if dzien is None else dzien).forma


def przytnij(formularz: Formularz, widoczne: frozenset[str]) -> Formularz:
    # Zmiana rodzaju, formy umowy albo rodzaju zmiany odwieża formularz, więc od razu pokazuje pola z niej wynikające.
    # Pola idą do bloków w kolejności z operacji, a odwieżające dostają znacznik bez zmiany ich zestawu.
    blok_pola = {klucz: tytul for tytul, klucze in BLOKI for klucz in klucze}
    wedlug_bloku: dict[str, list[Pole]] = {tytul: [] for tytul, _ in BLOKI}
    for czesc in formularz.czesci:
        if not isinstance(czesc, Sekcja):
            raise ValueError("Ekran czynności PCC nie ma tabel pól, więc nie wie, jak je przyciąć.")
        for pole in czesc.pola:
            if pole.klucz not in widoczne:
                continue
            if pole.klucz not in blok_pola:
                raise ValueError(f"Pole {pole.klucz} nie ma bloku na ekranie czynności PCC.")
            wynik = dataclasses.replace(pole, odswieza=True) if pole.klucz in POLA_ODSWIEZAJACE else pole
            wedlug_bloku[blok_pola[pole.klucz]].append(wynik)
    czesci = tuple(Sekcja(tytul=tytul, pola=tuple(wedlug_bloku[tytul])) for tytul, _ in BLOKI if wedlug_bloku[tytul])
    return dataclasses.replace(formularz, czesci=czesci)


def widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(OPERACJA)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    wartosci = dict(stan.wartosci)
    # Zestaw pól liczy ta sama funkcja, co zapis, a forma firmy pochodzi z dnia wpisanego w formularzu
    widoczne = pola_pytane(
        _forma_na_dzien(k, wartosci),
        _wybor(Rodzaj, wartosci.get("rodzaj", "")),
        _wybor(FormaUmowy, wartosci.get("forma_umowy", "")),
        _wybor(RodzajZmiany, wartosci.get("rodzaj_zmiany", "")),
    )
    formularz = przytnij(formularz, widoczne)
    formularz = dataclasses.replace(formularz, przelicz_etykieta="Pokaż pola tej czynności")
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
    )


EKRAN = Ekran(adres="/pcc/czynnosc", nazwa="Czynność PCC", operacje=(OPERACJA,), widok=widok)
