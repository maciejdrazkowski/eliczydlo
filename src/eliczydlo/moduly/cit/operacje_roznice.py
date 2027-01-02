"""Operacje różnic podatkowych CIT: lista, dodanie, koszt niepodatkowy z kategorii, cofnięcie, odwrócenie i uzupełnienie.

Żadnych reguł i SQL: to robi usługa. Nazwy wszystkich członków enumów są tu, bo rejestr tego wymaga.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.cit import usluga_roznice as usluga
from eliczydlo.moduly.cit.dane_roznice import (
    CharakterRoznicy,
    CofnijRoznice,
    DodajNkup,
    DodajRoznice,
    KategoriaNkup,
    ListaRoznic,
    OdwrocRoznice,
    PokazRoznice,
    RodzajRoznicy,
    StanRoznicy,
    UzupelnijRoznice,
    WierszRoznicy,
    ZapisanaRoznica,
    ZrodloPrzychodow,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    CzynnoscWiersza,
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst

_NAZWY_RODZAJU = (
    (RodzajRoznicy.NKUP, "Koszt niepodatkowy"),
    (RodzajRoznicy.PRZYCHOD_NIEPODATKOWY, "Przychód niepodatkowy"),
    (RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG, "Koszt podatkowy spoza ksiąg"),
    (RodzajRoznicy.PRZYCHOD_PODATKOWY_SPOZA_KSIAG, "Przychód podatkowy spoza ksiąg"),
)
_NAZWY_ZRODLA = (
    (ZrodloPrzychodow.INNE, "Inne źródła"),
    (ZrodloPrzychodow.KAPITALOWE, "Zyski kapitałowe"),
)
_NAZWY_CHARAKTERU = (
    (CharakterRoznicy.TRWALY, "Trwała"),
    (CharakterRoznicy.PRZEJSCIOWY, "Przejściowa"),
)
_NAZWY_STANU = (
    (StanRoznicy.CZEKA_NA_ODPOWIEDZ, "Czeka na odpowiedź"),
    (StanRoznicy.ZAPISANA, "Zapisana"),
    (StanRoznicy.W_ZLOZONYM_CIT8, "W złożonym CIT-8"),
)
_NAZWY_KATEGORII = (
    (KategoriaNkup.REPREZENTACJA, "Reprezentacja"),
    (KategoriaNkup.DAROWIZNA, "Darowizna"),
    (KategoriaNkup.PODATEK_DOCHODOWY, "Podatek dochodowy"),
    (KategoriaNkup.GRZYWNA, "Grzywna"),
    (KategoriaNkup.OPLATA_SANKCYJNA, "Opłata sankcyjna"),
    (KategoriaNkup.VAT, "VAT nieodliczony"),
    (KategoriaNkup.INNA, "Inny wydatek"),
    (KategoriaNkup.SAMOCHOD_ODPIS, "Samochód: odpis"),
    (KategoriaNkup.SAMOCHOD_UBEZPIECZENIE, "Samochód: ubezpieczenie"),
    (KategoriaNkup.SAMOCHOD_OPLATY, "Samochód: opłaty"),
    (KategoriaNkup.SAMOCHOD_UZYWANIE, "Samochód: używanie"),
    (KategoriaNkup.ODSETKI_NIEZAPLACONE, "Odsetki niezapłacone"),
    (KategoriaNkup.KAPITAL_WLASNY, "Kapitał własny"),
    (KategoriaNkup.DLUG_NA_NABYCIE_SPOLKI, "Dług na nabycie spółki"),
    (KategoriaNkup.DLUG_NA_KAPITAL, "Dług na kapitał"),
    (KategoriaNkup.ODPIS_NALEZNOSCI, "Odpis należności"),
    (KategoriaNkup.ODPIS_SFINANSOWANY, "Odpis sfinansowany"),
    (KategoriaNkup.PLATNOSC_BEZ_RACHUNKU, "Płatność bez rachunku"),
    (KategoriaNkup.ROZNICA_KURSOWA, "Różnica kursowa"),
    (KategoriaNkup.AMORTYZACJA, "Amortyzacja"),
    (KategoriaNkup.WYNAGRODZENIA_I_SKLADKI, "Wynagrodzenia i składki"),
)

_COFNIECIE_WPISU = "Wpis cofniesz na liście różnic."
_COFNIECIE_UZUPELNIENIA = "Cofnij różnicę i dodaj ją jeszcze raz."


def _miesiac_dzis(k: Kontekst) -> str:
    return f"{k.zegar.dzis():%Y-%m}"


def _blokada(w: WierszRoznicy) -> str:
    return w.powod_blokady


def _zdanie_zapisu(w: ZapisanaRoznica) -> str:
    zdanie = f"Zapisano różnicę z {_data(w.data_ujecia)} na {kwota_tekst(w.kwota)} zł."
    return " ".join((zdanie, *w.uwagi))


def _zdanie_cofniecia(w: ZapisanaRoznica) -> str:
    return f"Cofnięto różnicę z {_data(w.data_ujecia)} na {kwota_tekst(w.kwota)} zł."


def _zdanie_uzupelnienia(w: ZapisanaRoznica) -> str:
    return f"Uzupełniono różnicę z {_data(w.data_ujecia)} na {kwota_tekst(w.kwota)} zł."


def _data(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w zdaniach dla użytkownika: 3.11.2026.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaRoznice = (
    Operacja[PokazRoznice, ListaRoznic, WierszRoznicy, Never]
    | Operacja[DodajRoznice, ZapisanaRoznica, Never, Never]
    | Operacja[DodajNkup, ZapisanaRoznica, Never, Never]
    | Operacja[CofnijRoznice, ZapisanaRoznica, Never, Never]
    | Operacja[OdwrocRoznice, ZapisanaRoznica, Never, Never]
    | Operacja[UzupelnijRoznice, ZapisanaRoznica, Never, Never]
)

_COFA_DODANIE = CofaOperacja(operacja="cit.roznica_cofnij", pole_polecenia="roznica_id", pole_wyniku="id")

OPERACJE_ROZNICE: tuple[OperacjaRoznice, ...] = (
    Operacja(
        klucz="cit.roznice",
        nazwa="Różnice podatkowe",
        opis="Różnice czynne z datą ujęcia w miesiącu, z ich stanem i powodem, dla którego nie wolno ich cofnąć",
        skutek=Skutek.ODCZYT,
        polecenie=PokazRoznice,
        wykonaj=usluga.pokaz_roznice,
        pola=(PoleWejscia(nazwa="rok", etykieta="Miesiąc", podstaw=_miesiac_dzis),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="data_ujecia", naglowek="Dzień ujęcia"),
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="kategoria", naglowek="Kategoria", nazwy=_NAZWY_KATEGORII, brak=""),
                KolumnaWyniku(nazwa="kwota", naglowek="Kwota"),
                KolumnaWyniku(nazwa="stan", naglowek="Stan", nazwy=_NAZWY_STANU),
            ),
            panel=(
                KolumnaWyniku(nazwa="opis", naglowek="Opis"),
                KolumnaWyniku(nazwa="zrodlo", naglowek="Źródło", nazwy=_NAZWY_ZRODLA),
                KolumnaWyniku(nazwa="charakter", naglowek="Charakter", nazwy=_NAZWY_CHARAKTERU, brak=""),
                KolumnaWyniku(nazwa="rok_ujecia_w_ksiegach", naglowek="Rok ujęcia w księgach", brak=""),
            ),
            pusto="Nie ma różnic podatkowych w tym miesiącu.",
            dodaj="cit.roznica_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="cit.roznica_cofnij",
                    z_wiersza=(("roznica_id", "id"),),
                    blokada=_blokada,
                ),
            ),
        ),
        menu=Menu("CIT", 30),
    ),
    Operacja(
        klucz="cit.roznica_dodaj",
        nazwa="Dodaj różnicę",
        opis="Przychód albo koszt spoza ksiąg, albo przychód niepodatkowy. Koszt z kategorii liczy się osobno",
        skutek=Skutek.ZAPIS,
        polecenie=DodajRoznice,
        wykonaj=usluga.dodaj_roznice,
        pola=(
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj różnicy", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło przychodów", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(nazwa="kategoria", etykieta="Kategoria kosztu", nazwy=_NAZWY_KATEGORII, nieobowiazkowe=True),
            PoleWejscia(nazwa="data_ujecia", etykieta="Dzień ujęcia"),
            PoleWejscia(nazwa="kwota", etykieta="Kwota w złotych z groszami"),
            PoleWejscia(nazwa="opis", etykieta="Opis"),
            PoleWejscia(
                nazwa="charakter",
                etykieta="Charakter różnicy",
                nazwy=_NAZWY_CHARAKTERU,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="rok_ujecia_w_ksiegach",
                etykieta="Rok ujęcia w księgach, tylko dla różnic spoza ksiąg",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="dekret_id", etykieta="Numer dekretu", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="dotyczy_id",
                etykieta="Numer pierwotnej różnicy, gdy to część spłaty",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="okres_dra", etykieta="Miesiąc DRA", nieobowiazkowe=True),
            PoleWejscia(nazwa="pozycja_placy_id", etykieta="Numer pozycji płac", nieobowiazkowe=True),
            PoleWejscia(nazwa="ppk", etykieta="Czy to PPK", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie=_COFNIECIE_WPISU,
        cofa_operacja=_COFA_DODANIE,
    ),
    Operacja(
        klucz="cit.nkup_dodaj",
        nazwa="Dodaj koszt niepodatkowy z kategorii",
        opis="Wydatek z kategorii z art. 16 ust. 1. Program liczy wyjątek i zapisuje resztę",
        skutek=Skutek.ZAPIS,
        polecenie=DodajNkup,
        wykonaj=usluga.nkup_dodaj,
        pola=(
            PoleWejscia(nazwa="kategoria", etykieta="Kategoria", nazwy=_NAZWY_KATEGORII),
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło przychodów", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(nazwa="charakter", etykieta="Charakter", nazwy=_NAZWY_CHARAKTERU),
            PoleWejscia(nazwa="data_ujecia", etykieta="Dzień ujęcia"),
            PoleWejscia(nazwa="kwota", etykieta="Wydatek w złotych z groszami"),
            PoleWejscia(
                nazwa="kwota_wyjatku",
                etykieta="Wyjątek w złotych z groszami, tylko darowizna i VAT",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="opis", etykieta="Opis"),
            PoleWejscia(
                nazwa="rok_ujecia_w_ksiegach",
                etykieta="Rok ujęcia w księgach",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="dekret_id", etykieta="Numer dekretu", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie=_COFNIECIE_WPISU,
        cofa_operacja=_COFA_DODANIE,
    ),
    Operacja(
        klucz="cit.roznica_cofnij",
        nazwa="Cofnij różnicę",
        opis="Cofnięcie zostawia wpis w dzienniku i zdejmuje różnicę z listy",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijRoznice,
        wykonaj=usluga.cofnij_roznice,
        pola=(
            PoleWejscia(nazwa="roznica_id", etykieta="Numer różnicy"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="",
    ),
    Operacja(
        klucz="cit.roznica_odwroc",
        nazwa="Odwróć różnicę",
        opis="Jeden wiersz rodzaju przeciwnego z pełną kwotą. Nie odwraca się tej samej różnicy drugi raz",
        skutek=Skutek.ZAPIS,
        polecenie=OdwrocRoznice,
        wykonaj=usluga.odwroc_roznice,
        pola=(
            PoleWejscia(nazwa="roznica_id", etykieta="Numer różnicy"),
            PoleWejscia(nazwa="data_ujecia", etykieta="Dzień ujęcia odwrócenia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie=_COFNIECIE_WPISU,
    ),
    Operacja(
        klucz="cit.roznica_uzupelnij",
        nazwa="Uzupełnij odpowiedź o różnicy",
        opis="Dopisuje brakujący charakter albo odpowiedź o księgach. Przyjmuje tylko tę, której brakuje",
        skutek=Skutek.ZAPIS,
        polecenie=UzupelnijRoznice,
        wykonaj=usluga.uzupelnij_roznice,
        pola=(
            PoleWejscia(nazwa="roznica_id", etykieta="Numer różnicy"),
            PoleWejscia(
                nazwa="charakter",
                etykieta="Charakter różnicy",
                nazwy=_NAZWY_CHARAKTERU,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="rok_ujecia_w_ksiegach",
                etykieta="Rok ujęcia w księgach",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="nieujete_w_ksiegach", etykieta="Nigdy nieujęte w księgach"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_uzupelnienia),
        cofniecie=_COFNIECIE_UZUPELNIENIA,
    ),
)
