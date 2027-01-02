"""Dekretacja dokumentów: sprzedaż z zaliczkami i korektą, zaliczka, lista płac oraz cofnięcia (krok N08-1-15).

Każda operacja działa w `silnik.transakcja`. Odmowa w środku bloku cofa wszystkie zapisy, więc po niej nie
zostaje dekret, rozrachunek ani powiązanie. Reguły dekretu liczy usługa dekretu, a tutaj są układy kont,
kolejność zapisów i powiązania dokumentów z dekretami.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.moduly.ksiegi import baza_dekretacja, baza_rozrachunki
from eliczydlo.moduly.ksiegi.baza_dekretacja import ROLE_DEKRETU, SPRZEDAZ, ZAKUP
from eliczydlo.moduly.ksiegi.dane_dekret import (
    PozycjaDekretu,
    RodzajDowodu,
    StornujDekret,
    Strona,
    WynikDekretu,
    ZapiszDekret,
)
from eliczydlo.moduly.ksiegi.dane_dekretacja import (
    DekretListyPlac,
    DekretSprzedazy,
    DekretZaliczki,
    KwotaKonta,
    WynikDekretacji,
)
from eliczydlo.moduly.ksiegi.dane_rozrachunki import OtworzRozrachunek, RozliczRozrachunek
from eliczydlo.moduly.ksiegi.usluga_dekret import stornuj_dekret_w_transakcji, zapisz_dekret_w_transakcji
from eliczydlo.moduly.ksiegi.usluga_konto import konto_analityczne_w_transakcji
from eliczydlo.moduly.ksiegi.usluga_polityka import polityka_na_dzien
from eliczydlo.moduly.ksiegi.usluga_rozrachunki import (
    otwarte_rozrachunki,
    otworz_rozrachunek_w_transakcji,
    rozlicz_rozrachunek_w_transakcji,
)
from eliczydlo.silnik.baza.zapis import dopnij
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

# Kody odmów zgłaszanych przez ten moduł. Kody reguły dekretu i usługi dekretu leżą w ich modułach.
KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.dokument_ma_dekret",
    "ksiegi.dokument_bez_dekretu",
    "ksiegi.dekret_zerowy",
    "ksiegi.brak_konta_dokumentu",
    "ksiegi.brak_terminu",
    "ksiegi.zaliczka_bez_dekretu",
    "ksiegi.zaliczka_rozliczona",
    # Spoza tabeli kroku: korekta z zaliczką nie ma jednoznacznego rozrachunku do rozliczenia.
    "ksiegi.zaliczka_przy_korekcie",
    "ksiegi.suma_srodkow",
    "ksiegi.kwoty_listy",
)

_KONTO_NALEZNOSCI = "200"
_KONTO_ZALICZEK = "201"
_KONTO_VAT_NALEZNY = "221"
_KONTO_RACHUNKU_PLACOWEGO = "404"
_KONTO_SKLADEK_PLATNIKA = "405"
_KONTO_ZASILKOW = "225"
_KONTO_ZALICZKI_PIT = "224"
_KONTO_POTRACEN = "230"
_KONTO_PPK = "240"
_GROSZ = Decimal("0.01")
_UWAGA_PRZELEW = "Zapis powstanie po przypisaniu przelewu."


@dataclass(frozen=True, slots=True)
class _Zaliczka:
    faktura_id: int
    numer: str
    # Saldo Ma konta 201 z dekretów zaliczki, w złotych.
    saldo: Decimal


@dataclass(frozen=True, slots=True)
class _Podzial:
    # Część konta 200 zdejmująca otwarty rozrachunek faktury korygowanej, ze znakiem jak korekta.
    rozliczany: Decimal
    # Część konta 200 otwierająca własny rozrachunek, ze znakiem jak korekta.
    nadwyzka: Decimal
    rozrachunek_korygowany: int | None


# --- Sprzedaż ---


def zadekretuj_sprzedaz(k: Kontekst, p: DekretSprzedazy) -> WynikDekretacji:
    with transakcja(k.conn):
        return _zadekretuj_sprzedaz(k, p)


def _zadekretuj_sprzedaz(k: Kontekst, p: DekretSprzedazy) -> WynikDekretacji:
    _sprawdz_brak_dekretu(k, SPRZEDAZ, p.faktura_id)
    przychody = _przychody(p.przychody)
    netto = _suma(kwota for _, kwota in przychody)
    brutto = netto + p.vat
    if brutto == 0:
        raise Odmowa(
            "ksiegi.dekret_zerowy",
            "Z tego dokumentu nie wynika żadna kwota do ksiąg.",
            "Sprawdź kwoty dokumentu.",
            pole="przychody",
        )
    if p.koryguje_faktura_id is not None and p.zaliczki:
        raise Odmowa(
            "ksiegi.zaliczka_przy_korekcie",
            "Zaliczki rozlicza się fakturą sprzedaży, a nie korektą.",
            "Rozlicz zaliczkę fakturą, która ją wykorzystuje.",
            pole="zaliczki",
        )
    symbol, nazwa = _kontrahent(k, p.kontrahent_id)
    podzial = _podzial(k, p, brutto)
    if podzial.nadwyzka != 0 and p.termin is None:
        raise Odmowa("ksiegi.brak_terminu", "Dokument nie ma terminu płatności.", "Podaj termin.", pole="termin")
    zaliczki = _sprawdz_zaliczki(k, p.zaliczki)

    konto = konto_analityczne_w_transakcji(k, _KONTO_NALEZNOSCI, symbol, nazwa).numer
    waluta = None if p.kurs is None or p.brutto_waluty is None else p.kurs.waluta
    czesci = _czesci_naleznosci(brutto, podzial, p.brutto_waluty)
    pozycje: list[PozycjaDekretu] = [
        PozycjaDekretu(konto=konto, strona=Strona.WN, kwota=kwota, waluta=waluta, kwota_waluty=wal)
        for kwota, wal in czesci
    ]
    pozycje += [PozycjaDekretu(konto=numer, strona=Strona.MA, kwota=kwota) for numer, kwota in przychody]
    if p.vat != 0:
        pozycje.append(PozycjaDekretu(konto=_KONTO_VAT_NALEZNY, strona=Strona.MA, kwota=p.vat))
    wynik = zapisz_dekret_w_transakcji(
        k,
        ZapiszDekret(
            data_operacji=p.data_operacji,
            data_ujecia=p.data_ujecia,
            rodzaj_dowodu=RodzajDowodu.ZEWNETRZNY_WLASNY,
            numer_dowodu=p.numer,
            data_dowodu=p.data_dowodu,
            opis=p.opis,
            osoba_odpowiedzialna=p.osoba_odpowiedzialna,
            pozycje=tuple(pozycje),
            kurs=p.kurs,
            dokument_id=p.dokument_id,
        ),
    )
    _powiaz(k, wynik.id, SPRZEDAZ, p.faktura_id, "glowny")

    zapisy = baza_dekretacja.zapisy_na_koncie(k.conn, wynik.id, konto)
    rozrachunek_id: int | None = None
    if podzial.nadwyzka != 0:
        # Zapis z nadwyżką leży ostatni, bo część rozliczająca idzie pierwsza.
        rozrachunek_id = otworz_rozrachunek_w_transakcji(
            k, OtworzRozrachunek(zapis_id=zapisy[-1], kontrahent_id=p.kontrahent_id, termin=p.termin)
        )
    if podzial.rozliczany != 0 and podzial.rozrachunek_korygowany is not None:
        wal_rozliczany = abs(czesci[0][1]) if czesci[0][1] is not None else None
        rozlicz_rozrachunek_w_transakcji(
            k,
            RozliczRozrachunek(
                rozrachunek_id=podzial.rozrachunek_korygowany,
                zapis_id=zapisy[0],
                dzien=p.data_ujecia,
                kwota=abs(podzial.rozliczany),
                kwota_waluty=wal_rozliczany,
            ),
        )

    pomocnicze: list[int] = []
    if zaliczki:
        # Zaliczki rozlicza się tylko na rozrachunku faktury, a ten powstaje, gdy dokument ma nadwyżkę. Brak to błąd programu.
        if rozrachunek_id is None:
            raise ValueError("Rozliczenie zaliczki wymaga rozrachunku faktury.")
        for zaliczka in zaliczki:
            if zaliczka.saldo != 0:
                pomocnicze.append(_rozlicz_zaliczke(k, p, zaliczka, symbol, nazwa, rozrachunek_id))
    return WynikDekretacji(dekret_id=wynik.id, rozrachunek_id=rozrachunek_id, pomocnicze=tuple(pomocnicze), uwagi=())


def _rozlicz_zaliczke(
    k: Kontekst, p: DekretSprzedazy, zaliczka: _Zaliczka, symbol: str, nazwa: str, rozrachunek_id: int
) -> int:
    # Jeden dekret rozliczenia na zaliczkę: zdejmuje jej saldo z 201 i rozlicza część rozrachunku końcowej faktury.
    # Dekret leży pod fakturą zaliczki, bo tylko tak powiązanie wskazuje ją przy cofnięciu i przy sprawdzaniu.
    konto_zaliczki = konto_analityczne_w_transakcji(k, _KONTO_ZALICZEK, symbol, nazwa).numer
    konto_naleznosci = f"{_KONTO_NALEZNOSCI}.{symbol}"
    wynik = zapisz_dekret_w_transakcji(
        k,
        ZapiszDekret(
            data_operacji=p.data_operacji,
            data_ujecia=p.data_ujecia,
            rodzaj_dowodu=RodzajDowodu.ROZLICZENIOWY,
            numer_dowodu=p.numer,
            data_dowodu=p.data_dowodu,
            opis=f"Rozliczenie zaliczki {zaliczka.numer}",
            osoba_odpowiedzialna=p.osoba_odpowiedzialna,
            pozycje=(
                PozycjaDekretu(konto=konto_zaliczki, strona=Strona.WN, kwota=zaliczka.saldo),
                PozycjaDekretu(konto=konto_naleznosci, strona=Strona.MA, kwota=zaliczka.saldo),
            ),
        ),
    )
    _powiaz(k, wynik.id, SPRZEDAZ, zaliczka.faktura_id, "rozliczenie_zaliczek")
    zapis_ma = baza_dekretacja.zapisy_na_koncie(k.conn, wynik.id, konto_naleznosci)[0]
    rozlicz_rozrachunek_w_transakcji(
        k,
        RozliczRozrachunek(
            rozrachunek_id=rozrachunek_id, zapis_id=zapis_ma, dzien=p.data_ujecia, kwota=zaliczka.saldo
        ),
    )
    return wynik.id


def _podzial(k: Kontekst, p: DekretSprzedazy, brutto: Decimal) -> _Podzial:
    # Korekta w dół zdejmuje otwarty rozrachunek faktury korygowanej do jego reszty, a nadwyżka otwiera zwrot.
    # Korekta w górę i zwykła sprzedaż tylko otwierają rozrachunek.
    if p.koryguje_faktura_id is None or brutto > 0:
        return _Podzial(rozliczany=Decimal("0"), nadwyzka=brutto, rozrachunek_korygowany=None)
    rozrachunek = _rozrachunek_korygowanej(k, p.koryguje_faktura_id)
    if rozrachunek is None:
        return _Podzial(rozliczany=Decimal("0"), nadwyzka=brutto, rozrachunek_korygowany=None)
    reszta = _reszta_rozrachunku(k, rozrachunek.id, p.data_ujecia)
    limit = min(reszta, -brutto)
    rozliczany = -limit if limit != 0 else Decimal("0")
    return _Podzial(rozliczany=rozliczany, nadwyzka=brutto - rozliczany, rozrachunek_korygowany=rozrachunek.id)


def _rozrachunek_korygowanej(k: Kontekst, faktura_id: int) -> baza_rozrachunki.RozrachunekRow | None:
    dekrety = baza_dekretacja.dekrety_roli(k.conn, SPRZEDAZ, faktura_id, ("glowny",))
    if not dekrety:
        return None
    zapisy = baza_dekretacja.zapisy_na_koncie(k.conn, dekrety[0], _KONTO_NALEZNOSCI)
    if not zapisy:
        return None
    rozrachunek = baza_rozrachunki.rozrachunek_dla_zapisu(k.conn, zapisy[0])
    if rozrachunek is None or rozrachunek.wycofany:
        return None
    return rozrachunek


def _reszta_rozrachunku(k: Kontekst, rozrachunek_id: int, dzien: date) -> Decimal:
    for otwarty in otwarte_rozrachunki(k, dzien):
        if otwarty.id == rozrachunek_id:
            return otwarty.kwota
    return Decimal("0")


def _czesci_naleznosci(
    brutto: Decimal, podzial: _Podzial, brutto_waluty: Decimal | None
) -> tuple[tuple[Decimal, Decimal | None], ...]:
    # Kwota walutowa dzieli się proporcjonalnie, a ostatnia część dostaje resztę, żeby suma zgadzała się z dokumentem.
    czesci = [c for c in (podzial.rozliczany, podzial.nadwyzka) if c != 0]
    if brutto_waluty is None:
        return tuple((c, None) for c in czesci)
    wynik: list[tuple[Decimal, Decimal | None]] = []
    reszta_wal = brutto_waluty
    for i, czesc in enumerate(czesci):
        if i == len(czesci) - 1:
            wal = reszta_wal
        else:
            wal = (brutto_waluty * czesc / brutto).quantize(_GROSZ, rounding=ROUND_HALF_UP)
            reszta_wal -= wal
        wynik.append((czesc, wal))
    return tuple(wynik)


def _sprawdz_zaliczki(k: Kontekst, zaliczki: tuple[int, ...]) -> tuple[_Zaliczka, ...]:
    wynik: list[_Zaliczka] = []
    for faktura_id in zaliczki:
        numer = _numer_faktury(k, faktura_id)
        dekrety = baza_dekretacja.dekrety_zaliczki(k.conn, faktura_id)
        if not dekrety:
            raise Odmowa(
                "ksiegi.zaliczka_bez_dekretu",
                f"Zaliczka {numer} nie jest jeszcze zaksięgowana.",
                "Najpierw zaksięguj zaliczkę.",
                pole="zaliczki",
            )
        rozliczajace = baza_dekretacja.rozliczenia_zaliczki(k.conn, faktura_id)
        if rozliczajace:
            raise _zaliczka_rozliczona(k, rozliczajace[0])
        wynik.append(_Zaliczka(faktura_id, numer, z_groszy(baza_dekretacja.saldo_ma(k.conn, dekrety, _KONTO_ZALICZEK))))
    return tuple(wynik)


def _zaliczka_rozliczona(k: Kontekst, dekret_rozliczenia_id: int) -> Odmowa:
    # Numer faktury końcowej jest w dekrecie głównym faktury, która rozlicza zaliczkę.
    numer = baza_dekretacja.numer_faktury_rozliczajacej(k.conn, dekret_rozliczenia_id) or "bez numeru"
    return Odmowa(
        "ksiegi.zaliczka_rozliczona",
        f"Zaliczkę rozlicza już faktura {numer}.",
        "Najpierw cofnij księgowanie tej faktury.",
        pole="faktura_id",
    )


def _przychody(pozycje: tuple[KwotaKonta, ...]) -> tuple[tuple[str, Decimal], ...]:
    wynik: list[tuple[str, Decimal]] = []
    for poz in pozycje:
        if not poz.konto.strip():
            raise Odmowa(
                "ksiegi.brak_konta_dokumentu",
                "Nie wybrano konta dla tego dokumentu.",
                "Wybierz konto z planu.",
                pole="przychody",
            )
        if poz.kwota != 0:
            wynik.append((poz.konto, poz.kwota))
    return tuple(wynik)


# --- Zaliczka ---


def zadekretuj_zaliczke(k: Kontekst, p: DekretZaliczki) -> WynikDekretacji:
    with transakcja(k.conn):
        return _zadekretuj_zaliczke(k, p)


def _zadekretuj_zaliczke(k: Kontekst, p: DekretZaliczki) -> WynikDekretacji:
    _sprawdz_brak_dekretu(k, SPRZEDAZ, p.faktura_id)
    if p.konta_srodkow:
        suma = _suma(kwota.kwota for kwota in p.konta_srodkow)
        if suma != p.brutto:
            raise Odmowa(
                "ksiegi.suma_srodkow",
                f"Konta środków mają razem {kwota_tekst(suma)}, a wpłata to {kwota_tekst(p.brutto)}.",
                "Popraw podział wpłaty.",
                pole="konta_srodkow",
            )
    wplata = p.brutto != 0 and bool(p.konta_srodkow)
    if p.vat == 0 and not wplata:
        # Bez VAT-u i bez kont środków nie ma czego księgować, bo przelew zrobi zapis po przypisaniu.
        return WynikDekretacji(
            dekret_id=None,
            rozrachunek_id=None,
            pomocnicze=(),
            uwagi=() if p.konta_srodkow else (_UWAGA_PRZELEW,),
        )

    symbol, nazwa = _kontrahent(k, p.kontrahent_id)
    konto_zaliczki = konto_analityczne_w_transakcji(k, _KONTO_ZALICZEK, symbol, nazwa).numer
    glowny_id: int | None = None
    wplata_id: int | None = None
    if p.vat != 0:
        wynik = zapisz_dekret_w_transakcji(
            k,
            _polecenie_zaliczki(
                p,
                (
                    PozycjaDekretu(konto=konto_zaliczki, strona=Strona.WN, kwota=p.vat),
                    PozycjaDekretu(konto=_KONTO_VAT_NALEZNY, strona=Strona.MA, kwota=p.vat),
                ),
            ),
        )
        glowny_id = wynik.id
        _powiaz(k, glowny_id, SPRZEDAZ, p.faktura_id, "glowny")
    if wplata:
        pozycje_wplaty = [
            PozycjaDekretu(konto=kwota.konto, strona=Strona.WN, kwota=kwota.kwota)
            for kwota in p.konta_srodkow
            if kwota.kwota != 0
        ]
        pozycje_wplaty.append(PozycjaDekretu(konto=konto_zaliczki, strona=Strona.MA, kwota=p.brutto))
        wynik = zapisz_dekret_w_transakcji(k, _polecenie_zaliczki(p, tuple(pozycje_wplaty)))
        wplata_id = wynik.id
        # Bez głównego dekretu (VAT 0) wpłata sama jest dekretem głównym.
        _powiaz(k, wplata_id, SPRZEDAZ, p.faktura_id, "glowny" if glowny_id is None else "wplata_zaliczki")

    if glowny_id is not None:
        pomocnicze = (wplata_id,) if wplata_id is not None else ()
        return WynikDekretacji(dekret_id=glowny_id, rozrachunek_id=None, pomocnicze=pomocnicze, uwagi=())
    return WynikDekretacji(dekret_id=wplata_id, rozrachunek_id=None, pomocnicze=(), uwagi=())


def _polecenie_zaliczki(p: DekretZaliczki, pozycje: tuple[PozycjaDekretu, ...]) -> ZapiszDekret:
    # Zaliczka zwykle idzie jako zwykły dokument własny. Znak korekty zostaje w kwotach, bez zmiany stron.
    return ZapiszDekret(
        data_operacji=p.data_operacji,
        data_ujecia=p.data_ujecia,
        rodzaj_dowodu=RodzajDowodu.ZEWNETRZNY_WLASNY,
        numer_dowodu=p.numer,
        data_dowodu=p.data_dowodu,
        opis=p.opis,
        osoba_odpowiedzialna=p.osoba_odpowiedzialna,
        pozycje=pozycje,
        dokument_id=p.dokument_id,
    )


# --- Cofnięcia ---


def cofnij_dekret_sprzedazy(k: Kontekst, faktura_id: int, dzien: date, powod: str) -> tuple[int, ...]:
    with transakcja(k.conn):
        return _cofnij_sprzedaz(k, faktura_id, dzien, powod)


def _cofnij_sprzedaz(k: Kontekst, faktura_id: int, dzien: date, powod: str) -> tuple[int, ...]:
    dekrety = baza_dekretacja.dekrety_roli(k.conn, SPRZEDAZ, faktura_id, ROLE_DEKRETU)
    if not dekrety:
        raise Odmowa(
            "ksiegi.dokument_bez_dekretu",
            "Ten dokument nie jest zaksięgowany.",
            "Zaksięguj go w miesiącu.",
            pole="faktura_id",
        )
    rozliczajace = baza_dekretacja.rozliczenia_zaliczki(k.conn, faktura_id)
    if rozliczajace:
        raise _zaliczka_rozliczona(k, rozliczajace[0])

    # Dekrety rozliczeń zaliczek idą pierwsze. Ich storno zdejmuje rozliczenie z rozrachunku, więc dekret główny
    # przechodzi przez storno bez cudzego rozliczenia.
    numery: list[int] = [
        _storno(k, dekret_rozliczenia, dzien, powod)
        for dekret_rozliczenia in baza_dekretacja.rozliczenia_dekretu_glownego(k.conn, dekrety[0])
    ]
    numery += [_storno(k, dekret_id, dzien, powod) for dekret_id in dekrety]
    return tuple(numery)


# --- Odczyty ---


def dekrety_sprzedazy(k: Kontekst, faktury: tuple[int, ...]) -> tuple[tuple[int, int], ...]:
    return _pary(k, SPRZEDAZ, faktury)


def dekrety_zakupow(k: Kontekst, faktury: tuple[int, ...]) -> tuple[tuple[int, int], ...]:
    return _pary(k, ZAKUP, faktury)


def _pary(k: Kontekst, kolumna: str, faktury: tuple[int, ...]) -> tuple[tuple[int, int], ...]:
    wynik: list[tuple[int, int]] = []
    for faktura_id in faktury:
        dekret = _dekret_glowny_lub_wplata(k, kolumna, faktura_id)
        if dekret is not None:
            wynik.append((faktura_id, dekret))
    return tuple(wynik)


def _dekret_glowny_lub_wplata(k: Kontekst, kolumna: str, faktura_id: int) -> int | None:
    # Zaliczka bez dekretu głównego (VAT 0 i wpłata z wyciągu) pokazuje czynny dekret wpłaty.
    glowne = baza_dekretacja.dekrety_roli(k.conn, kolumna, faktura_id, ("glowny",))
    if glowne:
        return glowne[0]
    wplaty = baza_dekretacja.dekrety_roli(k.conn, kolumna, faktura_id, ("wplata_zaliczki",))
    return wplaty[0] if wplaty else None


# --- Lista płac ---


def zadekretuj_liste_plac_w_transakcji(k: Kontekst, p: DekretListyPlac) -> WynikDekretu:
    # Wołający ma otwartą transakcję, bo lista i jej dekret zapisują się razem.
    istnieje, dekret_id = baza_dekretacja.dekret_listy(k.conn, p.lista_plac_id)
    if not istnieje:
        raise ValueError(f"Nie ma listy płac {p.lista_plac_id}.")
    # Cofnięta lista ma dekret po storno, więc księguje się od nowa. Odmawia tylko czynny dekret.
    if dekret_id is not None and baza_dekretacja.czynny_dekret(k.conn, dekret_id):
        raise Odmowa(
            "ksiegi.dokument_ma_dekret",
            "Ten dokument jest już zaksięgowany.",
            "Cofnij księgowanie i zapisz je ponownie.",
            pole="lista_plac_id",
        )
    _sprawdz_kwoty_listy(p)
    pozycje = _pozycje_listy(p, polityka_na_dzien(k, p.dzien).konto_emerytalne)
    wynik = zapisz_dekret_w_transakcji(
        k,
        ZapiszDekret(
            data_operacji=p.dzien,
            data_ujecia=p.dzien,
            rodzaj_dowodu=RodzajDowodu.WEWNETRZNY,
            numer_dowodu=f"LP/{p.lista_plac_id}",
            data_dowodu=None,
            opis=f"Lista płac nr {p.lista_plac_id}",
            osoba_odpowiedzialna=p.osoba_odpowiedzialna,
            pozycje=pozycje,
        ),
    )
    dopnij(k.conn, "lista_plac", p.lista_plac_id, {"dekret_id": wynik.id})
    return wynik


def cofnij_dekret_listy_plac(k: Kontekst, lista_plac_id: int, dzien: date, powod: str) -> int:
    with transakcja(k.conn):
        istnieje, dekret_id = baza_dekretacja.dekret_listy(k.conn, lista_plac_id)
        if not istnieje:
            raise ValueError(f"Nie ma listy płac {lista_plac_id}.")
        if dekret_id is None or not baza_dekretacja.czynny_dekret(k.conn, dekret_id):
            raise Odmowa(
                "ksiegi.dokument_bez_dekretu",
                "Ten dokument nie jest zaksięgowany.",
                "Zaksięguj go w miesiącu.",
                pole="lista_plac_id",
            )
        # Dekret zostaje przy liście jako ślad, a nowe księgowanie robi lista korygująca.
        return _storno(k, dekret_id, dzien, powod)


def _sprawdz_kwoty_listy(p: DekretListyPlac) -> None:
    potracenia = p.skladki_ubezpieczonych + p.zaliczka_pit + p.inne_potracenia
    if potracenia > p.brutto + p.zasilki or p.w_tym_emerytalne_platnika > p.skladki_platnika:
        raise Odmowa(
            "ksiegi.kwoty_listy",
            "Potrącenia przekraczają wynagrodzenie brutto albo część emerytalna przekracza składki płatnika.",
            "Sprawdź kwoty listy płac.",
            pole="brutto",
        )


def _pozycje_listy(p: DekretListyPlac, konto_emerytalne: str | None) -> tuple[PozycjaDekretu, ...]:
    # Część emerytalna płatnika idzie na osobne konto z polityki, reszta składek zostaje na 405.
    emerytalne = p.w_tym_emerytalne_platnika if konto_emerytalne is not None else Decimal("0")
    pozycje: list[PozycjaDekretu] = []
    _dodaj(pozycje, _KONTO_RACHUNKU_PLACOWEGO, Strona.WN, p.brutto)
    if konto_emerytalne is not None:
        _dodaj(pozycje, konto_emerytalne, Strona.WN, emerytalne)
    _dodaj(pozycje, _KONTO_SKLADEK_PLATNIKA, Strona.WN, p.skladki_platnika - emerytalne)
    _dodaj(pozycje, _KONTO_ZASILKOW, Strona.WN, p.zasilki)
    _dodaj(pozycje, _KONTO_SKLADEK_PLATNIKA, Strona.WN, p.ppk_pracodawcy)
    _dodaj(
        pozycje,
        _KONTO_POTRACEN,
        Strona.MA,
        p.brutto + p.zasilki - p.skladki_ubezpieczonych - p.zaliczka_pit - p.inne_potracenia,
    )
    _dodaj(pozycje, _KONTO_ZASILKOW, Strona.MA, p.skladki_ubezpieczonych + p.skladki_platnika)
    _dodaj(pozycje, _KONTO_ZALICZKI_PIT, Strona.MA, p.zaliczka_pit)
    _dodaj(pozycje, _KONTO_PPK, Strona.MA, p.inne_potracenia + p.ppk_pracodawcy)
    return tuple(pozycje)


def _dodaj(pozycje: list[PozycjaDekretu], konto: str, strona: Strona, kwota: Decimal) -> None:
    # Pozycja zerowa nie istnieje, więc zero pomija się bez śladu.
    if kwota != 0:
        pozycje.append(PozycjaDekretu(konto=konto, strona=strona, kwota=kwota))


# --- Wspólne ---


def _sprawdz_brak_dekretu(k: Kontekst, kolumna: str, faktura_id: int) -> None:
    if baza_dekretacja.dekrety_roli(k.conn, kolumna, faktura_id, ROLE_DEKRETU):
        raise Odmowa(
            "ksiegi.dokument_ma_dekret",
            "Ten dokument jest już zaksięgowany.",
            "Cofnij księgowanie i zapisz je ponownie.",
            pole="faktura_id",
        )


def _powiaz(k: Kontekst, dekret_id: int, kolumna: str, faktura_id: int, rola: str) -> None:
    # Dekret dokumentu dostaje jeden wiersz z rolą. Druga kolumna faktury zostaje pusta, jak wymaga CHECK.
    naglowek: dict[str, int | str | None] = {
        "dekret_id": dekret_id,
        SPRZEDAZ: None,
        ZAKUP: None,
        "rola": rola,
        "prawo_do_odliczenia": None,
        "proporcja": None,
        "w_tym_netto_gr": None,
        "srodek_trwaly": None,
    }
    naglowek[kolumna] = faktura_id
    baza_dekretacja.dodaj_powiazanie(k.conn, naglowek, k.zegar.teraz())


def _storno(k: Kontekst, dekret_id: int, dzien: date, powod: str) -> int:
    # Storno z dokumentu idzie tą usługą, a nie ogólną ścieżką, bo ta odmawia dekretów z dokumentu.
    wynik = stornuj_dekret_w_transakcji(
        k, StornujDekret(dekret_id=dekret_id, data_ujecia=dzien, powod=powod), z_dokumentu=True
    )
    return wynik.numer


def _kontrahent(k: Kontekst, kontrahent_id: int) -> tuple[str, str]:
    # Kontrahent i faktura wskazane przez moduł faktur muszą istnieć, więc brak to błąd programu, nie odmowa.
    dane = baza_dekretacja.kontrahent(k.conn, kontrahent_id)
    if dane is None:
        raise ValueError(f"Nie ma kontrahenta {kontrahent_id}.")
    return dane


def _numer_faktury(k: Kontekst, faktura_id: int) -> str:
    numer = baza_dekretacja.numer_faktury_sprzedazy(k.conn, faktura_id)
    if numer is None:
        raise ValueError(f"Faktura {faktura_id} nie istnieje albo nie ma numeru.")
    return numer


def _suma(wartosci: Iterable[Decimal]) -> Decimal:
    return sum(wartosci, Decimal("0"))
