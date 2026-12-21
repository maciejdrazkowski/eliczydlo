"""Przelew w mechanizmie podzielonej płatności (MPP) za zakup z fakturą,
w której P_18A = 1.

Komunikat przelewu z art. 108a ust. 3 ustawy o VAT ma cztery pola: kwotę
podatku, kwotę brutto, numer faktury (od 1.01.2027 r. dla faktury
ustrukturyzowanej numer KSeF) i NIP dostawcy. Wszystkie cztery biorą się
z zapisu faktury zakupu, nie z wpisu człowieka, więc komunikat nie zgaduje
żadnej wartości. Gdy nie da się odczytać P_18A z dokumentu, komunikat się
nie składa: to odmowa z powodem, nie komunikat z wartością zastępczą.

Moduł nie zna dopasowania wyciągu (`bank.dopasowanie`), żeby ten drugi mógł
go importować bez cyklu."""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from decimal import Decimal

from lxml import etree

from eliczydlo.bledy import BankError
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.podatki import rejestr_regul


def numer_ksef_w_komunikacie(dzien: date) -> bool:
    """Czy od tego dnia numer KSeF zastępuje numer faktury w komunikacie MPP dla faktury
    ustrukturyzowanej (art. 108a ust. 3 pkt 3 ustawy o VAT). Ten sam dzień obowiązuje numer KSeF
    w tytule przelewu za fakturę (art. 108g ust. 1), więc dopasowanie wyciągu też z niego korzysta."""
    return rejestr_regul.wartosc(rejestr_regul.VAT_MPP_NUMER_KSEF_W_KOMUNIKACIE, dzien) == 1


def czy_mpp_z_dokumentu(sciezka_xml: str | None) -> bool | None:
    """P_18A z dokumentu faktury zakupu: True dla "1" (MPP obowiązkowy),
    False dla "2", None gdy nie da się tego ustalić: brak pliku, plik
    nieczytelny, brak pola albo więcej niż jedno pole. Dokument dostawcy
    z zewnątrz jest czytany bez rozwiązywania encji i bez sieci."""
    if not sciezka_xml:
        return None
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        drzewo = etree.parse(sciezka_xml, parser)
    except (OSError, etree.XMLSyntaxError):
        return None
    wartosci = drzewo.findall(".//{*}Adnotacje/{*}P_18A")
    if len(wartosci) != 1:
        return None
    return {"1": True, "2": False}.get((wartosci[0].text or "").strip())


def obowiazek_mpp(brutto: Decimal, sciezka_xml: str | None, data_platnosci: date) -> bool | None:
    """Czy zapłata za fakturę zakupu musi iść w MPP (art. 108a ust. 1a ustawy o VAT): faktura z P_18A = 1
    i kwota należności ogółem powyżej progu z rejestru. `None`, gdy P_18A nie da się odczytać: brak
    pewnej odpowiedzi to brak obowiązku w ogóle, nie `False`."""
    mpp = czy_mpp_z_dokumentu(sciezka_xml)
    if mpp is None:
        return None
    if not mpp:
        return False
    return brutto > rejestr_regul.wartosc(rejestr_regul.VAT_PROG_MPP_BRUTTO, data_platnosci)


_ZNACZNIK_VAT_W_OPISIE = re.compile(r"/VAT/(\d+(?:[.,]\d{1,2})?)")


def kwota_vat_w_opisie(opis: str) -> Decimal | None:
    """Kwota z podpola `/VAT/` w opisie operacji wyciągu. Banki wpisują ją przy zapłacie w MPP
    (MT940 i CSV). Brak podpola to brak informacji, a nie dowód, że MPP nie było."""
    dopasowanie = _ZNACZNIK_VAT_W_OPISIE.search(opis)
    if dopasowanie is None:
        return None
    return Decimal(dopasowanie.group(1).replace(",", "."))


def komunikat_mpp_dla_faktury(
    conn: sqlite3.Connection, faktura_zakupu_id: int, data_platnosci: date
) -> str | None:
    """Tekst komunikatu MPP dla faktury zakupu. None, gdy P_18A = 2 (zapłata
    zwykłym przelewem). BankError, gdy P_18A nie da się ustalić albo faktury
    nie ma: komunikat bez pewnego P_18A byłby zgadywaniem."""
    wiersz = conn.execute(
        "SELECT numer_faktury, sprzedawca_nip, "
        "CASE WHEN zrodlo = 'ksef' THEN nr_ksef END AS nr_ksef, vat, brutto, sciezka_xml "
        "FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise BankError(
            f"Brak faktury zakupu id={faktura_zakupu_id}", kod="bank.nieznana_faktura_zakupu"
        )
    numer_faktury, nip, nr_ksef, vat, brutto, sciezka_xml = wiersz
    mpp = czy_mpp_z_dokumentu(sciezka_xml)
    if mpp is None:
        raise BankError(
            f"Nie da się ustalić P_18A faktury {numer_faktury} (brak pliku XML albo pola "
            "P_18A), więc komunikat MPP nie powstaje.",
            kod="bank.brak_p18a",
        )
    if not mpp:
        return None
    if nr_ksef and numer_ksef_w_komunikacie(data_platnosci):
        numer = f"numer KSeF {nr_ksef}"
    else:
        numer = f"numer faktury {numer_faktury}"
    return (
        f"komunikat MPP (art. 108a ust. 3 ustawy o VAT): kwota podatku "
        f"{formatuj_kwote(Decimal(vat))} zł; kwota brutto {formatuj_kwote(Decimal(brutto))} zł; "
        f"{numer}; NIP dostawcy {nip}"
    )
