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
przez `po_zatwierdzeniu`, czyli dopiero po commicie."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import PodatkiError, VatJpkError
from eliczydlo.core import zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import do_bajtow
from eliczydlo.jpk import v7m
from eliczydlo.jpk.dane import DaneKwartaluV7K
from eliczydlo.podatki import korekta as podatki_korekta
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.podatki import profil as podatki_profil

#: Przestrzeń nazw wzoru JPK_V7K(3) — różni się od V7M ostatnim składnikiem
#: (14089 wobec 14090); pary wzorów kwartalnego i miesięcznego publikowane są
#: razem, w tym samym dniu (wyróżnik wzoru, podstawa art. 99 ust. 13a
#: ustawy o VAT).
_NS_MAIN = "http://crd.gov.pl/wzor/2025/12/19/14089/"
_NS_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"

_KOD_SYSTEMOWY = "JPK_V7K (3)"

#: Zdanie o wyłączeniach z metody kwartalnej, których program NIE SPRAWDZA: import
#: towarów z art. 33a ustawy o VAT (program ewidencjonuje go w rejestrze nabyców, więc to zdanie go
#: nie obejmuje) i stwierdzone naruszenia obowiązku z art. 19a ustawy Prawo przedsiębiorców.
#: Próg z dostaw towarów z załącznika nr 15 bramka liczy sama, więc tego zdania nie dotyczy. Pokazuje je ekran VAT i
#: JPK (okno i strona) przy podatniku kwartalnym. Tekst ustawy: t.j. Dz.U.
#: 2026 poz. 1263, art. 99 ust. 3a-3e.
WYKLUCZENIA_KWARTALNE = (
    "Metody kwartalnej NIE wolno stosować, gdy w danym kwartale albo w 4 "
    "poprzedzających je kwartałach dostawy towarów z załącznika nr 15 przekroczyły "
    "50 000 zł w którymkolwiek miesiącu (art. 99 ust. 3a pkt 2 i ust. 3c), po "
    "imporcie towarów na zasadach art. 33a ust. 1 — przez 12 miesięcy po "
    "kwartale, w którym taki import nastąpił (art. 99 ust. 3a pkt 3 i ust. 4a), "
    "oraz od stwierdzenia naruszenia obowiązku umożliwiania zapłaty instrumentem "
    "płatniczym (art. 99 ust. 3e). W każdym z tych przypadków deklaracje wracają "
    "na okresy miesięczne. Program sprawdza ten próg na pozycjach z załącznikiem nr 15 "
    "oznaczonych jako towary i odmawia kwartalnej deklaracji, gdy pozycje bez oznaczenia "
    "rodzaju mogłyby go przekroczyć (program nie zgaduje rodzaju). Nie sprawdza importu "
    "towarów (art. 33a ust. 1) ani naruszeń z art. 19a i art. 99 ust. 3e: sprawdź je sam, "
    "zanim złożysz deklaracje kwartalne."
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
    okres: str,
) -> NaruszenieProguZal15 | None:
    """Pierwszy miesiąc okna, którego przekroczenie zamyka kwartalną metodę za `okres` (ostatni miesiąc kwartału),
    albo `None`. Trzeci miesiąc samego `okres` nie blokuje jego deklaracji kwartalnej (art. 99 ust. 3c pkt 2),
    więc go pomija. `sumy`: miesiąc: (towary jawnie, pozycje bez rodzaju), obie kwoty netto, liczy je wołający."""
    for miesiac in sorted(sumy):
        if miesiac == okres:
            continue
        towary, nieznane = sumy[miesiac]
        od = pierwszy_miesiac_rozliczen_miesiecznych(miesiac)
        if towary > PROG_TOWARY_ZAL15_NETTO:
            return NaruszenieProguZal15(miesiac, towary, nieznane, pewne=True, od_miesiaca=od)
        if nieznane > 0 and towary + nieznane > PROG_TOWARY_ZAL15_NETTO:
            return NaruszenieProguZal15(miesiac, towary, nieznane, pewne=False, od_miesiaca=od)
    return None


def ostrzezenie_kwartalne(
    conn: sqlite3.Connection, okres: str, od_dzialalnosci: date
) -> str:
    """Zdanie ostrzegawcze o art. 99 ust. 3a pkt 1 albo napis pusty.

    Przepisów o kwartalnych okresach nie stosuje się do podatników
    zarejestrowanych jako czynni VAT „przez okres 12 miesięcy począwszy od
    miesiąca, w którym dokonana została rejestracja” (ustawa o VAT, t.j.
    Dz.U. 2026 poz. 1263). Program zna rejestrację TYLKO z profilu
    podatkowym (`obowiazuje_od` wiersza czynnego obejmującego początek
    kwartału) — to deklaracja podatnika, nie dowód rejestracji, więc stan
    „mniej niż 12 miesięcy” jest OSTRZEŻENIEM do sprawdzenia w CEIDG/urzędzie,
    a nie odmową: odmowę programu stać tylko na to, co wie na pewno.

    `od_dzialalnosci` ogranicza dzień, od którego szukamy profilu: początek
    kwartału, a gdy działalność zaczęła się później, dzień jej rozpoczęcia.
    Rejestrację VAT mówi profil (deklaracja podatnika, nie dowód), więc
    ostrzeżenie opiera się na nim."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    pierwszy_miesiac_kwartalu = ((miesiac - 1) // 3) * 3 + 1
    pierwszy = date(rok, pierwszy_miesiac_kwartalu, 1)
    dzien = max(pierwszy, od_dzialalnosci)
    try:
        profil = podatki_profil.obowiazujacy(conn, dzien)
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        return (
            f"UWAGA: żaden profil podatkowy nie obejmuje dnia {dzien.isoformat()}, "
            "więc program nie może sprawdzić, czy 12 miesięcy od rejestracji jako "
            "czynny podatnik VAT minęło (art. 99 ust. 3a pkt 1 ustawy o VAT, t.j. "
            "Dz.U. 2026 poz. 1263). Uzupełnij profil albo sprawdź datę rejestracji "
            "w CEIDG lub w urzędzie skarbowym."
        )
    if profil.status_vat != "czynny":
        return (
            f"UWAGA: profil obejmujący dzień {dzien.isoformat()} nie ma statusu "
            f"czynnego podatnika VAT (status: {profil.status_vat}). Program nie wie, od "
            "kiedy podatnik jest czynny, więc nie może sprawdzić, czy 12 miesięcy od "
            "rejestracji (art. 99 ust. 3a pkt 1 ustawy o VAT, t.j. Dz.U. 2026 poz. 1263) "
            "minęło. Sprawdź datę rejestracji w CEIDG albo w urzędzie skarbowym."
        )
    # Rejestracja liczy się od MIESIĄCA rejestracji: 12 miesięcy to miesiące
    # R..R+11, więc wyłączenie nie dotyka kwartału, który zaczyna się co najmniej
    # 12 miesięcy po miesiącu początku wiersza profilu. Porównanie dzienne byłoby
    # błędne: rejestracja 15.10.2025 nie jest "przed" 1.10.2025 z punktu widzenia miesiąca.
    przed_12 = date(rok - 1, pierwszy_miesiac_kwartalu, 1)
    if profil.obowiazuje_od.replace(day=1) <= przed_12:
        return ""
    return (
        f"UWAGA: wiersz profilu czynnego obejmujący dzień {dzien.isoformat()} zaczyna się "
        f"{profil.obowiazuje_od.isoformat()}, czyli mniej niż 12 miesięcy przed pierwszym "
        f"dniem kwartału ({pierwszy.isoformat()}). Profil to deklaracja podatnika, a nowy "
        "wiersz profilu powstaje też przy zmianie profilu (np. urzędu), więc to może "
        "nie być rejestracja VAT. Wyłączenie z art. 99 ust. 3a pkt 1 ustawy o VAT (t.j. "
        "Dz.U. 2026 poz. 1263) sprawdź w CEIDG albo w urzędzie skarbowym, zanim złożysz "
        "deklaracje kwartalne."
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
            v7m.sciezka_korekty(katalog, "JPK_V7K", okres)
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

        def zapisz_plik() -> None:
            katalog.mkdir(parents=True, exist_ok=True)
            sciezka_xml.write_bytes(xml_bytes)

        po_zatwierdzeniu(conn, zapisz_plik)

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

    return WynikGeneracjiV7K(
        okres=okres,
        kwartal=dane.kwartal,
        z_deklaracja=dane.z_deklaracja,
        sciezka_xml=sciezka_xml,
        dane=dane,
        xml_bytes=xml_bytes,
        ostrzezenie=ostrzezenie_kwartalne(conn, okres, cfg.data_rozpoczecia),
    )
