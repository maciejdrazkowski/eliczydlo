"""Zapłaty za faktury sprzedaży na metodzie kasowej (art. 21 ust. 1 ustawy o VAT).

Tu wpisuje się zapłatę spoza wyciągu bankowego. Zapłaty z dopasowanego wyciągu czyta
`podatki.vat_kasowy` z `wyciag_pozycja`. Okno, strona i CLI wołają tę funkcję przez
`klienci.polecenia`, więc każdy klient zapisuje to samo i z tą samą walidacją."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal, InvalidOperation

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy
from eliczydlo.uslugi.wejscie import operacja


def _kwota(tekst: str) -> Decimal:
    """Kwota z pola formularza: `4000`, `4000,00`, `4 000.00`. Zły zapis to odmowa, nie zero."""
    try:
        return Decimal(tekst.strip().replace(" ", "").replace(",", "."))
    except InvalidOperation:
        raise NieprawidloweDaneError(
            f"Nie czytam kwoty {tekst!r}: podaj kwotę brutto liczbą, np. 4000,00.",
            kod="podatki.vat_kasowy_kwota",
        ) from None


def _zaplacone(conn: sqlite3.Connection, faktura_id: int) -> Decimal:
    """Suma zapłat brutto już wpisanych za fakturę: z wyciągu (wpływy) i ręcznych."""
    suma = Decimal("0")
    for (kwota,) in conn.execute(
        "SELECT kwota FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ):
        if Decimal(kwota) > 0:
            suma += Decimal(kwota)
    for (kwota,) in conn.execute(
        "SELECT kwota_brutto FROM vat_kasowy_zaplata WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ):
        suma += Decimal(kwota)
    return suma


def zaplac_fakture(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    data_zaplaty: date,
    kwota: str,
) -> None:
    """Zapisuje zapłatę brutto `kwota` (tekst z formularza) za fakturę sprzedaży `faktura_id` z dnia `data_zaplaty`.

    Odmowa, gdy faktura nie jest na metodzie kasowej, gdy zapłata przekroczy brutto faktury
    (nadpłata nie daje obowiązku), albo gdy nabywca niebędący czynnym podatnikiem zapłacił po
    180. dniu: obowiązek już powstał tego dnia, więc taka zapłata nie zmienia rozliczenia."""
    kwota_zl = _kwota(kwota)
    if kwota_zl <= 0:
        raise NieprawidloweDaneError(
            "Zapłata musi być dodatnia.", kod="podatki.vat_kasowy_kwota"
        )
    wiersz = conn.execute(
        "SELECT w.kasowa, w.nabywca_czynny, f.brutto, f.data_sprzedazy, f.data_wystawienia, f.numer "
        "FROM rejestr_vat_sprzedaz w JOIN faktura_sprzedazy f ON f.id = w.faktura_sprzedazy_id "
        "WHERE w.faktura_sprzedazy_id = ?",
        (faktura_id,),
    ).fetchone()
    if wiersz is None or wiersz[0] != 1:
        raise NieprawidloweDaneError(
            f"Faktura nr {faktura_id} nie jest na metodzie kasowej: zapłatę wpisuje się tylko za "
            "fakturę z wierszem kasowym w rejestrze sprzedaży.",
            kod="podatki.vat_kasowy_nie_kasowa",
        )
    nabywca_czynny, brutto, sprzedaz, wystawienie, numer = wiersz[1], Decimal(wiersz[2]), wiersz[3], wiersz[4], wiersz[5]
    if not nabywca_czynny:
        dzien_180 = podatki_vat_kasowy.dzien_180(date.fromisoformat(sprzedaz or wystawienie))
        if data_zaplaty > dzien_180:
            raise NieprawidloweDaneError(
                f"Faktura {numer}: nabywca nie jest czynnym podatnikiem VAT, a zapłata przypada po "
                f"180. dniu ({dzien_180.isoformat()}). Obowiązek powstał tego dnia w całej kwocie, "
                "więc ta zapłata nie zmienia rozliczenia; wpisz ją tylko wtedy, gdy przyszła wcześniej.",
                kod="podatki.vat_kasowy_po_180_dniu",
            )
    zaplacone = _zaplacone(conn, faktura_id)
    if zaplacone + kwota_zl > brutto:
        raise NieprawidloweDaneError(
            f"Faktura {numer}: brutto {brutto} zł, zapłacone już {zaplacone} zł. Zapłata {kwota} zł "
            "przekroczy wartość faktury, a nadpłata nie daje obowiązku podatkowego.",
            kod="podatki.vat_kasowy_nadplata",
        )
    with operacja(conn, kontekst), transakcja(conn):
        conn.execute(
            "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) "
            "VALUES (?, ?, ?)",
            (faktura_id, data_zaplaty.isoformat(), str(kwota_zl)),
        )
        dziennik.zapisz(
            conn,
            operacja="vat_kasowy_zaplata",
            encja="faktura_sprzedazy",
            encja_id=faktura_id,
            dane_po={"data_zaplaty": data_zaplaty.isoformat(), "kwota_brutto": str(kwota_zl)},
        )
