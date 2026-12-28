"""Różnice kursowe z art. 24c ustawy o PIT przy zapłacie albo wpływie w walucie obcej.

Wołane z `bank.dopasowanie.zatwierdz_dopasowanie` w tej samej transakcji co
przypisanie pozycji wyciągu do faktury: gdy różnicy nie da się policzyć albo
zaksięgować, przypisanie też się nie zapisuje.

Wzór (art. 24c ust. 2 i 3): część netto faktury w walucie wyceniona kursem NBP
z dnia powstania kosztu albo przychodu (`netto_pln` faktury zakupu,
`netto_pln_kpir` faktury sprzedaży) porównana z tą samą częścią wyceniona kursem
dnia zapłaty albo wpływu. Część netto w złotych liczy się z proporcji do brutto
pokrytego łącznie: `_zaokr(netto_pln * pokryte_razem / brutto) -
_zaokr(netto_pln * pokryte_przed / brutto)`. Suma części po pełnym pokryciu równa
się `netto_pln` co do grosza, a zmiana podstawy kosztu między zapłatami nie zmienia
kwot już zapisanych w wierszach.

Zapłata z rachunku w złotych pokrywa część faktury: człowiek podaje kwotę w walucie
faktury, jaką przelew pokrywa, i tylko z tej części liczy się różnica. Kolejne zapłaty
tej samej faktury liczą się tak samo, każda we własnym wierszu `roznica_kursowa`,
dopóki ich kwoty nie dojdą do brutto. Zapłata z rachunku w walucie faktury też może
pokrywać część faktury (kwota pozycji wyciągu to część brutto). Kurs NBP z ostatniego
dnia roboczego przed zapłatą pobiera program (art. 24c ust. 4); kurs podany ręcznie
musi być równy tabeli. Brakująca prowizja zostaje niezapłaconą resztą.

Dzień wpisu KPiR wybiera jedna funkcja, `_data_wpisu`. Zakup datuje się od dnia
powstania kosztu: od dnia wystawienia faktury, gdy zapłata była wcześniej (art. 24c
ust. 7, art. 22 ust. 6b ustawy o PIT). Sprzedaż datuje się od dnia wpływu. Kurs zawsze
z dnia zapłaty. Wpływ przed dniem przychodu sprzedaży zatrzymuje przypisanie.

Faktura zaliczkowa w walucie obcej (zakup KSeF ZAL i KOR_ZAL, sprzedaż seria ZAL)
zatrzymuje przypisanie zawsze, bo program nie rozlicza zapłaty zaliczki.

Faktura KSeF z VAT, której nie ma w rejestrze VAT zakupu, zatrzymuje przypisanie:
bez wpisu w rejestrze nie wiadomo, ile VAT wchodzi do kosztu. Reprezentacja i faktura
pominięta tego nie wymagają, bo ich koszt nie wchodzi do KPiR.

Zapłata za środek trwały przed jego przyjęciem do używania nie idzie do KPiR. Różnicę
dolicza się do wartości początkowej środka (art. 22g ust. 5 ustawy o PIT), a wiersz
zapisuje kwotę korekty i id środka.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from collections.abc import Callable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import BankError
from eliczydlo.core import dziennik
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.kursy import nbp
from eliczydlo.podatki import momenty as podatki_momenty

_GROSZ = Decimal("0.01")
_PLN = "PLN"
_KOMUNIKAT_ZALICZKI = "Program jeszcze nie rozlicza zapłaty zaliczki. Przypisanie nie zostało zapisane."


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
    #: Zaliczka (zakup KSeF ZAL i KOR_ZAL, sprzedaż seria ZAL): nie dokumentuje kosztu ani przychodu, więc jej zapłata nie ma daty różnicy.
    zaliczkowa: bool
    #: Sprzedaż: data sprzedaży z faktury (przy usłudze okresowej koniec okresu). `None` dla zakupu.
    data_sprzedazy: date | None
    #: Sprzedaż: usługa rozliczana w okresach (art. 14 ust. 1e PIT). `False` dla zakupu.
    usluga_okresowa: bool
    #: Zakup: kwota VAT z faktury w jej walucie (dla sprzedaży zero).
    vat: Decimal
    #: Zakup KSeF z VAT, bez wiersza w rejestrze VAT zakupu: zatrzymuje przypisanie, dopóki nie ma wpisu.
    brak_rejestru_vat: bool


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _wczytaj_fakture(conn: sqlite3.Connection, typ: str, faktura_id: int) -> _Faktura:
    if typ == "zakup":
        wiersz = conn.execute(
            "SELECT numer_faktury, waluta, data_wystawienia, netto, brutto, netto_pln, COALESCE(vat, '0'), "
            "vat_obcy_pln, vat_obcy_do_kosztow, zrodlo, rodzaj_faktury, COALESCE(reprezentacja, 0), "
            "EXISTS (SELECT 1 FROM pominiecie_faktury_zakupu p WHERE p.faktura_zakupu_id = faktura_zakupu.id), "
            "(SELECT MAX(s.data_przyjecia) FROM srodek_trwaly s WHERE s.faktura_zakupu_id = faktura_zakupu.id), "
            "EXISTS (SELECT 1 FROM rejestr_vat_zakup r WHERE r.faktura_zakupu_id = faktura_zakupu.id) "
            "FROM faktura_zakupu WHERE id = ?",
            (faktura_id,),
        ).fetchone()
        if wiersz is None:
            raise _brak_faktury(faktura_id, typ)
        numer, waluta, wystawienie, netto, brutto, netto_pln, vat, vat_obcy_pln, vat_obcy_do_kosztow = wiersz[:9]
        zrodlo, rodzaj, reprezentacja, pominiecie, przyjecie, w_rejestrze = wiersz[9:]
        koszt_w_kpir = not (bool(reprezentacja) or bool(pominiecie))
        netto_kpir, netto_pln_kpir = _koszt_z_vat_zakupu(
            conn,
            faktura_id,
            netto=Decimal(netto),
            netto_pln=None if netto_pln is None else Decimal(netto_pln),
            vat=Decimal(vat),
            vat_obcy_pln=vat_obcy_pln,
            vat_obcy_do_kosztow=vat_obcy_do_kosztow,
            zrodlo=zrodlo,
        )
        return _Faktura(
            numer=numer,
            waluta=waluta,
            data_wystawienia=date.fromisoformat(wystawienie),
            netto=netto_kpir,
            brutto=Decimal(brutto),
            netto_pln=netto_pln_kpir,
            korekta=False,
            koszt_w_kpir=koszt_w_kpir,
            przyjecie_srodka=None if przyjecie is None else date.fromisoformat(przyjecie),
            zaliczkowa=zrodlo == "ksef" and rodzaj in ("ZAL", "KOR_ZAL"),
            data_sprzedazy=None,
            usluga_okresowa=False,
            vat=Decimal(vat),
            brak_rejestru_vat=zrodlo == "ksef" and Decimal(vat) != 0 and not w_rejestrze and koszt_w_kpir,
        )
    wiersz = conn.execute(
        "SELECT numer, waluta, data_wystawienia, netto, brutto, netto_pln_kpir, koryguje_fakture_id IS NOT NULL, "
        "data_sprzedazy, usluga_okresowa, seria FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if wiersz is None:
        raise _brak_faktury(faktura_id, typ)
    numer, waluta, wystawienie, netto, brutto, netto_pln, korekta, data_sprzedazy, okresowa, seria = wiersz
    return _Faktura(
        numer=numer,
        waluta=waluta,
        data_wystawienia=date.fromisoformat(wystawienie),
        netto=Decimal(netto),
        brutto=Decimal(brutto),
        netto_pln=None if netto_pln is None else Decimal(netto_pln),
        korekta=bool(korekta),
        koszt_w_kpir=True,
        przyjecie_srodka=None,
        zaliczkowa=seria == "ZAL",
        data_sprzedazy=None if data_sprzedazy is None else date.fromisoformat(data_sprzedazy),
        usluga_okresowa=bool(okresowa),
        vat=Decimal("0"),
        brak_rejestru_vat=False,
    )


def _brak_faktury(faktura_id: int, typ: str) -> BankError:
    return BankError(
        f"Brak faktury id={faktura_id} w rejestrze {'zakupów' if typ == 'zakup' else 'sprzedaży'}.",
        kod="bank.nieznana_faktura",
    )


def _koszt_z_vat_zakupu(
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    netto: Decimal,
    netto_pln: Decimal | None,
    vat: Decimal,
    vat_obcy_pln: str | None,
    vat_obcy_do_kosztow: int | None,
    zrodlo: str,
) -> tuple[Decimal, Decimal | None]:
    """(netto, netto w złotych) wchodzące do kosztu zakupu. Do kosztu idzie też VAT, którego nie odlicza się:
    polski VAT z zagranicznej faktury, gdy użytkownik wybrał, że wchodzi do kosztów (art. 23 ust. 1 pkt 43 lit. a PIT),
    a dla faktury KSeF część VAT nieodliczonego wg prawa z rejestru VAT. VAT z importu usług (odwrotne obciążenie)
    tą drogą nie wchodzi, bo nie jest zapisany w `vat_obcy_pln`. Faktura w złotych bez kursu zostaje bez zmian."""
    if vat_obcy_do_kosztow == 1:
        if netto_pln is not None and vat_obcy_pln is not None:
            netto_pln += Decimal(vat_obcy_pln)
        return netto + vat, netto_pln
    if zrodlo != "ksef":
        return netto, netto_pln
    prawo = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia FROM rejestr_vat_zakup "
        "WHERE faktura_zakupu_id = ? AND prawo_do_odliczenia <> 'pelne'",
        (faktura_id,),
    ).fetchone()
    if prawo is None or netto_pln is None:
        return netto, netto_pln
    # Import w funkcji, jak w `kpir/model.py`: `rejestr_vat.model` sięga z powrotem do pakietu KPiR (cykl importów).
    from eliczydlo.rejestr_vat import model as rv_model

    _, vat_pln = rv_model.kwoty_zakupu_pln(conn, faktura_id)
    proporcja = None if prawo[1] is None else Decimal(prawo[1])
    nieodliczony_pln = rv_model.vat_nieodliczony(vat_pln, prawo[0], proporcja)
    if nieodliczony_pln <= 0:
        return netto, netto_pln
    return netto + vat * nieodliczony_pln / vat_pln, netto_pln + nieodliczony_pln


def _rozliczone(conn: sqlite3.Connection, typ: str, faktura_id: int, *, bez_wiersza: int | None = None) -> Decimal:
    """Suma kwot w walucie faktury, jakie pokryły zapłaty tej faktury (z wierszy `roznica_kursowa`). `bez_wiersza`
    pomija jeden wiersz (poprawiany), a `None` nie pomija nic, bo `id IS NOT NULL` jest prawdą dla każdego wiersza.
    Części w złotych nie czyta się z wierszy: liczy się je z proporcji (`_czesc_netto_i_roznica`)."""
    kolumna = "faktura_zakupu_id" if typ == "zakup" else "faktura_sprzedazy_id"
    wiersze = conn.execute(
        f"SELECT kwota_waluty FROM roznica_kursowa WHERE {kolumna} = ? AND id IS NOT ?",
        (faktura_id, bez_wiersza),
    ).fetchall()
    return sum((Decimal(kwota) for (kwota,) in wiersze), Decimal("0"))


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


def _kolumny_kpir(typ: str, roznica: Decimal) -> tuple[Decimal, Decimal]:
    """(kol. 10, kol. 15) dla różnicy. Zakup: zapłacono w złotych więcej niż koszt po kursie NBP to koszt
    (art. 24c ust. 3 pkt 2). Sprzedaż: wpłynęło mniej złotych niż przychód po kursie NBP to koszt (pkt 1)."""
    if typ == "zakup":
        return max(-roznica, Decimal("0")), max(roznica, Decimal("0"))
    return max(roznica, Decimal("0")), max(-roznica, Decimal("0"))


def _srodek_przed_przyjeciem(typ: str, faktura: _Faktura, data_platnosci: date) -> bool:
    """Zakup środka trwałego zapłacony do dnia jego przyjęcia do używania. Różnica naliczona do tego dnia koryguje
    cenę nabycia (art. 22g ust. 5 ustawy o PIT), więc wpisu KPiR za nią nie ma."""
    return typ == "zakup" and faktura.przyjecie_srodka is not None and data_platnosci <= faktura.przyjecie_srodka


def _data_wpisu(typ: str, faktura: _Faktura, data_platnosci: date) -> date:
    """Dzień wpisu KPiR różnicy kursowej. To jedyne miejsce, w którym wybiera się datę wpisu.

    Zakup: koszt powstaje z dniem wystawienia faktury (art. 22 ust. 6b, art. 24c ust. 7 ustawy o PIT), więc gdy zapłata
    jest wcześniej, wpis idzie z datą faktury, a kurs i `roznica_kursowa.data_platnosci` zostają z dnia zapłaty.
    Sprzedaż: różnica powstaje przy wpływie, więc wpis idzie z dniem wpływu."""
    if typ == "zakup":
        return max(data_platnosci, faktura.data_wystawienia)
    return data_platnosci


def _ostrzezenie_srodek(faktura: _Faktura, data_platnosci: date, roznica: Decimal, powod: str) -> str:
    """Treść ostrzeżenia o zapłacie za środek przed przyjęciem, gdy korekty wartości nie wykonano: kwota do doliczenia
    do ceny nabycia i powód. Wtedy człowiek dolicza tę kwotę sam."""
    przyjecie = faktura.przyjecie_srodka
    assert przyjecie is not None
    return (
        f"Zapłata za środek trwały {faktura.numer} była przed jego przyjęciem do używania ({przyjecie.isoformat()}, "
        f"zapłata {data_platnosci.isoformat()}). Różnica kursowa {formatuj_kwote(roznica)} zł nie idzie do KPiR. "
        f"Do doliczenia do ceny nabycia środka: {formatuj_kwote(roznica)} zł (ujemna kwota oznacza odjęcie), "
        f"art. 22g ust. 5 ustawy o PIT. Korekty nie wykonano: {powod}."
    )


def _ostrzezenie_przedplaty(faktura: _Faktura, data_platnosci: date, roznica: Decimal) -> str:
    """Zdanie o zakupie zapłaconym przed fakturą: wpis KPiR idzie z datą faktury, bo wtedy powstał koszt."""
    return (
        f"Zapłata z {data_platnosci.isoformat()} jest przed fakturą {faktura.numer} z "
        f"{faktura.data_wystawienia.isoformat()}. Różnica kursowa {formatuj_kwote(roznica)} zł jest w KPiR z datą "
        "faktury, bo wtedy powstał koszt (art. 24c ust. 7 i art. 22 ust. 6b ustawy o PIT)."
    )


def _czesc_netto_i_roznica(
    faktura: _Faktura, pokryte_przed: Decimal, pokryte_razem: Decimal, wartosc_platnosci: Decimal
) -> tuple[Decimal, Decimal]:
    """Część netto po kursie NBP przypadająca na tę zapłatę i różnica kursowa. Część netto to różnica dwóch części
    z proporcji do brutto: pokrytej razem z tą zapłatą (`pokryte_razem`) i pokrytej przed nią (`pokryte_przed`).
    Nie czyta się jej z zapisanych wierszy, bo podstawa kosztu mogła się zmienić między zapłatami (VAT dołączony do
    kosztu po pierwszej racie); stare wiersze nie niosą wtedy tej samej podstawy.
    Część netto liczy się zawsze, także przy reprezentacji albo pominięciu: czy różnica trafia do KPiR, to osobna
    decyzja (`_ksieguj_roznice`). Gdyby reprezentację liczono jako zero, następna rata wzięłaby na siebie całe netto
    z wcześniejszych rat, a różnica zamieniłaby się w przychód."""
    assert faktura.netto_pln is not None
    netto_pln_czesci = _zaokr(faktura.netto_pln * pokryte_razem / faktura.brutto) - _zaokr(
        faktura.netto_pln * pokryte_przed / faktura.brutto
    )
    return netto_pln_czesci, wartosc_platnosci - netto_pln_czesci


def _ksieguj_roznice(
    conn: sqlite3.Connection,
    *,
    typ: str,
    faktura: _Faktura,
    data_wpisu: date,
    roznica: Decimal,
) -> int | None:
    """Wpis KPiR za różnicę tej zapłaty w miesiącu `data_wpisu`; `None`, gdy różnica wynosi zero i wpisu nie ma."""
    kol10, kol15 = _kolumny_kpir(typ, roznica)
    if kol10 == 0 and kol15 == 0:
        return None
    return kpir_model.zaksieguj_roznice_kursowa(
        conn,
        rok=data_wpisu.year,
        miesiac=data_wpisu.strftime("%Y-%m"),
        data_zdarzenia=data_wpisu,
        numer_dowodu=faktura.numer,
        opis=f"Różnica kursowa art. 24c do faktury {faktura.numer}",
        kol10=kol10,
        kol15=kol15,
    )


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
    potwierdz_srodek_trwaly: bool = False,
    bramka_daty: Callable[[date], None] | None = None,
) -> tuple[str, ...]:
    """Liczy różnicę kursową dla pary i wpisuje ją do KPiR w miesiącu wpisu (`_data_wpisu`). Faktura w złotych nie ma
    różnicy: wtedy nic się nie liczy i nic się nie zapisuje, a odmowy dotyczą wyłącznie faktur w walucie obcej.

    `kwota` to kwota pozycji wyciągu ze znakiem (zakup: ujemna, sprzedaż: dodatnia).
    `waluta_rachunku` to waluta rachunku z kartoteki, `None` gdy jej brak.
    `kurs_platnosci` to kurs NBP z dnia przed zapłatą; podaje się go tylko przy
    rachunku w walucie faktury.
    `wynik_nbp` to kurs z `kurs_nbp_do_zaplaty`, pobrany przed transakcją. Wymagany, gdy zapłata idzie z rachunku
    w walucie faktury, i tylko wtedy; funkcja sama NBP nie pyta, bo sieć nie może być w `BEGIN IMMEDIATE`.
    `kwota_waluty` to część faktury w jej walucie, jaką pokrywa przelew z rachunku
    w złotych. Wymagana przy takim rachunku, bo program nie zgaduje, czy przelew
    zamyka całą fakturę. Przy rachunku w walucie faktury podaje się ją zawsze pustą.
    `potwierdz_srodek_trwaly` to jawna zgoda na zapłatę za środek trwały przed jego przyjęciem do używania.
    Taka różnica koryguje wartość początkową środka (art. 22g ust. 5 ustawy o PIT), więc wiersz powstaje bez wpisu KPiR.
    Bez zgody różnica niezerowa to odmowa; zerowa przechodzi bez zgody.

    Zakup, którego koszt nie wchodzi do KPiR (reprezentacja, faktura pominięta), nie ma wpisu KPiR, ale jego
    część netto po kursie NBP zapisuje się jak każda inna. Zwraca ostrzeżenia dla wołającego.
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
        return ()

    if faktura.korekta:
        raise BankError(
            f"Faktura {faktura.numer} w walucie obcej jest korektą. Program nie liczy dla niej "
            "różnic kursowych. Przypisanie nie zostało zapisane.",
            kod="bank.roznica_korekta",
        )
    if faktura.zaliczkowa:
        raise BankError(_KOMUNIKAT_ZALICZKI, kod="bank.roznica_zaliczka")
    if typ == "sprzedaz":
        dzien = podatki_momenty.dzien_przychodu_faktury(
            faktura.data_sprzedazy, faktura.data_wystawienia, okresowa=faktura.usluga_okresowa
        )
        if data_platnosci < dzien:
            raise BankError(
                f"Wpływ z {data_platnosci.isoformat()} jest przed dniem przychodu faktury {faktura.numer} "
                f"({dzien.isoformat()}). Przy wpływie przed przychodem program nie liczy różnicy kursowej i "
                "zatrzymuje przypisanie do rozstrzygnięcia. Przypisanie nie zostało zapisane.",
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

    if faktura.brak_rejestru_vat:
        raise BankError(
            f"Faktura {faktura.numer} z KSeF ma VAT {formatuj_kwote(faktura.vat)} {faktura.waluta}, a nie ma jej w "
            "rejestrze VAT zakupu, więc nie wiadomo, ile VAT wchodzi do kosztu. Najpierw zaksięguj fakturę poleceniem "
            f"`kpir zaksieguj zakup --faktura-id {faktura_id} --miesiac RRRR-MM`, potem przypisz zapłatę. "
            "Przypisanie nie zostało zapisane.",
            kod="bank.roznica_brak_rejestru_vat",
        )
    inna = _inna_pozycja_bez_wiersza(conn, typ, faktura_id, pozycja_id)
    if inna is not None:
        raise BankError(
            f"Faktura {faktura.numer} ma już przypisaną pozycję wyciągu id={inna} bez wpisu różnicy "
            "kursowej, więc nie wiadomo, ile ona pokryła. Program nie zgaduje tej kwoty. "
            "Przypisanie nie zostało zapisane.",
            kod="bank.roznica_inna_pozycja_bez_wiersza",
        )

    pokryte = _rozliczone(conn, typ, faktura_id)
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
        pozostalo = faktura.brutto - pokryte
        if kwota_abs > pozostalo:
            raise BankError(
                f"Zapłata {kwota_abs} {faktura.waluta} przekracza to, co zostało z faktury {faktura.numer}: "
                f"{pozostalo} {faktura.waluta} z {faktura.brutto} {faktura.waluta} (wcześniejsze zapłaty pokryły "
                f"{pokryte} {faktura.waluta}). Przypisanie nie zostało zapisane.",
                kod="bank.roznica_kwota_waluty_poza_zakresem",
            )
        # Art. 24c ust. 4: kurs NBP z ostatniego dnia roboczego przed zapłatą. Bez podanego kursu bierze go program,
        # a podany musi być równy tabeli, bo literówka w kursie zmienia koszt w KPiR bez żadnego sygnału.
        if wynik_nbp is None or wynik_nbp.kurs is None or wynik_nbp.data_publikacji is None:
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
        # Część brutto z tej zapłaty przelicza się na część netto w kursie zapłaty, tak jak przy rachunku w złotych.
        wartosc_platnosci = _zaokr(faktura.netto * kwota_abs / faktura.brutto * kurs_platnosci)
        kurs_zapisany = kurs_platnosci
        kwota_pokryta = kwota_abs
    else:
        raise BankError(
            f"Rachunek w walucie {waluta_rachunku} a faktura w walucie {faktura.waluta}: program nie "
            "przelicza zapłaty między dwiema walutami obcymi. Przypisanie nie zostało zapisane.",
            kod="bank.roznica_waluta_rachunku",
        )

    # Część netto po kursie NBP za tę zapłatę: różnica między częścią pokrytą łącznie
    # a tym, co już zaksięgowano, więc po pełnym pokryciu suma części równa się netto_pln.
    netto_pln_czesci, roznica = _czesc_netto_i_roznica(faktura, pokryte, pokryte + kwota_pokryta, wartosc_platnosci)
    ostrzezenia: list[str] = []
    srodek_przed_przyjeciem = _srodek_przed_przyjeciem(typ, faktura, data_platnosci)
    korekta_kwota: str | None = None
    korekta_srodek_id: int | None = None
    if srodek_przed_przyjeciem and roznica != 0:
        if not potwierdz_srodek_trwaly:
            przyjecie = faktura.przyjecie_srodka
            assert przyjecie is not None
            raise BankError(
                f"Faktura {faktura.numer} dotyczy środka trwałego przyjętego do używania {przyjecie.isoformat()}, "
                f"a zapłata jest z {data_platnosci.isoformat()}, czyli do dnia przyjęcia. Różnica kursowa "
                f"{formatuj_kwote(roznica)} zł naliczona do dnia przekazania do używania koryguje cenę nabycia "
                "(art. 22g ust. 5 ustawy o PIT), a wpisu KPiR za nią nie ma. Potwierdź tę zapłatę jako środek "
                "trwały przed przyjęciem (`--potwierdz-srodek`, pole w oknie albo na stronie), a program zapisze przypisanie "
                "bez wpisu KPiR. Przypisanie nie zostało zapisane.",
                kod="bank.roznica_srodek_trwaly",
            )
        wynik = srodki_trwale.koryguj_wartosc_o_roznice_kursowa(
            conn, faktura_zakupu_id=faktura_id, kwota=roznica, data_zdarzenia=data_platnosci
        )
        if wynik.srodek_id is None:
            ostrzezenia.append(_ostrzezenie_srodek(faktura, data_platnosci, roznica, wynik.powod or ""))
        else:
            korekta_kwota, korekta_srodek_id = str(roznica), wynik.srodek_id
    # Wiersz zostaje nawet przy zerowej różnicy, bo jego kwota w walucie zajmuje część faktury,
    # a bez niego kolejna zapłata nie widziałaby, ile już pokryto. Wpisu KPiR nie ma przy reprezentacji
    # i pominięciu oraz za środek zapłacony przed przyjęciem (to koryguje wartość środka, nie koszt).
    bez_wpisu_kpir = not faktura.koszt_w_kpir or srodek_przed_przyjeciem
    data_wpisu = _data_wpisu(typ, faktura, data_platnosci)
    # Bramka końca działalności stoi przed wpisem KPiR, a nie przed całym przypisaniem: bez wpisu KPiR
    # i przy zerowej różnicy nie ma czego odmawiać.
    if not bez_wpisu_kpir and roznica != 0 and bramka_daty is not None:
        bramka_daty(data_wpisu)
    wpis_id = (
        None
        if bez_wpisu_kpir
        else _ksieguj_roznice(conn, typ=typ, faktura=faktura, data_wpisu=data_wpisu, roznica=roznica)
    )
    if wpis_id is not None and data_wpisu != data_platnosci:
        ostrzezenia.append(_ostrzezenie_przedplaty(faktura, data_platnosci, roznica))
    conn.execute(
        "INSERT INTO roznica_kursowa (pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, "
        "data_platnosci, kwota_waluty, wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id, "
        "korekta_srodka, korekta_srodka_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
            korekta_kwota,
            korekta_srodek_id,
        ),
    )
    return tuple(ostrzezenia)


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
    if not kurs_nbp_potrzebny(conn, typ=typ, faktura_id=faktura_id, waluta_rachunku=waluta_rachunku):
        return None
    return _nbp_przed_zaplata(_wczytaj_fakture(conn, typ, faktura_id).waluta, data_platnosci)


def kurs_nbp_potrzebny(conn: sqlite3.Connection, *, typ: str, faktura_id: int, waluta_rachunku: str | None) -> bool:
    """Czy zapłata z tego rachunku potrzebuje kursu NBP: faktura w walucie obcej i rachunek w tej samej walucie.
    Strona nie ma sieci, więc o tym, czy pobrać kurs, rozstrzyga tu sama reguła, a nie wołający."""
    faktura = _wczytaj_fakture(conn, typ, faktura_id)
    return faktura.waluta != _PLN and waluta_rachunku == faktura.waluta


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
    wraca do stanu sprzed zapłaty. Kwota korekty zapisana w wierszu zdejmuje się z wartości środka. Wiersz
    `roznica_kursowa` znika, więc pozycja da się rozstrzygnąć od nowa.
    Storno idzie przez `zaksieguj_roznice_kursowa`, który przy zamkniętym miesiącu odmawia
    (`wymagaj_miesiac_otwarty`), więc cofnięcie wtedy się nie zapisuje. Pozycja bez wpisu (różnica zero) tylko traci wiersz.
    Środek z odpisami odmawia przed zapisem: korekty nie da się zdjąć po cichu (`srodki_trwale.zdejmij_korekte`)."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT kpir_wpis_id, korekta_srodka, korekta_srodka_id FROM roznica_kursowa WHERE pozycja_id = ?",
            (pozycja_id,),
        ).fetchone()
        if wiersz is None:
            return
        wpis_id, korekta, srodek_id = wiersz
        if srodek_id is not None:
            srodki_trwale.zdejmij_korekte_roznicy_kursowej(conn, srodek_id=srodek_id, kwota=Decimal(korekta))
        if wpis_id is not None:
            _storno_wpisu_roznicy(conn, wpis_id, dopisek=" (cofnięcie przypisania)")
        conn.execute("DELETE FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,))


def _storno_wpisu_roznicy(conn: sqlite3.Connection, wpis_id: int, *, dopisek: str = "") -> None:
    """Storno wpisu KPiR różnicy kursowej w miesiącu tego wpisu: ta sama kolumna dostaje kwotę ujemną."""
    wpis = conn.execute(
        "SELECT rok, miesiac, data_zdarzenia, kol4_nr_dowodu, kol10_pozostale_przychody, "
        "kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?",
        (wpis_id,),
    ).fetchone()
    kpir_model.zaksieguj_roznice_kursowa(
        conn,
        rok=wpis[0],
        miesiac=wpis[1],
        data_zdarzenia=date.fromisoformat(wpis[2]),
        numer_dowodu=wpis[3],
        opis=f"Storno różnicy kursowej art. 24c do faktury {wpis[3]}{dopisek}",
        # Zero odjęte od kwoty, a nie `-kwota`: `-Decimal("0")` zapisałoby "-0" w kolumnie KPiR.
        kol10=Decimal("0") - Decimal(wpis[4]),
        kol15=Decimal("0") - Decimal(wpis[5]),
    )


@dataclass(frozen=True)
class WierszDoPoprawy:
    roznica_id: int
    pozycja_id: int
    typ: str
    numer_faktury: str
    waluta: str
    brutto: Decimal
    data_platnosci: date
    kwota_waluty: Decimal
    #: Ostatni wiersz faktury. Tylko on się poprawia: późniejsze zapłaty liczą się z wcześniejszych.
    poprawialny: bool


def wiersze_do_poprawy(conn: sqlite3.Connection) -> tuple[WierszDoPoprawy, ...]:
    """Wiersze z zapłat z rachunku w złotych (`kurs_platnosci IS NULL`). Tylko przy nich kwota w walucie
    faktury pochodzi od człowieka albo z migracji 0280, która wpisała brutto, więc tylko one mogą być błędne."""
    wiersze = conn.execute(
        "SELECT r.id, r.pozycja_id, r.faktura_zakupu_id, r.faktura_sprzedazy_id, r.data_platnosci, r.kwota_waluty, "
        "CASE WHEN r.faktura_zakupu_id IS NOT NULL "
        "THEN (SELECT MAX(x.id) FROM roznica_kursowa x WHERE x.faktura_zakupu_id = r.faktura_zakupu_id) "
        "ELSE (SELECT MAX(x.id) FROM roznica_kursowa x WHERE x.faktura_sprzedazy_id = r.faktura_sprzedazy_id) END "
        "FROM roznica_kursowa r WHERE r.kurs_platnosci IS NULL ORDER BY r.id"
    ).fetchall()
    wynik = []
    for roznica_id, pozycja_id, zakup_id, sprzedaz_id, data_txt, kwota, ostatni in wiersze:
        typ, faktura_id = ("zakup", zakup_id) if zakup_id is not None else ("sprzedaz", sprzedaz_id)
        faktura = _wczytaj_fakture(conn, typ, faktura_id)
        wynik.append(
            WierszDoPoprawy(
                roznica_id=roznica_id,
                pozycja_id=pozycja_id,
                typ=typ,
                numer_faktury=faktura.numer,
                waluta=faktura.waluta,
                brutto=faktura.brutto,
                data_platnosci=date.fromisoformat(data_txt),
                kwota_waluty=Decimal(kwota),
                poprawialny=ostatni == roznica_id,
            )
        )
    return tuple(wynik)


def popraw_kwote_waluty(
    conn: sqlite3.Connection,
    *,
    roznica_id: int,
    kwota_waluty: Decimal,
    bramka_daty: Callable[[date], None] | None = None,
) -> tuple[str, ...] | None:
    """Ustawia część faktury w jej walucie, jaką pokrywa zapłata z rachunku w złotych, i przelicza
    różnicę tego wiersza. Program nie zgaduje kwoty: podaje ją człowiek.

    Poprawia tylko ostatni wiersz faktury (późniejsze zapłaty liczą się z wcześniejszych), w jednej
    transakcji: stare wpisy KPiR zostają i dostają storno o tej samej kwocie w tym samym miesiącu,
    a nowa różnica idzie jako nowy wpis. Przy zerowej różnicy zostaje samo storno. Miesiąc zamknięty
    odmawia przed jakimkolwiek zapisem. Gdy kwota w walucie, część NBP i wartość płatności są równe zapisanym,
    nic nie zapisuje i zwraca `None`.

    Korekta wartości środka idzie tak: zapisana kwota zdejmuje się z wartości, a nowa dolicza się od nowa. Środek
    z odpisami odmawia przed zapisem. Wiersz bez zapisanej korekty (sprzed zmiany) nie rusza wartości środka i daje
    ostrzeżenie. Zwraca ostrzeżenia tak jak `zaksieguj_pare`.
    """
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, data_platnosci, kwota_waluty, "
            "wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id, korekta_srodka, korekta_srodka_id "
            "FROM roznica_kursowa WHERE id = ?",
            (roznica_id,),
        ).fetchone()
        if wiersz is None:
            raise BankError(
                f"Brak wiersza różnicy kursowej id={roznica_id}. Przypisanie nie zostało zmienione.",
                kod="bank.roznica_nieznany_wiersz",
            )
        (
            pozycja_id,
            zakup_id,
            sprzedaz_id,
            data_txt,
            stara_kwota,
            stara_nbp,
            stara_platnosc,
            kurs,
            kpir_wpis_id,
            stara_korekta,
            stara_srodek_id,
        ) = wiersz
        if kurs is not None:
            raise BankError(
                "Kwotę w walucie faktury poprawia się tylko przy zapłacie z rachunku w złotych. Przy rachunku "
                "w walucie faktury kwota pozycji wyciągu już ją niesie. Nic nie zmieniono.",
                kod="bank.roznica_popraw_nie_zlote",
            )
        typ, faktura_id = ("zakup", zakup_id) if zakup_id is not None else ("sprzedaz", sprzedaz_id)
        kolumna = "faktura_zakupu_id" if typ == "zakup" else "faktura_sprzedazy_id"
        ostatni = conn.execute(f"SELECT MAX(id) FROM roznica_kursowa WHERE {kolumna} = ?", (faktura_id,)).fetchone()[0]
        faktura = _wczytaj_fakture(conn, typ, faktura_id)
        if ostatni != roznica_id:
            raise BankError(
                f"Wiersz id={roznica_id} nie jest ostatnią zapłatą faktury {faktura.numer}. Późniejsze zapłaty "
                "liczą się z tej, więc program poprawia tylko ostatnią. Nic nie zmieniono.",
                kod="bank.roznica_popraw_nieostatni",
            )
        data = date.fromisoformat(data_txt)
        data_wpisu = _data_wpisu(typ, faktura, data)
        kpir_model.wymagaj_remanent(conn, data_wpisu.year)
        kpir_model.wymagaj_miesiac_otwarty(conn, data_wpisu.strftime("%Y-%m"))
        if faktura.netto_pln is None:
            raise BankError(
                f"Faktura {faktura.numer} nie ma w bazie kursu NBP i kwoty w złotych. Nic nie zmieniono.",
                kod="bank.roznica_brak_kursu_faktury",
            )

        pokryte_inne = _rozliczone(conn, typ, faktura_id, bez_wiersza=roznica_id)
        pozostalo = faktura.brutto - pokryte_inne
        if kwota_waluty <= 0 or kwota_waluty > pozostalo:
            raise BankError(
                f"Kwota {kwota_waluty} {faktura.waluta} nie mieści się w tym, co zostało z faktury "
                f"{faktura.numer}: {pozostalo} {faktura.waluta} z {faktura.brutto} {faktura.waluta} "
                f"(pozostałe zapłaty pokryły {pokryte_inne} {faktura.waluta}). Nic nie zmieniono.",
                kod="bank.roznica_kwota_waluty_poza_zakresem",
            )
        if kwota_waluty != _zaokr(kwota_waluty):
            raise BankError(
                f"Kwota {kwota_waluty} {faktura.waluta} ma więcej niż dwa miejsca po przecinku. Nic nie zmieniono.",
                kod="bank.roznica_kwota_waluty_poza_zakresem",
            )

        kwota_pozycji = conn.execute("SELECT kwota FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0]
        wartosc_platnosci = _zaokr(faktura.netto * abs(Decimal(kwota_pozycji)) / faktura.brutto)
        netto_pln_czesci, roznica = _czesc_netto_i_roznica(
            faktura, pokryte_inne, pokryte_inne + kwota_waluty, wartosc_platnosci
        )
        if (
            kwota_waluty == Decimal(stara_kwota)
            and netto_pln_czesci == Decimal(stara_nbp)
            and wartosc_platnosci == Decimal(stara_platnosc)
        ):
            # Storno i identyczny wpis dawałyby tylko zbędne wiersze KPiR i dziennika.
            return None

        # Ta sama reguła co przy `zaksieguj_pare`: bez wpisu przy reprezentacji, pominięciu i środku zapłaconym przed przyjęciem.
        srodek_przed_przyjeciem = _srodek_przed_przyjeciem(typ, faktura, data)
        bez_wpisu_kpir = not faktura.koszt_w_kpir or srodek_przed_przyjeciem
        # Bramka końca działalności stoi przed nowym wpisem, tak jak w `zaksieguj_pare`: po cofnięciu daty zakończenia
        # poprawka nie może dopisać wpisu z datą wpisu po końcu. Odmowa idzie przed storno, więc nic się nie zapisuje.
        if not bez_wpisu_kpir and roznica != 0 and bramka_daty is not None:
            bramka_daty(data_wpisu)

        # Korekta środka: zapisaną kwotę zdejmuje się przed nową. Środek z odpisami odmawia, zanim cokolwiek się zapisze.
        korekta_kwota: str | None = None
        korekta_srodek_id: int | None = None
        ostrzezenia: list[str] = []
        if stara_srodek_id is not None:
            srodki_trwale.zdejmij_korekte_roznicy_kursowej(
                conn, srodek_id=stara_srodek_id, kwota=Decimal(stara_korekta)
            )
            conn.execute(
                "UPDATE roznica_kursowa SET korekta_srodka = NULL, korekta_srodka_id = NULL WHERE id = ?", (roznica_id,)
            )
        if srodek_przed_przyjeciem and roznica != 0:
            if stara_srodek_id is None:
                ostrzezenia.append(
                    _ostrzezenie_srodek(
                        faktura,
                        data,
                        roznica,
                        "wiersz powstał bez korekty wartości środka, więc program jej nie zmienia",
                    )
                )
            else:
                wynik = srodki_trwale.koryguj_wartosc_o_roznice_kursowa(
                    conn, faktura_zakupu_id=faktura_id, kwota=roznica, data_zdarzenia=data
                )
                if wynik.srodek_id is None:
                    ostrzezenia.append(_ostrzezenie_srodek(faktura, data, roznica, wynik.powod or ""))
                else:
                    korekta_kwota, korekta_srodek_id = str(roznica), wynik.srodek_id

        if kpir_wpis_id is not None:
            _storno_wpisu_roznicy(conn, kpir_wpis_id)
        nowy_wpis_id = (
            None
            if bez_wpisu_kpir
            else _ksieguj_roznice(conn, typ=typ, faktura=faktura, data_wpisu=data_wpisu, roznica=roznica)
        )
        if nowy_wpis_id is not None and data_wpisu != data:
            ostrzezenia.append(_ostrzezenie_przedplaty(faktura, data, roznica))

        conn.execute(
            "UPDATE roznica_kursowa SET kwota_waluty = ?, wartosc_nbp_pln = ?, wartosc_platnosci_pln = ?, "
            "kpir_wpis_id = ?, korekta_srodka = ?, korekta_srodka_id = ? WHERE id = ?",
            (
                str(kwota_waluty),
                str(netto_pln_czesci),
                str(wartosc_platnosci),
                nowy_wpis_id,
                korekta_kwota,
                korekta_srodek_id,
                roznica_id,
            ),
        )
        dziennik.zapisz(
            conn,
            operacja="roznica_kursowa_popraw_kwote_waluty",
            encja="roznica_kursowa",
            encja_id=roznica_id,
            dane_przed={
                "kwota_waluty": str(stara_kwota),
                "wartosc_nbp_pln": str(stara_nbp),
                "wartosc_platnosci_pln": str(stara_platnosc),
                "kpir_wpis_id": kpir_wpis_id,
                "korekta_srodka": stara_korekta,
                "korekta_srodka_id": stara_srodek_id,
            },
            dane_po={
                "kwota_waluty": str(kwota_waluty),
                "wartosc_nbp_pln": str(netto_pln_czesci),
                "wartosc_platnosci_pln": str(wartosc_platnosci),
                "kpir_wpis_id": nowy_wpis_id,
                "korekta_srodka": korekta_kwota,
                "korekta_srodka_id": korekta_srodek_id,
            },
        )
        return tuple(ostrzezenia)
