"""Różnice kursowe z art. 24c ustawy o PIT przy zapłacie albo wpływie w walucie obcej.

Wołane z `bank.dopasowanie.zatwierdz_dopasowanie` w tej samej transakcji co
przypisanie pozycji wyciągu do faktury: gdy różnicy nie da się policzyć albo
zaksięgować, przypisanie też się nie zapisuje.

Wzór (art. 24c ust. 2 i 3): część netto faktury w walucie wyceniona kursem NBP
z dnia powstania kosztu albo przychodu (`netto_pln` faktury zakupu,
`netto_pln_kpir` faktury sprzedaży) porównana z tą samą częścią wyceniona kursem
dnia zapłaty albo wpływu. Zapłata w złotych daje kurs wynikający z kwoty
(zapłata w złotych podzielona przez część brutto faktury w walucie). Rachunek w
walucie faktury daje kurs NBP z ostatniego dnia
roboczego przed dniem zapłaty (art. 24c ust. 4), Program nie zna kursu, po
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
from eliczydlo.kursy import nbp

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
    #: Koszt faktury wchodzi do KPiR: zakup nie jest reprezentacją ani pominięty; sprzedaż zawsze wchodzi.
    koszt_w_kpir: bool
    #: Zakup będący środkiem trwałym: dzień przyjęcia do używania (najpóźniejszy z jego środków). `None` dla reszty.
    przyjecie_srodka: date | None


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _wczytaj_fakture(conn: sqlite3.Connection, typ: str, faktura_id: int) -> _Faktura:
    if typ == "zakup":
        wiersz = conn.execute(
            "SELECT numer_faktury, waluta, data_wystawienia, netto, brutto, netto_pln, 0, "
            "COALESCE(reprezentacja, 0), "
            "EXISTS (SELECT 1 FROM pominiecie_faktury_zakupu p WHERE p.faktura_zakupu_id = faktura_zakupu.id), "
            "(SELECT MAX(s.data_przyjecia) FROM srodek_trwaly s WHERE s.faktura_zakupu_id = faktura_zakupu.id) "
            "FROM faktura_zakupu WHERE id = ?",
            (faktura_id,),
        ).fetchone()
    else:
        wiersz = conn.execute(
            "SELECT numer, waluta, data_wystawienia, netto, brutto, netto_pln_kpir, "
            "koryguje_fakture_id IS NOT NULL, 0, 0, NULL FROM faktura_sprzedazy WHERE id = ?",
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
        koszt_w_kpir=not (bool(wiersz[7]) or bool(wiersz[8])),
        przyjecie_srodka=None if wiersz[9] is None else date.fromisoformat(wiersz[9]),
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
    wynik_nbp: nbp.WynikKursu | None,
) -> None:
    """Liczy różnicę kursową dla pary i wpisuje ją do KPiR w miesiącu zapłaty albo
    wpływu. Faktura w złotych nie ma różnicy: wtedy nic się nie liczy i nic się nie
    zapisuje, a odmowy dotyczą wyłącznie faktur w walucie obcej.

    `kwota` to kwota pozycji wyciągu ze znakiem (zakup: ujemna, sprzedaż: dodatnia).
    `waluta_rachunku` to waluta rachunku z kartoteki, `None` gdy jej brak.
    `kurs_platnosci` to kurs NBP z dnia przed zapłatą; podaje się go tylko przy
    rachunku w walucie faktury.
    `wynik_nbp` to kurs z `kurs_nbp_do_zaplaty`, pobrany przed transakcją. Wymagany, gdy zapłata idzie z rachunku
    w walucie faktury, i tylko wtedy; funkcja sama NBP nie pyta, bo sieć nie może być w `BEGIN IMMEDIATE`.
    `kwota_waluty` to część faktury w jej walucie, jaką pokrywa przelew z rachunku
    w złotych. Wymagana przy takim rachunku, bo program nie zgaduje, czy przelew
    zamyka całą fakturę. Przy rachunku w walucie faktury podaje się ją zawsze pustą.

    Zakup, którego koszt nie wchodzi do KPiR (reprezentacja, faktura pominięta), nie ma różnicy: przypisanie
    i wiersz `roznica_kursowa` się zapisują, wpisu KPiR nie ma. Zakup będący środkiem trwałym odmawia tylko
    przy zapłacie do dnia jego przyjęcia do używania: wcześniejsza różnica koryguje cenę nabycia, a tej korekty
    program nie robi. Po przyjęciu różnica idzie do KPiR.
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

    if typ == "zakup" and faktura.przyjecie_srodka is not None and data_platnosci <= faktura.przyjecie_srodka:
        raise BankError(
            f"Faktura {faktura.numer} dotyczy środka trwałego przyjętego do używania {faktura.przyjecie_srodka.isoformat()}, "
            f"a zapłata jest z {data_platnosci.isoformat()}, czyli do dnia przyjęcia. Różnica kursowa naliczona do dnia "
            "przekazania do używania koryguje cenę nabycia (art. 22g ust. 5 ustawy o PIT), a tej korekty program nie robi. "
            "Co zrobić: ujmij tę różnicę w cenie nabycia środka poza programem; w KPiR jej nie będzie. "
            "Przypisanie nie zostało zapisane.",
            kod="bank.roznica_srodek_trwaly",
        )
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
        # Art. 24c ust. 4: kurs NBP z ostatniego dnia roboczego przed zapłatą. Bez podanego kursu bierze go program,
        # a podany musi być równy tabeli, bo literówka w kursie zmienia koszt w KPiR bez żadnego sygnału.
        if wynik_nbp is None:
            raise BankError(
                "Brak kursu NBP dla zapłaty w walucie faktury. Kurs pobiera się przed zapisem "
                "(`kurs_nbp_do_zaplaty`); przypisanie nie zostało zapisane.",
                kod="bank.roznica_kurs_nie_pobrany",
            )
        if kurs_platnosci is None:
            kurs_platnosci = wynik_nbp.kurs
        elif kurs_platnosci != wynik_nbp.kurs:
            raise BankError(
                f"Kurs {kurs_platnosci} nie zgadza się z kursem NBP {wynik_nbp.kurs} {faktura.waluta} z "
                f"{wynik_nbp.data_publikacji.isoformat()} (tabela {wynik_nbp.tabela}), czyli z ostatniego dnia "
                "roboczego przed zapłatą. Program nie przyjmuje kursu spoza tabeli NBP (art. 24c ust. 4). "
                "Przypisanie nie zostało zapisane.",
                kod="bank.roznica_kurs_nie_z_nbp",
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
    if faktura.koszt_w_kpir:
        netto_pln_czesci = _zaokr(faktura.netto_pln * (pokryte + kwota_pokryta) / faktura.brutto) - nbp_wczesniej
        roznica = wartosc_platnosci - netto_pln_czesci
    else:
        # Reprezentacja i pominięta faktura nie mają kosztu w KPiR, więc od ich części netto różnicy nie ma.
        netto_pln_czesci = Decimal("0")
        roznica = Decimal("0")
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


def kurs_nbp_do_zaplaty(
    conn: sqlite3.Connection,
    *,
    typ: str,
    faktura_id: int,
    data_platnosci: date,
    waluta_rachunku: str | None,
) -> nbp.WynikKursu | None:
    """Kurs NBP, którego `zaksieguj_pare` potrzebuje dla tej zapłaty, albo `None`, gdy go nie potrzebuje.

    Kurs jest potrzebny tylko przy fakturze w walucie obcej zapłaconej z rachunku w tej samej walucie. Sieć jest
    tu, więc wołający pobiera go PRZED `BEGIN IMMEDIATE` (zasada z `uslugi.kursy.pobierz_kurs_nbp`): blokada
    pisarza nie czeka na NBP. Funkcja niczego nie zapisuje.
    """
    faktura = _wczytaj_fakture(conn, typ, faktura_id)
    if faktura.waluta == _PLN or waluta_rachunku != faktura.waluta:
        return None
    return _nbp_przed_zaplata(faktura.waluta, data_platnosci)


def _nbp_przed_zaplata(waluta: str, data_platnosci: date) -> nbp.WynikKursu:
    """Kurs NBP z ostatniego dnia roboczego przed dniem zapłaty (art. 24c ust. 4). `pobierz(waluta, dzien)` sam
    bierze tabelę z dnia przed podanym i schodzi wstecz do ostatniej ogłoszonej, więc podaje się dzień zapłaty wprost.
    Odjęcie dnia tutaj cofałoby kurs o dzień roboczy za daleko. Brak tabeli albo awaria to odmowa: program nie zgaduje kursu."""
    wynik = nbp.pobierz(waluta, data_platnosci)
    if wynik.kurs is None:
        raise BankError(
            f"Nie ma kursu NBP {waluta} z ostatniego dnia roboczego przed {data_platnosci.isoformat()}"
            f"{'' if wynik.blad is None else ' (' + wynik.blad + ')'}. Zapłaty z rachunku w walucie nie da się "
            "przypisać bez kursu z tabeli NBP. Przypisanie nie zostało zapisane.",
            kod="bank.roznica_brak_kursu_nbp",
        )
    return wynik


def cofnij_pare(conn: sqlite3.Connection, pozycja_id: int) -> None:
    """Cofa różnicę kursową pozycji (C038#8). Wpis KPiR z tego wiersza zostaje skorygowany stornem w miesiącu tego
    wpisu: ta sama kolumna dostaje kwotę ujemną (kol. 10 albo 15 pomniejsza się o kwotę wpisu), więc suma kolumn
    wraca do stanu sprzed zapłaty. Wiersz `roznica_kursowa` znika, więc pozycja da się rozstrzygnąć od nowa.
    Storno idzie przez `zaksieguj_roznice_kursowa`, który przy zamkniętym miesiącu odmawia
    (`wymagaj_miesiac_otwarty`), więc cofnięcie wtedy się nie zapisuje. Pozycja bez wpisu (różnica zero) tylko traci wiersz."""
    wiersz = conn.execute("SELECT kpir_wpis_id FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)).fetchone()
    if wiersz is None:
        return
    if wiersz[0] is not None:
        wpis = conn.execute(
            "SELECT rok, miesiac, data_zdarzenia, kol4_nr_dowodu, kol10_pozostale_przychody, "
            "kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?",
            (wiersz[0],),
        ).fetchone()
        kpir_model.zaksieguj_roznice_kursowa(
            conn,
            rok=wpis[0],
            miesiac=wpis[1],
            data_zdarzenia=date.fromisoformat(wpis[2]),
            numer_dowodu=wpis[3],
            opis=f"Storno różnicy kursowej art. 24c do faktury {wpis[3]} (cofnięcie przypisania)",
            # Zero odjęte od kwoty, a nie `-kwota`: `-Decimal("0")` zapisałoby "-0" w kolumnie KPiR.
            kol10=Decimal("0") - Decimal(wpis[4]),
            kol15=Decimal("0") - Decimal(wpis[5]),
        )
    conn.execute("DELETE FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,))
