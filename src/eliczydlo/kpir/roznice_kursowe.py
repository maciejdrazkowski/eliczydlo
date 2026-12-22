"""Różnice kursowe z art. 24c ustawy o PIT przy zapłacie albo wpływie w walucie obcej.

Wołane z `bank.dopasowanie.zatwierdz_dopasowanie` w tej samej transakcji co
przypisanie pozycji wyciągu do faktury: gdy różnicy nie da się policzyć albo
zaksięgować, przypisanie też się nie zapisuje.

Wzór (art. 24c ust. 2 i 3): część netto faktury w walucie wyceniona kursem NBP
z dnia powstania kosztu albo przychodu (`netto_pln` faktury zakupu,
`netto_pln_kpir` faktury sprzedaży) porównana z tą samą częścią wyceniona kursem
dnia zapłaty albo wpływu. Zapłata w złotych daje kurs wynikający z kwoty
(zapłata w złotych podzielona przez część brutto faktury w walucie). Rachunek w
walucie faktury daje kurs podany przez człowieka: kurs NBP z ostatniego dnia
roboczego przed dniem zapłaty (art. 24c ust. 4), bo program nie zna kursu, po
którym bank przeliczył wpływ.

Zapłata z rachunku w złotych może pokrywać część faktury: człowiek podaje kwotę w
walucie faktury, jaką przelew pokrywa, a program liczy różnicę tylko z tej części
(netto i netto_pln w tej samej proporcji). Kolejne zapłaty z rachunku w złotych
tej samej faktury liczą się tak samo, każda we własnym wierszu `roznica_kursowa`,
dopóki ich kwoty w walucie faktury nie dojdą do brutto. Część netto po kursie NBP
liczy się jako różnica między częścią pokrytą łącznie a tym, co wcześniej
zaksięgowano, więc po pełnym pokryciu suma części daje `netto_pln` co do grosza.
Zapłata z rachunku w walucie faktury musi pokrywać całą fakturę i nie łączy się z
wcześniejszymi zapłatami. Zapłaty przed wystawieniem faktury też nie liczy:
przypisanie zatrzymuje się do rozstrzygnięcia.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import BankError
from eliczydlo.kpir import model as kpir_model

_GROSZ = Decimal("0.01")
_PLN = "PLN"


@dataclass(frozen=True)
class _Faktura:
    numer: str
    waluta: str
    data_wystawienia: date
    netto: Decimal
    brutto: Decimal
    #: Część netto po kursie NBP z dnia powstania; `None`, gdy faktura nie ma jej w bazie.
    netto_pln: Decimal | None
    korekta: bool


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _wczytaj_fakture(conn: sqlite3.Connection, typ: str, faktura_id: int) -> _Faktura:
    if typ == "zakup":
        wiersz = conn.execute(
            "SELECT numer_faktury, waluta, data_wystawienia, netto, brutto, netto_pln, 0 "
            "FROM faktura_zakupu WHERE id = ?",
            (faktura_id,),
        ).fetchone()
    else:
        wiersz = conn.execute(
            "SELECT numer, waluta, data_wystawienia, netto, brutto, netto_pln_kpir, "
            "koryguje_fakture_id IS NOT NULL FROM faktura_sprzedazy WHERE id = ?",
            (faktura_id,),
        ).fetchone()
    if wiersz is None:
        raise BankError(
            f"Brak faktury id={faktura_id} w rejestrze {'zakupów' if typ == 'zakup' else 'sprzedaży'}.",
            kod="bank.nieznana_faktura",
        )
    return _Faktura(
        numer=wiersz[0],
        waluta=wiersz[1],
        data_wystawienia=date.fromisoformat(wiersz[2]),
        netto=Decimal(wiersz[3]),
        brutto=Decimal(wiersz[4]),
        netto_pln=None if wiersz[5] is None else Decimal(wiersz[5]),
        korekta=bool(wiersz[6]),
    )


def _rozliczone(conn: sqlite3.Connection, typ: str, faktura_id: int) -> tuple[Decimal, Decimal]:
    """Co już pokryły zapłaty tej faktury: suma kwot w walucie faktury i suma części
    netto po kursie NBP, obie z wierszy `roznica_kursowa`."""
    kolumna = "faktura_zakupu_id" if typ == "zakup" else "faktura_sprzedazy_id"
    wiersze = conn.execute(
        f"SELECT kwota_waluty, wartosc_nbp_pln FROM roznica_kursowa WHERE {kolumna} = ?",
        (faktura_id,),
    ).fetchall()
    pokryte = sum((Decimal(kwota) for kwota, _ in wiersze), Decimal("0"))
    nbp = sum((Decimal(wartosc) for _, wartosc in wiersze), Decimal("0"))
    return pokryte, nbp


def _inna_pozycja_bez_wiersza(conn: sqlite3.Connection, typ: str, faktura_id: int, pozycja_id: int) -> int | None:
    """Inna pozycja wyciągu tej samej faktury bez wiersza `roznica_kursowa`. Tak zostaje przypisana
    para z automatu (`dopasuj_wszystkie` zapisuje tylko przypisanie) albo zapłata sprzed tej zmiany,
    która wyszła z zerową różnicą. Nie wiadomo wtedy, ile ta pozycja pokryła, więc nie wolno liczyć
    kolejnej zapłaty tej faktury."""
    kolumna = "faktura_zakupu_id" if typ == "zakup" else "faktura_sprzedazy_id"
    wiersz = conn.execute(
        f"SELECT w.id FROM wyciag_pozycja w WHERE w.{kolumna} = ? AND w.id <> ? "
        "AND NOT EXISTS (SELECT 1 FROM roznica_kursowa r WHERE r.pozycja_id = w.id) "
        "ORDER BY w.id LIMIT 1",
        (faktura_id, pozycja_id),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def zaksieguj_pare(
    conn: sqlite3.Connection,
    *,
    pozycja_id: int,
    faktura_id: int,
    typ: str,
    kwota: Decimal,
    data_platnosci: date,
    waluta_rachunku: str | None,
    kurs_platnosci: Decimal | None,
    kwota_waluty: Decimal | None,
) -> None:
    """Liczy różnicę kursową dla pary i wpisuje ją do KPiR w miesiącu zapłaty albo
    wpływu. Faktura w złotych nie ma różnicy: wtedy nic się nie liczy i nic się nie
    zapisuje, a odmowy dotyczą wyłącznie faktur w walucie obcej.

    `kwota` to kwota pozycji wyciągu ze znakiem (zakup: ujemna, sprzedaż: dodatnia).
    `waluta_rachunku` to waluta rachunku z kartoteki, `None` gdy jej brak.
    `kurs_platnosci` to kurs NBP z dnia przed zapłatą; podaje się go tylko przy
    rachunku w walucie faktury.
    `kwota_waluty` to część faktury w jej walucie, jaką pokrywa przelew z rachunku
    w złotych. Wymagana przy takim rachunku, bo program nie zgaduje, czy przelew
    zamyka całą fakturę. Przy rachunku w walucie faktury podaje się ją zawsze pustą.
    """
    faktura = _wczytaj_fakture(conn, typ, faktura_id)
    if faktura.waluta == _PLN:
        if kurs_platnosci is not None:
            raise BankError(
                "Kurs podaje się tylko przy fakturze w walucie obcej. Przy fakturze w złotych "
                "różnicy nie ma, a kurs nie jest nikomu potrzebny. Przypisanie nie zostało zapisane.",
                kod="bank.roznica_kurs_zbedny",
            )
        if kwota_waluty is not None:
            raise BankError(
                "Kwotę w walucie faktury podaje się tylko przy fakturze w walucie obcej. Przy fakturze w "
                "złotych różnicy nie ma, a kwota nie jest nikomu potrzebna. Przypisanie nie zostało zapisane.",
                kod="bank.roznica_kwota_waluty_zbedna",
            )
        return

    if faktura.korekta:
        raise BankError(
            f"Faktura {faktura.numer} w walucie obcej jest korektą. Program nie liczy dla niej "
            "różnic kursowych. Przypisanie nie zostało zapisane.",
            kod="bank.roznica_korekta",
        )
    if data_platnosci < faktura.data_wystawienia:
        raise BankError(
            f"Zapłata z {data_platnosci.isoformat()} jest przed fakturą {faktura.numer} z "
            f"{faktura.data_wystawienia.isoformat()}. Przy zapłacie przed wystawieniem program nie "
            "liczy różnicy kursowej i zatrzymuje przypisanie do rozstrzygnięcia. Przypisanie nie "
            "zostało zapisane.",
            kod="bank.roznica_przed_faktura",
        )
    if faktura.netto_pln is None:
        raise BankError(
            f"Faktura {faktura.numer} w walucie {faktura.waluta} nie ma w bazie kursu NBP i kwoty "
            "w złotych, więc nie ma z czego policzyć różnicy. Przypisanie nie zostało zapisane.",
            kod="bank.roznica_brak_kursu_faktury",
        )
    if faktura.brutto <= 0:
        raise BankError(
            f"Faktura {faktura.numer} ma brutto zero albo ujemne, więc nie da się z niej policzyć różnicy.",
            kod="bank.roznica_brutto",
        )
    if (kwota < 0) != (typ == "zakup"):
        raise BankError(
            "Znak kwoty pozycji nie zgadza się z typem faktury: zakup to wypłata, sprzedaż to wpływ. "
            "Przypisanie nie zostało zapisane.",
            kod="bank.roznica_znak_kwoty",
        )
    if waluta_rachunku is None:
        raise BankError(
            "Rachunek pozycji nie ma waluty w kartotece, więc nie wiadomo, czy zapłata była w złotych. "
            "Ustaw walutę poleceniem `bank rachunek ustaw-walute`. Program nie zgaduje złotych. "
            "Przypisanie nie zostało zapisane.",
            kod="bank.roznica_brak_waluty_rachunku",
        )

    inna = _inna_pozycja_bez_wiersza(conn, typ, faktura_id, pozycja_id)
    if inna is not None:
        raise BankError(
            f"Faktura {faktura.numer} ma już przypisaną pozycję wyciągu id={inna} bez wpisu różnicy "
            "kursowej, więc nie wiadomo, ile ona pokryła. Program nie zgaduje tej kwoty. "
            "Przypisanie nie zostało zapisane.",
            kod="bank.roznica_inna_pozycja_bez_wiersza",
        )

    pokryte, nbp_wczesniej = _rozliczone(conn, typ, faktura_id)
    kwota_abs = abs(kwota)
    if waluta_rachunku == _PLN:
        if kurs_platnosci is not None:
            raise BankError(
                "Kurs podaje się tylko przy rachunku w walucie faktury. Przy zapłacie w złotych kurs "
                "wynika z kwoty. Przypisanie nie zostało zapisane.",
                kod="bank.roznica_kurs_zbedny",
            )
        if kwota_waluty is None:
            raise BankError(
                f"Zapłata z rachunku w złotych za fakturę w walucie {faktura.waluta} wymaga kwoty w tej "
                "walucie, którą przelew pokrywa (`--kwota-waluty`). Program nie zgaduje, czy przelew "
                "zamyka całą fakturę. Przypisanie nie zostało zapisane.",
                kod="bank.roznica_brak_kwoty_waluty",
            )
        pozostalo = faktura.brutto - pokryte
        if kwota_waluty <= 0 or kwota_waluty > pozostalo:
            raise BankError(
                f"Kwota {kwota_waluty} {faktura.waluta} nie mieści się w tym, co zostało z faktury "
                f"{faktura.numer}: {pozostalo} {faktura.waluta} z {faktura.brutto} {faktura.waluta} "
                f"(wcześniejsze zapłaty pokryły {pokryte} {faktura.waluta}). Przypisanie nie zostało zapisane.",
                kod="bank.roznica_kwota_waluty_poza_zakresem",
            )
        if kwota_waluty != _zaokr(kwota_waluty):
            raise BankError(
                f"Kwota {kwota_waluty} {faktura.waluta} ma więcej niż dwa miejsca po przecinku. "
                "Przypisanie nie zostało zapisane.",
                kod="bank.roznica_kwota_waluty_poza_zakresem",
            )
        wartosc_platnosci = _zaokr(faktura.netto * kwota_abs / faktura.brutto)
        kurs_zapisany = None
        kwota_pokryta = kwota_waluty
    elif waluta_rachunku == faktura.waluta:
        if kwota_waluty is not None:
            raise BankError(
                "Kwotę w walucie faktury podaje się tylko przy rachunku w złotych. Przy rachunku w walucie "
                "faktury kwota pozycji wyciągu już ją niesie. Przypisanie nie zostało zapisane.",
                kod="bank.roznica_kwota_waluty_zbedna",
            )
        if kurs_platnosci is None or kurs_platnosci <= 0:
            raise BankError(
                f"Zapłata z rachunku w walucie {faktura.waluta} wymaga kursu NBP z ostatniego dnia "
                "roboczego przed dniem zapłaty. Podaj kurs (`bank rozstrzygnij --kurs`). Przypisanie "
                "nie zostało zapisane.",
                kod="bank.roznica_brak_kursu_platnosci",
            )
        if kwota_abs != faktura.brutto:
            raise BankError(
                f"Zapłata {kwota_abs} {faktura.waluta} nie pokrywa całej faktury {faktura.numer} "
                f"({faktura.brutto} {faktura.waluta}). Program liczy różnicę tylko z zapłaty całej "
                "faktury. Przypisanie nie zostało zapisane.",
                kod="bank.roznica_zaplata_czesciowa",
            )
        if pokryte > 0:
            raise BankError(
                f"Faktura {faktura.numer} ma już zapłaty z rachunku w złotych na {pokryte} {faktura.waluta}. "
                "Zapłata z rachunku w walucie faktury musi pokrywać całą fakturę, więc nie da się jej "
                "przypisać obok tamtych. Przypisanie nie zostało zapisane.",
                kod="bank.roznica_czesci_juz_zaplacone",
            )
        wartosc_platnosci = _zaokr(faktura.netto * kurs_platnosci)
        kurs_zapisany = kurs_platnosci
        kwota_pokryta = faktura.brutto
    else:
        raise BankError(
            f"Rachunek w walucie {waluta_rachunku} a faktura w walucie {faktura.waluta}: program nie "
            "przelicza zapłaty między dwiema walutami obcymi. Przypisanie nie zostało zapisane.",
            kod="bank.roznica_waluta_rachunku",
        )

    # Część netto po kursie NBP za tę zapłatę: różnica między częścią pokrytą łącznie
    # a tym, co już zaksięgowano, więc po pełnym pokryciu suma części równa się netto_pln.
    netto_pln_czesci = _zaokr(faktura.netto_pln * (pokryte + kwota_pokryta) / faktura.brutto) - nbp_wczesniej
    roznica = wartosc_platnosci - netto_pln_czesci
    if typ == "zakup":
        # Zapłacono w złotych więcej niż wynosi koszt po kursie NBP: koszt (art. 24c ust. 3 pkt 2).
        koszt = max(roznica, Decimal("0"))
        przychod = max(-roznica, Decimal("0"))
    else:
        # Wpłynęło mniej złotych niż przychód po kursie NBP: koszt (art. 24c ust. 3 pkt 1).
        koszt = max(-roznica, Decimal("0"))
        przychod = max(roznica, Decimal("0"))

    # Wiersz zostaje nawet przy zerowej różnicy, bo jego kwota w walucie zajmuje część faktury,
    # a bez niego kolejna zapłata nie widziałaby, ile już pokryto.
    wpis_id = None
    if koszt != 0 or przychod != 0:
        wpis_id = kpir_model.zaksieguj_roznice_kursowa(
            conn,
            rok=data_platnosci.year,
            miesiac=data_platnosci.strftime("%Y-%m"),
            data_zdarzenia=data_platnosci,
            numer_dowodu=faktura.numer,
            opis=f"Różnica kursowa art. 24c do faktury {faktura.numer}",
            kol10=przychod,
            kol15=koszt,
        )
    conn.execute(
        "INSERT INTO roznica_kursowa (pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, "
        "data_platnosci, kwota_waluty, wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            pozycja_id,
            faktura_id if typ == "zakup" else None,
            faktura_id if typ == "sprzedaz" else None,
            data_platnosci.isoformat(),
            str(kwota_pokryta),
            str(netto_pln_czesci),
            str(wartosc_platnosci),
            None if kurs_zapisany is None else str(kurs_zapisany),
            wpis_id,
        ),
    )


def cofnij_pare(conn: sqlite3.Connection, *, pozycja_id: int, data_cofniecia: date) -> None:
    """Cofa różnice kursowe pozycji wyciągu: kasuje jej wiersze `roznica_kursowa` i storno każdego
    wpisu KPiR, który one niosły. KPiR nie kasuje wpisów, więc storno to wpis o tych samych kwotach
    ze znakiem ujemnym, w miesiącu `data_cofniecia`. Pozycja bez wierszy nic nie zmienia.

    Zamknięty miesiąc storna to odmowa z KPiR, więc cała czynność się wycofuje razem z nim.
    Wywołuje to `bank.dopasowanie.cofnij_przypisanie` w jednej transakcji z odpięciem FK."""
    wiersze = conn.execute(
        "SELECT kpir_wpis_id FROM roznica_kursowa WHERE pozycja_id = ? ORDER BY id",
        (pozycja_id,),
    ).fetchall()
    for (kpir_wpis_id,) in wiersze:
        if kpir_wpis_id is None:
            # Zerowa różnica nie miała wpisu KPiR, więc nie ma czego stornować.
            continue
        kpir = conn.execute(
            "SELECT kol4_nr_dowodu, kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?",
            (kpir_wpis_id,),
        ).fetchone()
        kpir_model.zaksieguj_roznice_kursowa(
            conn,
            rok=data_cofniecia.year,
            miesiac=data_cofniecia.strftime("%Y-%m"),
            data_zdarzenia=data_cofniecia,
            numer_dowodu=kpir[0],
            opis=f"Storno różnicy kursowej art. 24c do faktury {kpir[0]}",
            kol10=Decimal("0") - Decimal(kpir[1]),
            kol15=Decimal("0") - Decimal(kpir[2]),
        )
    conn.execute("DELETE FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,))
