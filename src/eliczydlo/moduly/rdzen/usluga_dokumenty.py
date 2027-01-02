"""Usługa dokumentów: skan z datą, przypięcie do wpisu, odpięcie, wycofanie i listy części.

Każdy zapis otwiera transakcję, sprawdza dane, zapisuje przez `baza_dokumenty` i dopisuje wpis do dziennika
w tej samej transakcji. Plik idzie na dysk dopiero po zatwierdzeniu, więc wycofany zapis nie zostawia pliku.
Zapis dokumentu nie rusza księgi, a zamknięcie okresu go nie blokuje.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.rdzen import baza_dokumenty, usluga_dokument_szukaj
from eliczydlo.moduly.rdzen.dane_dokumenty import (
    CelDokumentu,
    Dokument,
    DodajDokument,
    ListaDokumentow,
    OdepnijDokument,
    PokazDokumenty,
    PrzypnijDokument,
    RodzajDokumentu,
    TrafienieWpisu,
    UstawDateDokumentu,
    WycofajDokument,
    WynikDokumentu,
    ZrodloDokumentu,
)
from eliczydlo.moduly.rdzen.numery import sprawdz_nip
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.plik import zapisz_plik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zegar import WARSZAWA

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.dokument_juz_jest",
    "rdzen.dokumentu_nie_ma",
    "rdzen.dokument_cel_niepelny",
    "rdzen.dokument_zla_para",
    "rdzen.dokument_wpisu_nie_ma",
    "rdzen.dokument_przypiety",
    "rdzen.dokument_nieprzypiety",
    "rdzen.dokument_zrodlowy",
    "rdzen.dokument_zaksiegowany",
    "rdzen.dokument_data",
    "rdzen.nip_bledny",
    "rdzen.kwota_grosze",
    "rdzen.powod_pusty",
)

# Rodzaje dokumentu, które wolno przypiąć do celu. Wpłata i środek trwały przyjmują też dokument INNY.
DOZWOLONE_PARY: dict[CelDokumentu, frozenset[RodzajDokumentu]] = {
    CelDokumentu.FAKTURA_SPRZEDAZY: frozenset({RodzajDokumentu.FAKTURA_SPRZEDAZY}),
    CelDokumentu.FAKTURA_ZAKUPU: frozenset({RodzajDokumentu.FAKTURA_ZAKUPU}),
    CelDokumentu.WYCIAG: frozenset({RodzajDokumentu.WYCIAG_BANKOWY}),
    CelDokumentu.SRODEK_TRWALY: frozenset({RodzajDokumentu.FAKTURA_ZAKUPU, RodzajDokumentu.INNY}),
    CelDokumentu.WPLATA: frozenset({RodzajDokumentu.WYCIAG_BANKOWY, RodzajDokumentu.INNY}),
    CelDokumentu.UMOWA: frozenset({RodzajDokumentu.INNY}),
}

# Faktura z KSeF albo wystawiona w programie jest treścią wpisu, więc jej skanu nie odpina się ani nie wycofuje.
_ZRODLA_TRESCI: frozenset[ZrodloDokumentu] = frozenset({ZrodloDokumentu.KSEF, ZrodloDokumentu.WYSTAWIENIE})


def dodaj_dokument(k: Kontekst, p: DodajDokument) -> WynikDokumentu:
    with transakcja(k.conn):
        wynik = _dodaj(k, p)
    return wynik


def dodaj_dokument_w_transakcji(k: Kontekst, p: DodajDokument) -> int:
    wymagaj_aktywnej(k.conn, "rdzen.dokument_dodaj")
    return _dodaj(k, p).id


def ustaw_date(k: Kontekst, p: UstawDateDokumentu) -> None:
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.dokument_data")
        przed = dokument(k, p.dokument_id)
        _sprawdz_dnia(k, p.data_dokumentu)
        wpis = _wpis_dokumentu(k, przed)
        if wpis is not None and wpis.zaksiegowany:
            raise _zaksiegowany(wpis)
        baza_dokumenty.ustaw_date(k.conn, p.dokument_id, p.data_dokumentu.isoformat())
        dziennik.zapisz(k, "rdzen.dokument_data", "dokument", p.dokument_id, przed, dokument(k, p.dokument_id))


def przypnij(k: Kontekst, p: PrzypnijDokument) -> None:
    with transakcja(k.conn):
        przypnij_w_transakcji(k, p)


def przypnij_w_transakcji(k: Kontekst, p: PrzypnijDokument) -> None:
    """Przypina dokument do wpisu w transakcji wołającego. Sprawdza dokument, parę i to, że wpis istnieje."""
    wymagaj_aktywnej(k.conn, "rdzen.dokument_przypnij")
    przed = dokument(k, p.dokument_id)
    if przed.wiersz_id is not None:
        raise Odmowa(
            kod="rdzen.dokument_przypiety",
            komunikat="Dokument jest już przypięty.",
            co_dalej="Najpierw go odepnij.",
            pole="dokument_id",
        )
    if przed.rodzaj not in DOZWOLONE_PARY[p.cel]:
        raise _zla_para(p.cel)
    if usluga_dokument_szukaj.wpis_dokumentu(k, p.cel, p.wiersz_id) is None:
        raise _wpisu_nie_ma()
    baza_dokumenty.ustaw_powiazanie(k.conn, p.dokument_id, p.cel.value, p.wiersz_id)
    dziennik.zapisz(k, "rdzen.dokument_przypnij", "dokument", p.dokument_id, przed, dokument(k, p.dokument_id))


def odepnij(k: Kontekst, p: OdepnijDokument) -> None:
    with transakcja(k.conn):
        odepnij_w_transakcji(k, p)


def odepnij_w_transakcji(k: Kontekst, p: OdepnijDokument) -> None:
    """Odpina dokument od wpisu w transakcji wołającego. Powód idzie do dziennika."""
    wymagaj_aktywnej(k.conn, "rdzen.dokument_odepnij")
    _sprawdz_powodu(p.powod)
    przed = dokument(k, p.dokument_id)
    if przed.wiersz_id is None:
        raise Odmowa(
            kod="rdzen.dokument_nieprzypiety",
            komunikat="Dokument nie jest przypięty.",
            co_dalej="Wybierz dokument z części Przypisane.",
            pole="dokument_id",
        )
    if przed.zrodlo in _ZRODLA_TRESCI:
        raise _zrodlowy()
    # Odpięcie jedynego dokumentu zaksięgowanego wpisu zostawiłoby księgę bez podstawy, więc to odmowa.
    if przed.cel is not None and przed.wiersz_id is not None:
        wpis = usluga_dokument_szukaj.wpis_dokumentu(k, przed.cel, przed.wiersz_id)
        innych = baza_dokumenty.przypiete_inne(k.conn, przed.cel.value, przed.wiersz_id, p.dokument_id)
        if wpis is not None and wpis.zaksiegowany and innych == 0:
            raise _zaksiegowany(wpis)
    baza_dokumenty.ustaw_powiazanie(k.conn, p.dokument_id, None, None)
    dziennik.zapisz(
        k,
        "rdzen.dokument_odepnij",
        "dokument",
        p.dokument_id,
        przed,
        dokument(k, p.dokument_id),
        powod=p.powod,
    )


def wycofaj(k: Kontekst, p: WycofajDokument) -> None:
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.dokument_wycofaj")
        _sprawdz_powodu(p.powod)
        przed = dokument(k, p.dokument_id)
        if przed.wiersz_id is not None:
            raise Odmowa(
                kod="rdzen.dokument_przypiety",
                komunikat="Dokument jest już przypięty.",
                co_dalej="Najpierw go odepnij.",
                pole="dokument_id",
            )
        if przed.zrodlo in _ZRODLA_TRESCI:
            raise _zrodlowy()
        baza_dokumenty.wycofaj(k.conn, p.dokument_id, chwila_utc(k.zegar.teraz()))
        dziennik.zapisz(k, "rdzen.dokument_wycofaj", "dokument", p.dokument_id, przed, None, powod=p.powod)


def dokumenty(k: Kontekst, p: PokazDokumenty) -> ListaDokumentow:
    wiersze = tuple(_dokument(w) for w in baza_dokumenty.lista(k.conn, p.czesc))
    return ListaDokumentow(wiersze=wiersze, uwagi=())


def dokument(k: Kontekst, dokument_id: int) -> Dokument:
    """Czynny dokument z jego plikiem. Czyta tylko tabele `dokument` i `plik`."""
    wiersz = baza_dokumenty.czynny(k.conn, dokument_id)
    if wiersz is None:
        raise Odmowa(
            kod="rdzen.dokumentu_nie_ma",
            komunikat="Nie ma czynnego dokumentu o tym numerze.",
            co_dalej="Wybierz go z listy.",
            pole="dokument_id",
        )
    return _dokument(wiersz)


def _dodaj(k: Kontekst, p: DodajDokument) -> WynikDokumentu:
    id_polecenia = _id_polecenia(k)
    nip = _nip(p.kontrahent_nip)
    numer = (p.numer or "").strip() or None
    grosze = _grosze(p.kwota_brutto)
    if (p.cel is None) != (p.wiersz_id is None):
        raise Odmowa(
            kod="rdzen.dokument_cel_niepelny",
            komunikat="Wskaż rodzaj wpisu i sam wpis.",
            co_dalej="Wybierz wpis z wyszukiwania albo wyczyść oba pola.",
            pole="wiersz_id",
        )
    if p.cel is not None and p.rodzaj not in DOZWOLONE_PARY[p.cel]:
        raise _zla_para(p.cel)
    if p.data_dokumentu is not None:
        _sprawdz_dnia(k, p.data_dokumentu)
    teraz = k.zegar.teraz()
    # Ta sama treść to ten sam plik. Czynny dokument z nim blokuje dodanie, a wycofany wraca z nowymi danymi.
    plik_id = baza_dokumenty.plik_id_po_sha256(k.conn, hashlib.sha256(p.plik.tresc).hexdigest())
    istniejacy = None if plik_id is None else baza_dokumenty.dokument_po_pliku(k.conn, plik_id)
    if istniejacy is not None and istniejacy[1] is None:
        raise Odmowa(
            kod="rdzen.dokument_juz_jest",
            komunikat=f"Ten plik jest już w programie od {_dzien(istniejacy[2])}.",
            co_dalej="Znajdź go na liście dokumentów.",
            pole="plik",
        )
    if p.cel is not None and p.wiersz_id is not None:
        if usluga_dokument_szukaj.wpis_dokumentu(k, p.cel, p.wiersz_id) is None:
            raise _wpisu_nie_ma()
    zapisany = zapisz_plik(k.conn, p.plik, k.katalog_plikow, id_polecenia=id_polecenia, teraz=teraz)
    dane: dict[str, SqlWartosc] = {
        "rodzaj": p.rodzaj.value,
        "numer_dokumentu": numer,
        "kontrahent_nip": nip,
        "data_dokumentu": None if p.data_dokumentu is None else p.data_dokumentu.isoformat(),
        "kwota_brutto_gr": grosze,
        "tabela": None if p.cel is None else p.cel.value,
        "wiersz_id": p.wiersz_id,
    }
    if istniejacy is None:
        dokument_id = baza_dokumenty.wstaw(
            k.conn,
            teraz,
            {**dane, "plik_id": zapisany.id, "zrodlo": ZrodloDokumentu.RECZNIE.value, "wersja": 1},
        )
        uwagi: tuple[str, ...] = ()
    else:
        # Źródło wycofanego wiersza zostaje, bo to ono mówi, skąd dokument przyszedł.
        dokument_id = istniejacy[0]
        baza_dokumenty.odtworz(k.conn, dokument_id, dane)
        uwagi = ("Dokument był wycofany i wraca z nowymi danymi.",)
    dziennik.zapisz(k, "rdzen.dokument_dodaj", "dokument", dokument_id, None, dokument(k, dokument_id))
    return WynikDokumentu(id=dokument_id, uwagi=uwagi)


def _wpis_dokumentu(k: Kontekst, dok: Dokument) -> TrafienieWpisu | None:
    if dok.cel is None or dok.wiersz_id is None:
        return None
    return usluga_dokument_szukaj.wpis_dokumentu(k, dok.cel, dok.wiersz_id)


def _dokument(w: baza_dokumenty.WierszDokumentu) -> Dokument:
    id_, rodzaj, plik_id, klucz, nazwa, numer, nr_ksef, nip, data, kwota_gr, zrodlo, tabela, wiersz_id, utworzono = w
    return Dokument(
        id=id_,
        rodzaj=RodzajDokumentu(rodzaj),
        plik_id=plik_id,
        klucz_pliku=klucz,
        nazwa_pliku=nazwa,
        numer_dokumentu=numer,
        nr_ksef=nr_ksef,
        kontrahent_nip=nip,
        data_dokumentu=None if data is None else date.fromisoformat(data),
        kwota_brutto=None if kwota_gr is None else z_groszy(kwota_gr),
        zrodlo=ZrodloDokumentu(zrodlo),
        cel=_cel(tabela),
        wiersz_id=wiersz_id,
        dodano=datetime.fromisoformat(utworzono),
    )


def _cel(tabela: str | None) -> CelDokumentu | None:
    # Dokument przeniesiony ze starego programu może wskazywać inną tabelę. Wtedy nie ma celu z tego modułu.
    return next((c for c in CelDokumentu if c.value == tabela), None)


def _id_polecenia(k: Kontekst) -> str:
    if k.id_polecenia is None:
        raise ValueError("Zapis dokumentu bez id_polecenia to błąd programu: plik potrzebuje numeru polecenia.")
    return k.id_polecenia


def _nip(tekst: str | None) -> str | None:
    if tekst is None:
        return None
    nip = "".join(znak for znak in tekst if not znak.isspace() and znak != "-")
    if nip[:2].upper() == "PL":
        nip = nip[2:]
    if not nip:
        return None
    if not sprawdz_nip(nip):
        raise Odmowa(
            kod="rdzen.nip_bledny",
            komunikat="Ten NIP jest nieprawidłowy.",
            co_dalej="Sprawdź 10 cyfr numeru.",
            pole="kontrahent_nip",
        )
    return nip


def _grosze(kwota: Decimal | None) -> int | None:
    if kwota is None:
        return None
    grosze = kwota.scaleb(2)
    if not grosze.is_finite() or grosze != grosze.to_integral_value():
        raise Odmowa(
            kod="rdzen.kwota_grosze",
            komunikat="Kwota ma ułamek grosza.",
            co_dalej="Podaj najwyżej dwa miejsca po przecinku.",
            pole="kwota_brutto",
        )
    return int(grosze)


def _sprawdz_dnia(k: Kontekst, dzien: date) -> None:
    if dzien > k.zegar.dzis():
        raise Odmowa(
            kod="rdzen.dokument_data",
            komunikat="Ta data jest z przyszłości.",
            co_dalej="Wpisz datę z dokumentu.",
            pole="data_dokumentu",
        )


def _sprawdz_powodu(powod: str) -> None:
    if not powod.strip():
        raise Odmowa(
            kod="rdzen.powod_pusty",
            komunikat="Wpisz powód.",
            co_dalej="Uzupełnij pole.",
            pole="powod",
        )


def _dzien(utworzono: str) -> str:
    return f"{datetime.fromisoformat(utworzono).astimezone(WARSZAWA):%d.%m.%Y}"


def _zla_para(cel: CelDokumentu) -> Odmowa:
    return Odmowa(
        kod="rdzen.dokument_zla_para",
        komunikat="Tego dokumentu nie można przypiąć do takiego wpisu.",
        co_dalej="Wybierz inny wpis albo popraw rodzaj dokumentu.",
        pole="cel",
    )


def _wpisu_nie_ma() -> Odmowa:
    return Odmowa(
        kod="rdzen.dokument_wpisu_nie_ma",
        komunikat="Nie ma takiego wpisu.",
        co_dalej="Wyszukaj wpis jeszcze raz.",
        pole="wiersz_id",
    )


def _zrodlowy() -> Odmowa:
    return Odmowa(
        kod="rdzen.dokument_zrodlowy",
        komunikat="Ten dokument jest treścią faktury.",
        co_dalej="Fakturę popraw korektą.",
        pole="dokument_id",
    )


def _zaksiegowany(wpis: TrafienieWpisu) -> Odmowa:
    return Odmowa(
        kod="rdzen.dokument_zaksiegowany",
        komunikat=f"Wpis {wpis.numer} jest w księdze na podstawie tego dokumentu.",
        co_dalej=f"Najpierw wystornuj wpis {wpis.numer}.",
        pole="dokument_id",
    )
