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
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.plik_wyniku import zalegly_zapis, zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import do_bajtow
from eliczydlo.jpk.dane import (
    ZWROTY_NADWYZKI,
    DaneKwartaluV7K,
    DaneOkresuJPK,
    WierszSprzedazy,
    WierszZakupu,
    pole_deklaracji,
)
from eliczydlo.podatki import korekta as podatki_korekta
from eliczydlo.podatki import postepowania as podatki_postepowania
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
#: K_13, K_15/16, K_17/18, K_19/20, K_21, K_22, K_23..K_26 (WNT i import art. 33a),
#: potem K_27..K_30, K_31/K_32 dostawy z art. 17 ust. 1 pkt 5, a na koniec K_33 spis z natury). K_14 pominięte
#: — poza zakresem, patrz `jpk.dane`.
_KOLEJNOSC_K_SPRZEDAZ = (
    "k_10", "k_11", "k_12", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20",
    "k_21", "k_22", "k_23", "k_24", "k_25", "k_26", "k_27", "k_28", "k_29", "k_30", "k_31", "k_32", "k_33",
)

#: Kolumny korekt w `ZakupWiersz` po K_40 do K_43, w kolejności schemy.
_KOLEJNOSC_K_ZAKUPU_KOREKT = ("k_44", "k_45", "k_46", "k_47")

#: USTALENIE (nie z pamięci — wykryte walidacją XSD: `etd:TKwotaC`
#: (typ wszystkich P_xx w `Deklaracja/PozycjeSzczegolowe`) ma bazę
#: `xs:integer` — ZERO miejsc po przecinku, w odróżnieniu od `tns:TKwotowy`
#: (K_xx w `Ewidencja`, 2 miejsca po przecinku). To jest zgodne z art. 63
#: § 1 Ordynacji podatkowej, t.j. Dz.U. 2026 poz. 622: kwoty w
#: DEKLARACJACH podatkowych zaokrągla się do pełnych złotych (końcówki
#: <50 gr pomija się, >=50 gr podwyższa się — czyli zwykłe zaokrąglenie
#: "w połowie w górę"). Pole odpowiadające K_xx to groszowa suma ewidencji
#: zaokrąglona do złotego; pola łączne (P_37, P_38, P_48) i wynikowe
#: (P_51, P_53, P_62) `jpk.dane` liczy już z tych zaokrąglonych pól
#: („Suma kwot z P_...” w XSD i objaśnieniach rozporządzenia Dz.U.
#: 2019 poz. 1988).
#: Funkcje bez podkreślenia w tym module (naglowek_jpk, element,
#: kwota_deklaracji, podmiot1_*, pozycje_szczegolowe, pouczenia,
#: wiersz_*, ewidencja)
#: służą OBU wariantom rodziny JPK_VAT — miesięcznemu V7M i kwartalnemu
#: V7K (`jpk.v7k`), których nagłówki JPK, Podmiot1 i Ewidencja są
#: identyczne, różni się tylko kodSystemowy nagłówka oraz treść Deklaracji.
#: Kopiowanie ich do sąsiedniego generatora rozjeżdżałoby się po cichu przy
#: pierwszej zmianie w Ewidencja.
def kwota_deklaracji(kwota: Decimal) -> str:
    return str(pole_deklaracji(kwota))


def element(parent: etree._Element, tag: str, text: object = None, **attrib: str) -> etree._Element:
    e = etree.SubElement(parent, tag, **attrib)
    if text is not None:
        e.text = str(text)
    return e


def naglowek_jpk(
    root: etree._Element,
    dane: DaneOkresuJPK | DaneKwartaluV7K,
    kod_urzedu: str,
    wytworzenie: datetime,
    *,
    kod_systemowy: str = "JPK_V7M (3)",
) -> None:
    """Nagłówek JPK — wspólny dla V7M i V7K (`jpk.v7k` podaje swój
    `kod_systemowy`, reszta jest identyczna w obu schemach).

    `dane.okres` to miesiąc pliku ('YYYY-MM') w obu wariantach — kwartalny
    podatnik nie ma w nagłówku JPK pola kwartału, kwartał wpisuje dopiero
    deklaracja (schemat JPK_V7K(3), TNaglowek: Rok, Miesiac)."""
    rok, miesiac = (int(x) for x in dane.okres.split("-"))
    naglowek = etree.SubElement(root, "Naglowek")
    element(naglowek, "KodFormularza", "JPK_VAT", kodSystemowy=kod_systemowy, wersjaSchemy="1-0E")
    element(naglowek, "WariantFormularza", "3")
    element(naglowek, "DataWytworzeniaJPK", zegar.czas_xsd_utc(wytworzenie))
    element(naglowek, "NazwaSystemu", "Eliczydlo")
    # 1 = złożenie pierwotne, 2 = korekta okresu, za który istnieje złożenie
    # przyjęte przez urząd (`jpk.dane.zbierz`). Schema nie wymaga przy korekcie żadnego innego elementu,
    # ale program wymaga `P_ORDZU` (uzasadnienia) przy nadpłacie ponad próg z art. 81 § 2b OP (`podatki.korekta.sprawdz`).
    element(naglowek, "CelZlozenia", str(dane.cel_zlozenia), poz="P_7")
    element(naglowek, "KodUrzedu", kod_urzedu)
    element(naglowek, "Rok", str(rok))
    element(naglowek, "Miesiac", str(miesiac))


def podmiot1_osoba_fizyczna(
    root: etree._Element, nip: str, imie: str, nazwisko: str, data_urodzenia, email: str
) -> None:
    podmiot1 = etree.SubElement(root, "Podmiot1", rola="Podatnik")
    osoba = etree.SubElement(podmiot1, "OsobaFizyczna")
    element(osoba, f"{{{_NS_ETD}}}NIP", nip)
    element(osoba, f"{{{_NS_ETD}}}ImiePierwsze", imie)
    element(osoba, f"{{{_NS_ETD}}}Nazwisko", nazwisko)
    element(
        osoba,
        f"{{{_NS_ETD}}}DataUrodzenia",
        data_urodzenia.isoformat() if hasattr(data_urodzenia, "isoformat") else str(data_urodzenia),
    )
    element(osoba, "Email", email)


def podmiot1_osoba_niefizyczna(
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
    element(osoba, "NIP", nip)
    element(osoba, "PelnaNazwa", pelna_nazwa)
    element(osoba, "Email", email)


def _deklaracja(
    root: etree._Element, dane: DaneOkresuJPK, uzasadnienie: str | None = None
) -> None:
    deklaracja = etree.SubElement(root, "Deklaracja")
    naglowek = etree.SubElement(deklaracja, "Naglowek")
    kod = etree.SubElement(naglowek, "KodFormularzaDekl")
    kod.text = "VAT-7"
    kod.set("kodSystemowy", "VAT-7 (23)")
    kod.set("kodPodatku", "VAT")
    kod.set("rodzajZobowiazania", "Z")
    kod.set("wersjaSchemy", "1-0E")
    element(naglowek, "WariantFormularzaDekl", "23")

    pozycje_szczegolowe(deklaracja, dane, uzasadnienie=uzasadnienie)
    pouczenia(deklaracja)


def pozycje_szczegolowe(
    deklaracja: etree._Element, kwoty: DaneOkresuJPK, *, uzasadnienie: str | None = None
) -> None:
    """PozycjeSzczegolowe P_10..P_62 z kwot `DaneOkresuJPK` — dopisuje element
    do DOPISANEJ deklaracji. Tabela pozycji i kolejność pól są WSPÓLNE dla
    V7M i V7K (schemy różnią się tylko nagłówkiem deklaracji: VAT-7 (23) wobec
    VAT-7K (17) plus element Kwartal), więc pisze ją raz `v7m`, a `v7k`
    woła. Kwoty za kwartał podaje `jpk.dane.zbierz_kwartal` w tym samym
    typie."""
    pozycje = etree.SubElement(deklaracja, "PozycjeSzczegolowe")
    if kwoty.k_10:
        element(pozycje, "P_10", kwota_deklaracji(kwoty.k_10))
    # P_11 i P_12 to jedna sekwencja schemy: P_12 (np II) występuje tylko razem z P_11.
    # K_12 jest pozycją „w tym” względem K_11 (wniosek z sumy P_37, do potwierdzenia MF),
    # a zapis wiersza (`rejestr_vat.model`)
    # wpisuje np II do obu kolumn naraz, więc K_12 ≠ 0 zawsze idzie z K_11 ≠ 0.
    if kwoty.k_11:
        element(pozycje, "P_11", kwota_deklaracji(kwoty.k_11))
        if kwoty.k_12:
            element(pozycje, "P_12", kwota_deklaracji(kwoty.k_12))
    if kwoty.k_13:
        element(pozycje, "P_13", kwota_deklaracji(kwoty.k_13))
    if kwoty.k_15 or kwoty.k_16:
        element(pozycje, "P_15", kwota_deklaracji(kwoty.k_15))
        element(pozycje, "P_16", kwota_deklaracji(kwoty.k_16))
    if kwoty.k_17 or kwoty.k_18:
        element(pozycje, "P_17", kwota_deklaracji(kwoty.k_17))
        element(pozycje, "P_18", kwota_deklaracji(kwoty.k_18))
    if kwoty.k_19 or kwoty.k_20:
        element(pozycje, "P_19", kwota_deklaracji(kwoty.k_19))
        element(pozycje, "P_20", kwota_deklaracji(kwoty.k_20))
    # P_21 (WDT) i P_22 (eksport) to pojedyncze pola opcjonalne po P_20, przed P_23.
    if kwoty.k_21:
        element(pozycje, "P_21", kwota_deklaracji(kwoty.k_21))
    if kwoty.k_22:
        element(pozycje, "P_22", kwota_deklaracji(kwoty.k_22))
    # WNT (P_23/P_24) i import towarów z art. 33a (P_25/P_26): po P_22, przed P_27.
    if kwoty.k_23 or kwoty.k_24:
        element(pozycje, "P_23", kwota_deklaracji(kwoty.k_23))
        element(pozycje, "P_24", kwota_deklaracji(kwoty.k_24))
    if kwoty.k_25 or kwoty.k_26:
        element(pozycje, "P_25", kwota_deklaracji(kwoty.k_25))
        element(pozycje, "P_26", kwota_deklaracji(kwoty.k_26))
    # Import usług: P_27/P_28 (usługodawca spoza UE) i P_29/P_30 (podatnik VAT
    # z UE, art. 28b) — kolejność ze schemy: po P_20, przed P_37.
    if kwoty.k_27 or kwoty.k_28:
        element(pozycje, "P_27", kwota_deklaracji(kwoty.k_27))
        element(pozycje, "P_28", kwota_deklaracji(kwoty.k_28))
    if kwoty.k_29 or kwoty.k_30:
        element(pozycje, "P_29", kwota_deklaracji(kwoty.k_29))
        element(pozycje, "P_30", kwota_deklaracji(kwoty.k_30))
    # Dostawa z art. 17 ust. 1 pkt 5 (nabywca rozlicza VAT): P_31/P_32 po P_30, przed P_33 (kolejność ze schemy).
    if kwoty.k_31 or kwoty.k_32:
        element(pozycje, "P_31", kwota_deklaracji(kwoty.k_31))
        element(pozycje, "P_32", kwota_deklaracji(kwoty.k_32))
    # P_33 po P_32, przed P_37 (kolejność ze schemy). Pojawia się tylko w okresie zakończenia
    # działalności, gdy spis z natury niesie podatek należny (art. 14 ust. 5 ustawy o VAT).
    if kwoty.p_33:
        element(pozycje, "P_33", kwota_deklaracji(kwoty.p_33))
    element(pozycje, "P_37", kwota_deklaracji(kwoty.p_37_suma_podstaw))
    element(pozycje, "P_38", kwota_deklaracji(kwoty.p_38_podatek_nalezny))
    if kwoty.p_39:
        element(pozycje, "P_39", kwota_deklaracji(kwoty.p_39))
    if kwoty.k_40 or kwoty.k_41:
        element(pozycje, "P_40", kwota_deklaracji(kwoty.k_40))
        element(pozycje, "P_41", kwota_deklaracji(kwoty.k_41))
    if kwoty.k_42 or kwoty.k_43:
        element(pozycje, "P_42", kwota_deklaracji(kwoty.k_42))
        element(pozycje, "P_43", kwota_deklaracji(kwoty.k_43))
    # P_44 do P_47: korekty z K_44 do K_47 (art. 91 ust. 7a, art. 89b). P_46 jest ≤ 0 w
    # schemie, P_47 ≥ 0; tak wychodzi z ich źródeł.
    if kwoty.k_44:
        element(pozycje, "P_44", kwota_deklaracji(kwoty.k_44))
    if kwoty.k_45:
        element(pozycje, "P_45", kwota_deklaracji(kwoty.k_45))
    if kwoty.k_46:
        element(pozycje, "P_46", kwota_deklaracji(kwoty.k_46))
    if kwoty.k_47:
        element(pozycje, "P_47", kwota_deklaracji(kwoty.k_47))
    element(pozycje, "P_48", kwota_deklaracji(kwoty.p_48_podatek_naliczony))
    element(pozycje, "P_51", kwota_deklaracji(kwoty.p_51_do_zaplaty))
    if kwoty.p_53_nadwyzka_naliczonego:
        element(pozycje, "P_53", kwota_deklaracji(kwoty.p_53_nadwyzka_naliczonego))
    if kwoty.zwrot_termin is not None and kwoty.p_54_zwrot:
        # P_54 i jedno z P_55, P_56, P_58 to jedna sekwencja schemy: pole terminu zwrotu
        # idzie za kwotą, a z wyboru wynika, które z nich.
        element(pozycje, "P_54", kwota_deklaracji(kwoty.p_54_zwrot))
        element(pozycje, ZWROTY_NADWYZKI[kwoty.zwrot_termin], "1")
    if kwoty.p_62_do_przeniesienia:
        element(pozycje, "P_62", kwota_deklaracji(kwoty.p_62_do_przeniesienia))
    # P_63 do P_66 program nie wypełnia. P_67 (obniżenie z art. 108d) stoi w schemie po P_62 i przed P_68.
    if kwoty.obnizenie_108d:
        element(pozycje, "P_67", "1")
    # P_68 i P_69 (po P_67, przed P_ORDZU): korekta podstawy i podatku z ulgi art. 89a ust. 1. Schema
    # trzyma oba razem, a w okresie bez ulgi ich nie ma.
    if kwoty.korekty_89a_w_okresie:
        element(pozycje, "P_68", kwota_deklaracji(kwoty.p_68_korekta_podstawy))
        element(pozycje, "P_69", kwota_deklaracji(kwoty.p_69_korekta_podatku))
    # P_ORDZU to ostatni element sekwencji PozycjeSzczegolowe w schemie (po P_68 i P_69).
    # Uzasadnienie korekty idzie tu, a nie tylko do bazy: urząd ma je dostać w pliku.
    if uzasadnienie is not None:
        element(pozycje, "P_ORDZU", uzasadnienie)


def pouczenia(deklaracja: etree._Element) -> None:
    """Element `Pouczenia` deklaracji (wartość "1") — wspólny dla V7M i V7K.
    Potwierdzenie zapoznania się z pouczeniami jest akceptowane implicite
    uruchomieniem polecenia wysyłki, nie jest daną wymagającą dodatkowej
    weryfikacji. Sekwencja schemy każe mu iść po `PozycjeSzczegolowe`, więc
    wołający dopisuje pozycje przed nim."""
    element(deklaracja, "Pouczenia", "1")


def _znacznik_bez_ksef(znacznik: str | None, dowod: str) -> str:
    """Element wyboru `OFF|BFK|DI` dla dowodu bez numeru KSeF. Brak znacznika to brak danych:
    program nie zgaduje, czy dowód jest fakturą spoza KSeF, więc JPK nie powstaje."""
    if znacznik is None:
        raise NieprawidloweDaneError(
            f"Dowód {dowod} nie ma numeru KSeF ani oznaczenia spoza KSeF (BFK, OFF albo DI), "
            "więc JPK nie powstaje. Uzupełnij numer KSeF albo tryb dokumentu.",
            kod="jpk.brak_znacznika_dowodu",
        )
    return znacznik


def wiersz_sprzedazy(parent: etree._Element, wiersz: WierszSprzedazy) -> None:
    w = etree.SubElement(parent, "SprzedazWiersz")
    element(w, "LpSprzedazy", str(wiersz.lp))
    if wiersz.kod_kraju_tin:
        element(w, "KodKrajuNadaniaTIN", wiersz.kod_kraju_tin)
    element(w, "NrKontrahenta", wiersz.nr_kontrahenta)
    element(w, "NazwaKontrahenta", wiersz.nazwa_kontrahenta)
    element(w, "DowodSprzedazy", wiersz.dowod_sprzedazy)
    element(w, "DataWystawienia", wiersz.data_wystawienia)
    if wiersz.data_sprzedazy and wiersz.data_sprzedazy != wiersz.data_wystawienia:
        element(w, "DataSprzedazy", wiersz.data_sprzedazy)
    if wiersz.nr_ksef:
        element(w, "NrKSeF", wiersz.nr_ksef)
    else:
        element(w, _znacznik_bez_ksef(wiersz.znacznik, wiersz.dowod_sprzedazy), "1")
    if wiersz.typ_dokumentu:
        element(w, "TypDokumentu", wiersz.typ_dokumentu)
    for kod in wiersz.gtu:
        element(w, f"GTU_{kod}", "1")
    # Sekwencja procedur w schemie: WSTO_EE przed TP.
    if wiersz.wsto_ee:
        element(w, "WSTO_EE", "1")
    if wiersz.tp:
        element(w, "TP", "1")
    # Korekta art. 89a: znacznik, po nim termin (ulga) albo dzień zapłaty (zwrot). Kolejność jak w schemie,
    # po sekwencji procedur, przed K_10.
    if wiersz.termin_platnosci is not None:
        element(w, "KorektaPodstawyOpodt", "1")
        element(w, "TerminPlatnosci", wiersz.termin_platnosci)
    elif wiersz.data_zaplaty is not None:
        element(w, "KorektaPodstawyOpodt", "1")
        element(w, "DataZaplaty", wiersz.data_zaplaty)
    for kolumna_k in _KOLEJNOSC_K_SPRZEDAZ:
        if kolumna_k in wiersz.kwoty:
            element(w, kolumna_k.upper(), str(wiersz.kwoty[kolumna_k]))


def wiersz_zakupu(parent: etree._Element, wiersz: WierszZakupu) -> None:
    # NrDostawcy jest wymagany w XSD (ZakupWiersz, bez minOccurs). Brak numeru to brak danych:
    # program nie wpisuje wypełniacza w polu, które trafia do urzędu.
    nr_dostawcy = (wiersz.nr_dostawcy or "").strip()
    if not nr_dostawcy:
        raise NieprawidloweDaneError(
            f"Zakup {wiersz.dowod_zakupu} od {wiersz.nazwa_dostawcy} nie ma numeru dostawcy, "
            "a schema JPK go wymaga (NrDostawcy). JPK nie powstaje: uzupełnij numer dostawcy "
            "w danych tego dowodu zakupu.",
            kod="jpk.brak_nr_dostawcy",
        )
    w = etree.SubElement(parent, "ZakupWiersz")
    element(w, "LpZakupu", str(wiersz.lp))
    if wiersz.kod_kraju_tin:
        element(w, "KodKrajuNadaniaTIN", wiersz.kod_kraju_tin)
    element(w, "NrDostawcy", nr_dostawcy)
    element(w, "NazwaDostawcy", wiersz.nazwa_dostawcy)
    element(w, "DowodZakupu", wiersz.dowod_zakupu)
    element(w, "DataZakupu", wiersz.data_zakupu)
    if wiersz.data_wplywu:
        element(w, "DataWplywu", wiersz.data_wplywu)
    if wiersz.nr_ksef:
        element(w, "NrKSeF", wiersz.nr_ksef)
    else:
        element(w, _znacznik_bez_ksef(wiersz.znacznik, wiersz.dowod_zakupu), "1")
    if wiersz.dokument_zakupu:
        element(w, "DokumentZakupu", wiersz.dokument_zakupu)
    if wiersz.imp:
        element(w, "IMP", "1")
    if wiersz.srodek_trwaly:
        if "k_40" in wiersz.kwoty:
            element(w, "K_40", str(wiersz.kwoty["k_40"]))
            element(w, "K_41", str(wiersz.kwoty["k_41"]))
    else:
        if "k_42" in wiersz.kwoty:
            element(w, "K_42", str(wiersz.kwoty["k_42"]))
            element(w, "K_43", str(wiersz.kwoty["k_43"]))
    # Wiersz korekty niesie tylko K_44 do K_47 (bez K_40 do K_43 tej faktury, bo jej VAT
    # był już w okresie zakupu).
    for kolumna_k in _KOLEJNOSC_K_ZAKUPU_KOREKT:
        if kolumna_k in wiersz.kwoty:
            element(w, kolumna_k.upper(), str(wiersz.kwoty[kolumna_k]))


def ewidencja(root: etree._Element, dane: DaneOkresuJPK) -> None:
    ewidencja = etree.SubElement(root, "Ewidencja")
    for wiersz in dane.sprzedaz:
        wiersz_sprzedazy(ewidencja, wiersz)
    ctrl = etree.SubElement(ewidencja, "SprzedazCtrl")
    element(ctrl, "LiczbaWierszySprzedazy", str(len(dane.sprzedaz)))
    element(ctrl, "PodatekNalezny", str(dane.podatek_nalezny))

    for wiersz_z in dane.zakup:
        wiersz_zakupu(ewidencja, wiersz_z)
    ctrl_z = etree.SubElement(ewidencja, "ZakupCtrl")
    element(ctrl_z, "LiczbaWierszyZakupow", str(len(dane.zakup)))
    element(ctrl_z, "PodatekNaliczony", str(dane.podatek_naliczony))


def _zbuduj_dokument(
    dane: DaneOkresuJPK,
    kod_urzedu: str,
    wytworzenie: datetime,
    wpisz_podmiot1: Callable[[etree._Element], None],
    uzasadnienie: str | None = None,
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

    naglowek_jpk(root, dane, kod_urzedu, wytworzenie)
    wpisz_podmiot1(root)
    _deklaracja(root, dane, uzasadnienie)
    ewidencja(root, dane)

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
    uzasadnienie: str | None = None,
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
        lambda root: podmiot1_osoba_fizyczna(root, nip, imie, nazwisko, data_urodzenia, email),
        uzasadnienie=uzasadnienie,
    )


def buduj_xml_osoba_niefizyczna(
    dane: DaneOkresuJPK,
    *,
    nip: str,
    pelna_nazwa: str,
    email: str,
    kod_urzedu: str,
    data_wytworzenia: datetime | None = None,
    uzasadnienie: str | None = None,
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
        lambda root: podmiot1_osoba_niefizyczna(root, nip, pelna_nazwa, email),
        uzasadnienie=uzasadnienie,
    )


@dataclass(frozen=True)
class WynikGeneracji:
    okres: str
    sciezka_xml: Path
    dane: DaneOkresuJPK
    xml_bytes: bytes


def budowniczy_xml(cfg: Konfiguracja) -> Callable[..., bytes]:
    """Budowniczy XML dla formy prawnej z configu: osoba fizyczna (JDG) albo spółka.
    Odczyty `cfg` idą w kolejności, której pilnują testy braków konfiguracji: forma prawna pierwsza,
    potem pola podatnika albo spółki. Rozgałęzienie po formie prawnej jest w programie w tym jednym miejscu."""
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


def kod_urzedu_okresu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, data_wytworzenia: date) -> str:
    """Kod urzędu za miesiąc `okres` z profilu podatkowego na dzień wytworzenia (wspólne dla V7M i V7K)."""
    rok_okresu, miesiac_okresu = int(okres[:4]), int(okres[5:7])
    return podatki_profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=date(rok_okresu, miesiac_okresu, 1),
        ostatni_dzien_okresu=date(
            rok_okresu, miesiac_okresu, calendar.monthrange(rok_okresu, miesiac_okresu)[1]
        ),
        data_wytworzenia=data_wytworzenia,
    )


def czas_wytworzenia_z_pliku(xml_bytes: bytes) -> datetime:
    """Moment z `DataWytworzeniaJPK` pliku jako czas lokalny programu, czyli jak `zegar.teraz()`
    przy generowaniu. Zapis ma sekundy i końcówkę `Z`, więc ten sam moment daje ten sam nagłówek."""
    tekst = etree.fromstring(xml_bytes).find(".//{*}DataWytworzeniaJPK").text
    return datetime.strptime(tekst, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).astimezone()


def uzasadnienie_z_pliku(xml_bytes: bytes) -> str | None:
    """Uzasadnienie korekty (P_ORDZU) z pliku albo None. To tekst użytkownika, a nie dana z rejestrów, więc
    kontrola zgodności bierze go z pliku; inaczej każda korekta z uzasadnieniem byłaby „nieaktualna”."""
    pole = etree.fromstring(xml_bytes).find(".//{*}P_ORDZU")
    return None if pole is None else pole.text


def xml_okresu(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    okres: str,
    *,
    korekty: jpk_dane.KorektyZakupu,
    data_wytworzenia: datetime,
    zwrot_termin: str | None,
    uzasadnienie: str | None,
) -> bytes:
    """Bajty JPK_V7M, jakie `generuj` zapisałby z obecnych danych, bez zapisu pliku i wiersza.
    Wysyłka porównuje nimi plik na dysku, żeby nie wysłać deklaracji sprzed zmiany ewidencji (C119#1)."""
    dane = jpk_dane.zbierz(conn, okres, cfg=cfg, korekty=korekty, zwrot_termin=zwrot_termin)
    return budowniczy_xml(cfg)(
        dane,
        kod_urzedu=kod_urzedu_okresu(cfg, conn, okres, data_wytworzenia.date()),
        data_wytworzenia=data_wytworzenia,
        uzasadnienie=uzasadnienie,
    )


def sciezka_korekty(conn: sqlite3.Connection, katalog: Path, rodzaj: str, okres: str) -> Path:
    """Plik korekty okresu: pierwszy wolny z nazw `_korekta`, `_korekta2`, `_korekta3`, ...

    Każda korekta to osobna wysyłka z własnym UPO, a plik już zapisanej korekty jest dowodem
    tego, co poszło do urzędu. Dlatego nazwa wybierana jest tak, żeby nie nadpisać żadnego
    istniejącego pliku. Zajęta jest też nazwa, pod którą czeka zapis w `plik_oczekujacy` (druga
    korekta w tej samej transakcji): jej bajty jeszcze nie leżą na dysku, a zapis by je nadpisał.
    Sufiks niesie też UPO tej korekty (`uslugi.jpk.nazwa_upo`)."""
    numer = 1
    while True:
        sufiks = "_korekta" if numer == 1 else f"_korekta{numer}"
        sciezka = katalog / f"{rodzaj}_{okres}{sufiks}.xml"
        if not sciezka.exists() and not zalegly_zapis(conn, sciezka):
            return sciezka
        numer += 1


def wyslano_na_prod(conn: sqlite3.Connection, tabela_prob: str, okres: str) -> bool:
    """Czy za `okres` była choć jedna próba wysyłki na bramkę produkcyjną (przyjęta, odrzucona albo nierozstrzygnięta).
    `tabela_prob` to `proba_wysylki_jpk` (V7M) albo `proba_wysylki_jpk_v7k` (V7K) — nazwy ze stałych generatorów."""
    return (
        conn.execute(f"SELECT 1 FROM {tabela_prob} WHERE okres = ? AND srodowisko = 'prod' LIMIT 1", (okres,)).fetchone()
        is not None
    )


def sciezka_pierwotnego(katalog: Path, rodzaj: str, okres: str, *, wyslany: bool) -> Path:
    """Plik złożenia pierwotnego okresu. Dopóki nic z tego okresu nie poszło na bramkę produkcyjną, generacja
    nadpisuje ten sam plik (podgląd i poprawki przed wysyłką). Gdy coś poszło, a złożenia nie ma (próba
    nierozstrzygnięta albo odrzucona), plik wysłany jest dowodem, więc nowa generacja dostaje wolną nazwę
    `_ponownie`, `_ponownie2`, ... i nie nadpisuje niczego."""
    sciezka = katalog / f"{rodzaj}_{okres}.xml"
    if not wyslany or not sciezka.exists():
        return sciezka
    numer = 1
    while True:
        sufiks = "_ponownie" if numer == 1 else f"_ponownie{numer}"
        kandydat = katalog / f"{rodzaj}_{okres}{sufiks}.xml"
        if not kandydat.exists():
            return kandydat
        numer += 1


def generuj(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    okres: str,
    *,
    korekty: jpk_dane.KorektyZakupu = jpk_dane.BRAK_KOREKT,
    data_wytworzenia: datetime | None = None,
    zwrot_termin: str | None = None,
    uzasadnienie: str | None = None,
) -> WynikGeneracji:
    """Orkiestracja pełnego łańcucha `jpk v7m --okres`: zbiera dane
    z rejestrów VAT (`jpk.dane.zbierz`, czysty
    konsument), buduje XML, waliduje wobec XSD (XML niewalidujący się
    nigdy nie wychodzi z programu —), wylicza plik w
    zapisuje go przez `core.plik_wyniku` i persystuje wiersz
    `jpk_v7m_deklaracja`
    (ciągłość P_39 dla następnego okresu + dane dla uzgodnienia KPIR<->JPK,
    zadanie). Idempotentne na poziomie zapisu: wywołanie dla okresu
    już wygenerowanego NADPISUJE poprzedni plik i wiersz, dopóki nic z tego
    okresu nie poszło na bramkę produkcyjną. Po wysyłce plik jest dowodem
    (`sciezka_pierwotnego`, `sciezka_korekty`) i nie jest nadpisywany.

    Odczyt rejestrów, budowa XML, walidacja XSD i zapis wiersza są w
    JEDNEJ transakcji: plik i wiersz opisują TEN SAM snapshot rejestrów,
    a wpuszczenie między nie równoległego pisarza rozjechałoby kwoty
    P_xx w bazie z kwotami w XML-u.

    Zapis pliku idzie przez `core.plik_wyniku.zapisz_wpis_z_plikiem` i wykonuje się
    dopiero po commicie. Inaczej wycofanie transakcji zostawiałoby na
    dysku XML z danymi, których w bazie nie ma — a przy powtórnym
    generowaniu poprzedni, poprawny plik byłby już nadpisany."""
    with transakcja(conn):
        dane = jpk_dane.zbierz(conn, okres, cfg=cfg, korekty=korekty, zwrot_termin=zwrot_termin)
        # Odmowa stawek stoi przed plikiem i przed wierszem, więc nie zostaje ani plik, ani wiersz.
        jpk_dane.wymagaj_stawek_krajowych(dane.odmowy_pozycji, okres, skutek="Nic nie zapisano")
        # Deklaracja V7M niesie P_39. Bez niego odmowa przed plikiem i przed wierszem w bazie.
        dane.wymagaj_p_39()
        wytworzenie = data_wytworzenia or zegar.teraz()
        podatki_postepowania.sprawdz_korekty(
            conn,
            deklaracja="JPK_V7M",
            okres_od=okres,
            okres_do=okres,
            cel_zlozenia=dane.cel_zlozenia,
            na_dzien=wytworzenie.date(),
        )
        nadplata = (
            jpk_dane.nadplata_korekty(conn, okres, dane.p_51_do_zaplaty) if dane.cel_zlozenia == 2 else Decimal(0)
        )
        tekst_uzasadnienia = podatki_korekta.sprawdz(
            cel_zlozenia=dane.cel_zlozenia,
            nadplata=nadplata,
            uzasadnienie=uzasadnienie,
            na_dzien=wytworzenie.date(),
        )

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
        zbuduj = budowniczy_xml(cfg)
        kod_urzedu = kod_urzedu_okresu(cfg, conn, okres, wytworzenie.date())

        xml_bytes = zbuduj(
            dane, kod_urzedu=kod_urzedu, data_wytworzenia=wytworzenie, uzasadnienie=tekst_uzasadnienia
        )

        xsd_sciezka = cfg.sciezka("xsd") / "JPK_V7M(3)_schemat.xsd"
        WalidatorXSD(xsd_sciezka).waliduj_lub_wyjatek(xml_bytes)

        rok = int(okres[:4])
        katalog = cfg.sciezka("biezace") / str(rok) / "jpk"
        # Korekta idzie do OSOBNEGO pliku: plik złożenia pierwotnego jest dowodem
        # tego, co poszło do urzędu, i nie wolno go nadpisać. Kolejna korekta tego samego
        # okresu dostaje następny wolny numer, bo poprzednia korekta też jest już dowodem.
        sciezka_xml = (
            sciezka_korekty(conn, katalog, "JPK_V7M", okres)
            if dane.cel_zlozenia == 2
            else sciezka_pierwotnego(
                katalog, "JPK_V7M", okres, wyslany=wyslano_na_prod(conn, "proba_wysylki_jpk", okres)
            )
        )

        if tekst_uzasadnienia is not None:
            podatki_korekta.zapisz(
                conn,
                rodzaj="JPK_V7M",
                okres=okres,
                nadplata=nadplata,
                uzasadnienie=tekst_uzasadnienia,
            )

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
                p_62_do_przeniesienia, p_54_zwrot, zwrot_termin
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (okres) DO UPDATE SET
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
                str(sciezka_xml),
                str(dane.p_37_suma_podstaw),
                str(dane.p_38_podatek_nalezny),
                str(dane.p_48_podatek_naliczony),
                str(dane.p_51_do_zaplaty),
                str(dane.p_53_nadwyzka_naliczonego),
                str(dane.p_62_do_przeniesienia),
                str(dane.p_54_zwrot) if dane.zwrot_termin is not None else None,
                dane.zwrot_termin,
            ),
        )

    return WynikGeneracji(okres=okres, sciezka_xml=sciezka_xml, dane=dane, xml_bytes=xml_bytes)
