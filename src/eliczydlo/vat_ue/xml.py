"""Budowa XML informacji VAT-UE(5) v2-0E i VAT-UEK(5) v2-1E.

Schemy z crd.gov.pl w `core/schematy_xsd/` (źródło i daty pobrania: README
tamże). Obie mają `elementFormDefault="qualified"`: elementy struktury są w
przestrzeni nazw formularza (tns), a `OsobaFizyczna`/`OsobaNiefizyczna`
i ich dzieci w przestrzeni `etd`. Tak samo jak w JPK, tylko inne tns.

Każdy dokument przechodzi przez `WalidatorXSD` PRZED zwróceniem bajtów.
XML, który nie waliduje się, nie wychodzi z programu.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import KonfiguracjaError, VatUeError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.vat_ue.model import (
    GRUPA_CALL_OFF,
    GRUPA_USL,
    GRUPA_WDT,
    GRUPA_WNT,
    KOLEJNOSC_GRUP,
    Klucz,
    klucz_sortowania,
)

TNS_VAT_UE = "http://crd.gov.pl/wzor/2021/01/12/10293/"
TNS_VAT_UEK = "http://crd.gov.pl/wzor/2021/01/26/10316/"
ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2020/03/11/eD/DefinicjeTypy/"

PLIK_XSD_VAT_UE = "VAT-UE(5)_v2-0E_schemat.xsd"
PLIK_XSD_VAT_UEK = "VAT-UEK(5)_v2-1E_schemat.xsd"


@dataclass(frozen=True)
class Podmiot:
    """Podatnik w `Podmiot1`. Osoba fizyczna (JDG) podaje imię, nazwisko i datę
    urodzenia; osoba niefizyczna (spółka) podaje pełną nazwę. Bez e-maila:
    schema VAT-UE tego pola nie zna (w JPK jest, tu nie ma)."""

    nip: str
    imie: str | None = None
    nazwisko: str | None = None
    data_urodzenia: date | None = None
    pelna_nazwa: str | None = None

    def __post_init__(self) -> None:
        jdg = self.imie is not None or self.nazwisko is not None or self.data_urodzenia is not None
        spolka = self.pelna_nazwa is not None
        if jdg == spolka:
            raise KonfiguracjaError(
                "Podmiot informacji VAT-UE musi mieć albo imię, nazwisko i datę urodzenia "
                "(osoba fizyczna), albo pełną nazwę (spółka) — nie oba naraz i nie żadne.",
                kod="vat_ue.podmiot",
            )
        if jdg and (self.imie is None or self.nazwisko is None or self.data_urodzenia is None):
            raise KonfiguracjaError(
                "Osoba fizyczna w informacji VAT-UE wymaga imienia, nazwiska i daty urodzenia "
                "w config.toml ([podatnik]).",
                kod="vat_ue.podmiot",
            )


def _el(rodzic: etree._Element, tag: str, tekst: str | None = None) -> etree._Element:
    e = etree.SubElement(rodzic, tag)
    if tekst is not None:
        e.text = tekst
    return e


def _naglowek(
    root: etree._Element,
    tns: str,
    *,
    kod_formularza: str,
    kod_systemowy: str,
    wersja_schemy: str,
    okres: str,
    kod_urzedu: str,
) -> None:
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    naglowek = etree.SubElement(root, f"{{{tns}}}Naglowek")
    kf = etree.SubElement(
        naglowek,
        f"{{{tns}}}KodFormularza",
        kodSystemowy=kod_systemowy,
        wersjaSchemy=wersja_schemy,
    )
    kf.text = kod_formularza
    _el(naglowek, f"{{{tns}}}WariantFormularza", "5")
    _el(naglowek, f"{{{tns}}}Rok", str(rok))
    _el(naglowek, f"{{{tns}}}Miesiac", str(miesiac))
    _el(naglowek, f"{{{tns}}}CelZlozenia", "1")
    _el(naglowek, f"{{{tns}}}KodUrzedu", kod_urzedu)


def _podmiot1(root: etree._Element, tns: str, podmiot: Podmiot) -> None:
    p1 = etree.SubElement(root, f"{{{tns}}}Podmiot1", rola="Podatnik")
    if podmiot.pelna_nazwa is None:
        urodzony = podmiot.data_urodzenia
        if urodzony is None:
            raise KonfiguracjaError("Osoba fizyczna bez daty urodzenia w informacji VAT-UE.", kod="vat_ue.podmiot")
        osoba = _el(p1, f"{{{ETD}}}OsobaFizyczna")
        _el(osoba, f"{{{ETD}}}NIP", podmiot.nip)
        _el(osoba, f"{{{ETD}}}ImiePierwsze", podmiot.imie)
        _el(osoba, f"{{{ETD}}}Nazwisko", podmiot.nazwisko)
        _el(osoba, f"{{{ETD}}}DataUrodzenia", urodzony.isoformat())
    else:
        osoba = _el(p1, f"{{{ETD}}}OsobaNiefizyczna")
        _el(osoba, f"{{{ETD}}}NIP", podmiot.nip)
        _el(osoba, f"{{{ETD}}}PelnaNazwa", podmiot.pelna_nazwa)


def _pouczenie(root: etree._Element, tns: str) -> None:
    _el(root, f"{{{tns}}}Pouczenie", "1")


def _zakooncz(root: etree._Element, xsd: Path) -> bytes:
    xml = etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)
    WalidatorXSD(xsd).waliduj_lub_wyjatek(xml)
    return xml


def buduj_vat_ue(
    *,
    xsd_dir: Path,
    okres: str,
    podmiot: Podmiot,
    kod_urzedu: str,
    pozycje: dict[Klucz, int],
) -> bytes:
    """Informacja VAT-UE(5) v2-0E za `okres`: Grupa1 (WDT) i Grupa3 (usługi
    art. 28b), każda pozycja jako osobny element Grupa. Pusta treść to odmowa
    po stronie wołającego: informacji bez pozycji się nie składa."""
    if not pozycje:
        raise VatUeError("Informacja VAT-UE bez pozycji nie ma czego składać.", kod="vat_ue.pusta")
    root = etree.Element(f"{{{TNS_VAT_UE}}}Deklaracja", nsmap={None: TNS_VAT_UE, "etd": ETD})
    _naglowek(
        root,
        TNS_VAT_UE,
        kod_formularza="VAT-UE",
        kod_systemowy="VAT-UE (5)",
        wersja_schemy="2-0E",
        okres=okres,
        kod_urzedu=kod_urzedu,
    )
    _podmiot1(root, TNS_VAT_UE, podmiot)
    poz = etree.SubElement(root, f"{{{TNS_VAT_UE}}}PozycjeSzczegolowe")
    for grupa in KOLEJNOSC_GRUP:
        for klucz in sorted((k for k in pozycje if k[0] == grupa), key=klucz_sortowania):
            _grupa_vat_ue(poz, klucz, pozycje[klucz])
    _pouczenie(root, TNS_VAT_UE)
    return _zakooncz(root, xsd_dir / PLIK_XSD_VAT_UE)


def _grupa_vat_ue(poz: etree._Element, klucz: Klucz, kwota: int) -> None:
    grupa, kraj, nr, flaga = klucz
    if grupa == GRUPA_WDT:
        g = _el(poz, f"{{{TNS_VAT_UE}}}Grupa1")
        _el(g, f"{{{TNS_VAT_UE}}}P_Da", kraj)
        _el(g, f"{{{TNS_VAT_UE}}}P_Db", nr)
        _el(g, f"{{{TNS_VAT_UE}}}P_Dc", str(kwota))
        _el(g, f"{{{TNS_VAT_UE}}}P_Dd", str(flaga))
    elif grupa == GRUPA_WNT:
        g = _el(poz, f"{{{TNS_VAT_UE}}}Grupa2")
        _el(g, f"{{{TNS_VAT_UE}}}P_Na", kraj)
        _el(g, f"{{{TNS_VAT_UE}}}P_Nb", nr)
        _el(g, f"{{{TNS_VAT_UE}}}P_Nc", str(kwota))
        _el(g, f"{{{TNS_VAT_UE}}}P_Nd", str(flaga))
    elif grupa == GRUPA_USL:
        g = _el(poz, f"{{{TNS_VAT_UE}}}Grupa3")
        _el(g, f"{{{TNS_VAT_UE}}}P_Ua", kraj)
        _el(g, f"{{{TNS_VAT_UE}}}P_Ub", nr)
        _el(g, f"{{{TNS_VAT_UE}}}P_Uc", str(kwota))
    elif grupa == GRUPA_CALL_OFF:
        # Grupa4 nie ma kwoty; wybór P_Cc (zastąpiony) albo P_Cd (flaga powrotu) jest obowiązkowy.
        g = _el(poz, f"{{{TNS_VAT_UE}}}Grupa4")
        _el(g, f"{{{TNS_VAT_UE}}}P_Ca", kraj)
        _el(g, f"{{{TNS_VAT_UE}}}P_Cb", nr)
        _el(g, f"{{{TNS_VAT_UE}}}P_Cd", str(flaga))
    else:
        raise VatUeError(f"Nieznana grupa informacji VAT-UE: {grupa!r}.", kod="vat_ue.grupa")


def buduj_vat_uek(
    *,
    xsd_dir: Path,
    okres: str,
    podmiot: Podmiot,
    kod_urzedu: str,
    zmiany: tuple[tuple[Klucz, int, int], ...],
) -> bytes:
    """Korekta VAT-UEK(5) v2-1E za `okres`. Zmieniona pozycja niesie BYŁO (kwota z ZŁOŻONEJ
    informacji) i JEST (kwota po korekcie), z tym samym kluczem; pozycja nowa niesie tylko JEST, a
    usunięta tylko BYŁO. Pozycje bez zmiany do korekty nie wchodzą."""
    if not zmiany:
        raise VatUeError("Korekta VAT-UEK bez zmian nie ma czego składać.", kod="vat_ue.brak_zmian")
    root = etree.Element(f"{{{TNS_VAT_UEK}}}Deklaracja", nsmap={None: TNS_VAT_UEK, "etd": ETD})
    _naglowek(
        root,
        TNS_VAT_UEK,
        kod_formularza="VAT-UEK",
        kod_systemowy="VATUEK (5)",
        wersja_schemy="2-1E",
        okres=okres,
        kod_urzedu=kod_urzedu,
    )
    _podmiot1(root, TNS_VAT_UEK, podmiot)
    poz = etree.SubElement(root, f"{{{TNS_VAT_UEK}}}PozycjeSzczegolowe")
    for grupa in KOLEJNOSC_GRUP:
        for klucz, byl, jest in sorted(
            (z for z in zmiany if z[0][0] == grupa), key=lambda z: klucz_sortowania(z[0])
        ):
            _grupa_vat_uek(poz, klucz, byl, jest)
    _pouczenie(root, TNS_VAT_UEK)
    return _zakooncz(root, xsd_dir / PLIK_XSD_VAT_UEK)


def _grupa_vat_uek(poz: etree._Element, klucz: Klucz, byl: int, jest: int) -> None:
    grupa, kraj, nr, flaga = klucz
    if grupa == GRUPA_CALL_OFF:
        raise VatUeError(
            "Korekta VAT-UEK pozycji call-off (grupa 4) nie jest obsługiwana w tym programie. "
            "Pozycję trzeba skorygować poza programem, a program nie wysyła takiej korekty.",
            kod="vat_ue.call_off_korekta",
        )
    if grupa == GRUPA_WDT:
        g = _el(poz, f"{{{TNS_VAT_UEK}}}Grupa1")
        prefiks = "P_D"
    elif grupa == GRUPA_WNT:
        g = _el(poz, f"{{{TNS_VAT_UEK}}}Grupa2")
        prefiks = "P_N"
    elif grupa == GRUPA_USL:
        g = _el(poz, f"{{{TNS_VAT_UEK}}}Grupa3")
        prefiks = "P_U"
    else:
        raise VatUeError(f"Nieznana grupa informacji VAT-UEK: {grupa!r}.", kod="vat_ue.grupa")
    # BYŁO i JEST to osobne bloki schematu (minOccurs="0"). Zero to strona nieobecna: `dane.py` nie daje
    # pozycji zerowych. Pozycja nowa w korekcie niesie tylko JEST, usunięta tylko BYŁO, a 0 nie wchodzi do XML.
    if byl != 0:
        _el(g, f"{{{TNS_VAT_UEK}}}{prefiks}Ba", kraj)
        _el(g, f"{{{TNS_VAT_UEK}}}{prefiks}Bb", nr)
        _el(g, f"{{{TNS_VAT_UEK}}}{prefiks}Bc", str(byl))
        if grupa in (GRUPA_WDT, GRUPA_WNT):
            _el(g, f"{{{TNS_VAT_UEK}}}{prefiks}Bd", str(flaga))
    if jest != 0:
        _el(g, f"{{{TNS_VAT_UEK}}}{prefiks}Ja", kraj)
        _el(g, f"{{{TNS_VAT_UEK}}}{prefiks}Jb", nr)
        _el(g, f"{{{TNS_VAT_UEK}}}{prefiks}Jc", str(jest))
        if grupa in (GRUPA_WDT, GRUPA_WNT):
            _el(g, f"{{{TNS_VAT_UEK}}}{prefiks}Jd", str(flaga))
