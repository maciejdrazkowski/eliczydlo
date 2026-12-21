"""Procedura OSS, warstwa usług. CLI, okno i strona wołają te same funkcje przez `klienci.polecenia`.

* `zarejestruj` zapisuje rejestrację w procedurze unijnej (art. 130b ustawy o VAT); od tego dnia
  każda sprzedaż WSTO/TBE idzie w kraju konsumenta.
* `ustaw_kurs_ebc` wpisuje kurs EBC z ostatniego dnia kwartału do przeliczenia kwot VIU-DO.
* `zloz_deklaracje` odnotowuje złożenie VIU-DO w rejestrze złożeń. Program niczego nie wysyła.
* `deklaracja` i `stan` tylko czytają.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal, InvalidOperation

from eliczydlo.bledy import NieprawidloweDaneError, OssError
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.oss import sprzedaz
from eliczydlo.oss.model import zaokr
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi.wejscie import operacja

RODZAJ_ZLOZENIA = "VIU-DO"


def zarejestruj(conn: sqlite3.Connection, *, kontekst: Kontekst, data_rejestracji: date) -> None:
    """Rejestracja w OSS od `data_rejestracji`. Jedna rejestracja na podmiot: druga to odmowa."""
    with operacja(conn, kontekst), transakcja(conn):
        if sprzedaz.rejestracja(conn) is not None:
            raise OssError(
                "Podatnik jest już zarejestrowany w OSS. Zmiana państwa identyfikacji nie wchodzi "
                "w tej wersji programu.",
                kod="oss.juz_zarejestrowany",
            )
        conn.execute(
            "INSERT INTO oss_rejestracja (id, data_rejestracji) VALUES (1, ?)",
            (data_rejestracji.isoformat(),),
        )


def ustaw_kurs_ebc(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dzien: date,
    kurs_pln: Decimal | str,
    zrodlo: str,
) -> None:
    """Kurs EUR z EBC (złote za euro) z dnia `dzien`. Zapis zastępuje wcześniejszy wpis tego dnia.
    Kurs z formularza przychodzi napisem (`"4,25"` albo `"4.25"`)."""
    try:
        kurs_pln = Decimal(str(kurs_pln).strip().replace(",", "."))
    except InvalidOperation as blad:
        raise NieprawidloweDaneError("kurs: kurs EBC to liczba złotych za euro.") from blad
    if kurs_pln <= 0:
        raise OssError("Kurs EBC to dodatnia liczba złotych za euro.", kod="oss.kurs_ebc")
    if not zrodlo.strip():
        raise OssError("Kurs EBC wymaga źródła (np. adres publikacji EBC).", kod="oss.kurs_ebc_zrodlo")
    with operacja(conn, kontekst), transakcja(conn):
        conn.execute(
            "INSERT INTO oss_kurs_ebc (dzien, kurs_pln, zrodlo) VALUES (?, ?, ?) "
            "ON CONFLICT(dzien) DO UPDATE SET kurs_pln = excluded.kurs_pln, zrodlo = excluded.zrodlo",
            (dzien.isoformat(), str(kurs_pln), zrodlo.strip()),
        )


def zloz_deklaracje(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    kwartal: int,
    zlozono: date,
    identyfikator: str | None = None,
) -> int:
    """Odnotowuje złożenie VIU-DO za kwartał (wpis w rejestrze złożeń, kanał `inny`). Zwraca id wpisu."""
    okres = sprzedaz.okres_viu_do(rok, kwartal)
    with operacja(conn, kontekst), transakcja(conn):
        return uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst,
            kanal="inny",
            rodzaj=RODZAJ_ZLOZENIA,
            zlozono=zlozono.isoformat(),
            status="wyslane",
            zrodlo="recznie",
            okres=okres,
            identyfikator=identyfikator,
        )


def deklaracja(conn: sqlite3.Connection, rok: int, kwartal: int) -> sprzedaz.Deklaracja:
    return sprzedaz.deklaracja(conn, rok, kwartal)


def stan(conn: sqlite3.Connection, na_dzien: date) -> sprzedaz.Stan:
    return sprzedaz.stan(conn, na_dzien)


def wydruk_deklaracji(dekl: sprzedaz.Deklaracja, nip: str, termin: date) -> str:
    """Kwoty do przepisania do e-formularza VIU-DO (schemat XML nie jest w programie, patrz README).
    Kwoty w euro, dwa miejsca po przecinku; termin z terminarza."""
    linie = [
        f"VIU-DO za {dekl.kwartal}. kwartał {dekl.rok} (NIP {nip}), kwoty w euro.",
        f"Termin złożenia: {termin.isoformat()} (koniec miesiąca po kwartale, art. 130c ust. 2 ustawy o VAT).",
    ]
    if dekl.kurs_ebc_pln is not None:
        linie.append(
            f"Kurs EBC z {dekl.koniec.isoformat()}: {dekl.kurs_ebc_pln} zł za euro (art. 130c ust. 7)."
        )
    if not dekl.wiersze:
        linie.append("Brak sprzedaży w procedurze OSS w tym kwartale: deklaracja zerowa.")
    for wiersz in dekl.wiersze:
        linie.append(
            f"  {wiersz.kraj}, stawka {wiersz.stawka}%: netto {wiersz.netto_eur} EUR, "
            f"VAT {wiersz.vat_eur} EUR"
        )
    linie.append(f"Kwota podatku należnego ogółem: {zaokr(dekl.vat_ogolem)} EUR.")
    linie.append("Program niczego nie wysyła. Składa podatnik w e-Urzędzie Skarbowym.")
    return "\n".join(linie)
