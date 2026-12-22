"""Czytanie faktury z pliku XML FA(3) wygenerowanego przez INNY program.

Zakres: wyłącznie pliki FA(3) w wersji v1-0E (przestrzeń nazw wzoru
`http://crd.gov.pl/wzor/2025/06/25/13775/`, ta sama co schemat
`core/schematy_xsd/schemat_FA(3)_v1-0E.xsd`), rodzaj `VAT` (faktura
podstawowa) i waluta PLN. Inna wersja wzoru, plik spoza schemy,
korekta/zaliczka albo waluta obca (bez przeliczenia wpisałaby do jednego
rejestru kwoty w różnych pieniądzach) to
ODMOWA z komunikatem (`NieprawidloweDaneError`), nigdy zgadywanie: te pliki
opisują historię księgową, więc ślepe dopasowanie pól byłoby defektem.

To nie jest `faktury.odtworz.dane_z_fa3`: tamten czyta XML wystawiony przez
ten program po to, żeby odtworzyć go bajt w bajt (i wymaga flag, których XML
nie niesie). Tu plik przychodzi z zewnątrz, zostaje w oryginale (kopia w
`katalog_zalacznikow/import-historii/`) i czytamy z niego tylko pola rejestru
`faktura_import`. Kwoty nagłówka liczone z elementów sum (P_13/P_14/P_15),
zawsze z kontrolą tożsamości P_15 = suma P_13 + suma P_14 (rozjazd oznacza
plik niezgodny ze schemą merytorycznie, choć poprawny składniowo).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.xsd import WalidatorXSD

#: Wersja wzoru FA(3), którą program czyta. Plik FA(3) innej wersji ma inną
#: przestrzeń nazw i zostaje odmówiony — czytanie „podobnych" pól bez schemy
#: byłoby zgadywaniem.
NS_MAIN = "http://crd.gov.pl/wzor/2025/06/25/13775/"
#: Nazwa pliku schemy w katalogu `[sciezki] xsd`.
NAZWA_XSD = "schemat_FA(3)_v1-0E.xsd"

_NS: dict[str, str] = {"f": NS_MAIN}

_KOD = "import_historii.zly_plik"

#: Tolerancja tożsamości P_15 = ΣP_13 + ΣP_14: jeden grosz, bo suma wielu
#: pozycji zaokrąglanych niezależnie może odbiegać o grosz od sumy nagłówka
#: wydrukowanej przez program źródłowy; większy rozjazd to zepsuty plik.
_TOLERANCJA = Decimal("0.01")


def _odmow(komunikat: str) -> NieprawidloweDaneError:
    return NieprawidloweDaneError(komunikat, kod=_KOD)


@dataclass(frozen=True)
class FakturaZImportu:
    """Pola jednej faktury z pliku FA(3), gotowe do podglądu i rejestru."""

    numer: str
    data_wystawienia: date
    data_sprzedazy: date
    sprzedawca_nip: str
    nabywca_nip: str | None
    nabywca_nazwa: str
    nabywca_adres: str | None
    netto: Decimal
    vat: Decimal
    brutto: Decimal
    waluta: str
    termin_platnosci: date | None
    liczba_pozycji: int
    plik_sha256: str
    #: Identyfikator nabywcy bez NIP-u ("UE ...", "ID ...", "BRAK"); `None` przy NIP-ie.
    nabywca_identyfikator: str | None = None
    #: Liczba różnych terminów płatności w pliku. Więcej niż jeden to raty, a wtedy `termin_platnosci` jest `None`.
    liczba_terminow_platnosci: int = 0


def _tekst(rodzic: etree._Element, sciezka: str) -> str:
    element = rodzic.find(sciezka, _NS)
    opis = sciezka.replace("f:", "")
    if element is None or element.text is None or not element.text.strip():
        raise _odmow(f"XML FA(3): brakuje elementu {opis} albo jest pusty.")
    return element.text.strip()


def _tekst_opcjonalny(rodzic: etree._Element, sciezka: str) -> str | None:
    element = rodzic.find(sciezka, _NS)
    if element is None or element.text is None or not element.text.strip():
        return None
    return element.text.strip()


def _data(tekst: str, opis: str) -> date:
    try:
        return date.fromisoformat(tekst)
    except ValueError as blad:
        raise _odmow(f"XML FA(3): {opis} nie jest datą ISO: {tekst!r}.") from blad


def _suma_pola(fa: etree._Element, przedrostek: str) -> Decimal:
    """Suma elementów `P_13_*` (albo `P_14_*`) będących wprost dziećmi `Fa`.

    Bez rozpoznawania grup po numerze: struktura grup (stawki, WDT, eksport,
    „nie podlega") różni się między fakturami, a tożsamość P_15 kontroluje
    wynik całościowo. Elementy w `Adnotacje`, `FaWiersz` itd. nie są dziećmi
    `Fa`, więc do sumy nie wpadają."""
    suma = Decimal("0")
    for element in fa:
        tag = etree.QName(element).localname if isinstance(element.tag, str) else ""
        if tag.startswith(przedrostek) and element.text and element.text.strip():
            try:
                suma += Decimal(element.text.strip().replace(",", "."))
            except Exception as blad:
                raise _odmow(f"XML FA(3): {tag} nie jest kwotą: {element.text!r}.") from blad
    return suma


def _identyfikator_nabywcy(dane_id: etree._Element) -> str:
    """Identyfikator nabywcy bez NIP-u, zgodnie z xsd:choice TPodmiot2 (dokładnie jeden wariant)."""
    kod_ue = _tekst_opcjonalny(dane_id, "f:KodUE")
    nr_vat_ue = _tekst_opcjonalny(dane_id, "f:NrVatUE")
    if kod_ue is not None and nr_vat_ue is not None:
        return f"UE {kod_ue} {nr_vat_ue}"
    nr_id = _tekst_opcjonalny(dane_id, "f:NrID")
    if nr_id is not None:
        kod_kraju = _tekst_opcjonalny(dane_id, "f:KodKraju") or "-"
        return f"ID {kod_kraju} {nr_id}"
    return "BRAK"


def _podmiot2(root: etree._Element) -> tuple[str | None, str | None, str, str | None]:
    podmiot = root.find("f:Podmiot2", _NS)
    if podmiot is None:
        raise _odmow("XML FA(3): brakuje elementu Podmiot2.")
    dane_id = podmiot.find("f:DaneIdentyfikacyjne", _NS)
    if dane_id is None:
        raise _odmow("XML FA(3): brakuje elementu Podmiot2/DaneIdentyfikacyjne.")
    nazwa = _tekst(dane_id, "f:Nazwa")
    nip = _tekst_opcjonalny(dane_id, "f:NIP")
    identyfikator = None if nip is not None else _identyfikator_nabywcy(dane_id)
    adres = _tekst_opcjonalny(podmiot, "f:Adres/f:AdresL1")
    return nip, identyfikator, nazwa, adres


def czytaj_fa3(zawartosc: bytes, *, sciezka_xsd: Path) -> FakturaZImportu:
    """Czyta jeden plik FA(3) i zwraca pola rejestru. Odmowa = wyjątek
    `NieprawidloweDaneError` z kodem `import_historii.zly_plik`."""
    if not zawartosc.strip():
        raise _odmow("Plik jest pusty.")
    try:
        root = etree.fromstring(zawartosc)
    except etree.XMLSyntaxError as blad:
        raise _odmow(f"Plik nie jest poprawnym XML: {blad}") from blad
    if not isinstance(root.tag, str) or root.tag != f"{{{NS_MAIN}}}Faktura":
        raise _odmow(
            "Plik nie jest fakturą FA(3) w wersji v1-0E "
            "(przestrzeń nazw wzoru 2025/06/25/13775) — program nie zgaduje "
            "w innych wersjach wzoru."
        )
    wynik = WalidatorXSD(sciezka_xsd).waliduj(zawartosc)
    if not wynik.ok:
        raise _odmow(f"Plik nie jest zgodny ze schemą FA(3): {wynik.bledy[0]}")

    naglowek = root.find("f:Naglowek", _NS)
    if naglowek is None:
        raise _odmow("XML FA(3): brakuje elementu Naglowek.")
    kod = _tekst(naglowek, "f:KodFormularza")
    wariant = _tekst(naglowek, "f:WariantFormularza")
    if kod != "FA" or wariant != "3":
        raise _odmow(f"XML FA(3): KodFormularza={kod!r}, WariantFormularza={wariant!r} — czytam wyłącznie FA(3).")

    fa = root.find("f:Fa", _NS)
    if fa is None:
        raise _odmow("XML FA(3): brakuje elementu Fa.")
    rodzaj = _tekst(fa, "f:RodzajFaktury")
    if rodzaj != "VAT":
        raise _odmow(
            f"XML FA(3): RodzajFaktury={rodzaj!r} — ta wersja importu czyta "
            "wyłącznie faktury podstawowe (VAT), bez korekt i zaliczek."
        )

    numer = _tekst(fa, "f:P_2")
    data_wystawienia = _data(_tekst(fa, "f:P_1"), "P_1 (data wystawienia)")
    p_6 = _tekst_opcjonalny(fa, "f:P_6")
    data_sprzedazy = _data(p_6, "P_6 (data sprzedaży)") if p_6 is not None else data_wystawienia

    waluta = _tekst_opcjonalny(fa, "f:KodWaluty") or "PLN"
    if waluta != "PLN":
        raise _odmow(
            f"XML FA(3): KodWaluty={waluta!r} — ta wersja importu czyta "
            "wyłącznie faktury w PLN; kwoty w innym pieniądzu bez przeliczenia "
            "nie trafiają do rejestru."
        )

    sprzedawca_nip = _tekst(root.find("f:Podmiot1", _NS), "f:DaneIdentyfikacyjne/f:NIP")
    nabywca_nip, nabywca_identyfikator, nabywca_nazwa, nabywca_adres = _podmiot2(root)

    netto = _suma_pola(fa, "P_13_")
    vat = _suma_pola(fa, "P_14_")
    brutto = Decimal(_tekst(fa, "f:P_15").replace(",", "."))
    if abs(netto + vat - brutto) > _TOLERANCJA:
        raise _odmow(
            f"XML FA(3): suma P_13 ({netto}) i P_14 ({vat}) nie zgadza się "
            f"z P_15 ({brutto}) — plik wewnętrznie niespójny."
        )

    # Kilka różnych terminów to raty: FA(3) nie podaje kwoty każdej raty, więc żadnej daty nie wybieramy.
    # Termin zostaje pusty, a liczbę terminów podgląd pokazuje jako uwagę.
    terminy = sorted(
        {(element.text or "").strip() for element in fa.findall("f:Platnosc/f:TerminPlatnosci/f:Termin", _NS)} - {""}
    )
    termin = terminy[0] if len(terminy) == 1 else None
    return FakturaZImportu(
        numer=numer,
        data_wystawienia=data_wystawienia,
        data_sprzedazy=data_sprzedazy,
        sprzedawca_nip=sprzedawca_nip,
        nabywca_nip=nabywca_nip,
        nabywca_nazwa=nabywca_nazwa,
        nabywca_adres=nabywca_adres,
        netto=netto,
        vat=vat,
        brutto=brutto,
        waluta=waluta,
        termin_platnosci=_data(termin, "Termin płatności") if termin is not None else None,
        liczba_pozycji=len(fa.findall("f:FaWiersz", _NS)),
        plik_sha256=hashlib.sha256(zawartosc).hexdigest(),
        nabywca_identyfikator=nabywca_identyfikator,
        liczba_terminow_platnosci=len(terminy),
    )
