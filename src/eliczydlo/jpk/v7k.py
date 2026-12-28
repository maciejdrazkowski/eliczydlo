"""Generator XML JPK_V7K(3) — kwartalna deklaracja VAT z miesięczną ewidencją.

Podatnik rozliczający się kwartalnie (mały podatnik, art. 99 ust. 2 i 3
ustawy o VAT — wybór metody leży w profilu podatkowym,
`podatki.profil` `czestotliwosc_jpk="kwartalna"`) przesyła JPK_V7K za
KAŻDY miesiąc kwartału: plik niesie ewidencję za ten jeden miesiąc
(sumy kontrolne `SprzedazCtrl`/`ZakupCtrl` liczą się z niego), a
deklarację za CAŁY kwartał dopiero w pliku za ostatni miesiąc kwartału.
W schemie (`eliczydlo/core/schematy_xsd/JPK_V7K(3)_schemat.xsd`, wzór CRD
2025/12/19/14089, obowiązujący od 1.02.2026) odpowiada temu `Deklaracja`
z `minOccurs="0"` oraz element `Kwartal` w nagłówku deklaracji — pliki za
miesiące 1 i 2 kwartału elementu `Deklaracja` w ogóle nie zawierają.

Elementy dokumentu piszą funkcje WSPÓLNE z `jpk.v7m` (nagłówek JPK,
`Podmiot1`, `Ewidencja`, tabela pozycji P_xx) — oba warianty rodziny
JPK_VAT różnią się kodem systemowym nagłówka (JPK_V7K (3) wobec JPK_V7M
(3)), kodem formularza deklaracji (VAT-7K (17) wobec VAT-7 (23)),
elementem `Kwartal` i tym, że Deklaracja bywa nieobecna. Własny jest tu
tylko skład dokumentu i nagłówek deklaracji.

Determinizm i transakcja jak w `jpk.v7m.generuj`: `data_wytworzenia` jest
PARAMETREM (dwa wywołania z tymi samymi danymi dają bajt w bajt ten sam
XML), a odczyt rejestrów, budowa XML, walidacja XSD i zapis wiersza
`jpk_v7k_deklaracja` biegną w JEDNEJ transakcji — plik na dysk idzie
przez `core.plik_wyniku.zapisz_wpis_z_plikiem`, czyli dopiero po commicie."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import PodatkiError, VatJpkError
from eliczydlo.core import zegar
from eliczydlo.core.config import RODZAJ_KSIEGI, Konfiguracja
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury.model import przelicz_na_pln
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import do_bajtow
from eliczydlo.jpk import v7m
from eliczydlo.jpk.dane import DaneKwartaluV7K
from eliczydlo.podatki import korekta as podatki_korekta
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import status_vat as kartoteka_vat
from eliczydlo.rejestr_vat import import_uslug
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.zlozenia.model import WARUNEK_JPK_V7K

#: Przestrzeń nazw wzoru JPK_V7K(3) — różni się od V7M ostatnim składnikiem
#: (14089 wobec 14090); pary wzorów kwartalnego i miesięcznego publikowane są
#: razem, w tym samym dniu (wyróżnik wzoru, podstawa art. 99 ust. 13a
#: ustawy o VAT).
_NS_MAIN = "http://crd.gov.pl/wzor/2025/12/19/14089/"
_NS_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"

_KOD_SYSTEMOWY = "JPK_V7K (3)"

#: Zdanie o wyłączeniach z metody kwartalnej: co program sprawdza, a czego NIE. Nie sprawdza naruszenia obowiązku
#: z art. 19a ustawy Prawo przedsiębiorców (art. 99 ust. 3a pkt 4 i ust. 3e), o którym nie ma danych.
#: Sprawdzane przed generacją: import z art. 33a (`_wymagaj_miesiecznego_nie_kwartalnego`), sprzedaż roku do drugiego
#: miesiąca kwartału (`_wymagaj_sprzedazy_roku_w_limicie`) i próg towarów z załącznika nr 15
#: (`uslugi.jpk._wymagaj_progu_towarow_zal15`). Zdanie pokazuje ekran VAT i
#: JPK (okno i strona) przy podatniku kwartalnym. Tekst ustawy: t.j. Dz.U.
#: 2026 poz. 1263, art. 99 ust. 3a-3e, 4b, 5.
WYKLUCZENIA_KWARTALNE = (
    "Przed generacją program sprawdza import na zasadach art. 33a ust. 1 (art. 99 ust. 3a pkt 3, 3d i 4a), "
    "sprzedaż roku powyżej limitu do drugiego miesiąca kwartału (art. 99 ust. 5) oraz próg 50 000 zł z dostaw "
    "towarów z załącznika nr 15 (art. 99 ust. 3a pkt 2 i ust. 3c ustawy o VAT): liczy go z pozycji oznaczonych "
    "jako towary i odmawia też, gdy pozycje bez oznaczenia towar/usługa mogłyby go przekroczyć. Liczy wyłącznie "
    "pozycje faktur wystawionych w programie: sprzedaży z raportów kasy (RO) program nie zna jako dostaw z załącznika "
    "nr 15, więc do progu nie wchodzi i trzeba ją sprawdzić samemu. NIE sprawdza "
    "naruszenia obowiązku umożliwiania zapłaty instrumentem płatniczym (art. 99 ust. 3a pkt 4 i ust. 3e), o którym "
    "program nie ma danych. Dostaw z poz. 92 załącznika nr 15 (paliwa na stacjach i gaz sieciowy, art. 99 ust. 3b) program "
    "nie wyłącza z progu: nie oznaczaj ich załącznikiem nr 15, bo wejdą do sumy. Sprawdź to sam zanim złożysz "
    "deklaracje kwartalne."
)

#: Próg z art. 99 ust. 3a pkt 2 ustawy o VAT: dostawy towarów z załącznika nr 15 bez kwoty podatku
#: w żadnym miesiącu kwartału i 4 poprzedzających kwartałów nie mogą przekroczyć tej kwoty.
PROG_TOWARY_ZAL15_NETTO = Decimal("50000.00")


@dataclass(frozen=True)
class NaruszenieProguZal15:
    miesiac: str
    towary: Decimal
    nieznane: Decimal
    #: `True`: towary oznaczone jawnie przekraczają próg. `False`: przekracza go dopiero
    #: suma z pozycji bez rozstrzygniętego rodzaju, a program ich nie zgaduje.
    pewne: bool
    #: Pierwszy miesiąc kwartału, od którego rozliczenia są miesięczne, jako `RRRR-MM` (art. 99 ust. 3c).
    od_miesiaca: str


def pierwszy_miesiac_rozliczen_miesiecznych(miesiac: str) -> str:
    """Art. 99 ust. 3c: przekroczenie w 1. albo 2. miesiącu kwartału zaczyna rozliczenia miesięczne od tego
    kwartału, w 3. miesiącu od następnego. Zwraca pierwszy miesiąc tego kwartału jako `RRRR-MM`."""
    indeks = int(miesiac[:4]) * 12 + int(miesiac[5:7]) - 1
    if indeks % 3 == 2:
        indeks += 1
    poczatek = indeks - indeks % 3
    return f"{poczatek // 12:04d}-{poczatek % 12 + 1:02d}"


def opis_kwartalu(miesiac: str) -> str:
    """Kwartał, w którym leży `miesiac` (`RRRR-MM`), jak w komunikacie: „2. kwartału 2026 r.”."""
    return f"{(int(miesiac[5:7]) - 1) // 3 + 1}. kwartału {miesiac[:4]} r."


def przekroczenie_progu_zal15(
    sumy: Mapping[str, tuple[Decimal, Decimal]],
) -> NaruszenieProguZal15 | None:
    """Pierwszy miesiąc w `sumy`, którego przekroczenie zamyka kwartalną metodę, albo `None`.
    `sumy`: miesiąc: (towary jawnie, pozycje bez rodzaju), obie kwoty netto, liczy je wołający. Wołający podaje okno
    kwartału od 4 poprzedzających kwartałów do 2. miesiąca kwartału, którego dotyczy plik. 3. miesiąc tego kwartału
    w oknie nie leży: przekroczenie w nim nie blokuje jego deklaracji kwartalnej, tylko następny kwartał (art. 99 ust. 3c
    pkt 2 ustawy o VAT). 3. miesiąc kwartału poprzedzającego wchodzi do okna, bo przekroczenie w nim zamyka kwartał wołającego."""
    for miesiac in sorted(sumy):
        towary, nieznane = sumy[miesiac]
        od = pierwszy_miesiac_rozliczen_miesiecznych(miesiac)
        if towary > PROG_TOWARY_ZAL15_NETTO:
            return NaruszenieProguZal15(miesiac, towary, nieznane, pewne=True, od_miesiaca=od)
        if nieznane > 0 and towary + nieznane > PROG_TOWARY_ZAL15_NETTO:
            return NaruszenieProguZal15(miesiac, towary, nieznane, pewne=False, od_miesiaca=od)
    return None


#: Statusy faktur wchodzących do obrotu, jak w rejestrze sprzedaży (`oss.sprzedaz.STATUSY_WYSTAWIONE`).
STATUSY_SPRZEDAZY_WYSTAWIONE = ("wyslana", "przyjeta", "offline")


def _netto_pln_do_progu(numer: str, netto: str, waluta: str, kurs: str | None) -> Decimal:
    """Netto pozycji w złotych do progu z art. 99 ust. 3a pkt 2 ustawy o VAT. Próg jest w złotych, a netto faktury w
    walucie obcej, więc przelicza się je po kursie VAT faktury (art. 31a ustawy o VAT), tym samym co rejestr sprzedaży.
    Waluta obca bez kursu to odmowa: program nie zgaduje kursu."""
    if waluta == "PLN":
        return Decimal(netto)
    if kurs is None:
        raise VatJpkError(
            f"Faktura {numer} w walucie {waluta} nie ma kursu VAT, więc nie da się policzyć progu z załącznika nr 15 "
            "(art. 99 ust. 3a pkt 2 ustawy o VAT). Program nie zgaduje kursu.",
            kod="jpk.v7k_zal15_brak_kursu",
        )
    return przelicz_na_pln(Decimal(netto), Decimal(kurs.replace(",", ".")))


def okno_progu_zal15(okres: str) -> tuple[str, str]:
    """Okno progu z art. 99 ust. 3a pkt 2 dla kwartału `okres`, `RRRR-MM` od-do: 4 poprzedzające kwartały i 2 miesiące
    kwartału, czyli 14 miesięcy. Przekroczenie w 3. miesiącu kwartału nie wchodzi do okna, bo nie blokuje własnego
    kwartału (art. 99 ust. 3c pkt 2)."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    pierwszy_miesiac_kwartalu = ((miesiac - 1) // 3) * 3 + 1
    indeks_poczatku = rok * 12 + (pierwszy_miesiac_kwartalu - 1) - 12
    poczatek = f"{indeks_poczatku // 12:04d}-{indeks_poczatku % 12 + 1:02d}"
    koniec = f"{rok:04d}-{pierwszy_miesiac_kwartalu + 1:02d}"
    return poczatek, koniec


def naruszenie_progu_zal15(conn: sqlite3.Connection, okres: str) -> NaruszenieProguZal15 | None:
    """Pierwsze przekroczenie progu z załącznika nr 15 w oknie kwartału `okres` albo `None`. Liczy je z pozycji faktur
    sprzedaży z programu: rejestr kasowy (`rejestr_vat_raport_kasy`) nie niesie oznaczenia załącznika nr 15, więc do
    progu nie wchodzi. Miesiąc dostawy to data sprzedaży, a bez niej data wystawienia, jak w rejestrze VAT. Korekta
    "przed i po" wchodzi ze znakiem minus. Pozycje bez oznaczenia rodzaju liczą się jak możliwe towary: program ich nie
    zgaduje."""
    poczatek, koniec = okno_progu_zal15(okres)
    znaki = ",".join("?" * len(STATUSY_SPRZEDAZY_WYSTAWIONE))
    wiersze = conn.execute(
        "SELECT substr(COALESCE(f.data_sprzedazy, f.data_wystawienia), 1, 7), "
        "p.towar_zal15, p.wartosc_netto, p.stan_przed, f.numer, f.waluta, f.kurs_nbp "
        "FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        f"WHERE p.zalacznik_15 = 1 AND f.status IN ({znaki}) "
        "AND substr(COALESCE(f.data_sprzedazy, f.data_wystawienia), 1, 7) BETWEEN ? AND ?",
        (*STATUSY_SPRZEDAZY_WYSTAWIONE, poczatek, koniec),
    ).fetchall()
    sumy: dict[str, tuple[Decimal, Decimal]] = {}
    for miesiac_dostawy, towar, netto, stan_przed, numer, waluta, kurs in wiersze:
        if towar == 0:
            continue  # usługa z załącznika nr 15: próg dotyczy wyłącznie towarów
        netto_pln = _netto_pln_do_progu(numer, netto, waluta, kurs)
        kwota = -netto_pln if stan_przed else netto_pln
        towary, nieznane = sumy.get(miesiac_dostawy, (Decimal("0"), Decimal("0")))
        if towar == 1:
            towary += kwota
        else:
            nieznane += kwota
        sumy[miesiac_dostawy] = (towary, nieznane)
    naruszenie = przekroczenie_progu_zal15(sumy)
    if naruszenie is None:
        return None
    # Rozliczenia miesięczne zaczynają się później z dwóch dat: kwartał przekroczenia albo początek bieżącej serii
    # kwartalnej. Profil, który zaczął kwartalne po miesięcznym, nie cofa się do wcześniejszego przekroczenia.
    poczatek_serii = podatki_profil.poczatek_serii_kwartalnej_okresu(conn, okres)
    if poczatek_serii is None or poczatek_serii <= naruszenie.od_miesiaca:
        return naruszenie
    return replace(naruszenie, od_miesiaca=poczatek_serii)


def naruszenie_progu_dla_okresu(conn: sqlite3.Connection, okres: str) -> NaruszenieProguZal15 | None:
    """Przekroczenie, które zamyka kwartalną metodę za `okres`. Miesiąc `okres` przypada od miesiąca `od_miesiaca`, więc
    rozlicza się go miesięcznie (art. 99 ust. 3c ustawy o VAT). Miesiące kwartału przed `od_miesiaca` zostają kwartalne."""
    naruszenie = naruszenie_progu_zal15(conn, okres)
    if naruszenie is None or okres < naruszenie.od_miesiaca:
        return None
    return naruszenie


def opis_naruszenia_zal15(naruszenie: NaruszenieProguZal15, okres: str) -> str:
    """Zdanie dla wiersza VAT: co przekroczono, od kiedy rozliczenie jest miesięczne i jaki jest termin, albo że kwota
    jest nieznana, gdy przekroczenie zależy od pozycji bez rozstrzygniętego rodzaju."""
    if naruszenie.pewne:
        return (
            f"Próg 50 000 zł z załącznika nr 15 przekroczony w miesiącu {naruszenie.miesiac} "
            f"({naruszenie.towary} zł netto). Od {opis_kwartalu(naruszenie.od_miesiaca)} rozliczenie jest miesięczne, "
            f"więc VAT za {okres} płacisz miesięcznie: termin 25. dnia miesiąca po miesiącu rozliczenia, "
            "a za pierwszy miesiąc kwartału, gdy przekroczenie było w drugim jego miesiącu, 25. dnia miesiąca po "
            "drugim miesiącu kwartału (art. 99 ust. 3c pkt 1 ustawy o VAT)."
        )
    return (
        f"W miesiącu {naruszenie.miesiac} pozycje z załącznika nr 15 bez oznaczenia towar/usługa razem z towarami dają "
        f"{naruszenie.towary + naruszenie.nieznane} zł netto, a próg to 50 000 zł. Program nie zgaduje rodzaju pozycji, "
        f"więc kwota VAT za {okres} jest nieznana: oznacz rodzaj każdej pozycji (art. 99 ust. 3c ustawy o VAT)."
    )


def ostrzezenie_kwartalne(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, od_dzialalnosci: date
) -> str:
    """Zdanie ostrzegawcze o art. 99 ust. 3a pkt 1 albo napis pusty.

    Przepisów o kwartalnych okresach nie stosuje się do podatników
    zarejestrowanych jako czynni VAT „przez okres 12 miesięcy począwszy od
    miesiąca, w którym dokonana została rejestracja” (ustawa o VAT, t.j.
    Dz.U. 2026 poz. 1263). Program zna rejestrację TYLKO z wpisu czynnego
    obejmującego początek kwartału (`obowiazuje_od`): u JDG to profil podatkowy,
    u spółki kartoteka statusu VAT. To deklaracja podatnika, nie dowód rejestracji,
    więc stan „mniej niż 12 miesięcy” jest OSTRZEŻENIEM do sprawdzenia w urzędzie
    (u JDG także w CEIDG), a nie odmową: odmowę programu stać tylko na to, co wie na pewno.

    `od_dzialalnosci` ogranicza dzień, od którego szukamy profilu: początek
    kwartału, a gdy działalność zaczęła się później, dzień jej rozpoczęcia.
    Rejestrację VAT mówi profil (deklaracja podatnika, nie dowód), więc
    ostrzeżenie opiera się na nim."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    pierwszy_miesiac_kwartalu = ((miesiac - 1) // 3) * 3 + 1
    pierwszy = date(rok, pierwszy_miesiac_kwartalu, 1)
    dzien = max(pierwszy, od_dzialalnosci)
    # Surowy odczyt, bo `cfg.rodzaj_ksiegi` odmawia przy configu bez formy prawnej, a to tylko wybór słów ostrzeżenia.
    spolka = RODZAJ_KSIEGI.get(cfg.dane_surowe.get("firma", {}).get("forma_prawna", "")) == "ksiegi_handlowe"
    miejsce_rejestracji = "w urzędzie skarbowym" if spolka else "w CEIDG albo w urzędzie skarbowym"
    kartoteka = kartoteka_vat.na_dzien(conn, dzien)
    if kartoteka is None and spolka:
        return (
            f"UWAGA: kartoteka statusu VAT spółki nie obejmuje dnia {dzien.isoformat()}, "
            "więc program nie może sprawdzić, czy 12 miesięcy od rejestracji jako "
            "czynny podatnik VAT minęło (art. 99 ust. 3a pkt 1 ustawy o VAT, t.j. "
            "Dz.U. 2026 poz. 1263). Sprawdź datę rejestracji VAT w urzędzie skarbowym, a jeżeli kartoteka "
            "jest niepełna albo ma błędną datę, popraw ją na ekranie „VAT i JPK”."
        )
    if kartoteka is None:
        return (
            f"UWAGA: żadna kartoteka VAT nie obejmuje dnia {dzien.isoformat()}, "
            "więc program nie może sprawdzić, czy 12 miesięcy od rejestracji jako "
            "czynny podatnik VAT minęło (art. 99 ust. 3a pkt 1 ustawy o VAT, t.j. "
            "Dz.U. 2026 poz. 1263). Uzupełnij profil albo sprawdź datę rejestracji "
            "w CEIDG lub w urzędzie skarbowym."
        )
    if kartoteka.status_vat != "czynny":
        return (
            f"UWAGA: kartoteka VAT obejmująca dzień {dzien.isoformat()} nie ma statusu "
            f"czynnego podatnika VAT (status: {kartoteka.status_vat}). Program nie wie, od "
            "kiedy podatnik jest czynny, więc nie może sprawdzić, czy 12 miesięcy od "
            "rejestracji (art. 99 ust. 3a pkt 1 ustawy o VAT, t.j. Dz.U. 2026 poz. 1263) "
            f"minęło. Sprawdź datę rejestracji {miejsce_rejestracji}."
        )
    # Rejestracja liczy się od MIESIĄCA rejestracji: 12 miesięcy to miesiące
    # R..R+11, więc wyłączenie nie dotyka kwartału, który zaczyna się co najmniej
    # 12 miesięcy po miesiącu początku wiersza profilu. Porównanie dzienne byłoby
    # błędne: rejestracja 15.10.2025 nie jest "przed" 1.10.2025 z punktu widzenia miesiąca.
    przed_12 = date(rok - 1, pierwszy_miesiac_kwartalu, 1)
    if kartoteka.obowiazuje_od.replace(day=1) <= przed_12:
        return ""
    return (
        f"UWAGA: wiersz kartoteki czynnego podatnika obejmujący dzień {dzien.isoformat()} zaczyna się "
        f"{kartoteka.obowiazuje_od.isoformat()}, czyli mniej niż 12 miesięcy przed pierwszym "
        f"dniem kwartału ({pierwszy.isoformat()}). "
        + (
            "Wpis kartoteki to deklaracja, a nowy wpis powstaje też przy zmianie metody JPK albo metody kasowej, "
            "więc to może nie być rejestracja VAT. Wyłączenie z art. 99 ust. 3a pkt 1 ustawy o VAT (t.j. "
            "Dz.U. 2026 poz. 1263) sprawdź w urzędzie skarbowym, zanim złożysz deklaracje kwartalne."
            if spolka
            else "Profil to deklaracja podatnika, a nowy wiersz profilu powstaje też przy zmianie profilu "
            "(np. urzędu), więc to może nie być rejestracja VAT. Wyłączenie z art. 99 ust. 3a pkt 1 ustawy "
            "o VAT (t.j. Dz.U. 2026 poz. 1263) sprawdź w CEIDG albo w urzędzie skarbowym, zanim złożysz "
            "deklaracje kwartalne."
        )
    )


def _deklaracja(
    root: etree._Element, dane: DaneKwartaluV7K, uzasadnienie: str | None = None
) -> None:
    """Deklaracja kwartalna — TYLKO w pliku za ostatni miesiąc kwartału
    (`dane.z_deklaracja`); pliki za miesiące 1 i 2 kwartału elementu nie
    dostają (`Deklaracja` ma w schemie `minOccurs="0"`) i od tego zależy
    wszystko, co wyróżnia JPK_V7K.

    Kod systemowy VAT-7K (17) i wariant 17 pochodzą wprost ze schemy
    (`TNaglowekDeklaracji`: atrybut `fixed` i enumeracja `WariantFormularzaDekl`),
    tak samo jak VAT-7 (23) przy V7M. `Kwartal` ma typ `etd:TKwartal` (1-4)."""
    if not dane.z_deklaracja:
        return
    deklaracja = etree.SubElement(root, "Deklaracja")
    naglowek = etree.SubElement(deklaracja, "Naglowek")
    kod = etree.SubElement(naglowek, "KodFormularzaDekl")
    kod.text = "VAT-7K"
    kod.set("kodSystemowy", "VAT-7K (17)")
    kod.set("kodPodatku", "VAT")
    kod.set("rodzajZobowiazania", "Z")
    kod.set("wersjaSchemy", "1-0E")
    v7m.element(naglowek, "WariantFormularzaDekl", "17")
    v7m.element(naglowek, "Kwartal", str(dane.kwartal))

    v7m.pozycje_szczegolowe(deklaracja, dane.kwartal_dane, uzasadnienie=uzasadnienie)
    v7m.pouczenia(deklaracja)


def _zbuduj_dokument(
    dane: DaneKwartaluV7K,
    kod_urzedu: str,
    wytworzenie: datetime,
    wpisz_podmiot1: Callable[[etree._Element], None],
    uzasadnienie: str | None = None,
) -> bytes:
    """Skład dokumentu JPK_V7K: nagłówek JPK, `Podmiot1`, DEKLARACJA tylko
    za ostatni miesiąc kwartału, `Ewidencja` zawsze (za miesiąc pliku).

    `nsmap` deklaruje `etd` nawet dla plików bez `Deklaracja`/`OsobaFizyczna`:
    nieużyta przestrzeń nazw jest poprawna wobec schemy, a warunek na nią
    niczego poza bajtami nie zmienia (patrz `v7m._zbuduj_dokument`)."""
    root = etree.Element("JPK", nsmap={None: _NS_MAIN, "etd": _NS_ETD})

    v7m.naglowek_jpk(root, dane, kod_urzedu, wytworzenie, kod_systemowy=_KOD_SYSTEMOWY)
    wpisz_podmiot1(root)
    _deklaracja(root, dane, uzasadnienie)
    v7m.ewidencja(root, dane.miesiac)

    return do_bajtow(root)


def buduj_xml(
    dane: DaneKwartaluV7K,
    *,
    nip: str,
    imie: str,
    nazwisko: str,
    data_urodzenia,
    email: str,
    kod_urzedu: str,
    data_wytworzenia: datetime | None = None,
    uzasadnienie: str | None = None,
) -> bytes:
    """Bajty XML JPK_V7K dla podatnika będącego OSOBĄ FIZYCZNĄ
    (`Podmiot1/OsobaFizyczna`) — gałąź `Podmiot1` jest wspólna z V7M i
    rozgałęzienie po formie prawnej wygląda tu identycznie (`xsd:choice` w
    schemie, wybór w `generuj` i tylko tam)."""
    return _zbuduj_dokument(
        dane,
        kod_urzedu,
        data_wytworzenia or zegar.teraz(),
        lambda root: v7m.podmiot1_osoba_fizyczna(root, nip, imie, nazwisko, data_urodzenia, email),
        uzasadnienie=uzasadnienie,
    )


def buduj_xml_osoba_niefizyczna(
    dane: DaneKwartaluV7K,
    *,
    nip: str,
    pelna_nazwa: str,
    email: str,
    kod_urzedu: str,
    data_wytworzenia: datetime | None = None,
    uzasadnienie: str | None = None,
) -> bytes:
    """Bajty XML JPK_V7K dla podatnika niebiędącego osobą fizyczną
    (`Podmiot1/OsobaNiefizyczna`) — patrz `buduj_xml` wyżej."""
    return _zbuduj_dokument(
        dane,
        kod_urzedu,
        data_wytworzenia or zegar.teraz(),
        lambda root: v7m.podmiot1_osoba_niefizyczna(root, nip, pelna_nazwa, email),
        uzasadnienie=uzasadnienie,
    )


@dataclass(frozen=True)
class WynikGeneracjiV7K:
    okres: str
    kwartal: int
    z_deklaracja: bool
    sciezka_xml: Path
    dane: DaneKwartaluV7K
    xml_bytes: bytes
    #: Zdanie o art. 99 ust. 3a pkt 1 albo napis pusty (`ostrzezenie_
    #: kwartalne` wyżej) — pustosze, gdy 12 miesięcy od rejestracji
    #: z profilu minęło. Okno i CLI pokazują je razem z potwierdzeniem
    #: generacji; odmowy to nie jest.
    ostrzezenie: str = ""
    #: Tylko ostrzeżenie o korekcie pliku za ostatni miesiąc kwartału (`ostrzezenie_zmiany_po_deklaracji`), bez
    #: zdania o 12 miesiącach. Strona WWW odróżnia je od ostrzeżenia z ekranu, które ma już przed generacją.
    ostrzezenie_po_deklaracji: str = ""
    #: Tylko zakupy odliczone przed zapłatą na metodzie kasowej (`ostrzezenie_kasowe_bez_zaplaty`), dla strony WWW jak wyżej.
    ostrzezenie_kasowe: str = ""


def budowniczy_xml(cfg: Konfiguracja) -> Callable[..., bytes]:
    """Budowniczy JPK_V7K dla formy prawnej z configu (osoba fizyczna albo spółka). Kolejność odczytów
    `cfg` jak w `v7m.budowniczy_xml`: forma prawna pierwsza."""
    forma_prawna = cfg.forma_prawna
    nip = cfg.firma_nip
    if forma_prawna == "jdg":
        return partial(
            buduj_xml,
            nip=nip,
            imie=cfg.podatnik_imie,
            nazwisko=cfg.podatnik_nazwisko,
            data_urodzenia=cfg.podatnik_data_urodzenia,
            email=cfg.podatnik_email,
        )
    return partial(
        buduj_xml_osoba_niefizyczna,
        nip=nip,
        pelna_nazwa=cfg.firma_nazwa,
        email=cfg.spolka_email,
    )


def ostrzezenie_kasowe_bez_zaplaty(conn: sqlite3.Connection, okres: str) -> str:
    """Zakupy już zapisane w kwartale, których odliczenie wyprzedza zapłatę na metodzie kasowej (art. 86 ust. 10e ustawy
    o VAT). Odmowa przy zapisie obejmuje tylko nowe wpisy, więc wiersze sprzed reguły albo z metodą ustawioną później
    zostają w rejestrze. Plik za kwartał nie jest odrzucany ani przeliczany: ostrzeżenie podaje numery dokumentów,
    żeby człowiek je sprawdził przed złożeniem. Zakupy z VAT RR (kraj PL, bez dnia obowiązku) są poza tą regułą."""
    pierwszy, ostatni = podatki_postepowania.okres_kwartalu(okres)
    # Osobno zakupy bez daty i zapłacone za późno: brak daty (każde nabycie sprzed migracji 0486) nie znaczy, że zapłaty
    # nie było. Klucz dokumentu trzyma jedną pozycję, bo faktura z dwiema stawkami ma dwa wiersze.
    nieznane: dict[tuple[object, ...], str] = {}
    pozniejsze: dict[tuple[object, ...], str] = {}

    def dopisz(klucz: tuple[object, ...], opis: str, prawo: rv.PrawoDoOdliczenia, dzien: str, zaplata: str | None) -> None:
        data_zaplaty = None if zaplata is None else date.fromisoformat(zaplata)
        if import_uslug.kasowy_bez_zaplaty(
            conn, prawo=prawo, dzien_obowiazku=date.fromisoformat(dzien), data_zaplaty=data_zaplaty
        ):
            (nieznane if data_zaplaty is None else pozniejsze).setdefault(klucz, opis)

    for faktura_id, numer, nazwa, dzien, zaplata, prawo in conn.execute(
        "SELECT f.id, f.numer_faktury, f.sprzedawca_nazwa, f.data_obowiazku, f.data_zaplaty, z.prawo_do_odliczenia "
        "FROM rejestr_vat_zakup z JOIN faktura_zakupu f ON f.id = z.faktura_zakupu_id "
        "WHERE z.okres BETWEEN ? AND ? AND z.anulowany_powod IS NULL AND z.prawo_do_odliczenia IS NOT NULL "
        "AND z.prawo_do_odliczenia <> 'brak' AND f.zrodlo = 'poza_ksef' AND f.kraj_dostawcy <> 'PL' "
        "AND f.data_obowiazku IS NOT NULL ORDER BY z.id",
        (pierwszy, ostatni),
    ).fetchall():
        dopisz(("faktura", faktura_id), f"{numer} od {nazwa}", prawo, dzien, zaplata)
    # Nabycie WNT i importu towarów ma datę zapłaty na wierszu pierwotnym, tę samą regułę kwartału co zakup. Korekta nie
    # dokłada odliczenia, więc liczy się tylko wiersz pierwotny.
    nabycie_bez_daty = False
    for nabycie_id, rodzaj, kontrahent, nazwa, dowod, dzien, zaplata, prawo in conn.execute(
        "SELECT n.id, n.rodzaj, n.nr_kontrahenta, n.nazwa_kontrahenta, n.dowod, n.data_obowiazku, n.data_zaplaty, "
        "n.prawo_do_odliczenia FROM rejestr_vat_nabycie_towarow n "
        "WHERE n.okres BETWEEN ? AND ? AND n.koryguje_id IS NULL AND n.wycofane_dnia IS NULL "
        "AND n.prawo_do_odliczenia IS NOT NULL AND n.prawo_do_odliczenia <> 'brak' ORDER BY n.id",
        (pierwszy, ostatni),
    ).fetchall():
        klucz = (rodzaj, kontrahent, dowod)
        dopisz(klucz, f"{dowod} (nabycie) od {nazwa}, id {nabycie_id}", prawo, dzien, zaplata)
        nabycie_bez_daty = nabycie_bez_daty or klucz in nieznane
    if not nieznane and not pozniejsze:
        return ""
    czesci = [
        f"UWAGA: metoda kasowa w kwartale {pierwszy} do {ostatni}. VAT odlicza się najwcześniej w rozliczeniu za okres "
        "zapłaty (art. 86 ust. 10e ustawy o VAT)."
    ]
    if nieznane:
        czesci.append(
            f"Program nie zna daty zapłaty: {'; '.join(nieznane.values())}. Jeśli całość zapłacono w tym kwartale albo "
            "wcześniej, odliczenie jest prawidłowe."
        )
    if nabycie_bez_daty:
        czesci.append(
            "Datę nabycia dopiszesz poleceniem rejestr-vat nabycie-odliczenie z tym samym prawem, tym samym "
            "--srodek-trwaly i --data-zaplaty RRRR-MM-DD albo w oknie i na stronie."
        )
    if pozniejsze:
        czesci.append(f"Zapłacone w późniejszym kwartale: {'; '.join(pozniejsze.values())}.")
    czesci.append(
        "Program ich nie zmienia i nie przelicza: odliczenie przed zapłatą skoryguj poza programem, zanim złożysz plik."
    )
    return " ".join(czesci)


def ostrzezenie_zmiany_po_deklaracji(
    conn: sqlite3.Connection,
    okres: str,
    dane: DaneKwartaluV7K,
    korekty: Mapping[str, jpk_dane.KorektyZakupu] | None,
    cfg: Konfiguracja,
) -> str:
    """Plik za miesiąc 1 lub 2 nie niesie deklaracji, więc kwoty kwartału mogą się zmienić po złożeniu
    deklaracji, a urząd o tym nie wie. Gdy za ostatni miesiąc kwartału jest przyjęte złożenie, a przeliczone kwoty
    różnią się od kwot przyjętego pliku, zwraca ostrzeżenie o korekcie pliku za ten ostatni miesiąc, bo tylko tam jest
    deklaracja.

    Porównanie idzie z przyjętym plikiem, a nie z wierszem `jpk_v7k_deklaracja`: szkic po ponownej generacji nadpisuje
    ten wiersz nowymi kwotami, więc różnica by zniknęła. Wiersz służy dopiero wtedy, gdy programu nie było przyjęcia.
    Przeliczenie idzie za ostatni miesiąc z terminem zwrotu z pliku i tymi samymi korektami, bo plik za miesiąc 1 albo 2
    nie ma P_39 z poprzedniej deklaracji ani zwrotu, więc porównanie z nim dałoby fałszywe wezwanie.
    Gdy P_39 kwartału nie da się ustalić albo plik nie daje się odczytać, zwraca powód zamiast wyjątku. Gdy po wysyłce
    złożono poza programem złożenie przyjęte, nie porównuje się z plikiem ani z wierszem."""
    if dane.z_deklaracja:
        return ""
    _, ostatni = podatki_postepowania.okres_kwartalu(okres)
    zlozono = conn.execute(
        f"SELECT 1 FROM v_zlozenie WHERE ({WARUNEK_JPK_V7K}) AND okres = ? AND status = 'przyjete' LIMIT 1",
        (ostatni,),
    ).fetchone()
    if zlozono is None:
        return ""
    przyjety = jpk_dane.pola_przyjetego_pliku(conn, ostatni, "proba_wysylki_jpk_v7k", cfg=cfg)
    if przyjety is not None:
        return _ostrzezenie_z_przyjetego_pliku(conn, ostatni, przyjety, korekty, cfg)
    wiersz = conn.execute(
        "SELECT p_37_suma_podstaw, p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
        "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia, zwrot_termin FROM jpk_v7k_deklaracja "
        "WHERE okres = ? AND z_deklaracja = 1",
        (ostatni,),
    ).fetchone()
    if wiersz is None:
        return ""
    *zapisana, zwrot_zapisany = tuple(wiersz)
    if any(v is None for v in zapisana):
        return ""
    przeliczona = jpk_dane.zbierz_kwartal(
        conn, ostatni, korekty=korekty, zwrot_termin=zwrot_zapisany, cfg=cfg
    ).kwartal_dane
    if przeliczona.p_39_powod:
        return f"UWAGA: deklaracji kwartalnej za {ostatni} nie da się teraz przeliczyć. {przeliczona.p_39_powod}"
    przeliczone = (
        przeliczona.p_37_suma_podstaw,
        przeliczona.p_38_podatek_nalezny,
        przeliczona.p_48_podatek_naliczony,
        przeliczona.p_51_do_zaplaty,
        przeliczona.p_53_nadwyzka_naliczonego,
        przeliczona.p_62_do_przeniesienia,
    )
    if all(Decimal(str(z)) == p for z, p in zip(zapisana, przeliczone, strict=True)):
        return ""
    return _ZDANIE_ZMIANA_PO_DEKLARACJI.format(ostatni=ostatni)


#: Pola kwot deklaracji porównywane z przeliczeniem (P_37, P_38, P_48, P_51, P_53, P_62), jak w sekcji pliku.
_POLA_KWOT_DEKLARACJI = ("P_37", "P_38", "P_48", "P_51", "P_53", "P_62")
_ZDANIE_ZMIANA_PO_DEKLARACJI = (
    "UWAGA: deklaracja kwartalna za {ostatni} została już złożona z innymi kwotami, niż liczy teraz "
    "program. Plik za ten miesiąc nie niesie deklaracji, więc skoryguj też plik za {ostatni} (ostatni miesiąc "
    "kwartału), inaczej w urzędzie zostanie stara deklaracja."
)


def _zwrot_z_pliku(pola: Mapping[str, Decimal]) -> str | None:
    """Zwrot nadwyżki wybrany w przyjętym pliku: pole P_xx z mapy `ZWROTY_NADWYZKI` ustawione na 1."""
    for zwrot, pole in jpk_dane.ZWROTY_NADWYZKI.items():
        if pola.get(pole, Decimal("0")) != 0:
            return zwrot
    return None


def _ostrzezenie_z_przyjetego_pliku(
    conn: sqlite3.Connection,
    ostatni: str,
    przyjety: jpk_dane.PolaPrzyjetegoPliku,
    korekty: Mapping[str, jpk_dane.KorektyZakupu] | None,
    cfg: Konfiguracja,
) -> str:
    """Porównanie przeliczenia z kwotami przyjętego pliku za ostatni miesiąc kwartału."""
    if przyjety.pozniejsze_zlozenie:
        return (
            f"UWAGA: deklaracji kwartalnej za {ostatni} nie da się porównać z przyjętym plikiem: po jego wysyłce "
            "złożono poza programem późniejsze złożenie. Sprawdź deklarację w urzędzie, nie porównuj jej z plikiem "
            "ani z wierszem programu."
        )
    if przyjety.pola is None:
        return f"UWAGA: deklaracji kwartalnej za {ostatni} nie da się porównać z przyjętym plikiem. {przyjety.powod}"
    zwrot = _zwrot_z_pliku(przyjety.pola)
    przeliczona = jpk_dane.zbierz_kwartal(conn, ostatni, korekty=korekty, zwrot_termin=zwrot, cfg=cfg).kwartal_dane
    if przeliczona.p_39_powod:
        return f"UWAGA: deklaracji kwartalnej za {ostatni} nie da się teraz przeliczyć. {przeliczona.p_39_powod}"
    przeliczone = {
        "P_37": przeliczona.p_37_suma_podstaw,
        "P_38": przeliczona.p_38_podatek_nalezny,
        "P_48": przeliczona.p_48_podatek_naliczony,
        "P_51": przeliczona.p_51_do_zaplaty,
        "P_53": przeliczona.p_53_nadwyzka_naliczonego,
        "P_62": przeliczona.p_62_do_przeniesienia,
    }
    if all(przyjety.pola.get(pole, Decimal("0")) == przeliczone[pole] for pole in _POLA_KWOT_DEKLARACJI):
        return ""
    return _ZDANIE_ZMIANA_PO_DEKLARACJI.format(ostatni=ostatni)


def xml_kwartalu(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    okres: str,
    *,
    korekty: dict[str, jpk_dane.KorektyZakupu] | None,
    data_wytworzenia: datetime,
    zwrot_termin: str | None,
    uzasadnienie: str | None,
) -> bytes:
    """Bajty JPK_V7K, jakie `generuj` zapisałby z obecnych danych, bez zapisu pliku i wiersza.
    Odpowiednik `v7m.xml_okresu` dla kwartalnej deklaracji; wysyłka tym porównuje plik na dysku."""
    dane = jpk_dane.zbierz_kwartal(conn, okres, cfg=cfg, korekty=korekty, zwrot_termin=zwrot_termin)
    return budowniczy_xml(cfg)(
        dane,
        kod_urzedu=v7m.kod_urzedu_okresu(cfg, conn, okres, data_wytworzenia.date()),
        data_wytworzenia=data_wytworzenia,
        uzasadnienie=uzasadnienie,
    )


def _miesiac_z_indeksu(indeks: int) -> str:
    return f"{indeks // 12:04d}-{indeks % 12 + 1:02d}"


def _wymagaj_miesiecznego_nie_kwartalnego(conn: sqlite3.Connection, okres: str) -> None:
    """Odmowa, gdy kwartał z `okres` nie może być rozliczony kwartalnie z powodu importu (art. 99 ust. 3a pkt 3 ustawy o VAT).

    Zdarzenie w pierwszym albo drugim miesiącu kwartału wyłącza ten kwartał, a w trzecim dopiero następny (art. 99
    ust. 3c i 3d). Dlatego liczą się miesiące od 12 miesięcy przed pierwszym miesiącem kwartału do jego drugiego
    miesiąca włącznie: cztery poprzednie kwartały i kwartał bieżący. Import z art. 33a odsuwa powrót do kwartałów
    o 12 miesięcy po kwartale importu (art. 99 ust. 4a), więc to samo okno.
    """
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    m1 = ((miesiac - 1) // 3) * 3 + 1
    start = rok * 12 + (m1 - 1)
    okno = [_miesiac_z_indeksu(i) for i in range(start - 12, start + 2)]

    import_rok = conn.execute(
        "SELECT okres FROM rejestr_vat_nabycie_towarow WHERE rodzaj = 'IMP' AND okres BETWEEN ? AND ? "
        "AND wycofane_dnia IS NULL AND koryguje_id IS NULL ORDER BY okres LIMIT 1",
        (okno[0], okno[-1]),
    ).fetchone()
    if import_rok is not None:
        raise PodatkiError(
            f"W {import_rok[0]} był import towarów na zasadach art. 33a ust. 1 ustawy o VAT, a w tym kwartale "
            "albo w 4 poprzednich nie wolno rozliczać kwartalnie (art. 99 ust. 3a pkt 3, 3d i 4a ustawy o VAT), "
            "więc JPK_V7K za ten kwartał nie zostaje wygenerowany. Rozlicz okresy miesięcznie (JPK_V7M).",
            kod="jpk.v7k_import_33a",
        )


def _wymagaj_sprzedazy_roku_w_limicie(conn: sqlite3.Connection, okres: str) -> None:
    """Odmowa, gdy sprzedaż roku do drugiego miesiąca kwartału z `okres` przekracza limit (art. 99 ust. 5 ustawy o VAT).

    Przekroczenie w pierwszym albo drugim miesiącu kwartału przenosi ten kwartał na miesiące, a w trzecim dopiero
    następny, więc wystarczy suma od stycznia do drugiego miesiąca włącznie. Regułę liczy `maly_podatnik`.
    """
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    drugi_miesiac = ((miesiac - 1) // 3) * 3 + 2
    podatki_maly.wymagaj_sprzedazy_roku_w_limicie(conn, rok=rok, do_miesiaca=drugi_miesiac)


def generuj(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    okres: str,
    *,
    korekty: dict[str, jpk_dane.KorektyZakupu] | None = None,
    data_wytworzenia: datetime | None = None,
    zwrot_termin: str | None = None,
    uzasadnienie: str | None = None,
) -> WynikGeneracjiV7K:
    """Orkiestracja pełnego łańcucha `jpk v7k --okres`: zbiera dane pliku
    (`jpk.dane.zbierz_kwartal` — ewidencja miesiąca plus kwoty kwartału),
    buduje XML, waliduje wobec schemy JPK_V7K(3) (XML niewalidujący się
    nigdy nie wychodzi z programu), zapisuje do `20_BIEZACE/{rok}/jpk/` i
    persystuje wiersz `jpk_v7k_deklaracja` (ciągłość P_39 między kwartałami
    + dowód tego, co plik naprawdę zawierał: `z_deklaracja` i kwoty tylko
    dla plików z deklaracją). Nadpisywanie i transakcja — patrz
    `jpk.v7m.generuj`, oba powody (idempotencja roboczego pliku przed
    wysyłką, spójny snapshot rejestrów) przenoszą się słowo w słowo."""
    # Rozliczenie kwartalne przysługuje małemu podatnikowi VAT (art. 99 ust. 2 i 3 pkt 1 ustawy o VAT);
    # status ustala sprzedaż roku poprzedniego, więc sprawdzamy go przed zbieraniem danych.
    podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=int(okres[:4]), od_dzialalnosci=cfg.data_rozpoczecia)
    # Import z art. 33a z danych programu (art. 99 ust. 3a pkt 3).
    _wymagaj_miesiecznego_nie_kwartalnego(conn, okres)
    _wymagaj_sprzedazy_roku_w_limicie(conn, okres)
    with transakcja(conn):
        dane = jpk_dane.zbierz_kwartal(conn, okres, cfg=cfg, korekty=korekty, zwrot_termin=zwrot_termin)
        # Plik za ostatni miesiąc kwartału niesie deklarację z P_39. Plik za miesiąc 1 albo 2 P_39 nie potrzebuje.
        if dane.z_deklaracja:
            dane.kwartal_dane.wymagaj_p_39()
        # Zwrot nadwyżki idzie z deklaracji kwartalnej, a ta jest tylko w pliku za ostatni miesiąc kwartału.
        # Wybrany zwrot za inny miesiąc zostałby po cichu w P_62, więc odmowa przed zapisem.
        if zwrot_termin is not None and not dane.z_deklaracja:
            raise VatJpkError(
                f"Zwrot nadwyżki dotyczy deklaracji kwartalnej, a ta jest tylko w pliku za ostatni "
                f"miesiąc kwartału. Wybierz zwrot dla okresu {okres}, który jest ostatnim miesiącem kwartału, "
                "albo zostaw bez zwrotu.",
                kod="jpk.zwrot_bez_deklaracji",
            )
        wytworzenie = data_wytworzenia or zegar.teraz()
        # Nadpłatę niesie deklaracja kwartalna. Plik za miesiąc 1 lub 2 kwartału jej
        # nie zawiera, więc nie ma z czego liczyć progu.
        nadplata = (
            jpk_dane.nadplata_korekty(conn, okres, dane.kwartal_dane.p_51_do_zaplaty, kwartalny=True)
            if dane.z_deklaracja and dane.cel_zlozenia == 2
            else Decimal(0)
        )
        kw_od, kw_do = podatki_postepowania.okres_kwartalu(okres)
        podatki_postepowania.sprawdz_korekty(
            conn,
            deklaracja="JPK_V7K",
            okres_od=kw_od,
            okres_do=kw_do,
            cel_zlozenia=dane.cel_zlozenia,
            na_dzien=wytworzenie.date(),
        )
        tekst_uzasadnienia = podatki_korekta.sprawdz(
            cel_zlozenia=dane.cel_zlozenia,
            nadplata=nadplata,
            uzasadnienie=uzasadnienie,
            na_dzien=wytworzenie.date(),
        )
        # Uzasadnienie korekty jest w deklaracji (P_ORDZU), a deklaracja jest tylko w pliku za
        # ostatni miesiąc kwartału. Plik za miesiąc 1 lub 2 nie ma miejsca na nie, więc odmowa.
        if tekst_uzasadnienia is not None and not dane.z_deklaracja:
            raise PodatkiError(
                "Uzasadnienie korekty idzie do deklaracji kwartalnej, a plik za ten miesiąc jej "
                "nie ma. Złóż korektę za ostatni miesiąc kwartału albo usuń --uzasadnienie.",
                kod="jpk.v7k_uzasadnienie_bez_deklaracji",
            )

        # Kolejność odczytów configu i `kod_urzedu_dla_okresu` przeniesiona z
        # `jpk.v7m.generuj` bez zmian (świadoma kolejność zgłaszania braków
        # konfiguracji; rozgałęzienie po formie prawnej raz w programie).
        zbuduj = budowniczy_xml(cfg)
        kod_urzedu = v7m.kod_urzedu_okresu(cfg, conn, okres, wytworzenie.date())

        xml_bytes = zbuduj(
            dane, kod_urzedu=kod_urzedu, data_wytworzenia=wytworzenie, uzasadnienie=tekst_uzasadnienia
        )

        xsd_sciezka = cfg.sciezka("xsd") / "JPK_V7K(3)_schemat.xsd"
        WalidatorXSD(xsd_sciezka).waliduj_lub_wyjatek(xml_bytes)

        rok = int(okres[:4])
        katalog = cfg.sciezka("biezace") / str(rok) / "jpk"
        # Korekta idzie do OSOBNEGO pliku: plik złożenia pierwotnego jest dowodem
        # tego, co poszło do urzędu, i nie wolno go nadpisać. To samo dla pierwotnego, który już
        # poszedł na bramkę produkcyjną (nierozstrzygnięty albo odrzucony).
        sciezka_xml = (
            v7m.sciezka_korekty(conn, katalog, "JPK_V7K", okres)
            if dane.cel_zlozenia == 2
            else v7m.sciezka_pierwotnego(
                katalog,
                "JPK_V7K",
                okres,
                wyslany=v7m.wyslano_na_prod(conn, "proba_wysylki_jpk_v7k", okres),
            )
        )

        if tekst_uzasadnienia is not None:
            podatki_korekta.zapisz(
                conn,
                rodzaj="JPK_V7K",
                okres=okres,
                nadplata=nadplata,
                uzasadnienie=tekst_uzasadnienia,
            )

        # Plik idzie przez `core.plik_wyniku` jak w V7M: wpis dziennika i bajty w jednej transakcji,
        # zapis na dysk po commicie, a przy awarii zapisu wpis zostaje do ponowienia.
        zapisz_wpis_z_plikiem(
            conn,
            operacja="generacja_jpk_v7k",
            encja="jpk_v7k",
            sciezka=sciezka_xml,
            bajty=xml_bytes,
            dane_po={"okres": okres, "cel_zlozenia": dane.cel_zlozenia, "z_deklaracja": dane.z_deklaracja},
        )

        # Kwoty zapisują się TYLKO dla pliku z deklaracją: tabela ma pokazywać,
        # co naprawdę poszło w plik za ten okres, a plik za miesiąc 1 lub 2
        # kwartału kwót deklaracji w ogóle nie zawiera (NULL, nie zera).
        kwoty = dane.kwartal_dane if dane.z_deklaracja else None
        conn.execute(
            """
            INSERT INTO jpk_v7k_deklaracja (
                okres, z_deklaracja, sciezka_xml, p_37_suma_podstaw,
                p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty,
                p_53_nadwyzka_naliczonego, p_62_do_przeniesienia, p_54_zwrot, zwrot_termin
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (okres) DO UPDATE SET
                z_deklaracja = excluded.z_deklaracja,
                sciezka_xml = excluded.sciezka_xml,
                p_37_suma_podstaw = excluded.p_37_suma_podstaw,
                p_38_podatek_nalezny = excluded.p_38_podatek_nalezny,
                p_48_podatek_naliczony = excluded.p_48_podatek_naliczony,
                p_51_do_zaplaty = excluded.p_51_do_zaplaty,
                p_53_nadwyzka_naliczonego = excluded.p_53_nadwyzka_naliczonego,
                p_62_do_przeniesienia = excluded.p_62_do_przeniesienia,
                p_54_zwrot = excluded.p_54_zwrot,
                zwrot_termin = excluded.zwrot_termin,
                wygenerowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """,
            (
                okres,
                1 if dane.z_deklaracja else 0,
                str(sciezka_xml),
                str(kwoty.p_37_suma_podstaw) if kwoty else None,
                str(kwoty.p_38_podatek_nalezny) if kwoty else None,
                str(kwoty.p_48_podatek_naliczony) if kwoty else None,
                str(kwoty.p_51_do_zaplaty) if kwoty else None,
                str(kwoty.p_53_nadwyzka_naliczonego) if kwoty else None,
                str(kwoty.p_62_do_przeniesienia) if kwoty else None,
                str(kwoty.p_54_zwrot) if kwoty and kwoty.zwrot_termin is not None else None,
                kwoty.zwrot_termin if kwoty else None,
            ),
        )

    ostrzezenie_po_deklaracji = ostrzezenie_zmiany_po_deklaracji(conn, okres, dane, korekty, cfg)
    ostrzezenie_kasowe = ostrzezenie_kasowe_bez_zaplaty(conn, okres)
    return WynikGeneracjiV7K(
        okres=okres,
        kwartal=dane.kwartal,
        z_deklaracja=dane.z_deklaracja,
        sciezka_xml=sciezka_xml,
        dane=dane,
        xml_bytes=xml_bytes,
        ostrzezenie=" ".join(
            uwaga
            for uwaga in (
                ostrzezenie_kwartalne(cfg, conn, okres, cfg.data_rozpoczecia),
                ostrzezenie_po_deklaracji,
                ostrzezenie_kasowe,
            )
            if uwaga
        ),
        ostrzezenie_po_deklaracji=ostrzezenie_po_deklaracji,
        ostrzezenie_kasowe=ostrzezenie_kasowe,
    )
