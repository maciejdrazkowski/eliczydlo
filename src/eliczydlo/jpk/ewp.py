"""JPK_EWP(4): ewidencja przychodów ryczałtowca w schemacie MF.

Generator buduje drzewo lxml z wierszy ewidencji i sum kontrolnych. Data
wytworzenia jest WSTRZYKIWANA parametrem (zegar nie siedzi w generatorze), więc
dwa wywołania z tymi samymi danymi dają ten sam bajt w bajt.

Walidacja wobec schematu MF jest osobnym krokiem (`waliduj`) i wołana jest przed
zapisem pliku: XML niewalidujący się nie wychodzi z programu.

Pola K_5 (numer KSeF) i K_6-K_7 (kraj i identyfikator kontrahenta) są opcjonalne w schemacie
i wypełniane z deklaracji wpisu, gdy ta jest ustawiona. K_10 (uwagi) nie jest wypełniane.

Korekta ewidencji to wiersz z ujemnym K_8 (K_4 niesie numer dowodu korekty). Schemat
TKwotowy tego nie zabrania. Cel złożenia (`CelZlozenia`) wybiera wołający.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import do_bajtow

#: targetNamespace `JPK_EWP(4)_schemat.xsd` (wersja schematu 1-0).
_NS_MAIN = "http://jpk.mf.gov.pl/wzor/2024/10/30/10301/"

#: TCelZlozenia w schemacie i broszurze MF (JPK_EWP(4), pole CelZlozenia): 0 = złożenie
#: na żądanie, 1 = złożenie po raz pierwszy, 2 = złożenie korekty. Kod 2 dotyczy wyłącznie
#: obligatoryjnego JPK, więc korektę za rok składa tylko podatnik z obowiązkiem.
CEL_NA_ZADANIE = 0
CEL_PIERWSZE_ZLOZENIE = 1
CEL_KOREKTA = 2

#: `etd:TIdentyfikatorOsobyFizycznej2` w tym schemacie idzie z wersji typów
#: dziedzinowych z 2022/01/05 — ta sama, co w `jpk/pkpir.py`.
_NS_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/"

#: Nazwa pliku schematu w `core/schematy_xsd/` (kopia bajt w bajt z MF).
NAZWA_XSD = "JPK_EWP(4)_schemat.xsd"

_ZERO = Decimal("0")
_GROSZ = Decimal("0.01")


@dataclass(frozen=True)
class WierszEWP:
    """Jeden zapis ewidencji w kształcie pól K_1–K_9 schematu."""

    lp: int
    data_wpisu: date
    data_uzyskania: date
    numer_dowodu: str
    kwota: Decimal
    #: Stawka w procentach jako napis (`17`, `8.5`), tak jak w K_9.
    stawka_procent: str
    #: K_5-K_7: wypełnia się tylko dla faktury (numer KSeF, kod kraju i identyfikator kontrahenta).
    #: `None` daje brak elementu, co schemat przyjmuje, a dowód wewnętrzny i raport fiskalny go nie mają.
    nr_ksef: str | None = None
    kontrahent_kraj: str | None = None
    kontrahent_id: str | None = None


def _el(parent: etree._Element, tag: str, text: object = None, **attrib: str) -> etree._Element:
    e = etree.SubElement(parent, tag, **attrib)
    if text is not None:
        e.text = str(text)
    return e


def _kwota(wartosc: Decimal) -> str:
    return format(wartosc.quantize(_GROSZ), "f")


def czas_utc(wytworzenie: datetime) -> datetime:
    """Czas wytworzenia w UTC, bo nagłówek niesie go z literą `Z`.

    Naiwny `datetime` to czas lokalny bez strefy. Oznaczony `Z` przesunąłby
    plik o strefę (w Polsce o 1 h zimą i 2 h latem), więc taki czas jest
    odrzucany, a nie zgadywany."""
    if wytworzenie.tzinfo is None:
        raise ValueError("DataWytworzeniaJPK wymaga czasu ze strefą, a dostał naiwny czas lokalny")
    return wytworzenie.astimezone(UTC)


def _naglowek(
    root: etree._Element,
    data_od: date,
    data_do: date,
    kod_urzedu: str,
    wytworzenie: datetime,
    cel_zlozenia: int,
) -> None:
    naglowek = etree.SubElement(root, "Naglowek")
    _el(naglowek, "KodFormularza", "JPK_EWP", kodSystemowy="JPK_EWP (4)", wersjaSchemy="1-0")
    _el(naglowek, "WariantFormularza", "4")
    _el(naglowek, "CelZlozenia", str(cel_zlozenia))
    _el(naglowek, "DataWytworzeniaJPK", wytworzenie.strftime("%Y-%m-%dT%H:%M:%SZ"))
    _el(naglowek, "DataOd", data_od.isoformat())
    _el(naglowek, "DataDo", data_do.isoformat())
    _el(naglowek, "KodUrzedu", kod_urzedu)


def _podmiot1(
    root: etree._Element,
    nip: str,
    imie: str,
    nazwisko: str,
    data_urodzenia: date,
    email: str | None,
) -> None:
    podmiot1 = etree.SubElement(root, "Podmiot1", rola="Podatnik")
    osoba = etree.SubElement(podmiot1, "OsobaFizyczna")
    _el(osoba, f"{{{_NS_ETD}}}NIP", nip)
    _el(osoba, f"{{{_NS_ETD}}}ImiePierwsze", imie)
    _el(osoba, f"{{{_NS_ETD}}}Nazwisko", nazwisko)
    _el(osoba, f"{{{_NS_ETD}}}DataUrodzenia", data_urodzenia.isoformat())
    if email:
        _el(osoba, "Email", email)


def _wiersz(parent: etree._Element, w: WierszEWP) -> None:
    el = etree.SubElement(parent, "EWPWiersz")
    _el(el, "K_1", str(w.lp))
    _el(el, "K_2", w.data_wpisu.isoformat())
    _el(el, "K_3", w.data_uzyskania.isoformat())
    _el(el, "K_4", w.numer_dowodu)
    if w.nr_ksef is not None:
        _el(el, "K_5", w.nr_ksef)
    if w.kontrahent_kraj is not None:
        _el(el, "K_6", w.kontrahent_kraj)
    if w.kontrahent_id is not None:
        _el(el, "K_7", w.kontrahent_id)
    _el(el, "K_8", _kwota(w.kwota))
    _el(el, "K_9", w.stawka_procent)


def buduj_xml(
    wiersze: tuple[WierszEWP, ...],
    *,
    nip: str,
    imie: str,
    nazwisko: str,
    data_urodzenia: date,
    email: str | None,
    kod_urzedu: str,
    data_od: date,
    data_do: date,
    data_wytworzenia: datetime,
    cel_zlozenia: int,
) -> bytes:
    """Gotowe bajty XML (UTF-8, z deklaracją) bez walidacji: ją robi `waliduj`."""
    if cel_zlozenia not in (CEL_NA_ZADANIE, CEL_PIERWSZE_ZLOZENIE, CEL_KOREKTA):
        raise ValueError(f"CelZlozenia {cel_zlozenia} nie jest obsługiwany przez ten generator")
    nsmap = {None: _NS_MAIN, "etd": _NS_ETD}
    root = etree.Element("JPK", nsmap=nsmap)

    _naglowek(root, data_od, data_do, kod_urzedu, czas_utc(data_wytworzenia), cel_zlozenia)
    _podmiot1(root, nip, imie, nazwisko, data_urodzenia, email)
    for w in wiersze:
        _wiersz(root, w)

    ctrl = etree.SubElement(root, "EWPCtrl")
    _el(ctrl, "LiczbaWierszy", str(len(wiersze)))
    _el(ctrl, "SumaPrzychodow", _kwota(sum((w.kwota for w in wiersze), _ZERO)))

    return do_bajtow(root)


def waliduj(xml: bytes, xsd_sciezka: Path) -> None:
    """Odmawia `PodatkiError` przy błędzie schematu MF. Wołający zapisuje plik dopiero
    po tej walidacji, więc plik z błędem nie trafia na dysk."""
    wynik = WalidatorXSD(xsd_sciezka).waliduj(xml)
    if not wynik.ok:
        raise PodatkiError(
            f"JPK_EWP(4) nie przechodzi schematu MF: {wynik.bledy[0]} Plik nie został zapisany.",
            kod="ryczalt.jpk_ewp_poza_schematem",
        )
