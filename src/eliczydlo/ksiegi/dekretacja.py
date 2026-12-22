"""Dekretacja dokumentów: schemat jako DANE, most dokument → dekret,
storno przy korekcie.

Zakres brzmi: „reguły
dekretacji jako **dane** (dokument → schemat dekretu → konta), nie jako
`if`-y".

## Dlaczego schemat jest tabelą, a nie funkcją z rozgałęzieniem

Dekretacja pisana `if`-ami rośnie o jedną gałąź na każdy nowy rodzaj
dokumentu i po roku nikt nie odpowie na pytanie „na jakie konta idzie
faktura sprzedaży", nie czytając całej funkcji. Tutaj odpowiedź jest
jednym wierszem `SCHEMATY` — czyta się ją tak, jak księgowa czyta
polecenie księgowania: rola, konto, strona, która kwota dokumentu.

Rodzaj dokumentu WYBIERA schemat kluczem w słowniku. To jest jedyne
miejsce, w którym „rodzaj dokumentu" cokolwiek rozstrzyga, i nie jest to
`if`: dopisanie schematu dla nowego rodzaju nie zmienia ani jednej linii
kodu wykonywalnego.

## Dlaczego to NIE jest plik CSV obok planu kont

`plan_kont_wzorcowy.csv` jest plikiem, bo właściciel ma prawo dopisać
sobie konto — a konto jest dla programu przezroczyste: numer, nazwa,
rodzaj. Wiersz schematu dekretacji przezroczysty nie jest: pole `zrodlo`
mówi, KTÓRĄ kwotę dokumentu wziąć, a lista tych kwot jest skończona i
zapisana w kodzie (`KwotyDokumentu`). Plik pozwoliłby napisać `zrodlo =
"marza"` — schemat składniowo poprawny, którego program nie ma czym
wypełnić, i odmowa padłaby dopiero przy pierwszej dekretacji, na
dokumencie właściciela.

Co JEST wymienne bez zmiany kodu: numery kont. `konto = None` w wierszu
schematu znaczy „to konto wskazuje wołający" i jest ODMOWĄ, a nie
wartością domyślną — faktura zakupu nie niesie w sobie informacji, czy
kupiono usługę obcą, materiał czy paliwo, więc konto kosztowe wybiera
człowiek. Podstawienie tu 402 „na wszelki wypadek" byłoby wartością
zastępczą wstawioną za decyzję, której program nie ma prawa podjąć.

## Most dokument → dekret

Wskazanie jest już w schemacie od migracji 0033: `dekret.dokument_id`.
Nowej tabeli ani nowej kolumny ten moduł NIE zakłada i to jest pomiar, a
nie oszczędność — `faktury.wystaw` (`dokumenty_model.zapisz_dokument`) i
`ksef.pull` obie zakładają wiersz `dokument` z `encja_typ`/`encja_id`
wskazującym fakturę, więc łańcuch faktura → dokument → dekret jest pełny
bez ani jednego nowego wiersza. Migracja 0034 odłożyła automatyczne
domknięcie rozrachunku po dopasowaniu bankowym właśnie do chwili, w
której ten most powstanie.

Dekret storna dziedziczy `dokument_id` po dekrecie pierwotnym
(`dziennik.stornuj_czerwonym`), więc „który dekret księguje ten
dokument" musi pytać także o `storno_do_dekretu_id IS NULL` — inaczej po
pierwszej korekcie dokument miałby dwa dekrety i żaden nie byłby
odpowiedzią.

## Storno przy korekcie zdejmuje też rozrachunek

Storno czerwone zeruje saldo konta rozrachunkowego, ale samo z siebie
nie zamyka rozrachunku otwartego przez dekret pierwotny — a wtedy
`rozrachunki.zgodnosc_z_ksiega` pokazuje różnicę: rozrachunek otwarty
na kwotę, której na koncie już nie ma. Dlatego `stornuj_dekret`
domyka rozrachunki zapisem storna. Jest to rozliczenie w pełni
prawidłowe: kwota ujemna po tej samej stronie ma przeciwny wkład, czego
pilnuje `trg_rozliczenie_konto_i_kierunek` (migracja 0034).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal, Mapping

from eliczydlo.bledy import KsiegiError
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import dziennik, plan_kont, rozrachunki
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi.model import Strona, na_grosze, z_groszy

#: Rola wiersza w dekrecie. Nazwa księgowa, nie numer konta — numer bywa
#: wymienny (`konto = None`), rola nie: to ona mówi, po co ten wiersz w
#: dekrecie stoi, i to po niej wołający podstawia konto.
Rola = Literal[
    "naleznosc",
    "zobowiazanie",
    "przychod",
    "koszt",
    "vat_nalezny",
    "vat_naliczony",
    # Podatek państwa konsumenta z procedury OSS albo IOSS (konto 220), nie polski VAT należny.
    "vat_panstwa_konsumenta",
    "srodki_pieniezne",
    # `koszt` by tu nie wystarczył i to nie jest
    # rozdrabnianie nazw: konto kosztowe faktury zakupu wskazuje
    # CZŁOWIEK (`konto=None`), bo dokument nie niesie informacji, czy
    # kupiono usługę, materiał czy paliwo. Konto amortyzacji nie jest
    # wyborem — odpis amortyzacyjny idzie na 400 „Amortyzacja" i na
    # nic innego. Wspólna rola zmusiłaby jeden ze schematów do
    # kłamstwa o tym, kto tu decyduje.
    "amortyzacja",
    "umorzenie",
    # Zaliczka otrzymana od odbiorcy (konto 201): zobowiązanie do czasu dostawy,
    # nie przychód: przychód to wzrost kapitału własnego (art. 3 ust. 1 pkt 30 ustawy
    # o rachunkowości), a zaliczka zwiększa wyłącznie zobowiązanie. Schematy ZAL i ROZ
    # niosą tę rolę, nie `naleznosc`.
    "zaliczka",
]

#: Która kwota dokumentu wypełnia wiersz. Lista skończona i zamknięta —
#: uzasadnienie w docstringu modułu.
ZrodloKwoty = Literal["netto", "vat", "brutto", "vat_panstwa"]

#: Co wiersz robi z rozrachunkiem. `otwiera` — zapis staje się nową
#: należnością albo zobowiązaniem; `rozlicza` — zapis zdejmuje kwotę z
#: rozrachunku otwartego wcześniej (wpłata, zapłata); `nie` — wiersz nie
#: ma z rozrachunkami nic wspólnego.
RolaRozrachunku = Literal["nie", "otwiera", "rozlicza"]


@dataclass(frozen=True)
class WierszSchematu:
    """Jeden wiersz polecenia księgowania, zapisany jako dane.

    `konto=None` znaczy „wskazuje wołający" (patrz
    `ksiegi.konto_roli_niewskazane`), a nie „jeszcze nie wiemy"."""

    rola: Rola
    strona: Strona
    zrodlo: ZrodloKwoty
    konto: str | None = None
    analityka_nip: bool = False
    rozrachunek: RolaRozrachunku = "nie"


@dataclass(frozen=True)
class SchematDekretu:
    """Schemat dekretu dla jednego rodzaju dokumentu."""

    nazwa: str
    opis: str
    wiersze: tuple[WierszSchematu, ...]

    @property
    def role_do_wskazania(self) -> tuple[Rola, ...]:
        """Role, których konta schemat zostawia wołającemu."""
        return tuple(w.rola for w in self.wiersze if w.konto is None)

    @property
    def wiersz_rozrachunku(self) -> WierszSchematu | None:
        for wiersz in self.wiersze:
            if wiersz.rozrachunek != "nie":
                return wiersz
        return None


#: Konta wzięte wprost z `plan_kont_wzorcowy.csv` — 200 (odbiorcy), 210
#: (dostawcy), 220 (rozrachunki publicznoprawne: podatek państwa konsumenta),
#: 221 (VAT należny), 222 (VAT naliczony), 130 (rachunek
#: bieżący), 700 (przychody ze sprzedaży usług), 225 (rozrachunki z ZUS),
#: 760 (pozostałe przychody operacyjne). Ich zmiana jest zmianą
#: JEDNEJ litery w tym pliku i nie dotyka żadnej funkcji.
#:
#: Cztery schematy dokumentowe i pieniężne: dwa dokumentowe (faktura
#: sprzedaży, faktura zakupu) i dwa pieniężne (wpłata od odbiorcy,
#: zapłata dostawcy). Te dwa ostatnie są tu dlatego, że bez nich most
#: „dokument → dekret" nie domyka rozrachunku: dopasowanie bankowe
#: wskazuje POZYCJĘ WYCIĄGU, a rozrachunek zdejmuje ZAPIS — a zapisu
#: wpłaty nie ma, dopóki ktoś jej nie zaksięguje.
#:
# Piąty schemat — `amortyzacja_miesieczna` — nie ma za
#: sobą dokumentu z kartoteki i to jest jedyne, czym się od tamtych
#: różni. Dowodem odpisu jest polecenie księgowania, a nie faktura, więc
#: `zadekretuj(..., dokument_id=None)` — i dlatego właśnie schemat jest
#: DANYMI, a nie funkcją w `ksiegi.amortyzacja`: odpowiedź na pytanie
#: „na jakie konta idzie odpis amortyzacyjny" ma stać w tej samej
#: tabeli, co odpowiedź o fakturze sprzedaży, a nie w drugim miejscu,
#: którego trzeba się domyślić.
#:
#: BILANSU OTWARCIA NIE MA W TEJ TABELI i to jest pomiar, nie
#: przeoczenie. Schemat dekretu jest listą wierszy USTALONĄ z góry,
#: którą kwoty dokumentu tylko wypełniają; bilans otwarcia ma za każdym
#: razem inne konta i inną ich liczbę, bo jest bilansem konkretnej
#: spółki. Wpisany tutaj byłby schematem, którego lista wierszy jest
#: argumentem — czyli nie schematem. Buduje go `ksiegi.bilans_otwarcia`.
SCHEMATY: Mapping[str, SchematDekretu] = {
    "sprzedaz_krajowa": SchematDekretu(
        nazwa="sprzedaz_krajowa",
        opis="Faktura sprzedaży krajowej",
        wiersze=(
            WierszSchematu(
                rola="naleznosc",
                strona="Wn",
                zrodlo="brutto",
                konto=rozrachunki.KONTO_ODBIORCY,
                analityka_nip=True,
                rozrachunek="otwiera",
            ),
            WierszSchematu(rola="przychod", strona="Ma", zrodlo="netto", konto="700"),
            WierszSchematu(rola="vat_nalezny", strona="Ma", zrodlo="vat", konto="221"),
            # Zerowy wiersz wypada, więc zwykła faktura ma nadal trzy zapisy.
            # Podatek państwa konsumenta (OSS, IOSS) to zobowiązanie publicznoprawne, nie wobec ZUS: 220, nie 225.
            WierszSchematu(rola="vat_panstwa_konsumenta", strona="Ma", zrodlo="vat_panstwa", konto="220"),
        ),
    ),
    "zakup_krajowy": SchematDekretu(
        nazwa="zakup_krajowy",
        opis="Faktura zakupu krajowego",
        wiersze=(
            # Konto kosztowe wskazuje człowiek — patrz docstring modułu.
            WierszSchematu(rola="koszt", strona="Wn", zrodlo="netto", konto=None),
            WierszSchematu(rola="vat_naliczony", strona="Wn", zrodlo="vat", konto="222"),
            WierszSchematu(
                rola="zobowiazanie",
                strona="Ma",
                zrodlo="brutto",
                konto=rozrachunki.KONTO_DOSTAWCY,
                analityka_nip=True,
                rozrachunek="otwiera",
            ),
        ),
    ),
    "wplata_od_odbiorcy": SchematDekretu(
        nazwa="wplata_od_odbiorcy",
        opis="Wpłata odbiorcy na rachunek bieżący",
        wiersze=(
            WierszSchematu(
                rola="srodki_pieniezne", strona="Wn", zrodlo="brutto", konto="130"
            ),
            WierszSchematu(
                rola="naleznosc",
                strona="Ma",
                zrodlo="brutto",
                konto=rozrachunki.KONTO_ODBIORCY,
                analityka_nip=True,
                rozrachunek="rozlicza",
            ),
        ),
    ),
    "zaplata_dostawcy": SchematDekretu(
        nazwa="zaplata_dostawcy",
        opis="Zapłata dostawcy z rachunku bieżącego",
        wiersze=(
            WierszSchematu(
                rola="zobowiazanie",
                strona="Wn",
                zrodlo="brutto",
                konto=rozrachunki.KONTO_DOSTAWCY,
                analityka_nip=True,
                rozrachunek="rozlicza",
            ),
            WierszSchematu(
                rola="srodki_pieniezne", strona="Ma", zrodlo="brutto", konto="130"
            ),
        ),
    ),
    # Zaliczka (ZAL, spółka). Dwa dekrety z jednej faktury ZAL: wpłata na rachunek
    # (brutto, bez dokumentu, bo wpłata jest zdarzeniem kasowym) i VAT należny od
    # zaliczki (art. 106f ust. 1 pkt 3 i art. 19a ust. 8 ustawy o VAT: obowiązek z chwilą
    # otrzymania zapłaty). Konto 201 jest zobowiązaniem wobec odbiorcy, nie rozrachunkiem.
    # Różnica kursowa przy zapłacie zobowiązania w walucie obcej, gdy złote zapłacone są ponad
    # kwotę z dnia powstania (koszt finansowy, art. 15a ust. 3 pkt 2 CIT). Zapłata w mniejszej kwocie
    # nie ma tu schematu: program jej nie rozstrzyga (patrz `uslugi.ksiegi_dokumenty`).
    "zaplata_dostawcy_roznica_koszt": SchematDekretu(
        nazwa="zaplata_dostawcy_roznica_koszt",
        opis="Różnica kursowa przy zapłacie zobowiązania w walucie (koszt finansowy)",
        wiersze=(
            WierszSchematu(rola="koszt", strona="Wn", zrodlo="brutto", konto="755"),
            WierszSchematu(rola="srodki_pieniezne", strona="Ma", zrodlo="brutto", konto="130"),
        ),
    ),
    # Wycena zobowiązania w walucie na dzień bilansowy, gdy kurs bilansowy podnosi złotowy
    # ciężar zobowiązania: strata na 755 po stronie Wn, zobowiązanie wobec dostawcy po Ma.
    # Wiersz dostawcy NIE otwiera rozrachunku (`rozrachunek="nie"`): rozrachunek faktury jest jeden
    # i zostaje ten, który otworzyła faktura; wycena jest tylko różnicą na tym samym koncie.
    "wycena_zobowiazania_strata": SchematDekretu(
        nazwa="wycena_zobowiazania_strata",
        opis="Wycena zobowiązania w walucie na dzień bilansowy: strata kursowa",
        wiersze=(
            WierszSchematu(rola="koszt", strona="Wn", zrodlo="brutto", konto="755"),
            WierszSchematu(
                rola="zobowiazanie",
                strona="Ma",
                zrodlo="brutto",
                konto=rozrachunki.KONTO_DOSTAWCY,
                analityka_nip=True,
            ),
        ),
    ),
    # Wycena zobowiązania w walucie na dzień bilansowy, gdy kurs bilansowy obniża złotowy
    # ciężar zobowiązania: zysk na 750 po stronie Ma, zobowiązanie wobec dostawcy po Wn.
    "wycena_zobowiazania_zysk": SchematDekretu(
        nazwa="wycena_zobowiazania_zysk",
        opis="Wycena zobowiązania w walucie na dzień bilansowy: zysk kursowy",
        wiersze=(
            WierszSchematu(
                rola="zobowiazanie",
                strona="Wn",
                zrodlo="brutto",
                konto=rozrachunki.KONTO_DOSTAWCY,
                analityka_nip=True,
            ),
            WierszSchematu(rola="przychod", strona="Ma", zrodlo="brutto", konto="750"),
        ),
    ),
    "zaliczka_wplata": SchematDekretu(
        nazwa="zaliczka_wplata",
        opis="Wpłata zaliczki od odbiorcy na rachunek, do kasy albo na rachunek VAT",
        wiersze=(
            # Konto wpłaty (rachunek 130, kasa 100) wskazuje wołający według formy zapłaty albo rachunku wyciągu.
            # Brak konta to odmowa `ksiegi.konto_roli_niewskazane`, nie domyślne 130.
            WierszSchematu(rola="srodki_pieniezne", strona="Wn", zrodlo="brutto", konto=None),
            WierszSchematu(rola="zaliczka", strona="Ma", zrodlo="brutto", konto="201"),
        ),
    ),
    # Wpłata zaliczki w mechanizmie podzielonej płatności (art. 108a ust. 2 ustawy o VAT): na rachunek VAT (131)
    # idzie kwota podatku z zaliczki, na rachunek bieżący (130) reszta brutto. Konta są stałe, bo forma MPP
    # wyznacza je sama. Netto i VAT dają brutto, a `_wymagaj_spojne_kwoty` odmawia, gdyby nie dawały, więc Wn 130
    # to dokładnie brutto minus VAT.
    "zaliczka_wplata_mpp": SchematDekretu(
        nazwa="zaliczka_wplata_mpp",
        opis="Wpłata zaliczki w MPP: VAT na rachunku VAT, reszta na rachunku bieżącym",
        wiersze=(
            WierszSchematu(rola="srodki_pieniezne", strona="Wn", zrodlo="vat", konto="131"),
            WierszSchematu(rola="srodki_pieniezne", strona="Wn", zrodlo="netto", konto="130"),
            WierszSchematu(rola="zaliczka", strona="Ma", zrodlo="brutto", konto="201"),
        ),
    ),
    # Zwrot nadpłaty zaliczki odbiorcy z rachunku (wypłata z wyciągu): zdejmuje zobowiązanie 201 wobec
    # odbiorcy, które zostało po korekcie zaliczki. Dopłata do zaliczki idzie schematem `zaliczka_wplata`.
    # Konto rachunku wskazuje wołający: wyciąg leży na rachunku bieżącym (130) albo na rachunku VAT (131).
    "zwrot_zaliczki": SchematDekretu(
        nazwa="zwrot_zaliczki",
        opis="Zwrot nadpłaty zaliczki odbiorcy z rachunku bieżącego albo rachunku VAT",
        wiersze=(
            WierszSchematu(rola="zaliczka", strona="Wn", zrodlo="brutto", konto="201"),
            WierszSchematu(rola="srodki_pieniezne", strona="Ma", zrodlo="brutto", konto=None),
        ),
    ),
    "zaliczka_faktura": SchematDekretu(
        nazwa="zaliczka_faktura",
        opis="Faktura zaliczkowa: VAT należny od otrzymanej zaliczki",
        wiersze=(
            WierszSchematu(rola="zaliczka", strona="Wn", zrodlo="vat", konto="201"),
            WierszSchematu(rola="vat_nalezny", strona="Ma", zrodlo="vat", konto="221"),
        ),
    ),
    # Rozliczenie zaliczek w fakturze ROZ: zdejmuje zobowiązanie 201 wobec odbiorcy
    # i zdejmuje z należności kwotę netto zaliczek (rozrachunek „rozlicza”).
    "rozliczenie_zaliczki": SchematDekretu(
        nazwa="rozliczenie_zaliczki",
        opis="Rozliczenie zaliczek w fakturze rozliczeniowej",
        wiersze=(
            WierszSchematu(rola="zaliczka", strona="Wn", zrodlo="netto", konto="201"),
            WierszSchematu(
                rola="naleznosc",
                strona="Ma",
                zrodlo="netto",
                konto=rozrachunki.KONTO_ODBIORCY,
                analityka_nip=True,
                rozrachunek="rozlicza",
            ),
        ),
    ),
    # Zaliczka zapłacona dostawcy (ZAL zakupu). Konto zaliczek wskazuje człowiek (rola `zaliczka`, brak w planie
    # wzorcowym). Netto zaliczki i VAT nieodliczony idą na konto zaliczek, odliczony VAT na 222 od razu przy
    # otrzymaniu faktury zaliczkowej. Zobowiązanie wobec dostawcy otwiera rozrachunek z terminem.
    "zakup_zaliczka": SchematDekretu(
        nazwa="zakup_zaliczka",
        opis="Faktura zaliczkowa od dostawcy: zaliczka na konto zaliczek, VAT naliczony od zaliczki",
        wiersze=(
            WierszSchematu(rola="zaliczka", strona="Wn", zrodlo="netto", konto=None),
            WierszSchematu(rola="vat_naliczony", strona="Wn", zrodlo="vat", konto="222"),
            WierszSchematu(
                rola="zobowiazanie",
                strona="Ma",
                zrodlo="brutto",
                konto=rozrachunki.KONTO_DOSTAWCY,
                analityka_nip=True,
                rozrachunek="otwiera",
            ),
        ),
    ),
    # Rozliczenie zaliczki dostawcy w fakturze końcowej: koszt dostaje netto zaliczki (z VAT nieodliczonym), a konto
    # zaliczek się zamyka. Faktura końcowa niesie resztę po zaliczce (art. 106f ust. 3 ustawy o VAT), więc rozrachunku
    # dostawcy ten dekret nie rusza: zaliczka zostaje na nim otwarta, dopóki jej nie zapłacono. VAT odliczony z
    # zaliczki zostaje na 222, bo faktura końcowa nie niesie jego kwoty. Dekret pomocniczy, bez numeru dokumentu.
    "rozliczenie_zaliczki_zakupu": SchematDekretu(
        nazwa="rozliczenie_zaliczki_zakupu",
        opis="Rozliczenie zaliczki dostawcy w fakturze końcowej",
        wiersze=(
            WierszSchematu(rola="koszt", strona="Wn", zrodlo="netto", konto=None),
            WierszSchematu(rola="zaliczka", strona="Ma", zrodlo="netto", konto=None),
        ),
    ),
    "amortyzacja_miesieczna": SchematDekretu(
        nazwa="amortyzacja_miesieczna",
        opis="Miesięczny odpis amortyzacyjny (amortyzacja bilansowa)",
        wiersze=(
            # `zrodlo="netto"` po obu stronach: rata amortyzacji nie ma
            # ani VAT-u, ani brutta — odpis nie jest zakupem. Wołający
            # (`ksiegi.amortyzacja`) podaje `KwotyDokumentu(netto=rata,
            # vat=0, brutto=rata)`; wiersz VAT-u w tym schemacie nie
            # występuje, więc nie ma czego wypadać.
            WierszSchematu(rola="amortyzacja", strona="Wn", zrodlo="netto", konto="400"),
            # 070 „Umorzenie środków trwałych" domyślnie; dla wartości
            # niematerialnej i prawnej wołający podstawia 075. Umorzenie
            # jest KOREKTĄ WARTOŚCI składnika, więc stoi po Ma konta
            # umorzeń, a nie po Ma konta 010 — wartość początkowa w
            # księdze zostaje nietknięta i widać obie liczby naraz.
            WierszSchematu(rola="umorzenie", strona="Ma", zrodlo="netto", konto="070"),
        ),
    ),
    # Wynagrodzenie płatnika od zasiłków (DRA V.02, § 1 rozporządzenia z 14.12.1998): należność od ZUS,
    # potrącona z należnych składek, na 225 „Rozrachunki z ZUS”, przychód na 760 „Pozostałe przychody
    # operacyjne”. Bez VAT: czy to czynność opodatkowana, nie rozstrzyga tekst (decyzja księgowego),
    # więc wołający podaje `KwotyDokumentu(netto=kwota, vat=0, brutto=kwota)`, jak przy amortyzacji.
    "wynagrodzenie_platnika": SchematDekretu(
        nazwa="wynagrodzenie_platnika",
        opis="Wynagrodzenie płatnika od zasiłków (DRA V.02), potrącone z należnych składek",
        wiersze=(
            WierszSchematu(rola="naleznosc", strona="Wn", zrodlo="netto", konto="225"),
            WierszSchematu(rola="przychod", strona="Ma", zrodlo="netto", konto="760"),
        ),
    ),
}


def schemat(nazwa: str) -> SchematDekretu:
    """Schemat po nazwie — albo odmowa wymieniająca znane nazwy."""
    try:
        return SCHEMATY[nazwa]
    except KeyError:
        raise KsiegiError(
            f"Nie ma schematu dekretacji „{nazwa}”. Znane schematy: "
            + ", ".join(sorted(SCHEMATY))
            + ".", kod="ksiegi.schemat_nieznany"
        ) from None


@dataclass(frozen=True)
class KwotyDokumentu:
    """Kwoty jednego dokumentu, w rozbiciu, którego używają schematy.

    Rozbicie na stawki VAT tu NIE WCHODZI i to jest granica, nie brak:
    dekret księguje VAT należny jedną kwotą na jedno konto, a rozbicie na
    stawki jest przedmiotem rejestru VAT (`rejestr_vat.model`), który
    czyta pozycje faktury osobno. Dwie ewidencje tego samego rozbicia
    rozjechałyby się przy pierwszej korekcie."""

    netto: Decimal
    vat: Decimal
    brutto: Decimal
    #: Podatek państwa konsumenta (OSS, IOSS): zobowiązanie wobec urzędu, ale nie polski VAT należny.
    vat_panstwa: Decimal = Decimal("0.00")

    def kwota(self, zrodlo: ZrodloKwoty) -> Decimal:
        if zrodlo == "vat_panstwa":
            return self.vat_panstwa
        if zrodlo == "netto":
            return self.netto
        if zrodlo == "vat":
            return self.vat
        return self.brutto


def _numer_konta(
    wiersz: WierszSchematu,
    konta: Mapping[str, str],
    nip: str | None,
    konto_rozrachunku: str | None = None,
) -> str:
    """Numer konta dla wiersza schematu.

    Podstawienie z `konta` WYGRYWA nad numerem ze schematu. To jest ta
    sama kolejność, co przy `Konfiguracja.sciezka('xsd')`: wartość
    wpisana przez właściciela zawsze bije wartość dostarczoną z
    programem, bo inaczej spółka z własnym planem kont musiałaby czekać
    na nową wersję programu, żeby zaksięgować przychód na 701 zamiast
    700."""
    numer = konta.get(wiersz.rola, wiersz.konto)
    if numer is None:
        raise KsiegiError(
            f"Schemat zostawia konto dla roli „{wiersz.rola}” do wskazania, a "
            "wołający go nie podał. Program nie podstawia tu konta domyślnego: "
            "dokument nie niesie w sobie informacji, na które konto ma pójść ta "
            "kwota, a konto wybrane za człowieka trafiłoby do księgi bez jego "
            "wiedzy.", kod="ksiegi.konto_roli_niewskazane"
        )
    if not wiersz.analityka_nip:
        return numer
    if konto_rozrachunku is not None:
        # Istniejący rozrachunek leży na koncie, które mogło powstać starym kluczem NIP-u. Liczenie
        # numeru z NIP-u z dokumentu dałoby drugie konto tego samego kontrahenta, więc bierze się konto rozrachunku.
        if konto_rozrachunku.rpartition(".")[0] != numer:
            raise KsiegiError(
                f"Rozrachunek stoi na koncie „{konto_rozrachunku}”, a wiersz roli „{wiersz.rola}” "
                f"idzie na konto „{numer}”. Zapis z innego konta nie zdejmuje tego długu.",
                kod="ksiegi.rozliczenie_niespojne",
            )
        return konto_rozrachunku
    if not (nip or "").strip():
        raise KsiegiError(
            f"Wiersz roli „{wiersz.rola}” prowadzi analitykę po NIP-ie "
            f"kontrahenta (konto „{numer}”), a NIP-u nie podano. Konto "
            "syntetyczne bez analityki nie wskazuje kontrahenta, więc "
            "rozrachunku na nim nie da się ani rozliczyć, ani zawiekować.", kod="ksiegi.kontrahent_niewskazany"
        )
    return rozrachunki.numer_analityczny(numer, str(nip))


def zbuduj_pozycje(
    wzor: SchematDekretu,
    kwoty: KwotyDokumentu,
    *,
    konta: Mapping[str, str] | None = None,
    nip: str | None = None,
    konto_rozrachunku: str | None = None,
) -> list[PozycjaDekretu]:
    """Zamienia schemat i kwoty dokumentu na pozycje dekretu. CZYSTA —
    nie dotyka bazy, więc wolno ją zawołać, żeby zobaczyć dekret ZANIM
    cokolwiek powstanie.

    Wiersze o kwocie ZEROWEJ wypadają. To nie jest uproszczenie, tylko
    reguła schematu: faktura zwolniona z VAT ma `vat = 0,00`, a
    `CHECK (kwota_grosze <> 0)` w migracji 0033 odmawia zapisu na zero —
    zapis na zero nie jest ani operacją, ani korektą, tylko wierszem bez
    treści. Wypadnięcie wiersza VAT nie rozbija bilansu, bo brutto
    równa się wtedy netto.
    """
    podstawienia: Mapping[str, str] = konta or {}
    pozycje = [
        PozycjaDekretu(
            konto_numer=_numer_konta(wiersz, podstawienia, nip, konto_rozrachunku),
            strona=wiersz.strona,
            kwota=kwoty.kwota(wiersz.zrodlo),
            opis=wiersz.rola,
        )
        for wiersz in wzor.wiersze
        if kwoty.kwota(wiersz.zrodlo) != Decimal("0")
    ]
    _wymagaj_spojne_kwoty(wzor, kwoty, pozycje)
    return pozycje


def _wymagaj_spojne_kwoty(
    wzor: SchematDekretu, kwoty: KwotyDokumentu, pozycje: list[PozycjaDekretu]
) -> None:
    """Drugi poziom równości Wn = Ma, liczony na KWOTACH DOKUMENTU.

    `dziennik._wymagaj_zbilansowany` liczy to samo raz jeszcze i to nie
    jest duplikat: tamten mówi o sumach Wn i Ma, ten mówi o netto, VAT i
    brutto z faktury — a dla kogoś, kto trzyma fakturę w ręku, to są dwie
    różne informacje. Bez tego komunikatu odmowa przy fakturze z błędnym
    brutto brzmiałaby „różnica 0,01", bez wskazania, gdzie ten grosz
    zgubiono."""
    saldo = sum(
        na_grosze(p.kwota) if p.strona == "Wn" else -na_grosze(p.kwota) for p in pozycje
    )
    if saldo == 0:
        return
    raise KsiegiError(
        f"Kwoty dokumentu nie składają się na dekret zbilansowany według "
        f"schematu „{wzor.nazwa}”: netto {kwoty.netto}, VAT {kwoty.vat}, "
        f"brutto {kwoty.brutto}, różnica {z_groszy(saldo)}. Sprawdź, czy "
        "brutto dokumentu równa się sumie netto i VAT — dekret z takiej "
        "faktury byłby niezbilansowany, a żaden wiersz nie powstał.", kod="ksiegi.dokument_niespojny"
    )


@dataclass(frozen=True)
class WynikDekretacji:
    """Co powstało z dekretacji jednego dokumentu."""

    dekret_id: int
    pozycje: tuple[PozycjaDekretu, ...]
    #: Zapis stojący na koncie rozrachunkowym — ten, który rozrachunek
    #: otwiera albo ten, którym rozrachunek zostanie zdjęty. `None`, gdy
    #: schemat rozrachunków nie dotyka.
    zapis_rozrachunkowy_id: int | None
    #: Wypełnione wyłącznie dla schematu, który rozrachunek OTWIERA.
    rozrachunek_id: int | None
    konto_rozrachunkowe: str | None


def ma_stornowany_dekret(conn: sqlite3.Connection, dokument_id: int) -> bool:
    """Czy ten dokument miał dekret i został on stornowany.

    Storno zostawia wiersz rejestru VAT zakupu, który dekret zasilił. Ponowne zadekretowanie po stornie
    może go poprawić. Wywoływać po `zadekretuj` albo przed nim tylko wtedy, gdy czynnego dekretu nie ma,
    bo `zadekretuj` i tak odmawia przy czynnym dekrecie tego samego dokumentu."""
    return (
        conn.execute(
            "SELECT 1 FROM dekret WHERE dokument_id = ? AND status = 'stornowany' LIMIT 1",
            (dokument_id,),
        ).fetchone()
        is not None
    )


def faktura_zakupu_ma_dekret(conn: sqlite3.Connection, faktura_id: int) -> bool:
    """Czy faktura zakupu ma czynny dekret. Dekretacja nie zmienia `status_ksiegowania`, który
    należy do KPiR, więc w spółce sam status niczego nie mówi. Czyta ją stąd pominięcie faktury; widok
    listy faktur (`ksef.widok.faktury_zakupu_roku`) liczy ten sam warunek zapytaniem na całą listę."""
    return any(
        dekret_dokumentu(conn, int(w[0])) is not None
        for w in conn.execute(
            "SELECT id FROM dokument WHERE encja_typ = 'faktura_zakupu' AND encja_id = ?", (faktura_id,)
        ).fetchall()
    )


def dekret_dokumentu(conn: sqlite3.Connection, dokument_id: int) -> sqlite3.Row | None:
    """Czynny dekret tego dokumentu — albo `None`.

    „Czynny" znaczy: nie jest stornem (`storno_do_dekretu_id IS NULL`) i
    sam nie został stornowany. Oba warunki są potrzebne osobno, bo dekret
    storna DZIEDZICZY `dokument_id` po pierwotnym — pytanie „który dekret
    księguje ten dokument" musi mieć jedną odpowiedź, także po korekcie.
    """
    conn.row_factory = sqlite3.Row
    return conn.execute(
        """
        SELECT * FROM dekret
         WHERE dokument_id = ?
           AND storno_do_dekretu_id IS NULL
           AND status IN ('roboczy', 'zatwierdzony')
         ORDER BY id DESC
         LIMIT 1
        """,
        (dokument_id,),
    ).fetchone()


#: Rola dekretu pomocniczego faktury (tabela `dekret_pomocniczy_faktury`, migracja 0094).
RolaPomocnicza = Literal["wplata_zaliczki", "rozliczenie_zaliczek"]


def zapisz_pomocniczy(
    conn: sqlite3.Connection, *, dekret_id: int, faktura_id: int, rola: RolaPomocnicza
) -> None:
    """Wiąże dekret pomocniczy (wpłatę zaliczki albo rozliczenie zaliczek) z fakturą.

    Wołane w tej samej transakcji, która zapisała dekret: bez tego wiązania korekta
    nie znajdzie dekretu, bo dekret pomocniczy nie niesie `dokument_id`."""
    conn.execute(
        "INSERT INTO dekret_pomocniczy_faktury (dekret_id, faktura_id, rola) VALUES (?, ?, ?)",
        (dekret_id, faktura_id, rola),
    )


def pomocniczy_czynny(
    conn: sqlite3.Connection, *, faktura_id: int, rola: RolaPomocnicza
) -> int | None:
    """Czynny dekret pomocniczy tej roli dla faktury — albo `None`.

    „Czynny” jak w `dekret_dokumentu`: nie jest stornem i nie został stornowany."""
    wiersz = conn.execute(
        """
        SELECT p.dekret_id
          FROM dekret_pomocniczy_faktury AS p
          JOIN dekret AS d ON d.id = p.dekret_id
         WHERE p.faktura_id = ?
           AND p.rola = ?
           AND d.storno_do_dekretu_id IS NULL
           AND d.status IN ('roboczy', 'zatwierdzony')
         ORDER BY p.dekret_id DESC
         LIMIT 1
        """,
        (faktura_id, rola),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def stornuj_pomocniczy(
    conn: sqlite3.Connection,
    *,
    dekret_id: int,
    data_zaksiegowania: date,
    opis: str,
) -> int:
    """Storno czerwone dekretu pomocniczego faktury; zwraca id dekretu storna.

    Dekret pomocniczy nie otwiera rozrachunku: wpłata zaliczki go nie ma, a rozliczenie
    ROZ zdejmuje rozrachunek faktury swoim zapisem. Idzie tą samą drogą co pozostałe storna
    (`stornuj_dekret`): rozliczenie ROZ jest zdejmowane, dopóki faktura stoi w księgach,
    a po stornie jej dekretu zostaje, bo rozrachunek jest już domknięty."""
    return stornuj_dekret(
        conn, dekret_id=dekret_id, data_zaksiegowania=data_zaksiegowania, opis=opis
    )


def _zapis_konta(
    conn: sqlite3.Connection, dekret_id: int, konto_numer: str
) -> int | None:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ? ORDER BY lp LIMIT 1",
        (dekret_id, konto_numer),
    ).fetchone()
    return None if wiersz is None else int(wiersz["id"])


def zadekretuj(
    conn: sqlite3.Connection,
    *,
    wzor: SchematDekretu,
    kwoty: KwotyDokumentu,
    data_operacji: date,
    data_zaksiegowania: date,
    opis: str,
    nip: str | None = None,
    nazwa_kontrahenta: str | None = None,
    dokument_id: int | None = None,
    termin: date | None = None,
    konta: Mapping[str, str] | None = None,
    konto_rozrachunku: str | None = None,
) -> WynikDekretacji:
    """Buduje dekret ze schematu, zatwierdza go i — gdy schemat tak mówi
    — otwiera rozrachunek na zapisie rozrachunkowym.

    `konto_rozrachunku` podaje konto analityczne ISTNIEJĄCEGO rozrachunku, na którym ma wylądować
    zapis wiersza z analityką (wpłata, zapłata domykająca ten rozrachunek). Bez niego konto liczy się z NIP-u,
    a dla kontrahenta z literą w NIP-ie ze starych zapisów to inne konto niż to, na którym stoi dług.

    Wszystko w JEDNEJ transakcji. Dekret bez rozrachunku byłby kwotą na
    koncie rozrachunkowym, do której żaden rozrachunek się nie przyznaje
    (`rozrachunki.zgodnosc_z_ksiega` pokazałaby różnicę), a rozrachunek
    bez dekretu jest niemożliwy — wyzwalacz `trg_rozrachunek_tylko_z_
    ksiag` odmawia rozrachunku na zapisie spoza ksiąg.

    `dokument_id` jest mostem do dowodu źródłowego. Podany dwa razy dla
    tego samego dokumentu kończy się odmową — patrz
    `ksiegi.dokument_juz_zadekretowany`.
    """
    wiersz_rozrachunku = wzor.wiersz_rozrachunku
    if wiersz_rozrachunku is not None and wiersz_rozrachunku.rozrachunek == "otwiera":
        if termin is None:
            raise KsiegiError(
                f"Schemat „{wzor.nazwa}” otwiera rozrachunek, a terminu "
                "płatności nie podano. Termin nie jest faktem księgowym — "
                "dziennik zna datę operacji i datę zaksięgowania, dnia umówionej "
                "zapłaty nie zna ani on, ani plan kont. Bez terminu nie ma "
                "wiekowania, bo „po terminie” nie ma miary.", kod="ksiegi.termin_niewskazany"
            )

    if konto_rozrachunku is not None and plan_kont.konto(conn, konto_rozrachunku) is None:
        raise KsiegiError(
            f"Rozrachunek stoi na koncie „{konto_rozrachunku}”, którego nie ma w planie kont.",
            kod="ksiegi.konto_nieznane",
        )

    with transakcja(conn):
        if dokument_id is not None:
            istniejacy = dekret_dokumentu(conn, dokument_id)
            if istniejacy is not None:
                raise KsiegiError(
                    f"Dokument {dokument_id} jest już zadekretowany dekretem "
                    f"{istniejacy['id']} (nr {istniejacy['numer']}). Drugi dekret "
                    "zaksięgowałby tę samą operację po raz drugi. Poprawkę "
                    "wprowadza się stornem; po stornie ten sam dokument wolno "
                    "zadekretować ponownie.", kod="ksiegi.dokument_juz_zadekretowany"
                )

        # Konto analityczne kontrahenta musi ISTNIEĆ, zanim powstanie na
        # nim zapis — `dziennik.utworz_dekret_roboczy` odmawia księgowania
        # na koncie spoza planu i robi to słusznie. Zakładanie idzie przez
        # `rozrachunki`, żeby analityka miała jedno źródło numeru.
        for wiersz in wzor.wiersze:
            if not (wiersz.analityka_nip and wiersz.konto is not None):
                continue
            if konto_rozrachunku is not None:
                # Konto rozrachunku już istnieje, a jego pochodzenie (stary albo nowy klucz) to nie jest sprawa tego zapisu.
                continue
            if not (nip or "").strip():
                # Odmowa należy do `_numer_konta` (niżej, w
                # `zbuduj_pozycje`) — mówi ona, KTÓREJ roli brakuje NIP-u.
                continue
            # Syntetyczne konto zakładanej analityki to to samo, które wybiera `_numer_konta` (z podstawieniem `konta`).
            rozrachunki.zapewnij_konto_rozrachunkowe(
                conn,
                nip=str(nip),
                obowiazuje_od=data_operacji,
                konto_syntetyczne=(konta or {}).get(wiersz.rola, wiersz.konto),
                nazwa=nazwa_kontrahenta,
            )

        pozycje = zbuduj_pozycje(
            wzor, kwoty, konta=konta, nip=nip, konto_rozrachunku=konto_rozrachunku
        )
        dekret_id = dziennik.zaksieguj(
            conn,
            data_operacji=data_operacji,
            data_zaksiegowania=data_zaksiegowania,
            opis=opis,
            pozycje=pozycje,
            dokument_id=dokument_id,
        )

        konto_rozrachunkowe: str | None = None
        zapis_rozrachunkowy_id: int | None = None
        rozrachunek_id: int | None = None
        if wiersz_rozrachunku is not None:
            konto_rozrachunkowe = _numer_konta(
                wiersz_rozrachunku, konta or {}, nip, konto_rozrachunku
            )
            zapis_rozrachunkowy_id = _zapis_konta(conn, dekret_id, konto_rozrachunkowe)
            if (
                wiersz_rozrachunku.rozrachunek == "otwiera"
                and zapis_rozrachunkowy_id is not None
                and termin is not None
            ):
                rozrachunek_id = rozrachunki.otworz_rozrachunek(
                    conn, zapis_id=zapis_rozrachunkowy_id, termin=termin
                )

    return WynikDekretacji(
        dekret_id=dekret_id,
        pozycje=tuple(pozycje),
        zapis_rozrachunkowy_id=zapis_rozrachunkowy_id,
        rozrachunek_id=rozrachunek_id,
        konto_rozrachunkowe=konto_rozrachunkowe,
    )


def stornuj_dokument(
    conn: sqlite3.Connection,
    *,
    dokument_id: int,
    data_zaksiegowania: date,
    opis: str,
) -> int:
    """Storno czerwone dekretu tego dokumentu razem z jego skutkami w
    rozrachunkach.

    Zwraca identyfikator dekretu storna. Skutki w rozrachunkach: `stornuj_dekret`.
    """
    with transakcja(conn):
        pierwotny = dekret_dokumentu(conn, dokument_id)
        if pierwotny is None:
            raise KsiegiError(
                f"Dokument {dokument_id} nie ma czynnego dekretu — nie ma czego "
                "stornować. Dokument, którego dekret już stornowano, wolno "
                "zadekretować od nowa.", kod="ksiegi.dokument_bez_dekretu"
            )
        return stornuj_dekret(
            conn,
            dekret_id=int(pierwotny["id"]),
            data_zaksiegowania=data_zaksiegowania,
            opis=opis,
        )


def stornuj_dekret(
    conn: sqlite3.Connection,
    *,
    dekret_id: int,
    data_zaksiegowania: date,
    opis: str,
) -> int:
    """Storno czerwone dekretu razem z tym, co na nim wisi. Zwraca id dekretu storna.

    Wszystko w jednej transakcji. Jedna droga dla polecenia `ksiegi dekret storno`
    (CLI, okno, strona przez `uslugi.ksiegi.stornuj_dekret`), dla `stornuj_dokument`
    i dla `stornuj_pomocniczy`, więc klienty nie rozjeżdżają się w tym, co zostaje
    w rozrachunkach. Obejmuje też dekrety bez `dokument_id`: wpłatę z wyciągu i
    listę płac.

    * rozliczenia, których zapisem jest zapis tego dekretu (wpłata), zdejmuje
      się — wpłata przestaje istnieć, więc faktura wraca do otwartych;
    * różnicę kursową zapłaty w walucie (dekret z `dekret_roznicy_zaplaty`) stornuje razem z zapłatą w tej
      samej transakcji, bo bez niej ponowne domknięcie wyciągu księgowałoby ją drugi raz;
    * rozrachunki, które ten dekret OTWORZYŁ, domyka zapis storna — bez tego
      zostają otwarte na kwotę, której na koncie już nie ma, a
      `rozrachunki.zgodnosc_z_ksiega` pokazuje różnicę.

    Gdy rozrachunek otwarty tym dekretem zdjął już w części albo w całości
    zapis spoza niego (wpłata albo zapłata), storno odmawia PRZED zapisem:
    program nie przenosi wpłat i nie zgaduje alokacji, a domknięcie reszty
    ukryłoby nadpłatę. Rozliczenie zaliczek faktury ROZ (dekret pomocniczy)
    jest częścią faktury, a nie wpłatą.

    Zwraca identyfikator dekretu storna.
    """
    with transakcja(conn):
        # Dekret wyceny zobowiązania ma swój odwracający dekret w następnym okresie i wiersz
        # wyceny. Storno samego jednego zostawiłoby wycenę bez pary, więc cofa się go wyłącznie
        # poleceniem wyceny, które kasuje wiersz i oba dekrety razem.
        if conn.execute(
            "SELECT 1 FROM wycena_zobowiazania WHERE dekret_wyceny_id = ? OR dekret_odwrocenia_id = ?",
            (dekret_id, dekret_id),
        ).fetchone() is not None:
            raise KsiegiError(
                f"Dekret {dekret_id} jest dekretem wyceny zobowiązania w walucie. Storno samego dekretu "
                "zostawiłoby wycenę bez pary, więc wycenę cofa się całą poleceniem wyceny cofnij.",
                kod="ksiegi.dekret_wyceny_zobowiazania",
            )
        otwarte = _rozrachunki_dekretu(conn, dekret_id)
        for rozrachunek_id, _konto in otwarte:
            if _rozliczony_wplata(conn, rozrachunek_id=rozrachunek_id, dekret_id=dekret_id):
                raise KsiegiError(
                    f"Rozrachunek {rozrachunek_id} z dekretu {dekret_id} jest już rozliczony wpłatą albo "
                    "zapłatą. Storno ukryłoby nadpłatę. Najpierw stornuj dekret wpłaty albo zapłaty "
                    "(to zdejmuje rozliczenie), potem ten dekret.",
                    kod="ksiegi.rozrachunek_rozliczony",
                )
        for rozliczenie_id in _rozliczenia_zapisow_dekretu(conn, dekret_id):
            rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=rozliczenie_id)
        storno_id = dziennik.stornuj_czerwonym(
            conn,
            dekret_id=dekret_id,
            data_zaksiegowania=data_zaksiegowania,
            opis=opis,
        )
        # Różnica kursowa zapłaty idzie razem z nią. Jej storno przechodzi dopiero po stornie zapłaty, bo
        # `dziennik.stornuj_czerwonym` odmawia storna różnicy, której zapłata stoi jeszcze w księgach.
        roznica = conn.execute(
            "SELECT dekret_roznicy_id FROM dekret_roznicy_zaplaty WHERE dekret_zaplaty_id = ?", (dekret_id,)
        ).fetchone()
        if roznica is not None:
            dziennik.stornuj_czerwonym(
                conn,
                dekret_id=int(roznica[0]),
                data_zaksiegowania=data_zaksiegowania,
                opis=opis,
            )

        for rozrachunek_id, konto_numer in otwarte:
            zapis_storna = _zapis_konta(conn, storno_id, konto_numer)
            if zapis_storna is None:
                continue
            rozrachunki.rozlicz(
                conn, rozrachunek_id=rozrachunek_id, zapis_id=zapis_storna, kwota=None
            )
    return storno_id


def _rozliczony_wplata(conn: sqlite3.Connection, *, rozrachunek_id: int, dekret_id: int) -> bool:
    """Czy rozrachunek zdjął zapis spoza tego dekretu, który nie jest rozliczeniem zaliczek ROZ."""
    return (
        conn.execute(
            """
            SELECT 1 FROM rozliczenie_rozrachunku AS rr
              JOIN zapis AS z ON z.id = rr.zapis_id
             WHERE rr.rozrachunek_id = ?
               AND z.dekret_id <> ?
               AND z.dekret_id NOT IN (
                   SELECT dekret_id FROM dekret_pomocniczy_faktury
                    WHERE rola = 'rozliczenie_zaliczek'
               )
             LIMIT 1
            """,
            (rozrachunek_id, dekret_id),
        ).fetchone()
        is not None
    )


def _rozliczenia_zapisow_dekretu(conn: sqlite3.Connection, dekret_id: int) -> list[int]:
    """Identyfikatory rozliczeń, których zapisem jest zapis tego dekretu.

    Wpłata zdejmuje rozrachunek swoim zapisem; po stornie wpłaty to powiązanie
    nie ma już podstawy i zostaje usunięte w tej samej transakcji. Jeden wyjątek:
    rozliczenie zaliczek faktury ROZ zostaje, gdy dekret tej faktury jest już
    stornowany (korekta stornuje go przed pomocniczym). Storno domknęło wtedy
    tylko resztę rozrachunku, więc zdjęcie rozliczenia otworzyłoby kwotę, której
    na koncie nie ma."""
    conn.row_factory = sqlite3.Row
    return [
        int(w["id"])
        for w in conn.execute(
            """
            SELECT rr.id
              FROM rozliczenie_rozrachunku AS rr
              JOIN zapis AS z ON z.id = rr.zapis_id
              JOIN rozrachunek AS r ON r.id = rr.rozrachunek_id
              JOIN zapis AS zr ON zr.id = r.zapis_id
              JOIN dekret AS dr ON dr.id = zr.dekret_id
             WHERE z.dekret_id = ?
               AND NOT (
                   dr.status = 'stornowany'
                   AND z.dekret_id IN (
                       SELECT dekret_id FROM dekret_pomocniczy_faktury
                        WHERE rola = 'rozliczenie_zaliczek'
                   )
               )
             ORDER BY rr.id
            """,
            (dekret_id,),
        ).fetchall()
    ]


def _rozrachunki_dekretu(
    conn: sqlite3.Connection, dekret_id: int
) -> list[tuple[int, str]]:
    """Rozrachunki otwarte zapisami tego dekretu, jako pary
    (identyfikator, numer konta) — konto potrzebne, żeby odnaleźć w
    stornie zapis stojący po tej samej stronie tego samego konta."""
    conn.row_factory = sqlite3.Row
    return [
        (int(w["id"]), str(w["konto_numer"]))
        for w in conn.execute(
            """
            SELECT r.id, z.konto_numer
              FROM rozrachunek AS r
              JOIN zapis AS z ON z.id = r.zapis_id
             WHERE z.dekret_id = ?
             ORDER BY r.id
            """,
            (dekret_id,),
        ).fetchall()
    ]
