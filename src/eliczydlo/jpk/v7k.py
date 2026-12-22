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
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import PodatkiError, VatJpkError
from eliczydlo.core import zegar
from eliczydlo.core.config import Konfiguracja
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

#: Przestrzeń nazw wzoru JPK_V7K(3) — różni się od V7M ostatnim składnikiem
#: (14089 wobec 14090); pary wzorów kwartalnego i miesięcznego publikowane są
#: razem, w tym samym dniu (wyróżnik wzoru, podstawa art. 99 ust. 13a
#: ustawy o VAT).
_NS_MAIN = "http://crd.gov.pl/wzor/2025/12/19/14089/"
_NS_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"

_KOD_SYSTEMOWY = "JPK_V7K (3)"

#: Zdanie o wyłączeniach z metody kwartalnej, których program NIE sprawdza: naruszenie obowiązku z art. 19a
#: ustawy Prawo przedsiębiorców (art. 99 ust. 4b), o którym program nie ma danych. Pozostałe wyłączenia sprawdza
#: przed generacją: dostawy z załącznika nr 15 i import z art. 33a (`_wymagaj_miesiecznego_nie_kwartalnego`) oraz
#: sprzedaż roku do drugiego miesiąca kwartału (`_wymagaj_sprzedazy_roku_w_limicie`). Zdanie pokazuje ekran VAT i
#: JPK (okno i strona) przy podatniku kwartalnym. Tekst ustawy: t.j. Dz.U.
#: 2026 poz. 1263, art. 99 ust. 3a-3e, 4b, 5.
WYKLUCZENIA_KWARTALNE = (
    "Przed generacją program sprawdza dostawy towarów z załącznika nr 15 powyżej 50 000 zł w miesiącu "
    "(art. 99 ust. 3a pkt 2 i ust. 3c ustawy o VAT), import na zasadach art. 33a ust. 1 "
    "(art. 99 ust. 3a pkt 3, 3d i 4a) oraz sprzedaż roku powyżej limitu do drugiego miesiąca kwartału "
    "(art. 99 ust. 5). NIE sprawdza naruszenia obowiązku umożliwiania zapłaty instrumentem płatniczym "
    "(art. 99 ust. 4b), bo nie ma o nim danych. Sprawdź to sam zanim złożysz deklaracje kwartalne."
)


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


def ostrzezenie_zmiany_po_deklaracji(
    conn: sqlite3.Connection, okres: str, dane: DaneKwartaluV7K
) -> str:
    """Plik za miesiąc 1 lub 2 nie niesie deklaracji, więc kwoty kwartału mogą się zmienić po złożeniu
    deklaracji, a urząd o tym nie wie. Gdy za ostatni miesiąc kwartału jest przyjęte złożenie, a przeliczone kwoty
    różnią się od zapisanych, zwraca ostrzeżenie o korekcie pliku za ten ostatni miesiąc, bo tylko tam jest deklaracja."""
    if dane.z_deklaracja:
        return ""
    _, ostatni = podatki_postepowania.okres_kwartalu(okres)
    zlozono = conn.execute(
        "SELECT 1 FROM zlozenie WHERE rodzaj = 'JPK_V7K' AND okres = ? AND status = 'przyjete'", (ostatni,)
    ).fetchone()
    zapisana = conn.execute(
        "SELECT p_37_suma_podstaw, p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
        "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia FROM jpk_v7k_deklaracja "
        "WHERE okres = ? AND z_deklaracja = 1",
        (ostatni,),
    ).fetchone()
    if zlozono is None or zapisana is None or any(v is None for v in zapisana):
        return ""
    k = dane.kwartal_dane
    przeliczona = (
        k.p_37_suma_podstaw,
        k.p_38_podatek_nalezny,
        k.p_48_podatek_naliczony,
        k.p_51_do_zaplaty,
        k.p_53_nadwyzka_naliczonego,
        k.p_62_do_przeniesienia,
    )
    if all(Decimal(str(z)) == p for z, p in zip(zapisana, przeliczona, strict=True)):
        return ""
    return (
        f"UWAGA: deklaracja kwartalna za {ostatni} została już złożona z innymi kwotami, niż liczy teraz "
        f"program. Plik za ten miesiąc nie niesie deklaracji, więc skoryguj też plik za {ostatni} (ostatni miesiąc "
        "kwartału), inaczej w urzędzie zostanie stara deklaracja."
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
    dane = jpk_dane.zbierz_kwartal(conn, okres, korekty=korekty, zwrot_termin=zwrot_termin)
    return budowniczy_xml(cfg)(
        dane,
        kod_urzedu=v7m.kod_urzedu_okresu(cfg, conn, okres, data_wytworzenia.date()),
        data_wytworzenia=data_wytworzenia,
        uzasadnienie=uzasadnienie,
    )


def _miesiac_z_indeksu(indeks: int) -> str:
    return f"{indeks // 12:04d}-{indeks % 12 + 1:02d}"


def _dostawy_zal15_miesieczne(conn: sqlite3.Connection, od: str, do: str) -> dict[str, Decimal]:
    """Wartość netto (PLN) dostaw z załącznika nr 15 według miesiąca sprzedaży (`data_sprzedazy`). Pozycja
    w walucie idzie po kursie NBP z faktury, tym samym przelicznikiem co rejestr VAT. Szkic i odrzucona nie wchodzą."""
    sumy: dict[str, Decimal] = {}
    for okres, netto, kurs in conn.execute(
        "SELECT substr(f.data_sprzedazy, 1, 7) AS okres, p.wartosc_netto, f.kurs_nbp "
        "FROM pozycja_faktury_sprzedazy AS p JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        "WHERE p.zalacznik_15 = 1 AND f.status NOT IN ('odrzucona', 'szkic') "
        "AND substr(f.data_sprzedazy, 1, 7) BETWEEN ? AND ?",
        (od, do),
    ).fetchall():
        wartosc = Decimal(netto)
        if kurs is not None:
            wartosc = przelicz_na_pln(wartosc, Decimal(kurs))
        sumy[okres] = sumy.get(okres, Decimal("0")) + wartosc
    return sumy


def _wymagaj_miesiecznego_nie_kwartalnego(conn: sqlite3.Connection, okres: str) -> None:
    """Odmowa, gdy kwartał z `okres` nie może być rozliczony kwartalnie (art. 99 ust. 3a pkt 2-3 ustawy o VAT).

    Zdarzenie w pierwszym albo drugim miesiącu kwartału wyłącza ten kwartał, a w trzecim dopiero następny (art. 99
    ust. 3c i 3d). Dlatego liczą się miesiące od 12 miesięcy przed pierwszym miesiącem kwartału do jego drugiego
    miesiąca włącznie: cztery poprzednie kwartały i kwartał bieżący. Import z art. 33a odsuwa powrót do kwartałów
    o 12 miesięcy po kwartale importu (art. 99 ust. 4a), więc to samo okno.
    """
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    m1 = ((miesiac - 1) // 3) * 3 + 1
    start = rok * 12 + (m1 - 1)
    okno = [_miesiac_z_indeksu(i) for i in range(start - 12, start + 2)]

    sumy = _dostawy_zal15_miesieczne(conn, okno[0], okno[-1])
    sumy_okna = {m: sumy[m] for m in okno if m in sumy}
    if podatki_profil.kwartalne_wylaczone_dostawami_zal15(sumy_okna):
        miesiac_zdarzenia, suma = max(sumy_okna.items(), key=lambda p: p[1])
        raise PodatkiError(
            f"W {miesiac_zdarzenia} dostawy towarów z załącznika nr 15 wyniosły {suma} zł netto, powyżej "
            "50 000 zł w miesiącu, w tym kwartale albo w 4 poprzednich (art. 99 ust. 3a pkt 2 i ust. 3c ustawy "
            "o VAT), więc JPK_V7K za ten kwartał nie zostaje wygenerowany. Rozlicz okresy miesięcznie (JPK_V7M).",
            kod="jpk.v7k_zal15_powyzej_progu",
        )

    import_rok = conn.execute(
        "SELECT okres FROM rejestr_vat_nabycie_towarow WHERE rodzaj = 'IMP' AND okres BETWEEN ? AND ? "
        "ORDER BY okres LIMIT 1",
        (okno[0], okno[-1]),
    ).fetchone()
    if import_rok is not None:
        raise PodatkiError(
            f"W {import_rok[0]} był import towarów na zasadach art. 33a ust. 1 ustawy o VAT, a w tym kwartale "
            "albo w 4 poprzednich nie wolno rozliczać kwartalnie (art. 99 ust. 3a pkt 3, 3d i 4a ustawy o VAT), "
            "o VAT), więc JPK_V7K za ten kwartał nie zostaje wygenerowany. Rozlicz okresy miesięcznie (JPK_V7M).",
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
    # Dostawy z zał. 15 i import z art. 33a z danych programu (art. 99 ust. 3a pkt 2-3).
    _wymagaj_miesiecznego_nie_kwartalnego(conn, okres)
    _wymagaj_sprzedazy_roku_w_limicie(conn, okres)
    with transakcja(conn):
        dane = jpk_dane.zbierz_kwartal(conn, okres, korekty=korekty, zwrot_termin=zwrot_termin)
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
                ostrzezenie_kwartalne(conn, okres, cfg.data_rozpoczecia),
                ostrzezenie_zmiany_po_deklaracji(conn, okres, dane),
            )
            if uwaga
        ),
    )
