"""Przelew w mechanizmie podzielonej płatności (MPP) za zakup z fakturą,
w której P_18A = 1.

Komunikat przelewu z art. 108a ust. 3 ustawy o VAT ma cztery pola: kwotę
podatku, kwotę brutto, numer faktury (od 1.01.2027 r. dla faktury
ustrukturyzowanej numer KSeF) i NIP dostawcy. Wszystkie cztery biorą się
z zapisu faktury zakupu, nie z wpisu człowieka, więc komunikat nie zgaduje
żadnej wartości. Gdy nie da się odczytać P_18A z dokumentu, komunikat się
nie składa: to odmowa z powodem, nie komunikat z wartością zastępczą.

Kwoty w złotych dla faktury w walucie obcej liczy `kwoty_pln_zakupu` po kursie VAT,
tym samym co rejestr VAT. Próg i komunikat nie porównują liczby w walucie z progiem w złotych.

Moduł nie zna dopasowania wyciągu (`bank.dopasowanie`), żeby ten drugi mógł
go importować bez cyklu."""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from decimal import Decimal

from lxml import etree

from eliczydlo.bledy import BankError, KsiegiError, VatJpkError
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


def kwoty_pln_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> tuple[Decimal, Decimal]:
    """Podatek i brutto faktury zakupu w złotych: próg MPP (art. 108a ust. 1a ustawy o VAT) i kwoty
    komunikatu (ust. 3) liczą się w złotych. PLN bez przeliczenia. Waluta obca: netto i VAT po kursie VAT
    (art. 31a ustawy o VAT), tym samym co rejestr VAT. Brak kwoty w złotych to BankError (`bank.mpp_brak_kursu`,
    rodzina braku kwoty, nie tylko kursu). Przyczynę niesie `__cause__`: `ZakupXmlError` przy pliku XML, `VatJpkError`
    przy kursie, `KsiegiError` przy korekcie w walucie bez faktury pierwotnej w programie (`ksiegi.korekta_waluta_bez_oryginalu`).
    Program nie zgaduje kwoty w złotych."""
    # Import w funkcji: `jpk.dane` importuje ten moduł, a rejestr VAT czyta `jpk`, więc na górze zamknąłby cykl.
    from eliczydlo.rejestr_vat.model import kwoty_nalezne_zakupu, kwoty_zakupu_pln

    wiersz = conn.execute(
        "SELECT waluta FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if wiersz is None:
        raise BankError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="bank.nieznana_faktura_zakupu")
    waluta = wiersz[0]
    if waluta == "PLN":
        # Kwoty po korektach: faktura RR ma w wierszu zakupu kwoty z wystawienia.
        _, vat, brutto = kwoty_nalezne_zakupu(conn, faktura_zakupu_id)
        return vat, brutto
    try:
        netto_pln, vat_pln = kwoty_zakupu_pln(conn, faktura_zakupu_id)
    except (VatJpkError, KsiegiError) as blad:
        # Kod jest ten sam dla każdej odmowy źródłowej; wołający rozróżniają przyczynę po `__cause__`.
        raise BankError(str(blad), kod="bank.mpp_brak_kursu") from blad
    return vat_pln, netto_pln + vat_pln


def vat_pln_zakupu_lub_none(conn: sqlite3.Connection, faktura_zakupu_id: int) -> Decimal | None:
    """Podatek w złotych do porównania z kwotą `/VAT/` z opisu wyciągu. `None`, gdy faktura w walucie nie
    ma kwoty w złotych (kurs albo XML): wtedy porównanie nic nie rozstrzyga, a program nie zgaduje kursu."""
    try:
        return kwoty_pln_zakupu(conn, faktura_zakupu_id)[0]
    except BankError as blad:
        if blad.kod != "bank.mpp_brak_kursu":
            raise
        return None


def xml_nieczytelny(sciezka_xml: str | None) -> bool:
    """Czy plik faktury wskazany w bazie nie daje się otworzyć ani sparsować tym samym parserem co `czy_mpp_z_dokumentu`.

    Pusta ścieżka to faktura spoza KSeF bez pliku, a nie błąd odczytu, więc wtedy `False`. Brak pliku przy
    wskazanej ścieżce to `True`: `czy_mpp_z_dokumentu` daje wtedy `None`, a `None` nie jest brakiem obowiązku."""
    if not sciezka_xml:
        return False
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        etree.parse(sciezka_xml, parser)
    except (OSError, etree.XMLSyntaxError):
        return True
    return False


def obowiazek_mpp(conn: sqlite3.Connection, faktura_zakupu_id: int, data_platnosci: date) -> bool | None:
    """Czy zapłata za fakturę zakupu musi iść w MPP (art. 108a ust. 1a ustawy o VAT): faktura z P_18A = 1
    i kwota należności ogółem w złotych powyżej progu z rejestru. `None`, gdy P_18A nie da się odczytać: brak
    pewnej odpowiedzi to brak obowiązku w ogóle, nie `False`. Przy P_18A = 1 bez kwoty w złotych
    BankError (`bank.mpp_brak_kursu`, przyczyna w `__cause__`): bez kwoty w złotych nie wiadomo, czy próg przekroczono."""
    wiersz = conn.execute("SELECT sciezka_xml FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()
    if wiersz is None:
        raise BankError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="bank.nieznana_faktura_zakupu")
    mpp = czy_mpp_z_dokumentu(wiersz[0])
    if mpp is None:
        return None
    if not mpp:
        return False
    _, brutto_pln = kwoty_pln_zakupu(conn, faktura_zakupu_id)
    return brutto_pln > rejestr_regul.wartosc(rejestr_regul.VAT_PROG_MPP_BRUTTO, data_platnosci)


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
        "CASE WHEN zrodlo = 'ksef' THEN nr_ksef END AS nr_ksef, sciezka_xml, anulowany_powod "
        "FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise BankError(
            f"Brak faktury zakupu id={faktura_zakupu_id}", kod="bank.nieznana_faktura_zakupu"
        )
    numer_faktury, nip, nr_ksef, sciezka_xml, anulowany_powod = wiersz
    if anulowany_powod is not None:
        raise BankError(
            f"Faktura zakupu id={faktura_zakupu_id} jest wycofana ({anulowany_powod}), więc nie ma czego opłacić. "
            "Nic nie zapisano.",
            kod="bank.faktura_wycofana",
        )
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
    vat_pln, brutto_pln = kwoty_pln_zakupu(conn, faktura_zakupu_id)
    return (
        f"komunikat MPP (art. 108a ust. 3 ustawy o VAT): kwota podatku "
        f"{formatuj_kwote(vat_pln)} zł; kwota brutto {formatuj_kwote(brutto_pln)} zł; "
        f"{numer}; NIP dostawcy {nip}"
    )
