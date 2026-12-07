"""Generator XML JPK_V7M(3).

Budowany drzewem `lxml.etree`, tym samym wzorcem co `faktury.fa3` —
kolejność i nazwy elementów zweryfikowane wprost ze schemą
(`eliczydlo/core/schematy_xsd/JPK_V7M(3)_schemat.xsd`). Determinizm: `data_wytworzenia` jest PARAMETREM, nigdy
wywołaniem zegara wewnątrz generatora — dwa wywołania z tym samym
`DaneOkresuJPK` i tym samym `data_wytworzenia` dają bajt w bajt ten sam
XML (kolejność wierszy = kolejność z `jpk.dane.zbierz`, która sama jest
deterministyczna — `ORDER BY faktura_*_id`).

 dodaje jedną zależność (ten sam dodatek co w `jpk/pkpir.py` i
`jpk/st.py`, z tym samym uzasadnieniem): `podatki.profil` (odczyt) —
`KodUrzedu` w nagłówku musi znać stan podatnika w czasie, którego bez
`podatki.profil.kod_urzedu_dla_okresu` nie da się rozstrzygnąć. Patrz
`generuj` niżej.

Generator ma drugą gałąź `Podmiot1`: `OsobaFizyczna` (imię, nazwisko i data
urodzenia) nie pasuje do spółki, która ich nie ma. Schema przewiduje tu
`xsd:choice` — `OsobaFizyczna` albo `OsobaNiefizyczna` — więc to jest
rozgałęzienie w generatorze, nie nowa schema ani nowy plik. Wybór gałęzi
robi `generuj` po `cfg.forma_prawna` i tylko tam; obie gałęzie mają
osobną funkcję budującą, bo mają rozłączne komplety danych."""

from __future__ import annotations

import calendar
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path

from lxml import etree

from eliczydlo.core import zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import do_bajtow
from eliczydlo.jpk.dane import DaneOkresuJPK, WierszSprzedazy, WierszZakupu, pole_deklaracji
from eliczydlo.podatki import profil as podatki_profil

_NS_MAIN = "http://crd.gov.pl/wzor/2025/12/19/14090/"
#: `TIdentyfikatorOsobyFizycznej2` (NIP/ImiePierwsze/Nazwisko/DataUrodzenia)
#: jest typem zdefiniowanym w schemie `etd` (DefinicjeTypy) i importowanym
#: do JPK — jego elementy potomne są QUALIFIED we WŁASNEJ przestrzeni nazw
#: etd, nie w domyślnej `tns` tego dokumentu (inaczej niż w `faktury.fa3`,
#: gdzie odpowiadające typy są zdefiniowane lokalnie w schemie FA(3)).
#: Zweryfikowane wprost przez walidację XSD (najpierw źle, potem dobrze).
_NS_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"

#: Kolejność K_xx w `SprzedazWiersz` — wprost jak w schemie (K_10, K_11, K_12,
#: K_13, K_15/16, K_17/18, K_19/20, K_21, K_22, potem K_27..K_30). K_14 pominięte
#: — poza zakresem, patrz `jpk.dane`.
_KOLEJNOSC_K_SPRZEDAZ = (
    "k_10", "k_11", "k_12", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20",
    "k_21", "k_22", "k_27", "k_28", "k_29", "k_30",
)

#: USTALENIE (nie z pamięci — wykryte walidacją XSD: `etd:TKwotaC`
#: (typ wszystkich P_xx w `Deklaracja/PozycjeSzczegolowe`) ma bazę
#: `xs:integer` — ZERO miejsc po przecinku, w odróżnieniu od `tns:TKwotowy`
#: (K_xx w `Ewidencja`, 2 miejsca po przecinku). To jest zgodne z art. 63
# Ordynacji podatkowej: kwoty w DEKLARACJACH podatkowych zaokrągla się
#: do pełnych złotych (końcówki <50 gr pomija się, >=50 gr podwyższa się —
#: czyli zwykłe zaokrąglenie "w połowie w górę"). Pole odpowiadające K_xx
#: to groszowa suma ewidencji zaokrąglona do złotego; pola łączne (P_37,
#: P_38, P_48) i wynikowe (P_51, P_53, P_62) `jpk.dane` liczy już z tych
#: zaokrąglonych pól („Suma kwot z P_...” w XSD i broszurze MF).
def _zaokr_pln(kwota: Decimal) -> str:
    return str(pole_deklaracji(kwota))


def _el(parent: etree._Element, tag: str, text: object = None, **attrib: str) -> etree._Element:
    e = etree.SubElement(parent, tag, **attrib)
    if text is not None:
        e.text = str(text)
    return e


def _naglowek_jpk(root: etree._Element, dane: DaneOkresuJPK, kod_urzedu: str, wytworzenie: datetime) -> None:
    rok, miesiac = (int(x) for x in dane.okres.split("-"))
    naglowek = etree.SubElement(root, "Naglowek")
    _el(naglowek, "KodFormularza", "JPK_VAT", kodSystemowy="JPK_V7M (3)", wersjaSchemy="1-0E")
    _el(naglowek, "WariantFormularza", "3")
    _el(naglowek, "DataWytworzeniaJPK", zegar.czas_xsd_utc(wytworzenie))
    _el(naglowek, "NazwaSystemu", "Eliczydlo")
    # 1 = złożenie pierwotne, 2 = korekta okresu, za który istnieje złożenie
    # przyjęte przez urząd (`jpk.dane.zbierz`). Schema nie wymaga przy korekcie
    # żadnego innego elementu (`P_ORDZU` jest opcjonalne).
    _el(naglowek, "CelZlozenia", str(dane.cel_zlozenia), poz="P_7")
    _el(naglowek, "KodUrzedu", kod_urzedu)
    _el(naglowek, "Rok", str(rok))
    _el(naglowek, "Miesiac", str(miesiac))


def _podmiot1_osoba_fizyczna(
    root: etree._Element, nip: str, imie: str, nazwisko: str, data_urodzenia, email: str
) -> None:
    podmiot1 = etree.SubElement(root, "Podmiot1", rola="Podatnik")
    osoba = etree.SubElement(podmiot1, "OsobaFizyczna")
    _el(osoba, f"{{{_NS_ETD}}}NIP", nip)
    _el(osoba, f"{{{_NS_ETD}}}ImiePierwsze", imie)
    _el(osoba, f"{{{_NS_ETD}}}Nazwisko", nazwisko)
    _el(
        osoba,
        f"{{{_NS_ETD}}}DataUrodzenia",
        data_urodzenia.isoformat() if hasattr(data_urodzenia, "isoformat") else str(data_urodzenia),
    )
    _el(osoba, "Email", email)


def _podmiot1_osoba_niefizyczna(
    root: etree._Element, nip: str, pelna_nazwa: str, email: str
) -> None:
    """Druga gałąź `xsd:choice` w `Podmiot1` — podmiot niebędący osobą
    fizyczną.

    USTALENIE ZMIERZONE W SCHEMIE, nie przyjęte przez analogię do gałęzi
    osoby fizycznej wyżej — i to jest cała trudność tej funkcji.
    `Podmiot1` ma typ `tns:TPodmiotDowolnyBezAdresu`, a ten JEST
    ZDEFINIOWANY LOKALNIE w `JPK_V7M(3)_schemat.xsd` (nie w importowanej
    schemie `etd`) i tam rozgałęzia się tak:

        OsobaFizyczna    -> rozszerza `etd:TIdentyfikatorOsobyFizycznej2`
        OsobaNiefizyczna -> rozszerza `tns:TIdentyfikatorOsobyNiefizycznej`

    Baza gałęzi osoby fizycznej mieszka w schemie `etd`, więc jej
    `NIP`/`ImiePierwsze`/`Nazwisko`/`DataUrodzenia` są kwalifikowane
    przestrzenią `etd` (stąd prefiksy wyżej). Baza gałęzi osoby
    niefizycznej — `TIdentyfikatorOsobyNiefizycznej` — jest zadeklarowana
    W TYM SAMYM pliku co `Podmiot1`, przy `elementFormDefault="qualified"`,
    więc jej `NIP` i `PelnaNazwa` są kwalifikowane przestrzenią DOMYŚLNĄ
    dokumentu, dokładnie jak `Email`. Odruch „skoro tam był prefiks `etd`,
    to i tu" daje XML odrzucany przez walidację — dowodzi tego test
    `test_osoba_niefizyczna_ma_nip_i_pelna_nazwe_w_domyslnej_przestrzeni`.

    `PelnaNazwa` zastępuje trzy pola naraz (imię, nazwisko, data
    urodzenia); `REGON` w tej gałęzi nie występuje w ogóle, mimo że wersje
    tego typu w schemach `etd` go mają. Kolejność elementów jest kolejnością
    ze schemy: NIP, PelnaNazwa, Email."""
    podmiot1 = etree.SubElement(root, "Podmiot1", rola="Podatnik")
    osoba = etree.SubElement(podmiot1, "OsobaNiefizyczna")
    _el(osoba, "NIP", nip)
    _el(osoba, "PelnaNazwa", pelna_nazwa)
    _el(osoba, "Email", email)


def _deklaracja(root: etree._Element, dane: DaneOkresuJPK) -> None:
    deklaracja = etree.SubElement(root, "Deklaracja")
    naglowek = etree.SubElement(deklaracja, "Naglowek")
    kod = etree.SubElement(naglowek, "KodFormularzaDekl")
    kod.text = "VAT-7"
    kod.set("kodSystemowy", "VAT-7 (23)")
    kod.set("kodPodatku", "VAT")
    kod.set("rodzajZobowiazania", "Z")
    kod.set("wersjaSchemy", "1-0E")
    _el(naglowek, "WariantFormularzaDekl", "23")

    pozycje = etree.SubElement(deklaracja, "PozycjeSzczegolowe")
    if dane.k_10:
        _el(pozycje, "P_10", _zaokr_pln(dane.k_10))
    # P_11 i P_12 to jedna sekwencja schemy: P_12 (np II) występuje tylko razem z P_11.
    # K_12 jest pozycją „w tym” względem K_11 (wniosek z sumy P_37, do potwierdzenia MF),
    # a zapis wiersza (`rejestr_vat.model`)
    # wpisuje np II do obu kolumn naraz, więc K_12 ≠ 0 zawsze idzie z K_11 ≠ 0.
    if dane.k_11:
        _el(pozycje, "P_11", _zaokr_pln(dane.k_11))
        if dane.k_12:
            _el(pozycje, "P_12", _zaokr_pln(dane.k_12))
    if dane.k_13:
        _el(pozycje, "P_13", _zaokr_pln(dane.k_13))
    if dane.k_15 or dane.k_16:
        _el(pozycje, "P_15", _zaokr_pln(dane.k_15))
        _el(pozycje, "P_16", _zaokr_pln(dane.k_16))
    if dane.k_17 or dane.k_18:
        _el(pozycje, "P_17", _zaokr_pln(dane.k_17))
        _el(pozycje, "P_18", _zaokr_pln(dane.k_18))
    if dane.k_19 or dane.k_20:
        _el(pozycje, "P_19", _zaokr_pln(dane.k_19))
        _el(pozycje, "P_20", _zaokr_pln(dane.k_20))
    # P_21 (WDT) i P_22 (eksport) to pojedyncze pola opcjonalne po P_20, przed P_23.
    if dane.k_21:
        _el(pozycje, "P_21", _zaokr_pln(dane.k_21))
    if dane.k_22:
        _el(pozycje, "P_22", _zaokr_pln(dane.k_22))
    # Import usług: P_27/P_28 (usługodawca spoza UE) i P_29/P_30 (podatnik VAT
    # z UE, art. 28b) — kolejność ze schemy: po P_20, przed P_37.
    if dane.k_27 or dane.k_28:
        _el(pozycje, "P_27", _zaokr_pln(dane.k_27))
        _el(pozycje, "P_28", _zaokr_pln(dane.k_28))
    if dane.k_29 or dane.k_30:
        _el(pozycje, "P_29", _zaokr_pln(dane.k_29))
        _el(pozycje, "P_30", _zaokr_pln(dane.k_30))
    _el(pozycje, "P_37", _zaokr_pln(dane.p_37_suma_podstaw))
    _el(pozycje, "P_38", _zaokr_pln(dane.p_38_podatek_nalezny))
    if dane.p_39_nadwyzka_z_poprzedniej:
        _el(pozycje, "P_39", _zaokr_pln(dane.p_39_nadwyzka_z_poprzedniej))
    if dane.k_40 or dane.k_41:
        _el(pozycje, "P_40", _zaokr_pln(dane.k_40))
        _el(pozycje, "P_41", _zaokr_pln(dane.k_41))
    if dane.k_42 or dane.k_43:
        _el(pozycje, "P_42", _zaokr_pln(dane.k_42))
        _el(pozycje, "P_43", _zaokr_pln(dane.k_43))
    _el(pozycje, "P_48", _zaokr_pln(dane.p_48_podatek_naliczony))
    _el(pozycje, "P_51", _zaokr_pln(dane.p_51_do_zaplaty))
    if dane.p_53_nadwyzka_naliczonego:
        _el(pozycje, "P_53", _zaokr_pln(dane.p_53_nadwyzka_naliczonego))
    if dane.p_62_do_przeniesienia:
        _el(pozycje, "P_62", _zaokr_pln(dane.p_62_do_przeniesienia))

    # Pouczenia: potwierdzenie zapoznania się z pouczeniami (wartość "1")
    # — akceptowane implicite uruchomieniem polecenia wysyłki (
    # zadanie), nie jest daną wymagającą dodatkowej weryfikacji.
    _el(deklaracja, "Pouczenia", "1")


def _wiersz_sprzedazy(parent: etree._Element, wiersz: WierszSprzedazy) -> None:
    w = etree.SubElement(parent, "SprzedazWiersz")
    _el(w, "LpSprzedazy", str(wiersz.lp))
    if wiersz.kod_kraju_tin:
        _el(w, "KodKrajuNadaniaTIN", wiersz.kod_kraju_tin)
    _el(w, "NrKontrahenta", wiersz.nr_kontrahenta)
    _el(w, "NazwaKontrahenta", wiersz.nazwa_kontrahenta)
    _el(w, "DowodSprzedazy", wiersz.dowod_sprzedazy)
    _el(w, "DataWystawienia", wiersz.data_wystawienia)
    if wiersz.data_sprzedazy and wiersz.data_sprzedazy != wiersz.data_wystawienia:
        _el(w, "DataSprzedazy", wiersz.data_sprzedazy)
    if wiersz.nr_ksef:
        _el(w, "NrKSeF", wiersz.nr_ksef)
    elif wiersz.bfk:
        _el(w, "BFK", "1")
    else:
        _el(w, "OFF", "1")
    if wiersz.typ_dokumentu:
        _el(w, "TypDokumentu", wiersz.typ_dokumentu)
    for kod in wiersz.gtu:
        _el(w, f"GTU_{kod}", "1")
    if wiersz.tp:
        _el(w, "TP", "1")
    for kolumna_k in _KOLEJNOSC_K_SPRZEDAZ:
        if kolumna_k in wiersz.kwoty:
            _el(w, kolumna_k.upper(), str(wiersz.kwoty[kolumna_k]))


def _wiersz_zakupu(parent: etree._Element, wiersz: WierszZakupu) -> None:
    w = etree.SubElement(parent, "ZakupWiersz")
    _el(w, "LpZakupu", str(wiersz.lp))
    if wiersz.kod_kraju_tin:
        _el(w, "KodKrajuNadaniaTIN", wiersz.kod_kraju_tin)
    if wiersz.nr_dostawcy:
        _el(w, "NrDostawcy", wiersz.nr_dostawcy)
    _el(w, "NazwaDostawcy", wiersz.nazwa_dostawcy)
    _el(w, "DowodZakupu", wiersz.dowod_zakupu)
    _el(w, "DataZakupu", wiersz.data_zakupu)
    if wiersz.data_wplywu:
        _el(w, "DataWplywu", wiersz.data_wplywu)
    if wiersz.nr_ksef:
        _el(w, "NrKSeF", wiersz.nr_ksef)
    elif wiersz.bfk:
        _el(w, "BFK", "1")
    else:
        _el(w, "OFF", "1")
    if wiersz.dokument_zakupu:
        _el(w, "DokumentZakupu", wiersz.dokument_zakupu)
    if wiersz.imp:
        _el(w, "IMP", "1")
    if wiersz.srodek_trwaly:
        if "k_40" in wiersz.kwoty:
            _el(w, "K_40", str(wiersz.kwoty["k_40"]))
            _el(w, "K_41", str(wiersz.kwoty["k_41"]))
    else:
        if "k_42" in wiersz.kwoty:
            _el(w, "K_42", str(wiersz.kwoty["k_42"]))
            _el(w, "K_43", str(wiersz.kwoty["k_43"]))


def _ewidencja(root: etree._Element, dane: DaneOkresuJPK) -> None:
    ewidencja = etree.SubElement(root, "Ewidencja")
    for wiersz_sprzedazy in dane.sprzedaz:
        _wiersz_sprzedazy(ewidencja, wiersz_sprzedazy)
    ctrl = etree.SubElement(ewidencja, "SprzedazCtrl")
    _el(ctrl, "LiczbaWierszySprzedazy", str(len(dane.sprzedaz)))
    _el(ctrl, "PodatekNalezny", str(dane.podatek_nalezny))

    for wiersz_zakupu in dane.zakup:
        _wiersz_zakupu(ewidencja, wiersz_zakupu)
    ctrl_z = etree.SubElement(ewidencja, "ZakupCtrl")
    _el(ctrl_z, "LiczbaWierszyZakupow", str(len(dane.zakup)))
    _el(ctrl_z, "PodatekNaliczony", str(dane.podatek_naliczony))


def _zbuduj_dokument(
    dane: DaneOkresuJPK,
    kod_urzedu: str,
    wytworzenie: datetime,
    wpisz_podmiot1: Callable[[etree._Element], None],
) -> bytes:
    """Wszystko poza `Podmiot1` — czyli wszystko, co obu formom prawnym
    wychodzi identycznie.

    Wydzielone przy po to, żeby rozgałęzienie na formę prawną było
    JEDNYM elementem drzewa, a nie drugą kopią całego generatora. Kopia
    rozjeżdża się przy pierwszej zmianie w `Deklaracja` — i rozjeżdża się
    po cichu, bo obie wersje dalej walidują się wobec schemy.

    `nsmap` jest ten sam w obu gałęziach, także wtedy, gdy w dokumencie
    spółki nie ma ani jednego elementu z przestrzeni `etd`: nieużyta
    deklaracja przestrzeni nazw jest poprawna wobec schemy, a warunek na
    nią byłby drugim rozgałęzieniem po formie prawnej w miejscu, w którym
    nic to nie zmienia poza bajtami."""
    root = etree.Element("JPK", nsmap={None: _NS_MAIN, "etd": _NS_ETD})

    _naglowek_jpk(root, dane, kod_urzedu, wytworzenie)
    wpisz_podmiot1(root)
    _deklaracja(root, dane)
    _ewidencja(root, dane)

    return do_bajtow(root)


def buduj_xml(
    dane: DaneOkresuJPK,
    *,
    nip: str,
    imie: str,
    nazwisko: str,
    data_urodzenia,
    email: str,
    kod_urzedu: str,
    data_wytworzenia: datetime | None = None,
) -> bytes:
    """Zwraca gotowe do walidacji/wysyłki bajty XML (UTF-8, z deklaracją)
    dla podatnika będącego OSOBĄ FIZYCZNĄ (`Podmiot1/OsobaFizyczna`).

    Podmiot niebędący osobą fizyczną ma własną funkcję,
    `buduj_xml_osoba_niefizyczna` — nie flagę i nie opcjonalne argumenty.
    Powód jest w schemie: `Podmiot1` to `xsd:choice`, więc dwa komplety
    danych NIE są dwoma wariantami tego samego zestawu pól, tylko dwoma
    rozłącznymi zestawami. Jedna funkcja z pięcioma argumentami, z których
    połowa musi być `None`, pozwalałaby zbudować kombinację, której schema
    nie ma — i przesuwałaby wykrycie błędu z sygnatury na walidację XSD.

    `data_wytworzenia`: WSTRZYKIWANA, nie brana z zegara wewnątrz tej
    funkcji domyślnie z `zegar.teraz()` gdy `None` — do testów
    determinizmu (i do generacji "na sucho" spójnej między uruchomieniami)
    wołający MUSI podać wartość jawnie."""
    return _zbuduj_dokument(
        dane,
        kod_urzedu,
        data_wytworzenia or zegar.teraz(),
        lambda root: _podmiot1_osoba_fizyczna(root, nip, imie, nazwisko, data_urodzenia, email),
    )


def buduj_xml_osoba_niefizyczna(
    dane: DaneOkresuJPK,
    *,
    nip: str,
    pelna_nazwa: str,
    email: str,
    kod_urzedu: str,
    data_wytworzenia: datetime | None = None,
) -> bytes:
    """To samo co `buduj_xml`, ale dla podatnika niebędącego osobą
    fizyczną (spółka) — `Podmiot1/OsobaNiefizyczna`.

    Trzy dane zamiast pięciu, bo tyle ma ta gałąź schemy: NIP, pełna nazwa,
    e-mail. Reszta dokumentu (nagłówek, deklaracja, ewidencja) jest
    identyczna — spółka będąca czynnym podatnikiem VAT składa JPK_V7M na
    tych samych zasadach i w tych samych terminach co osoba fizyczna."""
    return _zbuduj_dokument(
        dane,
        kod_urzedu,
        data_wytworzenia or zegar.teraz(),
        lambda root: _podmiot1_osoba_niefizyczna(root, nip, pelna_nazwa, email),
    )


@dataclass(frozen=True)
class WynikGeneracji:
    okres: str
    sciezka_xml: Path
    dane: DaneOkresuJPK
    xml_bytes: bytes


def generuj(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    okres: str,
    *,
    data_wytworzenia: datetime | None = None,
) -> WynikGeneracji:
    """Orkiestracja pełnego łańcucha `jpk v7m --okres`: zbiera dane
    z rejestrów VAT (`jpk.dane.zbierz`, czysty
    konsument), buduje XML, waliduje wobec XSD (XML niewalidujący się
    nigdy nie wychodzi z programu —), wylicza plik w
    `20_BIEZACE/{rok}/jpk/`, zapisuje go przez `core.plik_wyniku` i persystuje wiersz
    `jpk_v7m_deklaracja`
    (ciągłość P_39 dla następnego okresu + dane dla uzgodnienia KPIR<->JPK,
    zadanie). Idempotentne na poziomie zapisu: wywołanie dla okresu
    już wygenerowanego NADPISUJE poprzedni plik i wiersz — JPK nie jest
    jeszcze wysłany (zasada storna dotyczy zaksięgowanych danych KPIR, nie
    roboczego pliku deklaracji przed wysyłką).

    Odczyt rejestrów, budowa XML, walidacja XSD i zapis wiersza są w
    JEDNEJ transakcji: plik i wiersz opisują TEN SAM snapshot rejestrów,
    a wpuszczenie między nie równoległego pisarza rozjechałoby kwoty
    P_xx w bazie z kwotami w XML-u.

    Zapis pliku idzie przez `core.plik_wyniku.zapisz_wpis_z_plikiem` i wykonuje się
    dopiero po commicie. Inaczej wycofanie transakcji zostawiałoby na
    dysku XML z danymi, których w bazie nie ma — a przy powtórnym
    generowaniu poprzedni, poprawny plik byłby już nadpisany."""
    with transakcja(conn):
        dane = jpk_dane.zbierz(conn, okres)
        wytworzenie = data_wytworzenia or zegar.teraz()

        rok_okresu, miesiac_okresu = int(okres[:4]), int(okres[5:7])

        # Kolejność walidacji configu jest umowna, ale ŚWIADOMA: najpierw
        # tanie odczyty właściwości `cfg` (bez I/O, mogą podnieść
        # `KonfiguracjaError`), dopiero potem `kod_urzedu_dla_okresu`,
        # które odpytuje `profil_podatkowy` w bazie. `test_gui_vat_jpk.py`
        # (`test_brak_konfiguracji_przy_generowaniu_v7m_...`) opiera się na
        # tym, że przy jednoczesnym braku kilku pól w config.toml to
        # `data_urodzenia` zgłasza się pierwsza — nie odwracać tej
        # kolejności bez świadomej zmiany testu.
        #
        # dokłada nad tą kolejnością JEDEN odczyt, `forma_prawna`, i
        # to jest jedyna zmiana w kolejności zgłaszania braków dla JDG:
        # gałąź osoby fizycznej niżej zachowuje swoje cztery odczyty w
        # niezmienionej kolejności. Forma prawna musi być pierwsza, bo
        # rozstrzyga, KTÓRE pola są w ogóle wymagane — komunikat „brakuje
        # [podatnik] data_urodzenia" postawiony przed nią byłby dla spółki
        # poleceniem uzupełnienia pola, którego spółka nie ma czym
        # wypełnić. Konfiguracja sprzed decyzji (bez `forma_prawna`)
        # dostaje tu odmowę z instrukcją, a nie zgadniętą gałąź JDG.
        #
        # KOLEJNOŚĆ DLA SPÓŁKI, definiowana tu po raz pierwszy i celowo
        # INNA niż dla JDG: NIP -> pełna nazwa -> e-mail. Nie jest wzięta
        # z sufitu — jest kolejnością elementów w gałęzi
        # `OsobaNiefizyczna` schemy (`NIP`, `PelnaNazwa`, `Email`), czyli
        # kotwicą zewnętrzną, a nie preferencją autora. Właściciel
        # uzupełniający config idzie wtedy tą samą trasą, którą czyta
        # generator.
        forma_prawna = cfg.forma_prawna
        nip = cfg.firma_nip

        # `partial` zamiast dwóch `if`-ów (jeden na odczyty, drugi na
        # budowę) — odczyty `cfg` MUSZĄ zostać przed `kod_urzedu_dla_
        # okresu`, a budowa XML-a musi być po nim. Rozgałęzienie po formie
        # prawnej jest dzięki temu w programie dokładnie raz.
        zbuduj: Callable[..., bytes]
        if forma_prawna == "jdg":
            zbuduj = partial(
                buduj_xml,
                nip=nip,
                imie=cfg.podatnik_imie,
                nazwisko=cfg.podatnik_nazwisko,
                data_urodzenia=cfg.podatnik_data_urodzenia,
                email=cfg.podatnik_email,
            )
        else:
            zbuduj = partial(
                buduj_xml_osoba_niefizyczna,
                nip=nip,
                pelna_nazwa=cfg.firma_nazwa,
                email=cfg.spolka_email,
            )

        kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
            cfg,
            conn,
            pierwszy_dzien_okresu=date(rok_okresu, miesiac_okresu, 1),
            ostatni_dzien_okresu=date(
                rok_okresu, miesiac_okresu, calendar.monthrange(rok_okresu, miesiac_okresu)[1]
            ),
            data_wytworzenia=wytworzenie.date(),
        )

        xml_bytes = zbuduj(dane, kod_urzedu=kod_urzedu, data_wytworzenia=wytworzenie)

        xsd_sciezka = cfg.sciezka("xsd") / "JPK_V7M(3)_schemat.xsd"
        WalidatorXSD(xsd_sciezka).waliduj_lub_wyjatek(xml_bytes)

        rok = int(okres[:4])
        katalog = cfg.sciezka("biezace") / str(rok) / "jpk"
        # Korekta idzie do OSOBNEGO pliku: plik złożenia pierwotnego jest dowodem
        # tego, co poszło do urzędu, i nie wolno go nadpisać.
        sufiks = "_korekta" if dane.cel_zlozenia == 2 else ""
        sciezka_xml = katalog / f"JPK_V7M_{okres}{sufiks}.xml"

        zapisz_wpis_z_plikiem(
            conn,
            operacja="generacja_jpk_v7m",
            encja="jpk_v7m",
            sciezka=sciezka_xml,
            bajty=xml_bytes,
            dane_po={"okres": okres, "cel_zlozenia": dane.cel_zlozenia},
        )

        conn.execute(
            """
            INSERT INTO jpk_v7m_deklaracja (
                okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny,
                p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego,
                p_62_do_przeniesienia
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (okres) DO UPDATE SET
                sciezka_xml = excluded.sciezka_xml,
                p_37_suma_podstaw = excluded.p_37_suma_podstaw,
                p_38_podatek_nalezny = excluded.p_38_podatek_nalezny,
                p_48_podatek_naliczony = excluded.p_48_podatek_naliczony,
                p_51_do_zaplaty = excluded.p_51_do_zaplaty,
                p_53_nadwyzka_naliczonego = excluded.p_53_nadwyzka_naliczonego,
                p_62_do_przeniesienia = excluded.p_62_do_przeniesienia,
                wygenerowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """,
            (
                okres,
                str(sciezka_xml),
                str(dane.p_37_suma_podstaw),
                str(dane.p_38_podatek_nalezny),
                str(dane.p_48_podatek_naliczony),
                str(dane.p_51_do_zaplaty),
                str(dane.p_53_nadwyzka_naliczonego),
                str(dane.p_62_do_przeniesienia),
            ),
        )

    return WynikGeneracji(okres=okres, sciezka_xml=sciezka_xml, dane=dane, xml_bytes=xml_bytes)
