"""Odczyt faktur, pozycji, wysyłek i komunikatów KSeF z bazy.

Wiersze mają jedno pole na kolumnę, a kwoty w groszach wracają jako `Decimal`. Zapisy komunikatów
idą przez `zapis.py`, a odmowy i dziennik dokłada usługa `usluga_komunikaty.py`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum, auto
from pathlib import Path

from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy


class RodzajKomunikatu(Enum):
    NIEDOSTEPNOSC = auto()
    AWARIA = auto()
    AWARIA_CALKOWITA = auto()


@dataclass(frozen=True, slots=True)
class WierszKomunikatu:
    """Komunikat ministra przepisany przez użytkownika, w kształcie listy komunikatów."""

    id: int
    rodzaj: RodzajKomunikatu
    zamieszczono: date
    zakonczono: date | None
    zrodlo: str


# Czynny wiersz to ten, którego nie cofnął żaden inny wiersz. Cofnięcie zostaje w tabeli jako osobny wiersz.
_CZYNNY = "k.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM ksef_komunikat c WHERE c.cofa_id = k.id)"


def _kwota(grosze: int | None) -> Decimal | None:
    return None if grosze is None else z_groszy(grosze)


def _wiersze(conn: sqlite3.Connection, sql: str, parametry: tuple[int | str, ...]) -> list[sqlite3.Row]:
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    return kursor.execute(sql, parametry).fetchall()


def _komunikat(w: sqlite3.Row) -> WierszKomunikatu:
    zakonczono = w["zakonczono"]
    return WierszKomunikatu(
        id=w["id"],
        rodzaj=RodzajKomunikatu[w["rodzaj"]],
        zamieszczono=date.fromisoformat(w["zamieszczono"]),
        zakonczono=None if zakonczono is None else date.fromisoformat(zakonczono),
        zrodlo=w["zrodlo"],
    )


def komunikat(conn: sqlite3.Connection, komunikat_id: int) -> WierszKomunikatu | None:
    """Komunikat o tym numerze, także cofnięty. Brak wiersza daje None."""
    wiersze = _wiersze(conn, "SELECT * FROM ksef_komunikat WHERE id = ?", (komunikat_id,))
    return None if not wiersze else _komunikat(wiersze[0])


def jest_czynny(conn: sqlite3.Connection, komunikat_id: int) -> bool:
    """Prawda, gdy komunikat o tym numerze nie został cofnięty. Brak wiersza daje fałsz."""
    wiersze = _wiersze(conn, f"SELECT k.id FROM ksef_komunikat AS k WHERE k.id = ? AND {_CZYNNY}", (komunikat_id,))
    return bool(wiersze)


def czynne_komunikaty(conn: sqlite3.Connection) -> tuple[WierszKomunikatu, ...]:
    wiersze = _wiersze(
        conn,
        f"SELECT k.* FROM ksef_komunikat AS k WHERE {_CZYNNY} ORDER BY k.zamieszczono, k.id",
        (),
    )
    return tuple(_komunikat(w) for w in wiersze)


def czynny_na_dzien(conn: sqlite3.Connection, rodzaj: RodzajKomunikatu, dzien: date) -> WierszKomunikatu | None:
    """Czynny komunikat tego rodzaju, który obejmuje dzień. Zakończenie jest dniem włącznie.

    Gdy obejmuje dzień więcej komunikatów, wygrywa ten zamieszczony najpóźniej.
    """
    wiersze = _wiersze(
        conn,
        "SELECT k.* FROM ksef_komunikat AS k WHERE k.rodzaj = ? AND k.zamieszczono <= ? "
        f"AND (k.zakonczono IS NULL OR k.zakonczono >= ?) AND {_CZYNNY} "
        "ORDER BY k.zamieszczono DESC, k.id DESC LIMIT 1",
        (rodzaj.name, dzien.isoformat(), dzien.isoformat()),
    )
    return None if not wiersze else _komunikat(wiersze[0])


def dodaj_komunikat(
    conn: sqlite3.Connection,
    rodzaj: RodzajKomunikatu,
    zamieszczono: date,
    zakonczono: date | None,
    zrodlo: str,
    teraz: datetime,
) -> int:
    return zapis.dodaj_zapis(
        conn,
        "ksef_komunikat",
        {
            "rodzaj": rodzaj.name,
            "zamieszczono": zamieszczono.isoformat(),
            "zakonczono": None if zakonczono is None else zakonczono.isoformat(),
            "zrodlo": zrodlo,
        },
        teraz=teraz,
    )


def zakoncz_komunikat(conn: sqlite3.Connection, komunikat_id: int, zakonczono: date) -> None:
    # Koniec wolno wpisać raz, z pustego pola. Poprawkę robi się przez cofnięcie i nowy wpis.
    zapis.dopnij(conn, "ksef_komunikat", komunikat_id, {"zakonczono": zakonczono.isoformat()})


def cofnij_komunikat(conn: sqlite3.Connection, komunikat_id: int, powod: str, teraz: datetime) -> int:
    return zapis.cofnij(conn, "ksef_komunikat", komunikat_id, powod=powod, teraz=teraz)


# Wiersze faktur, pozycji i wysyłek. Kolumny są z bazy, a zmiana kolumny zmienia i tę klasę.



@dataclass(frozen=True, slots=True)
class WierszFaktury:
    """Faktura sprzedaży z bazy: jedno pole na kolumnę, kwoty `*_gr` w `Decimal`, reszta tak jak w bazie."""

    id: int | None
    seria: str
    rok: int | None
    nr_w_roku: int | None
    numer: str | None
    rodzaj: str
    typ_korekty: int | None
    koryguje_id: int | None
    powod_korekty: str | None
    dzien_przyczyny: str | None
    wyjatek_potwierdzenia: str | None
    korekta_omylka: int | None
    zastepuje_id: int | None
    sposob: str | None
    komunikat_id: int | None
    wylaczenie: str | None
    dokument_kasowy: str | None
    srodowisko: str | None
    data_wystawienia: str | None
    data_sprzedazy: str | None
    okres_od: str | None
    okres_do: str | None
    zaplata_przed_sprzedaza: str | None
    miejsce_wystawienia: str | None
    termin_platnosci: str | None
    sprzedawca_nip: str
    sprzedawca_nazwa: str | None
    sprzedawca_adres: str | None
    nabywca_rodzaj_id: str
    nabywca_numer: str | None
    nabywca_kraj: str
    nabywca_nazwa: str | None
    nabywca_adres: str | None
    nabywca_numer_ex: str | None
    nabywca_ust4: int | None
    jst: int | None
    gv: int | None
    waluta: str
    netto_gr: Decimal | None
    vat_gr: Decimal | None
    brutto_gr: Decimal | None
    netto_wal: str | None
    vat_wal: str | None
    brutto_wal: str | None
    kwota_przed_korekta_gr: Decimal | None
    przychod_gr: Decimal | None
    przychod_pln_gr: Decimal | None
    kurs: str | None
    tabela_nbp: str | None
    kurs_dzien: str | None
    kurs_dochodowy: str | None
    tabela_dochodowa: str | None
    kurs_dochodowy_dzien: str | None
    rachunek_iban: str | None
    rachunek_bank: str | None
    tryb_vat: str
    podstawa_zwolnienia: str | None
    metoda_kasowa: int | None
    mpp: int | None
    odwrotne_obciazenie: int | None
    usluga_budowlana: int
    usluga_art19a_ust3_4: int | None
    usluga_art19a_5pkt4: int | None
    usluga_okresowa: int
    usluga_dla_pracodawcy: int | None
    te_same_czynnosci: int | None
    ujeta_na_kasie: int | None
    faktura_do_paragonu: int
    posrednik: int
    vat_ue_ostatni: str | None
    zwolnienie_sme_kraj: str | None
    gtu: str | None
    tp: int | None
    potwierdzenie_wywozu: int
    potwierdzono_9a: int
    weryfikacja_json: str | None
    sumy_z_pozycji: int
    otrzymano_poza_ksef: str | None
    nr_ksef: str | None
    nr_ksef_nadano: str | None
    plik_id: int | None
    kod_ii_url: str | None
    zatwierdzono: str | None
    utworzono: str


@dataclass(frozen=True, slots=True)
class WierszPozycji:
    """Pozycja faktury sprzedaży z bazy: jedno pole na kolumnę, kwoty `*_gr` w `Decimal`."""

    id: int | None
    faktura_id: int
    czesc: str
    lp: int
    nazwa: str | None
    jm: str | None
    ilosc: str | None
    cena_wal: str | None
    stawka: str
    netto_gr: Decimal | None
    vat_gr: Decimal | None
    brutto_gr: Decimal | None
    netto_wal: str | None
    vat_wal: str | None
    brutto_wal: str | None
    zalacznik_15: int
    oss_rodzaj: str | None
    oss_stawka: str | None
    oss_zrodlo: str | None
    utworzono: str


@dataclass(frozen=True, slots=True)
class WierszWysylki:
    """Wysyłka z bazy: jedno pole na kolumnę, kwota `w_tym_do_zaplaty_gr` w `Decimal`."""

    id: int | None
    id_polecenia: str
    kanal: str
    srodowisko: str
    rodzaj: str | None
    odbiorcy: str | None
    tryb_autoryzacji: str | None
    deklaracja_id: int | None
    plik_id: int | None
    w_tym_do_zaplaty_gr: Decimal | None
    rozpoczeto: str
    wyslano: str | None
    numer_referencyjny: str | None
    zakonczono: str | None
    wynik: str | None
    komunikat: str | None
    upo_numer: str | None
    upo_plik_id: int | None
    utworzono: str
    faktura_sprzedazy_id: int | None


def _faktura(w: sqlite3.Row) -> WierszFaktury:
    return WierszFaktury(
        id=w["id"],
        seria=w["seria"],
        rok=w["rok"],
        nr_w_roku=w["nr_w_roku"],
        numer=w["numer"],
        rodzaj=w["rodzaj"],
        typ_korekty=w["typ_korekty"],
        koryguje_id=w["koryguje_id"],
        powod_korekty=w["powod_korekty"],
        dzien_przyczyny=w["dzien_przyczyny"],
        wyjatek_potwierdzenia=w["wyjatek_potwierdzenia"],
        korekta_omylka=w["korekta_omylka"],
        zastepuje_id=w["zastepuje_id"],
        sposob=w["sposob"],
        komunikat_id=w["komunikat_id"],
        wylaczenie=w["wylaczenie"],
        dokument_kasowy=w["dokument_kasowy"],
        srodowisko=w["srodowisko"],
        data_wystawienia=w["data_wystawienia"],
        data_sprzedazy=w["data_sprzedazy"],
        okres_od=w["okres_od"],
        okres_do=w["okres_do"],
        zaplata_przed_sprzedaza=w["zaplata_przed_sprzedaza"],
        miejsce_wystawienia=w["miejsce_wystawienia"],
        termin_platnosci=w["termin_platnosci"],
        sprzedawca_nip=w["sprzedawca_nip"],
        sprzedawca_nazwa=w["sprzedawca_nazwa"],
        sprzedawca_adres=w["sprzedawca_adres"],
        nabywca_rodzaj_id=w["nabywca_rodzaj_id"],
        nabywca_numer=w["nabywca_numer"],
        nabywca_kraj=w["nabywca_kraj"],
        nabywca_nazwa=w["nabywca_nazwa"],
        nabywca_adres=w["nabywca_adres"],
        nabywca_numer_ex=w["nabywca_numer_ex"],
        nabywca_ust4=w["nabywca_ust4"],
        jst=w["jst"],
        gv=w["gv"],
        waluta=w["waluta"],
        netto_gr=_kwota(w["netto_gr"]),
        vat_gr=_kwota(w["vat_gr"]),
        brutto_gr=_kwota(w["brutto_gr"]),
        netto_wal=w["netto_wal"],
        vat_wal=w["vat_wal"],
        brutto_wal=w["brutto_wal"],
        kwota_przed_korekta_gr=_kwota(w["kwota_przed_korekta_gr"]),
        przychod_gr=_kwota(w["przychod_gr"]),
        przychod_pln_gr=_kwota(w["przychod_pln_gr"]),
        kurs=w["kurs"],
        tabela_nbp=w["tabela_nbp"],
        kurs_dzien=w["kurs_dzien"],
        kurs_dochodowy=w["kurs_dochodowy"],
        tabela_dochodowa=w["tabela_dochodowa"],
        kurs_dochodowy_dzien=w["kurs_dochodowy_dzien"],
        rachunek_iban=w["rachunek_iban"],
        rachunek_bank=w["rachunek_bank"],
        tryb_vat=w["tryb_vat"],
        podstawa_zwolnienia=w["podstawa_zwolnienia"],
        metoda_kasowa=w["metoda_kasowa"],
        mpp=w["mpp"],
        odwrotne_obciazenie=w["odwrotne_obciazenie"],
        usluga_budowlana=w["usluga_budowlana"],
        usluga_art19a_ust3_4=w["usluga_art19a_ust3_4"],
        usluga_art19a_5pkt4=w["usluga_art19a_5pkt4"],
        usluga_okresowa=w["usluga_okresowa"],
        usluga_dla_pracodawcy=w["usluga_dla_pracodawcy"],
        te_same_czynnosci=w["te_same_czynnosci"],
        ujeta_na_kasie=w["ujeta_na_kasie"],
        faktura_do_paragonu=w["faktura_do_paragonu"],
        posrednik=w["posrednik"],
        vat_ue_ostatni=w["vat_ue_ostatni"],
        zwolnienie_sme_kraj=w["zwolnienie_sme_kraj"],
        gtu=w["gtu"],
        tp=w["tp"],
        potwierdzenie_wywozu=w["potwierdzenie_wywozu"],
        potwierdzono_9a=w["potwierdzono_9a"],
        weryfikacja_json=w["weryfikacja_json"],
        sumy_z_pozycji=w["sumy_z_pozycji"],
        otrzymano_poza_ksef=w["otrzymano_poza_ksef"],
        nr_ksef=w["nr_ksef"],
        nr_ksef_nadano=w["nr_ksef_nadano"],
        plik_id=w["plik_id"],
        kod_ii_url=w["kod_ii_url"],
        zatwierdzono=w["zatwierdzono"],
        utworzono=w["utworzono"],
    )


def _pozycja(w: sqlite3.Row) -> WierszPozycji:
    return WierszPozycji(
        id=w["id"],
        faktura_id=w["faktura_id"],
        czesc=w["czesc"],
        lp=w["lp"],
        nazwa=w["nazwa"],
        jm=w["jm"],
        ilosc=w["ilosc"],
        cena_wal=w["cena_wal"],
        stawka=w["stawka"],
        netto_gr=_kwota(w["netto_gr"]),
        vat_gr=_kwota(w["vat_gr"]),
        brutto_gr=_kwota(w["brutto_gr"]),
        netto_wal=w["netto_wal"],
        vat_wal=w["vat_wal"],
        brutto_wal=w["brutto_wal"],
        zalacznik_15=w["zalacznik_15"],
        oss_rodzaj=w["oss_rodzaj"],
        oss_stawka=w["oss_stawka"],
        oss_zrodlo=w["oss_zrodlo"],
        utworzono=w["utworzono"],
    )


def _wysylka(w: sqlite3.Row) -> WierszWysylki:
    return WierszWysylki(
        id=w["id"],
        id_polecenia=w["id_polecenia"],
        kanal=w["kanal"],
        srodowisko=w["srodowisko"],
        rodzaj=w["rodzaj"],
        odbiorcy=w["odbiorcy"],
        tryb_autoryzacji=w["tryb_autoryzacji"],
        deklaracja_id=w["deklaracja_id"],
        plik_id=w["plik_id"],
        w_tym_do_zaplaty_gr=_kwota(w["w_tym_do_zaplaty_gr"]),
        rozpoczeto=w["rozpoczeto"],
        wyslano=w["wyslano"],
        numer_referencyjny=w["numer_referencyjny"],
        zakonczono=w["zakonczono"],
        wynik=w["wynik"],
        komunikat=w["komunikat"],
        upo_numer=w["upo_numer"],
        upo_plik_id=w["upo_plik_id"],
        utworzono=w["utworzono"],
        faktura_sprzedazy_id=w["faktura_sprzedazy_id"],
    )


def faktura(conn: sqlite3.Connection, id: int) -> WierszFaktury | None:
    """Faktura sprzedaży o tym numerze wewnętrznym albo None."""
    wiersze = _wiersze(conn, "SELECT * FROM faktura_sprzedazy WHERE id = ?", (id,))
    return None if not wiersze else _faktura(wiersze[0])


def pozycje(conn: sqlite3.Connection, id: int, czesc: str) -> tuple[WierszPozycji, ...]:
    """Pozycje faktury o tym numerze w jednej części, np. `pozycja` albo `suma`, w kolejności `lp`."""
    wiersze = _wiersze(
        conn,
        "SELECT * FROM faktura_sprzedazy_pozycja WHERE faktura_id = ? AND czesc = ? ORDER BY lp",
        (id, czesc),
    )
    return tuple(_pozycja(w) for w in wiersze)


def ostatnia_wysylka(conn: sqlite3.Connection, faktura_id: int) -> WierszWysylki | None:
    """Ostatnia wysyłka faktury, czyli wiersz o najwyższym numerze."""
    wiersze = _wiersze(
        conn,
        "SELECT * FROM wysylka WHERE faktura_sprzedazy_id = ? ORDER BY id DESC LIMIT 1",
        (faktura_id,),
    )
    return None if not wiersze else _wysylka(wiersze[0])


def sciezka_pliku(k: Kontekst, plik_id: int) -> Path:
    # Plik czyta się tylko przez usługę plików rdzenia, bo ona mapuje zapisaną ścieżkę na miejsce na tym komputerze.
    return rdzen_usluga.sciezka_pliku(k, plik_id)
