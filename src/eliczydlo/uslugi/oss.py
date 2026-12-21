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
from eliczydlo.oss.model import czy_numer_im, zaokr
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi.wejscie import operacja

RODZAJ_ZLOZENIA = "VIU-DO"
RODZAJ_ZLOZENIA_IOSS = "VIOSS-DO"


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


def zarejestruj_ioss(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_im: str,
    data_zgloszenia: date,
    posrednik_numer_im: str | None,
) -> None:
    """Zgłoszenie IOSS (art. 138e ustawy o VAT): numer IM i dzień zgłoszenia. Pośrednik odmawia przed zapisem.
    Jedno zgłoszenie na podmiot: drugie to odmowa, zmiana numeru nie wchodzi w tej wersji."""
    numer = numer_im.strip().upper()
    if not czy_numer_im(numer):
        raise OssError(
            "Numer IM ma postać IM, trzech cyfr, sześciu cyfr i znaku kontrolnego (12 znaków).",
            kod="ioss.numer_im",
        )
    posrednik = (posrednik_numer_im or "").strip().upper() or None
    if posrednik is not None:
        # Przy pośredniku deklarację IOSS składa pośrednik (art. 138g ust. 1 ustawy o VAT). Program nie
        # prowadzi pośrednika (art. 138c-138d), więc zgłoszenie z pośrednikiem zapisywałoby deklarację
        # dla podatnika, który jej nie składa. Odmowa przed zapisem.
        raise OssError(
            "Zgłoszenie IOSS z pośrednikiem nie jest obsługiwane: deklarację VIOSS-DO składa pośrednik "
            "(art. 138g ust. 1 ustawy o VAT), a program go nie prowadzi. Rozlicz tę sprzedaż poza programem.",
            kod="ioss.posrednik",
        )
    with operacja(conn, kontekst), transakcja(conn):
        if sprzedaz.zgloszenie_ioss(conn) is not None:
            raise OssError(
                "Podatnik jest już zgłoszony do IOSS. Zmiana numeru IM nie wchodzi w tej wersji programu.",
                kod="ioss.juz_zgloszony",
            )
        conn.execute(
            "INSERT INTO ioss_rejestracja (id, numer_im, data_zgloszenia, posrednik_numer_im) "
            "VALUES (1, ?, ?, ?)",
            (numer, data_zgloszenia.isoformat(), posrednik),
        )


def zloz_deklaracje_ioss(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    miesiac: int,
    zlozono: date,
    identyfikator: str | None = None,
) -> int:
    """Odnotowuje złożenie deklaracji IOSS za miesiąc (wpis w rejestrze złożeń, kanał `inny`). Zwraca id wpisu."""
    if not 1 <= miesiac <= 12:
        raise OssError(f"Miesiąc to 1-12, nie {miesiac}.", kod="ioss.miesiac")
    okres = f"{rok:04d}-{miesiac:02d}"
    with operacja(conn, kontekst), transakcja(conn):
        return uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst,
            kanal="inny",
            rodzaj=RODZAJ_ZLOZENIA_IOSS,
            zlozono=zlozono.isoformat(),
            status="wyslane",
            zrodlo="recznie",
            okres=okres,
            identyfikator=identyfikator,
        )


def deklaracja_ioss(conn: sqlite3.Connection, rok: int, miesiac: int) -> sprzedaz.DeklaracjaIoss:
    if not 1 <= miesiac <= 12:
        raise OssError(f"Miesiąc to 1-12, nie {miesiac}.", kod="ioss.miesiac")
    return sprzedaz.deklaracja_ioss(conn, rok, miesiac)


def wydruk_deklaracji_ioss(dekl: sprzedaz.DeklaracjaIoss, nip: str, termin: date) -> str:
    """Kwoty IOSS za miesiąc do przepisania do e-formularza VIOSS-DO, tekstem (art. 138g ust. 4)."""
    linie = [
        f"Deklaracja IOSS (VIOSS-DO) za {dekl.miesiac:02d}.{dekl.rok} (NIP {nip}), kwoty w euro.",
        f"Termin złożenia: {termin.isoformat()} (koniec miesiąca następującego po miesiącu, "
        "art. 138g ust. 2 ustawy o VAT).",
    ]
    if dekl.kurs_ebc_pln is not None:
        linie.append(
            f"Kurs EBC z {dekl.koniec.isoformat()}: {dekl.kurs_ebc_pln} zł za euro (art. 138g ust. 7)."
        )
    if not dekl.wiersze:
        linie.append("Brak sprzedaży w procedurze importu IOSS w tym miesiącu: deklaracja zerowa.")
    for wiersz in dekl.wiersze:
        linie.append(
            f"  {wiersz.kraj}, stawka {wiersz.stawka}%: netto {wiersz.netto_eur} EUR, "
            f"VAT {wiersz.vat_eur} EUR"
        )
    linie.append(f"Kwota podatku należnego ogółem: {zaokr(dekl.vat_ogolem)} EUR.")
    linie.append("Program niczego nie wysyła. Składa podatnik w e-Urzędzie Skarbowym.")
    return "\n".join(linie)


def stan_ioss(conn: sqlite3.Connection, na_dzien: date) -> tuple[sprzedaz.ZgloszenieIoss | None, Decimal | None]:
    """Zgłoszenie IOSS i próg przesyłki na rok dnia. Brak kursu EBC z pazdziernika daje `None`, a nie błąd:
    to odczyt, który ma pokazać brakujący kurs, a nie przerywać ekran."""
    zgloszenie = sprzedaz.zgloszenie_ioss(conn)
    try:
        prog = sprzedaz.prog_ioss(conn, na_dzien.year)
    except OssError as blad:
        if blad.kod != "ioss.brak_kursu_progu":
            raise
        prog = None
    return zgloszenie, prog


def ewidencja_ioss(conn: sqlite3.Connection, rok: int) -> tuple[sprzedaz.WpisEwidencjiIoss, ...]:
    return sprzedaz.ewidencja_ioss(conn, rok)


def wydruk_ewidencji_ioss(wpisy: tuple[sprzedaz.WpisEwidencjiIoss, ...], rok: int) -> str:
    """Zestawienie IOSS za rok, tekstem: jedna linia na transakcję. To nie jest ewidencja z art. 138h
    ust. 1 ustawy o VAT: ta wymaga pól z art. 63c ust. 2 rozporządzenia 282/2011, których program nie prowadzi."""
    linie = [
        f"Zestawienie IOSS za {rok} (pomocnicze, nie ewidencja z art. 138h; kwoty w walucie faktury, netto)."
    ]
    if not wpisy:
        linie.append("Brak transakcji IOSS w tym roku.")
    for wpis in wpisy:
        linie.append(
            f"{wpis.data_sprzedazy.isoformat()} {wpis.numer_faktury} {wpis.kraj}, "
            f"stawka {wpis.stawka_panstwa}%: netto {wpis.netto} {wpis.waluta}"
        )
    linie.append(
        "Do ewidencji z art. 138h brakuje w tym zestawieniu: opisu, ilości towaru i kwoty VAT w walucie, "
        "dat i kwot płatności oraz numeru zamówienia (art. 63c ust. 2 rozporządzenia 282/2011). "
        "Ewidencję prowadzi się poza programem."
    )
    return "\n".join(linie)
