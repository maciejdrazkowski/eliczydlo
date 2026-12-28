"""Generator XML JPK_ST(1) — ewidencja środków trwałych i WNiP.

## Dlaczego ten plik w ogóle istnieje

Przesyłanie ewidencji środków trwałych jest roczne: plik składa się po
zakończeniu roku podatkowego, w terminie do upływu terminu złożenia zeznania
(art. 24a ust. 1e pkt 1 ustawy o PIT), czyli razem z JPK_PKPiR. Za który rok plik
jest obowiązkowy, mówi art. 66 ust. 1 ustawy zmieniającej (Dz.U. 2021 poz. 2105):
od roku 2026 dla podatnika składającego JPK_V7M, od roku 2027 dla pozostałych.
To rozstrzyga `uslugi.skrzynka._termin_jpk_kpir`, nie ten moduł.

Struktura: `JPK_ST(1)`, `wersjaSchemy="1-2"`, wariant 1, namespace
`http://jpk.mf.gov.pl/wzor/2024/11/26/11262/` (jeszcze inny niż
`jpk/pkpir.py` i `jpk/v7m.py` — każda struktura JPK ma własny; nie
kopiować stałych między plikami). Importuje te same dwie schemy
pomocnicze co `JPK_PKPiR(3)` (`StrukturyDanych_v10-0E`,
`KodyUrzedowSkarbowych_v8-0E`), które leżą już w `eliczydlo/core/schematy_xsd/` — więc
rezolucja importów jest lokalna i offline, bez pobierania czegokolwiek
(patrz `core/xsd.py`, `uri_mapper=`).

## Ten sam wzorzec co `jpk/pkpir.py`

Drzewo `lxml.etree`, `data_wytworzenia` WSTRZYKIWANA parametrem (nigdy
zegar wewnątrz generatora), walidacja wobec prawdziwej schemy przez
`core.xsd.WalidatorXSD` w `generuj` — XML niewalidujący się nigdy nie
wychodzi z programu. Determinizm: dwa wywołania z tymi samymi danymi i
tą samą `data_wytworzenia` dają bajt w bajt ten sam XML (kolejność
wierszy = `ORDER BY data_przyjecia, id`).

`jpk` jest CZYSTYM KONSUMENTEM: `zbierz` czyta `srodek_trwaly` i
`odpis_amortyzacyjny` wprost SQL-em, nigdy nic nie zapisuje.

 dodaje jedną zależność do tego (ten sam dodatek co w `jpk/pkpir.py`,
z tym samym uzasadnieniem): `podatki.profil` (odczyt) — `KodUrzedu` w
nagłówku musi znać stan podatnika w czasie, którego bez `podatki.profil
.kod_urzedu_dla_okresu` nie da się rozstrzygnąć. Patrz `generuj` niżej.

## Czego ewidencja nie miała i skąd to teraz bierze

Schema wymaga trzech danych, których tabela `srodek_trwaly` (migracja
0003) nie zbierała — dodała je migracja 0022, jako kolumny NULL-owalne:

* **G_2 albo G_3 — data nabycia.** To NIE jest data przyjęcia do
  używania (G_4), którą tabela trzyma od początku. Sprzęt kupiony 20
  grudnia i wprowadzony do ewidencji 2 stycznia ma dwie różne daty.
* **G_6 — sposób nabycia** (`TNabycia`: S umowa sprzedaży / D darowizna
  / N wkład niepieniężny / W wytworzenie / F faktura VAT / I inne).
  Wymagany, bez wartości domyślnej w schemie.
* **wybór między G_2 a G_3** — czy składnik jest środkiem trwałym, czy
  wartością niematerialną i prawną. Schema stawia tu `xsd:choice`: nie
  da się wypełnić obu ani żadnego. Program trzymał oba rodzaje w jednej
  tabeli, nie zapisując, który to który.

Środek przyjęty przed migracją 0022 ma tam NULL. Generator wtedy
ODMAWIA (`jpk.brak_danych_srodka_trwalego`) i mówi, którego środka
brakuje oraz jakim poleceniem go uzupełnić. Nie zgaduje: „pewnie kupione
tego samego dnia, co przyjęte" i „pewnie faktura" to wymyślanie treści
deklaracji składanej do urzędu — ta sama zasada, co
`jpk.brak_adresu_kontrahenta` w `jpk/pkpir.py`.

## G_18–G_20 — wykreślenie z ewidencji (dodane wraz ze zbyciem)

Sprawdzone u źródła w `JPK_ST(1)_v1-2.xsd`: G_18/G_19/G_20 i
opakowujący je element `KSeF` (G_21) leżą w JEDNYM `xsd:sequence
minOccurs="0"` — cała trójka G_18/G_19/G_20 jest więc „wszystko albo
nic": albo żadnego z nich w pliku (środek, który nie został zbyty), albo
wszystkie trzy naraz (`KSeF`/G_21 ma własne, dodatkowe `minOccurs="0"`
WEWNĄTRZ tej sekwencji, więc jest opcjonalny nawet przy zbyciu).

Migracja 0024 dołożyła do `srodek_trwaly` kolumny `data_zbycia`,
`przyczyna_zbycia`, `dokument_zbycia` — zapisuje je
`kpir.srodki_trwale.zbadz_skladnik`. Generator wypełnia nimi G_18 (data),
G_19 (przyczyna — kod `TWykreslenie`: S/X/K/D/N/I, TE SAME kody co w
kolumnie `przyczyna_zbycia`, bez tłumaczenia) i G_20 (numer dokumentu)
dla środków, których `data_zbycia` przypada do 31 grudnia roku pliku
(zbycie w następnym roku wykazuje dopiero plik tego roku). Dla pozostałych ta
trójka jest w XML-u NIEOBECNA (opcjonalna sekwencja), nie pusta.

* **G_21 (numer KSeF dokumentu zbycia) NIE jest wypełniany.**
  `srodek_trwaly` nie trzyma numeru KSeF zbycia: `kpir_wpis_zbycia_id`
  wskazuje na wpis KPiR, nie na fakturę ani na `nr_ksef` z
  `proba_wysylki_ksef`. Dociągnięcie go wymagałoby wieloetapowego joina
  przez fakturowanie i wysyłki KSeF — to osobna, świadoma zmiana poza
  zakresem tego generatora. Pole jest opcjonalne w schemie, więc program
  je po prostu pomija zamiast zgadywać.

## Czego ten generator NIE robi

* **Nie wypełnia G_13, G_16, G_17** (zaktualizowana wartość początkowa,
  zaktualizowane odpisy, zmiana wartości początkowej). Wszystkie
  opcjonalne; program nie zna aktualizacji wyceny.
* **G_10 to stawka bazowa środka, G_11 to stawka roku zmiany** (art. 22i
  ust. 9 PIT). G_11 jest w pliku tylko za rok, w którym stawka została
  zmieniona; poza tym rokiem pola nie ma.
* **G_22 (reklasyfikacja) zawsze `2` — NIE.** To jest wartość domyślna
  schemy i jedyna, którą program potrafi uzasadnić: reklasyfikacji
  środka trwałego nie prowadzi.
* **Nie zgaduje metody amortyzacji spoza trzech, które program przyjmuje.**
  Liniowa, degresywna i jednorazowa (CHECK z migracji 0124) trafiają do G_9
  jako `L`, `D` i `J`. Inna wartość w bazie kończy się odmową zamiast
  zgadywania kodu ze słownika `TMetodaAmortyzacji`.
"""

from __future__ import annotations

from eliczydlo.bledy import VatJpkError
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.core import zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import do_bajtow
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.podatki import amortyzacja_stawki
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import profil as podatki_profil

#: targetNamespace `JPK_ST(1)_v1-2.xsd` — INNY niż JPK_PKPiR(3)
#: ("http://jpk.mf.gov.pl/wzor/2024/10/30/10302/") i niż JPK_V7M(3).
_NS_MAIN = "http://jpk.mf.gov.pl/wzor/2024/11/26/11262/"

#: Ta sama wersja typów dziedzinowych co w `JPK_PKPiR(3)` (2022/01/05) —
#: zweryfikowane wprost z nagłówka `JPK_ST(1)_v1-2.xsd` (`xmlns:etd=`).
_NS_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/"

_ZERO = Decimal("0")
_GROSZ = Decimal("0.01")

#: `TZnacznikST` — 2 = ewidencja dla podmiotów prowadzących PKPiR. Jedyna
#: wartość, jaką ten generator wytwarza: wariant ryczałtu (1, EWP) odmawia
#: `_wymagaj_pkpir`, bo jego treści program nie zna.
ZNACZNIK_PKPIR = "2"

#: `forma_opodatkowania` z `podatki.profil`, która idzie do wariantu EWP (ZnacznikST=1).
_FORMA_RYCZALT = "ryczalt"

#: `srodek_trwaly.metoda_amortyzacji` -> `TMetodaAmortyzacji` (G_9).
#: Klucze to wartości CHECK z migracji 0124, wartości to kody słownika
#: `TMetodaAmortyzacji` w `JPK_ST(1)_v1-2.xsd`: D degresywna, L liniowa,
#: J jednorazowa.
_METODY_AMORTYZACJI = {"liniowa": "L", "degresywna": "D", "jednorazowa": "J"}

#: `srodek_trwaly.rodzaj_skladnika` -> nazwa elementu z `xsd:choice`.
_ELEMENT_DATY_NABYCIA = {"srodek_trwaly": "G_2", "wnip": "G_3"}

#: `TWykreslenie` (G_19) — te same kody, co w CHECK migracji 0024 na
#: `srodek_trwaly.przyczyna_zbycia`; sprawdzane tu ponownie defensywnie,
#: na wypadek gdyby CHECK obszedł ktoś tak jak w
#: `test_metoda_spoza_przyjmowanych_konczy_sie_odmowa`.
_KODY_WYKRESLENIA = frozenset({"S", "X", "K", "D", "N", "I"})


def _dec(wartosc: object) -> Decimal:
    if wartosc is None:
        return _ZERO
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


@dataclass(frozen=True)
class WierszST:
    """Jeden wiersz ewidencji (`PKPIR/Wiersz` w schemie). Pola nazwane
    dziedzinowo, nie `G_xx` — mapowanie na numery schemy jest w
    `_wiersz` i tylko tam."""

    lp: int
    srodek_trwaly_id: int
    rodzaj_skladnika: str  # 'srodek_trwaly' -> G_2, 'wnip' -> G_3
    data_nabycia: str
    data_przyjecia: str
    dokument_przyjecia: str | None
    sposob_nabycia: str
    nazwa: str
    kst: str | None
    metoda_amortyzacji: str
    stawka_amortyzacji_roczna: Decimal
    # G_11 — stawka roku zmiany (art. 22i ust. 9). `None` = rok bez zmiany,
    # pola G_11 nie ma w XML-u.
    stawka_po_korekcie: Decimal | None
    wartosc_poczatkowa: Decimal
    odpisy_za_rok: Decimal
    odpisy_narastajaco: Decimal
    # G_18/G_19/G_20 — wykreślenie z ewidencji. `None` = środek nie
    # zbyty, trójka nieobecna w XML-u (sekwencja opcjonalna w schemie).
    data_zbycia: str | None
    przyczyna_zbycia: str | None
    dokument_zbycia: str | None


@dataclass(frozen=True)
class DaneRokuST:
    rok: int
    wiersze: tuple[WierszST, ...]


def _wymagaj_dane(w: sqlite3.Row) -> None:
    """Sprawdza trzy dane wymagane przez schemę, których migracja 0003
    nie zbierała. Jeden komunikat na środek, z pełną listą braków — żeby
    uzupełnianie nie było odkrywaniem braków po jednym na próbę."""
    braki: list[str] = []
    if not w["rodzaj_skladnika"]:
        braki.append(
            "rodzaj składnika (środek trwały czy WNiP — schema stawia tu "
            "xsd:choice między G_2 a G_3, więc program nie może wybrać za "
            "podatnika)"
        )
    if not w["data_nabycia"]:
        braki.append(
            "data nabycia/wytworzenia (G_2/G_3) — to NIE jest data "
            f"przyjęcia do używania, którą ewidencja ma ({w['data_przyjecia']})"
        )
    if not w["sposob_nabycia"]:
        braki.append(
            "sposób nabycia (G_6): S umowa sprzedaży, D darowizna, "
            "N wkład niepieniężny, W wytworzenie, F faktura VAT, I inne"
        )
    if not braki:
        return
    raise VatJpkError(
        f"Środek trwały id={w['id']} ({w['nazwa']}) nie ma danych "
        f"wymaganych przez JPK_ST(1): {'; '.join(braki)}. "
        "Ewidencja zaczęła je zbierać dopiero od migracji 0022, więc "
        "środki przyjęte wcześniej mają tu pusto — program nie wpisuje w "
        "deklarację wartości zmyślonej. Uzupełnij: "
        f"`srodki-trwale uzupelnij --id {w['id']} --rodzaj ... "
        "--data-nabycia YYYY-MM-DD --sposob-nabycia ...`.", kod="jpk.brak_danych_srodka_trwalego"
    )


def _wymagaj_zbycie_kompletne(w: sqlite3.Row) -> None:
    """G_18/G_19/G_20 są w schemie „wszystko albo nic" (jeden wspólny
    `xsd:sequence minOccurs="0"`, bez `minOccurs` na poszczególnych
    polach) — jeśli `data_zbycia` jest wypełniona, `przyczyna_zbycia` i
    `dokument_zbycia` MUSZĄ być też. `zbadz_skladnik` (kpir/srodki_trwale)
    zapisuje je zawsze razem, więc w praktyce ten stan nie powinien się
    zdarzyć — kontrola jest tu na wypadek danych wpisanych z pominięciem
    tamtej funkcji, tak jak przy metodzie amortyzacji."""
    if not w["data_zbycia"]:
        return
    braki: list[str] = []
    if not w["przyczyna_zbycia"]:
        braki.append("przyczyna zbycia (G_19)")
    elif w["przyczyna_zbycia"] not in _KODY_WYKRESLENIA:
        braki.append(
            f"przyczyna zbycia (G_19) ma nieznany kod {w['przyczyna_zbycia']!r} — "
            f"dozwolone (TWykreslenie): {', '.join(sorted(_KODY_WYKRESLENIA))}"
        )
    if not w["dokument_zbycia"]:
        braki.append("numer dokumentu wykreślenia (G_20)")
    if not braki:
        return
    raise VatJpkError(
        f"Środek trwały id={w['id']} ({w['nazwa']}) ma datę zbycia "
        f"({w['data_zbycia']}), ale brakuje: {'; '.join(braki)}. G_18/G_19/G_20 "
        "są w schemie JPK_ST(1) sekwencją \"wszystko albo nic\" — program nie "
        "wypełni daty zbycia bez przyczyny i dokumentu.", kod="jpk.brak_danych_srodka_trwalego"
    )


def _metoda(w: sqlite3.Row) -> str:
    metoda = _METODY_AMORTYZACJI.get(w["metoda_amortyzacji"])
    if metoda is None:
        raise VatJpkError(
            f"Środek trwały id={w['id']} ({w['nazwa']}) ma metodę "
            f"amortyzacji {w['metoda_amortyzacji']!r}, której program nie "
            "umie przełożyć na słownik TMetodaAmortyzacji ze schemy "
            "JPK_ST(1) (D degresywna, L liniowa, J jednorazowa, I inna, "
            "X brak amortyzacji). Program przekłada liniową, degresywną i "
            "jednorazową i nie zgaduje kodu dla pozostałych.", kod="jpk.brak_danych_srodka_trwalego"
        )
    return metoda


def zbierz(conn: sqlite3.Connection, rok: int) -> DaneRokuST:
    """Zbiera ewidencję na dzień 31 grudnia `rok`.

    Do pliku wchodzą środki przyjęte do używania NAJPÓŹNIEJ 31 grudnia
    tego roku — środek przyjęty w styczniu następnego roku nie był w tej
    ewidencji, więc nie ma go w ewidencji za ten rok. Dolnej granicy nie
    ma: ewidencja jest narastająca — zbyty środek zostaje w pliku dalej,
    tylko z wypełnionym G_18/G_19/G_20 (patrz „G_18–G_20" w docstringu
    modułu). Wykreślenie z datą po 31 grudnia `rok` do tego pliku nie
    wchodzi: plik za 2026 r. nie może deklarować zbycia z 2027 r.

    `ORDER BY data_przyjecia, id` — ta sama kolejność, co w
    `kpir.srodki_trwale.wszystkie_srodki_trwale`, więc numeracja G_1 w
    pliku zgadza się z kolejnością na ekranie ewidencji."""
    conn.row_factory = sqlite3.Row

    koniec_roku = f"{rok}-12-31"
    srodki = conn.execute(
        "SELECT * FROM srodek_trwaly WHERE data_przyjecia <= ? "
        "ORDER BY data_przyjecia, id",
        (koniec_roku,),
    ).fetchall()

    wiersze: list[WierszST] = []
    for lp, s in enumerate(srodki, start=1):
        _wymagaj_dane(s)
        # Wykreślenie po 31 grudnia roku pliku należy do pliku za rok, w którym
        # nastąpiło: tu środek jest zwykłym składnikiem bez G_18/G_19/G_20.
        zbyty = bool(s["data_zbycia"]) and s["data_zbycia"] <= koniec_roku
        if zbyty:
            _wymagaj_zbycie_kompletne(s)

        odpisy = conn.execute(
            "SELECT miesiac, kwota FROM odpis_amortyzacyjny "
            "WHERE srodek_trwaly_id = ? ORDER BY miesiac",
            (s["id"],),
        ).fetchall()
        # Sumowanie w Pythonie, nie SQL-owym SUM — kwoty są TEXT-em,
        # a SQLite policzyłby je przez REAL (float). Ta sama zasada, co
        # w `kpir.srodki_trwale.wszystkie_srodki_trwale`.
        za_rok = sum(
            (Decimal(o["kwota"]) for o in odpisy if o["miesiac"][:4] == str(rok)),
            _ZERO,
        )
        # Odpisy sprzed programu wchodzą do G_15 narastająco od roku, w którym kończą się ich miesiące. G_14 ich nie ma,
        # bo nie były w księdze programu. Gdy ich miesiące kończą się w roku pliku, G_14 jest o ich część niższy:
        # taką sytuację zgłasza ostrzeżenie z `_kontroluj_odpisy`.
        przed_programem = (
            _dec(s["odpisy_przed_programem"])
            if s["odpisy_przed_programem_do"] and int(s["odpisy_przed_programem_do"][:4]) <= rok
            else _ZERO
        )
        narastajaco = (
            sum(
                (Decimal(o["kwota"]) for o in odpisy if o["miesiac"][:4] <= str(rok)),
                _ZERO,
            )
            + przed_programem
        )

        stawki_lat = amortyzacja_stawki.stawki_roczne(conn, int(s["id"]))
        wiersze.append(
            WierszST(
                lp=lp,
                srodek_trwaly_id=s["id"],
                rodzaj_skladnika=s["rodzaj_skladnika"],
                data_nabycia=s["data_nabycia"],
                data_przyjecia=s["data_przyjecia"],
                dokument_przyjecia=s["dokument_przyjecia"],
                sposob_nabycia=s["sposob_nabycia"],
                nazwa=s["nazwa"],
                kst=s["kst"],
                metoda_amortyzacji=_metoda(s),
                # G_10 to stawka BAZOWA środka; stawka roku zmiany idzie do G_11.
                stawka_amortyzacji_roczna=_dec(s["stawka_amortyzacji_roczna"]),
                stawka_po_korekcie=stawki_lat.get(rok),
                wartosc_poczatkowa=_dec(s["wartosc_poczatkowa"]),
                odpisy_za_rok=za_rok,
                odpisy_narastajaco=narastajaco,
                data_zbycia=s["data_zbycia"] if zbyty else None,
                przyczyna_zbycia=s["przyczyna_zbycia"] if zbyty else None,
                dokument_zbycia=s["dokument_zbycia"] if zbyty else None,
            )
        )

    return DaneRokuST(rok=rok, wiersze=tuple(wiersze))


def _el(parent: etree._Element, tag: str, text: object = None, **attrib: str) -> etree._Element:
    e = etree.SubElement(parent, tag, **attrib)
    if text is not None:
        e.text = str(text)
    return e


def _naglowek(root: etree._Element, rok: int, kod_urzedu: str, wytworzenie: datetime) -> None:
    naglowek = etree.SubElement(root, "Naglowek")
    _el(
        naglowek,
        "KodFormularza",
        "JPK_ST",
        kodSystemowy="JPK_ST (1)",
        wersjaSchemy="1-2",
    )
    _el(naglowek, "WariantFormularza", "1")
    _el(naglowek, "CelZlozenia", "1")  # 1 = złożenie po raz pierwszy (korekty poza zakresem)
    _el(naglowek, "DataWytworzeniaJPK", zegar.czas_xsd_utc(wytworzenie))
    _el(naglowek, "DataOd", f"{rok}-01-01")
    _el(naglowek, "DataDo", f"{rok}-12-31")
    _el(naglowek, "KodUrzedu", kod_urzedu)


def _podmiot1(
    root: etree._Element,
    nip: str,
    imie: str,
    nazwisko: str,
    data_urodzenia: date | str,
    email: str,
    nazwa_spolki: str | None,
) -> None:
    """`Podmiot1` = wybór OsobaFizyczna/OsobaNiefizyczna (z
    `TPodmiotDowolnyBezAdresu`) ROZSZERZONY o `ZnacznikST` — kolejność
    wymuszona przez `xsd:extension`: najpierw osoba, potem znacznik."""
    podmiot1 = etree.SubElement(root, "Podmiot1", rola="Podatnik")
    if nazwa_spolki is not None:
        # Spółka cywilna prowadzi KPiR pod własnym NIP-em: podatnik to osoba niefizyczna
        # (jak w `jpk.pkpir`), a nie wspólnik z `[podatnik]`.
        osoba = etree.SubElement(podmiot1, "OsobaNiefizyczna")
        _el(osoba, "NIP", nip)
        _el(osoba, "PelnaNazwa", nazwa_spolki)
        _el(podmiot1, "ZnacznikST", ZNACZNIK_PKPIR)
        return
    osoba = etree.SubElement(podmiot1, "OsobaFizyczna")
    _el(osoba, f"{{{_NS_ETD}}}NIP", nip)
    _el(osoba, f"{{{_NS_ETD}}}ImiePierwsze", imie)
    _el(osoba, f"{{{_NS_ETD}}}Nazwisko", nazwisko)
    # `Konfiguracja.podatnik_data_urodzenia` deklaruje `date`, ale zwraca
    # to, co dał parser TOML-a: `datetime.date` dla daty niecytowanej i
    # `str` dla zacytowanej. Obie formy trafiają tu z produkcji, więc
    # generator przyjmuje obie zamiast wywracać się na cudzysłowie w
    # config.toml (ten sam wzorzec co `jpk/pkpir.py`).
    _el(
        osoba,
        f"{{{_NS_ETD}}}DataUrodzenia",
        data_urodzenia.isoformat() if isinstance(data_urodzenia, date) else data_urodzenia,
    )
    _el(osoba, "Email", email)
    _el(podmiot1, "ZnacznikST", ZNACZNIK_PKPIR)


def _procent(stawka_roczna: Decimal) -> str:
    """G_10 to `etd:TProcentowy` — wartość W PROCENTACH (0–100, dwa
    miejsca po przecinku), a `srodek_trwaly.stawka_amortyzacji_roczna`
    trzyma UŁAMEK ('0.20' = 20%/rok). Bez tego mnożenia plik deklarowałby
    stawkę 0,20% zamiast 20% — błąd cichy, bo obie liczby są poprawne
    względem schemy."""
    return str((stawka_roczna * Decimal("100")).quantize(_GROSZ, rounding=ROUND_HALF_UP))


def _wiersz(parent: etree._Element, w: WierszST) -> None:
    el = etree.SubElement(parent, "Wiersz")
    _el(el, "G_1", str(w.lp))
    # xsd:choice — dokładnie jeden z G_2 (środek trwały) / G_3 (WNiP).
    _el(el, _ELEMENT_DATY_NABYCIA[w.rodzaj_skladnika], w.data_nabycia)
    _el(el, "G_4", w.data_przyjecia)
    if w.dokument_przyjecia:
        _el(el, "G_5", w.dokument_przyjecia)
    _el(el, "G_6", w.sposob_nabycia)
    _el(el, "G_7", w.nazwa)
    if w.kst:
        _el(el, "G_8", w.kst)
    _el(el, "G_9", w.metoda_amortyzacji)
    _el(el, "G_10", _procent(w.stawka_amortyzacji_roczna))
    if w.stawka_po_korekcie is not None:
        _el(el, "G_11", _procent(w.stawka_po_korekcie))
    _el(el, "G_12", str(w.wartosc_poczatkowa))
    _el(el, "G_14", str(w.odpisy_za_rok))
    _el(el, "G_15", str(w.odpisy_narastajaco))
    # G_18/G_19/G_20 — "wszystko albo nic" (jeden wspólny xsd:sequence
    # minOccurs="0"): środek nie zbyty (data_zbycia None) nie dostaje
    # ŻADNEGO z tej trójki, nie pustych elementów.
    # G_21 (KSeF) świadomie pominięty — patrz docstring modułu, sekcja
    # "G_18–G_20".
    if w.data_zbycia:
        _el(el, "G_18", w.data_zbycia)
        _el(el, "G_19", w.przyczyna_zbycia)
        _el(el, "G_20", w.dokument_zbycia)
    _el(el, "G_22", "2")  # reklasyfikacja: NIE


def buduj_xml(
    dane: DaneRokuST,
    *,
    nip: str,
    imie: str,
    nazwisko: str,
    data_urodzenia: date | str,
    email: str,
    kod_urzedu: str,
    data_wytworzenia: datetime | None = None,
    nazwa_spolki: str | None = None,
) -> bytes:
    """Zwraca gotowe do walidacji/wysyłki bajty XML (UTF-8, z deklaracją).

    `data_wytworzenia`: WSTRZYKIWANA — do testów determinizmu wołający
    MUSI podać wartość jawnie (domyślnie `zegar.teraz()` tylko gdy
    `None`, tak jak w `jpk.pkpir.buduj_xml`)."""
    wytworzenie = data_wytworzenia or zegar.teraz()

    nsmap = {None: _NS_MAIN, "etd": _NS_ETD}
    root = etree.Element("JPK", nsmap=nsmap)

    _naglowek(root, dane.rok, kod_urzedu, wytworzenie)
    _podmiot1(root, nip, imie, nazwisko, data_urodzenia, email, nazwa_spolki)

    pkpir = etree.SubElement(root, "PKPIR")
    for w in dane.wiersze:
        _wiersz(pkpir, w)

    return do_bajtow(root)


@dataclass(frozen=True)
class WynikGeneracjiST:
    rok: int
    sciezka_xml: Path
    dane: DaneRokuST
    xml_bytes: bytes
    #: Odpisy, których nie da się już zaksięgować (plik powstaje bez nich); pusta, gdy nic takiego nie ma.
    ostrzezenia: tuple[str, ...]


def _wymagaj_pkpir(conn: sqlite3.Connection, rok: int) -> None:
    """Odmowa dla ryczałtu. `ZnacznikST=2` to ewidencja podmiotu na PKPiR; podatnik
    na ryczałcie ma wariant EWP (ZnacznikST=1), którego program nie wytwarza. Plik z
    ZnacznikST=2 podatnikowi ryczałtowemu byłby zadeklarowany w złej ewidencji.
    Forma liczy się na 31 grudnia roku, tak jak obowiązek JPK_EWP(4). Brak profilu
    tej odmowy nie wywołuje: wtedy program nie wie o formie i nie zgaduje jej."""
    profil = podatki_profil.na_dzien_albo_brak(conn, date(rok, 12, 31))
    if profil is not None and profil.forma_opodatkowania == _FORMA_RYCZALT:
        raise VatJpkError(
            f"Podatnik na 31.12.{rok} ma formę opodatkowania ryczałt. JPK_ST(1) z "
            "ZnacznikST=2 to ewidencja dla PKPiR; wariantu dla ryczałtu (ZnacznikST=1, "
            "EWP) program nie wytwarza i nie zgaduje jego treści. Plik nie został zapisany. "
            "CO ZROBIĆ: ten plik składa podatnik prowadzący PKPiR.",
            kod="jpk.st_forma_ryczalt",
        )


def _kontroluj_odpisy(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> tuple[str, ...]:
    """Kontrola odpisów planu do 31 grudnia roku. Rata, którą da się jeszcze zaksięgować (miesiąc otwarty, rok
    z remanentem), odmawia: G_14 i G_15 sumują tylko zaksięgowane odpisy, więc bez niej plik byłby zaniżony bez
    ostrzeżenia. Rata, której już nie da się zaksięgować (miesiąc zamknięty albo rok bez remanentu, np. sprzed pracy
    w programie), nie wróci do księgi, a plan jest narastający, więc odmowa zablokowałaby plik na zawsze. Te raty
    idą do pliku z ostrzeżeniem z listą miesięcy. Rata o kwocie zero nie jest brakiem. Zbycie kończy plan, więc raty
    po nim nie wchodzą. Miesiąc po końcu KPiR (zakończenie albo przekształcenie) nie ma ani odmowy, ani ostrzeżenia:
    odpis za ten miesiąc nie da się wpisać do księgi w ogóle, więc nie jest brakiem w pliku."""
    koniec = f"{rok}-12"
    koniec_ksiegi = podatki_cit.koniec_kpir(cfg, conn, ksiega_kpir=cfg.rodzaj_ksiegi == "kpir")
    srodki = conn.execute(
        "SELECT id, nazwa FROM srodek_trwaly WHERE data_przyjecia <= ? ORDER BY data_przyjecia, id",
        (f"{rok}-12-31",),
    ).fetchall()
    do_zaksiegowania: list[str] = []
    bez_mozliwosci: list[str] = []
    przed_programem_w_roku: list[str] = []
    for srodek in srodki:
        srodek_id = int(srodek[0])
        przed = conn.execute(
            "SELECT odpisy_przed_programem, odpisy_przed_programem_do FROM srodek_trwaly WHERE id = ?", (srodek_id,)
        ).fetchone()
        if przed[0] is not None and przed[1] is not None and str(przed[1])[:4] == str(rok) and _dec(przed[0]) > _ZERO:
            przed_programem_w_roku.append(f"{srodek[1]} (id={srodek_id}) do {przed[1]}: {przed[0]} zł")
        for rata in kpir_srodki_trwale.plan_odpisow(conn, srodek_id):
            if rata.miesiac <= koniec and not rata.zaksiegowany and rata.kwota != 0:
                if koniec_ksiegi is not None and date.fromisoformat(f"{rata.miesiac}-01") > koniec_ksiegi:
                    continue
                # Rata z miesięcy do zbycia włącznie nie wraca do księgi, gdy zbycie zaksięgowało koszt (`odpis_po_zbyciu_w_koszcie`),
                # więc JPK_ST jej nie żąda: polecenie `srodek-trwaly odpis` by ją odmówiło.
                if kpir_srodki_trwale.odpis_po_zbyciu_w_koszcie(conn, srodek_id, rata.miesiac):
                    bez_mozliwosci.append(f"{srodek[1]} (id={srodek_id}) {rata.miesiac}")
                elif kpir_srodki_trwale.da_sie_zaksiegowac_odpis(conn, rata.miesiac):
                    do_zaksiegowania.append(f"{srodek[1]} (id={srodek_id}) za {rata.miesiac}: {rata.kwota} zł")
                else:
                    bez_mozliwosci.append(f"{srodek[1]} (id={srodek_id}) {rata.miesiac}")
    if do_zaksiegowania:
        raise VatJpkError(
            f"JPK_ST za {rok} nie powstał: {len(do_zaksiegowania)} odpisów z planu nie jest "
            "zaksięgowanych w KPiR. Brakuje: " + "; ".join(do_zaksiegowania) + ". CO ZROBIĆ: "
            "zaksięguj każdy brakujący odpis poleceniem `kpir srodek-trwaly odpis --id <id> "
            "--miesiac <RRRR-MM>` i wygeneruj plik ponownie. Plik nie został zapisany.",
            kod="jpk.st_odpisy_niezaksiegowane",
        )
    ostrzezenia: list[str] = []
    if przed_programem_w_roku:
        ostrzezenia.append(
            "Odpisy sprzed programu za miesiące " + str(rok) + " wchodzą do G_15, ale nie do G_14, bo nie były w księdze programu. "
            "Przez to G_14 za " + str(rok) + " jest niższy o ich część. Sprawdź przed złożeniem pliku, czy kwota i miesiące tych odpisów "
            "zgadzają się z kartoteką: "
            + "; ".join(przed_programem_w_roku)
            + "."
        )
    if bez_mozliwosci:
        ostrzezenia.append(
            f"Odpisów: {len(bez_mozliwosci)}, nie da się już zaksięgować (miesiąc zamknięty, brak "
            "remanentu za rok albo rata jest już w koszcie zbycia), więc nie ma ich w pliku. Sumy G_14 i G_15 liczą tylko "
            "zaksięgowane odpisy (G_15 dodatkowo odpisy sprzed programu): "
            + "; ".join(bez_mozliwosci)
            + ". Sprawdź to przed złożeniem pliku."
        )
    return tuple(ostrzezenia)


@dataclass(frozen=True)
class PrzygotowanieST:
    """Ewidencja za rok po kontroli. Podgląd i generacja biorą ją z tej samej funkcji."""

    dane: DaneRokuST
    ostrzezenia: tuple[str, ...]


def przygotuj(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> PrzygotowanieST:
    """Jedna kontrola przed podglądem i generacją JPK_ST: forma na 31.12, odpisy planu i kompletność ewidencji.
    Podgląd kończy się więc odmową dokładnie wtedy, gdy plik by nie powstał."""
    _wymagaj_pkpir(conn, rok)
    dane = zbierz(conn, rok)
    return PrzygotowanieST(dane=dane, ostrzezenia=_kontroluj_odpisy(cfg, conn, rok))


def sciezka_pliku(cfg: Konfiguracja, rok: int) -> Path:
    """Miejsce zapisu JPK_ST(1) za `rok`: `20_BIEZACE/{rok}/jpk/JPK_ST_{rok}.xml`. Generacja i pobranie zapisanego
    pliku czytają tę samą ścieżkę, więc plik za rok ma jedno miejsce na dysku."""
    return cfg.sciezka("biezace") / str(rok) / "jpk" / f"JPK_ST_{rok}.xml"


def generuj(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    rok: int,
    *,
    data_wytworzenia: datetime | None = None,
    nazwa_spolki: str | None = None,
) -> WynikGeneracjiST:
    """Pełny łańcuch `jpk st --rok`: zbiera ewidencję, buduje XML,
    waliduje wobec `JPK_ST(1)_v1-2.xsd` (podschematy rozwiązywane
    lokalnie, bez sieci) i zwraca bajty wraz ze ścieżką `20_BIEZACE/{rok}/jpk/`.
    Niczego nie zapisuje na dysk: zapis robi `uslugi.jpk.generuj_st` przez
    `core.plik_wyniku`, z wpisem w dzienniku."""
    przygotowanie = przygotuj(cfg, conn, rok)
    dane = przygotowanie.dane
    wytworzenie = data_wytworzenia or zegar.teraz()

    # Kolejność walidacji configu jest umowna, ale ŚWIADOMA — patrz
    # `jpk.v7m.generuj` (ten sam wzorzec, tam z komentarzem odsyłającym
    # do `test_gui_vat_jpk.py`): najpierw tanie odczyty właściwości `cfg`
    # (bez I/O), dopiero potem `kod_urzedu_dla_okresu`, które odpytuje
    # `profil_podatkowy` w bazie.
    nip = cfg.firma_nip
    # Spółka nie ma `[podatnik]`, więc jej danych osoby fizycznej nie wolno czytać
    # (odczyt rzuciłby odmowę konfiguracji), tak jak w `jpk.pkpir.generuj`.
    # Dla spółki `_podmiot1` wraca przed zapisem daty urodzenia, więc "" jest tylko wartością zastępczą.
    data_urodzenia: date | str
    if nazwa_spolki is None:
        imie = cfg.podatnik_imie
        nazwisko = cfg.podatnik_nazwisko
        data_urodzenia = cfg.podatnik_data_urodzenia
        email = cfg.podatnik_email
    else:
        imie = nazwisko = email = ""
        data_urodzenia = ""

    kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=date(rok, 1, 1),
        ostatni_dzien_okresu=date(rok, 12, 31),
        data_wytworzenia=wytworzenie.date(),
    )

    xml_bytes = buduj_xml(
        dane,
        nip=nip,
        imie=imie,
        nazwisko=nazwisko,
        data_urodzenia=data_urodzenia,
        email=email,
        kod_urzedu=kod_urzedu,
        data_wytworzenia=wytworzenie,
        nazwa_spolki=nazwa_spolki,
    )

    xsd_sciezka = cfg.sciezka("xsd") / "JPK_ST(1)_v1-2.xsd"
    WalidatorXSD(xsd_sciezka).waliduj_lub_wyjatek(xml_bytes)

    sciezka_xml = sciezka_pliku(cfg, rok)

    return WynikGeneracjiST(
        rok=rok,
        sciezka_xml=sciezka_xml,
        dane=dane,
        xml_bytes=xml_bytes,
        ostrzezenia=przygotowanie.ostrzezenia,
    )
