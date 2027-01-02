"""Usługa umów i polis: zapis z terminem i skanem, zmiana, zamknięcie, wycofanie i przypomnienie o końcu.

Każdy zapis otwiera transakcję, sprawdza dane, zapisuje przez `baza_umowy` i dopisuje wpis do dziennika
w tej samej transakcji. Skan idzie przez usługę dokumentów, więc plik i jego wpis wycofują się razem z umową.
Dzień końca umowy należy jeszcze do umowy, a przypomnienie liczy się od dzisiaj z zegara programu.
"""

from __future__ import annotations

from datetime import date, timedelta

from eliczydlo.moduly.rdzen import baza_umowy, usluga_dokumenty
from eliczydlo.moduly.rdzen.baza_umowy import WierszUmowy
from eliczydlo.moduly.rdzen.dane_dokumenty import (
    CelDokumentu,
    DodajDokument,
    OdepnijDokument,
    RodzajDokumentu,
)
from eliczydlo.moduly.rdzen.dane_umowy import (
    DodajUmowe,
    ListaUmow,
    OtworzUmowe,
    PokazUmowy,
    PrzywrocUmowe,
    RodzajUmowy,
    Umowa,
    UstawOstrzezenieUmow,
    WycofajUmowe,
    ZamknijUmowe,
    ZmienUmowe,
)
from eliczydlo.moduly.rdzen.usluga_zapisy import ustawienie_na, zmien_ustawienie
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zobowiazanie import Sprawa

# Dni przed końcem, po których program przypomina o umowie. Brak ustawienia wyłącza przypomnienie.
KLUCZ_OSTRZEZENIA = "rdzen.umowy_dni_ostrzezenia"
BRAK_PRZYPOMNIENIA = "Nie ustawiono przypomnienia o końcu umów."
KLUCZ_SPRAWY = "rdzen.umowa_wygasa"
OPERACJA_SPRAWY = "rdzen.umowa_zmien"

# `rdzen.powod_pusty` jest już w rejestrze usługi dokumentów, więc tu się go nie powtarza.
KODY_ODMOW: tuple[str, ...] = (
    "rdzen.umowa_termin",
    "rdzen.umowa_nazwa",
    "rdzen.umowy_nie_ma",
    "rdzen.umowa_zamknieta",
    "rdzen.umowa_otwarta",
    "rdzen.umowa_nie_wycofana",
    "rdzen.umowy_dni",
)


def dodaj_umowe(k: Kontekst, p: DodajUmowe) -> int:
    _sprawdz_dane(p.nazwa, p.data_wygasniecia, p.bezterminowa)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.umowa_dodaj")
        umowa_id = baza_umowy.wstaw(
            k.conn,
            k.zegar.teraz(),
            rodzaj=p.rodzaj.value,
            nazwa=p.nazwa,
            kontrahent=p.kontrahent,
            numer=p.numer,
            data_wygasniecia=p.data_wygasniecia,
            bezterminowa=p.bezterminowa,
            uwagi=p.uwagi,
        )
        if p.skan is not None:
            # Wpis skanu wskazuje umowę, więc umowa musi już istnieć w tej samej transakcji.
            dokument_id = usluga_dokumenty.dodaj_dokument_w_transakcji(
                k,
                DodajDokument(
                    plik=p.skan,
                    rodzaj=RodzajDokumentu.INNY,
                    numer=None,
                    kontrahent_nip=None,
                    data_dokumentu=None,
                    kwota_brutto=None,
                    cel=CelDokumentu.UMOWA,
                    wiersz_id=umowa_id,
                ),
            )
            baza_umowy.ustaw_dokument(k.conn, umowa_id, dokument_id)
        dziennik.zapisz(k, "rdzen.umowa_dodaj", baza_umowy.TABELA, umowa_id, None, _pokaz(k, umowa_id))
    return umowa_id


def zmien_umowe(k: Kontekst, p: ZmienUmowe) -> None:
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.umowa_zmien")
        przed = _czynna(k, p.id)
        if przed.zamknieta_dnia is not None:
            raise _zamknieta()
        _sprawdz_dane(p.nazwa, p.data_wygasniecia, p.bezterminowa)
        baza_umowy.ustaw_dane(
            k.conn,
            p.id,
            nazwa=p.nazwa,
            kontrahent=p.kontrahent,
            numer=p.numer,
            data_wygasniecia=p.data_wygasniecia,
            bezterminowa=p.bezterminowa,
            uwagi=p.uwagi,
        )
        dziennik.zapisz(k, "rdzen.umowa_zmien", baza_umowy.TABELA, p.id, _umowa(k, przed), _pokaz(k, p.id))


def zamknij_umowe(k: Kontekst, p: ZamknijUmowe) -> None:
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.umowa_zamknij")
        przed = _czynna(k, p.id)
        if przed.zamknieta_dnia is not None:
            raise _zamknieta()
        baza_umowy.ustaw_zamkniecie(k.conn, p.id, p.dzien)
        dziennik.zapisz(k, "rdzen.umowa_zamknij", baza_umowy.TABELA, p.id, _umowa(k, przed), _pokaz(k, p.id))


def otworz_umowe(k: Kontekst, p: OtworzUmowe) -> None:
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.umowa_otworz")
        przed = _czynna(k, p.id)
        if przed.zamknieta_dnia is None:
            raise _otwarta()
        baza_umowy.ustaw_zamkniecie(k.conn, p.id, None)
        dziennik.zapisz(k, "rdzen.umowa_otworz", baza_umowy.TABELA, p.id, _umowa(k, przed), _pokaz(k, p.id))


def wycofaj_umowe(k: Kontekst, p: WycofajUmowe) -> None:
    _sprawdz_powodu(p.powod)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.umowa_wycofaj")
        przed = _czynna(k, p.id)
        # Skan odpina usługa dokumentów, która sama pilnuje, czy go można odpiąć, i zapisuje to w dzienniku.
        for dokument_id in baza_umowy.skany_przypiete(k.conn, p.id):
            usluga_dokumenty.odepnij_w_transakcji(k, OdepnijDokument(dokument_id=dokument_id, powod=p.powod))
        baza_umowy.wycofaj(k.conn, p.id, chwila_utc(k.zegar.teraz()))
        dziennik.zapisz(
            k,
            "rdzen.umowa_wycofaj",
            baza_umowy.TABELA,
            p.id,
            _umowa(k, przed),
            _pokaz(k, p.id),
            powod=p.powod,
        )


def przywroc_umowe(k: Kontekst, p: PrzywrocUmowe) -> None:
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.umowa_przywroc")
        przed = baza_umowy.wiersz(k.conn, p.id)
        if przed is None:
            raise _nie_ma()
        if not przed.wycofana:
            raise _nie_wycofana()
        baza_umowy.przywroc(k.conn, p.id)
        dziennik.zapisz(k, "rdzen.umowa_przywroc", baza_umowy.TABELA, p.id, _umowa(k, przed), _pokaz(k, p.id))


def lista_umow(k: Kontekst, p: PokazUmowy) -> ListaUmow:
    wiersze = tuple(_umowa(k, w) for w in baza_umowy.lista(k.conn, p.z_zamknietymi))
    uwagi: tuple[str, ...] = ()
    if ustawienie_na(k, KLUCZ_OSTRZEZENIA, k.zegar.dzis()) is None:
        uwagi = (BRAK_PRZYPOMNIENIA,)
    return ListaUmow(wiersze=wiersze, uwagi=uwagi)


def ustaw_ostrzezenie_umow(k: Kontekst, p: UstawOstrzezenieUmow) -> None:
    if p.dni < 1:
        raise Odmowa(
            kod="rdzen.umowy_dni",
            komunikat="Podaj co najmniej jeden dzień.",
            co_dalej="Popraw liczbę dni.",
            pole="dni",
        )
    zmien_ustawienie(k, KLUCZ_OSTRZEZENIA, str(p.dni), k.zegar.dzis())


def sprawy_umow(k: Kontekst) -> tuple[Sprawa, ...]:
    """Umowy niewycofane i niezamknięte, które wygasły albo wygasną najpóźniej za tyle dni, ile ustawiono."""
    dzis = k.zegar.dzis()
    dni = ustawienie_na(k, KLUCZ_OSTRZEZENIA, dzis)
    if dni is None:
        return ()
    granica = dzis + timedelta(days=int(dni))
    sprawy: list[Sprawa] = []
    for w in baza_umowy.lista(k.conn, z_zamknietymi=False):
        if w.data_wygasniecia is None or w.data_wygasniecia > granica:
            continue
        wygasla = w.data_wygasniecia < dzis
        koniec = _data(w.data_wygasniecia)
        sprawy.append(
            Sprawa(
                klucz=KLUCZ_SPRAWY,
                nazwa=w.nazwa,
                opis=f"Wygasła {koniec}." if wygasla else f"Wygasa {koniec}.",
                operacja=OPERACJA_SPRAWY,
                encja_id=str(w.id),
                pilne=wygasla,
            )
        )
    return tuple(sprawy)


def _sprawdz_dane(nazwa: str, data_wygasniecia: date | None, bezterminowa: bool) -> None:
    if not nazwa.strip():
        raise Odmowa(
            kod="rdzen.umowa_nazwa",
            komunikat="Umowa musi mieć nazwę.",
            co_dalej="Wpisz nazwę.",
            pole="nazwa",
        )
    # Umowa ma albo datę końca, albo jest bezterminowa. Brak obu i komplet obu to ta sama odmowa.
    if (data_wygasniecia is None) != bezterminowa:
        raise Odmowa(
            kod="rdzen.umowa_termin",
            komunikat="Podaj datę końca albo zaznacz umowę bezterminową.",
            co_dalej="Zostaw tylko jedną z tych odpowiedzi.",
            pole="data_wygasniecia",
        )


def _sprawdz_powodu(powod: str) -> None:
    if not powod.strip():
        raise Odmowa(
            kod="rdzen.powod_pusty",
            komunikat="Wpisz powód.",
            co_dalej="Uzupełnij pole.",
            pole="powod",
        )


def _czynna(k: Kontekst, umowa_id: int) -> WierszUmowy:
    wiersz = baza_umowy.czynna(k.conn, umowa_id)
    if wiersz is None:
        raise _nie_ma()
    return wiersz


def _pokaz(k: Kontekst, umowa_id: int) -> Umowa:
    wiersz = baza_umowy.wiersz(k.conn, umowa_id)
    if wiersz is None:
        raise ValueError(f"Umowa {umowa_id} zniknęła w trakcie zapisu, a to błąd programu.")
    return _umowa(k, wiersz)


def _umowa(k: Kontekst, w: WierszUmowy) -> Umowa:
    return Umowa(
        id=w.id,
        rodzaj=RodzajUmowy(w.rodzaj),
        nazwa=w.nazwa,
        kontrahent=w.kontrahent,
        numer=w.numer,
        data_wygasniecia=w.data_wygasniecia,
        bezterminowa=w.bezterminowa,
        zamknieta_dnia=w.zamknieta_dnia,
        dokument_id=w.dokument_id,
        uwagi=w.uwagi,
        obowiazuje=_obowiazuje(w, k.zegar.dzis()),
    )


def _obowiazuje(w: WierszUmowy, dzis: date) -> bool:
    # Dzień końca jeszcze należy do umowy, więc po nim dopiero przestaje obowiązywać.
    po_terminie = w.data_wygasniecia is not None and dzis > w.data_wygasniecia
    po_zamknieciu = w.zamknieta_dnia is not None and dzis > w.zamknieta_dnia
    return not (po_terminie or po_zamknieciu)


def _nie_ma() -> Odmowa:
    return Odmowa(
        kod="rdzen.umowy_nie_ma",
        komunikat="Nie ma czynnej umowy o tym numerze.",
        co_dalej="Wybierz ją z listy.",
        pole="id",
    )


def _zamknieta() -> Odmowa:
    return Odmowa(
        kod="rdzen.umowa_zamknieta",
        komunikat="Ta umowa jest już zamknięta.",
        co_dalej="Otwórz ją, jeśli chcesz ją zmienić.",
        pole="id",
    )


def _otwarta() -> Odmowa:
    return Odmowa(
        kod="rdzen.umowa_otwarta",
        komunikat="Ta umowa nie jest zamknięta.",
        co_dalej="Nic nie trzeba robić.",
        pole="id",
    )


def _nie_wycofana() -> Odmowa:
    return Odmowa(
        kod="rdzen.umowa_nie_wycofana",
        komunikat="Ta umowa nie jest wycofana.",
        co_dalej="Nic nie trzeba robić.",
        pole="id",
    )


def _data(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w zdaniach dla użytkownika: 9.05.2026.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"
