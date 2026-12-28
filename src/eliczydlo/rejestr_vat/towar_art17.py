"""Dostawa towarów, dla której podatnikiem jest nabywca (art. 17 ust. 1 pkt 5 ustawy
o VAT): zakup towaru od podatnika bez siedziby i stałego miejsca prowadzenia działalności
w Polsce, gdy nabywca jest czynnym podatnikiem VAT (migracja 0248).

Faktura takiego zakupu jest fakturą spoza KSeF (`zrodlo = 'poza_ksef'`) z flagą
`art17_dostawa` i stawką `art17_stawka`. Wiersze po obu stronach ewidencji JPK_V7M:

- sprzedażowa (`rejestr_vat_dostawa_art17`): K_31 podstawa i K_32 podatek należny z tej
  dostawy (art. 17 ust. 1 pkt 5 ustawy; w deklaracji P_31 i P_32);
- zakupowa (`rejestr_vat_zakup`): K_42 podstawa i K_43 podatek naliczony według prawa do
  odliczenia wybranego przy zapisie, tak jak przy imporcie usług (art. 86 ust. 2 pkt 4 lit. a,
  art. 86a, art. 88, art. 90). Przy `brak` nic nie wchodzi do K_42/K_43.

Kolumny importu usług (`podatek_import_pln`, `prawo_do_odliczenia_importu`,
`proporcja_odliczenia_importu`, `data_obowiazku`, `kurs_vat`, `tabela_vat`, `netto_vat_pln`)
niosą tu VAT z tej dostawy. Koszt w KPiR liczy `kpir.model`, a obie mutacje łączy w jednej
transakcji `uslugi.zakupy_zagraniczne`.

Moduł niczego nie zgaduje. Stawkę 23, 8 albo 5 wpisuje człowiek, bo program nie zna
klasyfikacji towaru. Prawo do odliczenia, kursy NBP i tabele wpisuje człowiek. Oświadczenie
dostawcy (brak siedziby i stałego miejsca w Polsce, brak rejestracji VAT w Polsce, dostawa
nie jest WDT ani sprzedażą na odległość, towar nie jest gazem, energią ani bonem) też składa
człowiek; bez niego to odmowa. Program nie sprawdza tych faktów w urzędzie."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import procent_stawki
from eliczydlo.podatki.momenty import data_obowiazku_vat
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat.import_uslug import (
    Dostawca,
    buduj_nr_ksef_techniczny,
    klasyfikuj_dostawce,
    sprawdz_kasowy_zakup_faktury,
)

_GROSZ = Decimal("0.01")
_KOD = "rejestr_vat.zakup_towaru_art17"

#: Stawki, które człowiek może wpisać dla dostawy towaru: podstawowa i obniżone
#: (art. 41 ust. 1 i 2 ustawy o VAT). Kod stawki to ten sam, co w `faktury.model`.
STAWKI_TOWARU: tuple[str, ...] = ("23", "8", "5")

#: Numer tabeli kursów średnich NBP typu A, np. `173/A/NBP/2026`.
_TABELA_NBP = re.compile(r"\d{1,3}/A/NBP/\d{4}")
_KOD_WALUTY = re.compile(r"[A-Z]{3}")


@dataclass(frozen=True)
class ZakupTowaruArt17:
    """Zwalidowana i przeliczona faktura zakupu towaru z art. 17 ust. 1 pkt 5, gotowa do zapisu."""

    numer_faktury: str
    nazwa_dostawcy: str
    dostawca: Dostawca
    data_wystawienia: date
    data_dostawy: date
    #: `None`, gdy faktura jeszcze nie została zapłacona.
    data_zaplaty: date | None
    #: Dzień obowiązku podatkowego: dostawa, a wcześniej zapłata (art. 19a ust. 1 i 8 ustawy o VAT).
    data_obowiazku: date
    waluta: str
    netto: Decimal
    #: Kurs kosztu PIT (dzień przed wystawieniem); `None` w PLN.
    kurs: Decimal | None
    tabela_nbp: str | None
    #: Kurs VAT (dzień przed obowiązkiem, art. 31a ust. 1); `None` w PLN.
    kurs_vat: Decimal | None
    tabela_vat: str | None
    netto_pln: Decimal
    #: Podstawa VAT w złotych: K_31 po stronie sprzedaży, K_42 po stronie zakupu.
    netto_vat_pln: Decimal
    stawka: str
    #: Podatek należny z dostawy: K_32 po stronie sprzedaży, równy podatkowi naliczonemu.
    podatek_pln: Decimal
    prawo_do_odliczenia: rv.PrawoDoOdliczenia
    proporcja_odliczenia: Decimal | None
    #: VAT wchodzący do K_43; `None` przy `brak` (nic nie wchodzi do K_42/K_43).
    vat_do_odliczenia_pln: Decimal | None
    #: VAT, którego program nie odlicza; idzie do kosztu KPiR (art. 23 ust. 1 pkt 43 lit. a PIT).
    vat_nieodliczony_pln: Decimal
    opis: str | None
    #: Adres dostawcy z faktury (K_5B w JPK_PKPiR); `None`, gdy użytkownik go nie podał.
    adres_dostawcy: str | None

    @property
    def nr_ksef_techniczny(self) -> str:
        return buduj_nr_ksef_techniczny(self.dostawca, self.nazwa_dostawcy, self.numer_faktury)


def _zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _data(nazwa: str, tekst: str | None) -> date:
    try:
        return date.fromisoformat((tekst or "").strip())
    except ValueError:
        raise NieprawidloweDaneError(f"{nazwa}: podaj datę w postaci RRRR-MM-DD.", kod=_KOD) from None


def _data_zaplaty(tekst: str | None) -> date | None:
    """Data zapłaty jest opcjonalna. Bez niej obowiązek powstaje w dniu dostawy (art. 19a ust. 1). Zapłata przed
    dostawą przesuwa obowiązek na dzień zapłaty tylko dla kwoty otrzymanej (art. 19a ust. 8), więc `przygotuj`
    przyjmuje ją tylko jako zapłatę całości, potwierdzoną osobno. Program nie zgaduje daty, której jeszcze nie ma."""
    if not (tekst or "").strip():
        return None
    return _data("Data zapłaty", tekst)


def dzien_obowiazku(data_dostawy: str, data_zaplaty: str | None) -> date:
    """Dzień obowiązku podatkowego dostawy z art. 17 ust. 1 pkt 5: dzień dostawy, a wcześniejsza
    zapłata go wyprzedza (art. 19a ust. 1 i 8 ustawy o VAT). Od niego zależy miesiąc JPK i rok
    proporcji z art. 90. Wystawienie faktury nie przesuwa tego dnia (dotyczy tylko usług budowlanych)."""
    d_dostawy = _data("Data dostawy", data_dostawy)
    # Nabywca dostawy z art. 17 ust. 1 pkt 5 to nasza firma, podatnik z NIP. Dostawa nie jest budowlana,
    # więc rodzaj nabywcy nie zmienia wyniku; wartość jest tu wymagana przez `data_obowiazku_vat`.
    return data_obowiazku_vat(
        d_dostawy,
        d_dostawy,
        usluga_budowlana=False,
        nabywca_rodzaj_id="nip",
        data_zaplaty=_data_zaplaty(data_zaplaty),
    )


def _sprawdz_odliczenie(prawo: rv.PrawoDoOdliczenia | None, proporcja: Decimal | None) -> rv.PrawoDoOdliczenia:
    """Prawo do odliczenia wybiera człowiek przy zapisie (art. 86 ust. 1 i art. 90 ustawy o VAT).
    Brak wyboru to odmowa, nie wartość domyślna. Zwraca wybór zawężony do wartości, a nie `None`."""
    if prawo is None:
        raise NieprawidloweDaneError(
            "Wybierz prawo do odliczenia VAT z dostawy towaru art. 17 ust. 1 pkt 5: pełne, pojazd 50 % "
            "(art. 86a), proporcja z art. 90 albo brak (art. 88 ustawy o VAT).",
            kod="rejestr_vat.import_uslug_odliczenie",
        )
    if prawo == "czesciowe":
        if proporcja is None or not (Decimal("0") < proporcja < Decimal("1")):
            raise NieprawidloweDaneError(
                "Częściowe prawo do odliczenia wymaga proporcji w przedziale (0, 1): 0,5 dla pojazdu z art. 86a, "
                "proporcja z art. 90 dla pozostałych towarów.",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
    elif proporcja is not None:
        raise NieprawidloweDaneError(
            "Proporcja ma sens wyłącznie przy częściowym prawie do odliczenia.",
            kod="rejestr_vat.import_uslug_odliczenie",
        )
    return prawo


def przygotuj(
    *,
    numer_faktury: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_wystawienia: str,
    data_dostawy: str,
    data_zaplaty: str,
    zaplata_calosc: bool | None,
    waluta: str,
    kwota_netto: Decimal,
    kwota_vat_obcego: Decimal,
    stawka: str | None,
    oswiadczenie: bool | None,
    kurs: Decimal | None,
    tabela_nbp: str | None,
    kurs_vat: Decimal | None,
    tabela_vat: str | None,
    opis: str | None,
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None,
    proporcja_odliczenia: Decimal | None,
    adres_dostawcy: str | None = None,
) -> ZakupTowaruArt17:
    """Waliduje dane zakupu towaru z art. 17 ust. 1 pkt 5 i przelicza je na złote.

    Odmowa, gdy: brak numeru albo nazwy dostawcy, dostawca z Polski, brak daty dostawy, kwota
    netto nie jest dodatnia, na fakturze jest polski VAT (dostawca bez siedziby w Polsce go nie
    wykazuje), brak oświadczenia dostawcy, stawka spoza 23/8/5, brak prawa do odliczenia,
    a w walucie obcej brak kursu NBP albo kursu VAT z tabelą. Zapłata przed dniem dostawy wymaga
    `zaplata_calosc=True`: obowiązek przy zapłacie dotyczy otrzymanej kwoty, więc program przyjmuje tylko
    zapłatę całości (art. 19a ust. 8). Potwierdzenie bez zapłaty przed dostawą to odmowa."""
    numer = (numer_faktury or "").strip()
    nazwa = (nazwa_dostawcy or "").strip()
    if not numer:
        raise NieprawidloweDaneError("Podaj numer faktury dostawcy.", kod=_KOD)
    if not nazwa:
        raise NieprawidloweDaneError("Podaj nazwę dostawcy.", kod=_KOD)
    dostawca = klasyfikuj_dostawce(kraj_dostawcy, nr_vat_dostawcy)
    if not dostawca.nr_bez_kodu:
        raise NieprawidloweDaneError(
            "Podaj numer identyfikacyjny dostawcy: sprzedaż w JPK_V7M wymaga numeru kontrahenta.", kod=_KOD
        )

    d_wyst = _data("Data wystawienia", data_wystawienia)
    d_dostawy = _data("Data dostawy", data_dostawy)
    d_zapl = _data_zaplaty(data_zaplaty)
    if d_zapl is not None and d_zapl < d_dostawy:
        if zaplata_calosc is not True:
            raise NieprawidloweDaneError(
                f"Zapłata {d_zapl.isoformat()} jest przed dostawą {d_dostawy.isoformat()}. Przy zapłacie przed "
                "dostawą obowiązek dotyczy otrzymanej kwoty (art. 19a ust. 8 ustawy o VAT), a program nie zna kwoty "
                "zaliczki. Taka zapłata przyjmuje się tylko po potwierdzeniu, że zapłacono całą fakturę "
                "(`--zaplata-calosc`, pole w oknie i na stronie). Przy zapłacie części wpisz zapłatę od dnia "
                "dostawy albo pustą, gdy zapłaty jeszcze nie ma. Odmowa, bez zapisu.",
                kod=_KOD,
            )
    elif zaplata_calosc:
        raise NieprawidloweDaneError(
            "Potwierdzenie zapłaty całości przed dostawą ma sens tylko przy dacie zapłaty przed dniem dostawy. "
            "Zostaw pole puste albo popraw datę zapłaty.",
            kod=_KOD,
        )
    d_obow = dzien_obowiazku(data_dostawy, data_zaplaty)

    waluta_n = (waluta or "").strip().upper()
    if not _KOD_WALUTY.fullmatch(waluta_n):
        raise NieprawidloweDaneError(
            f"Waluta {waluta!r} to nie trzyliterowy kod (np. EUR, USD, PLN).", kod=_KOD
        )
    if kwota_netto <= 0:
        raise NieprawidloweDaneError(
            "Kwota netto musi być większa od zera. Zapisanej dostawy program nie koryguje kwotą: błędną dostawę "
            "wycofuje się poleceniem `rejestr-vat dostawa-art17-anuluj` i wpisuje od nowa.",
            kod=_KOD,
        )
    if kwota_vat_obcego != 0:
        raise NieprawidloweDaneError(
            "Faktura z polskim VAT nie jest dostawą z art. 17 ust. 1 pkt 5: dostawca bez siedziby "
            "w Polsce nie wykazuje VAT, a podatek rozlicza nabywca. Usuń kwotę VAT albo zapisz fakturę "
            "jako zwykły zakup.",
            kod=_KOD,
        )
    if oswiadczenie is None:
        raise NieprawidloweDaneError(
            "Podaj oświadczenie dostawcy (--oswiadczenie-art17 w CLI, pole w oknie i na stronie): dostawca "
            "nie ma siedziby w Polsce, a jeśli ma stałe miejsce prowadzenia działalności, nie uczestniczy "
            "ono w dostawie (art. 17 ust. 1a), nie jest zarejestrowany jako podatnik VAT w Polsce (art. 17 "
            "ust. 1 pkt 5 lit. a tiret trzeci), dostawa nie jest WDT ani sprzedażą na odległość (lit. c), "
            "a towar nie jest gazem, energią ani bonem w rozumieniu lit. a. Program tego nie sprawdza.",
            kod=_KOD,
        )
    if oswiadczenie is False:
        raise NieprawidloweDaneError(
            "Bez oświadczenia dostawcy zakup nie jest dostawą z art. 17 ust. 1 pkt 5, więc nabywca nie "
            "rozlicza podatku. Zapisz fakturę jako zwykły zakup spoza KSeF albo podaj oświadczenie.",
            kod=_KOD,
        )
    if stawka is None or stawka not in STAWKI_TOWARU:
        raise NieprawidloweDaneError(
            "Podaj stawkę VAT dostawy towaru: 23, 8 albo 5. Program nie zna klasyfikacji towaru i nie zgaduje.",
            kod=_KOD,
        )
    prawo_do_odliczenia = _sprawdz_odliczenie(prawo_do_odliczenia, proporcja_odliczenia)

    tabela = (tabela_nbp or "").strip() or None
    tabela_v = (tabela_vat or "").strip() or None
    if waluta_n == "PLN":
        if kurs is not None or tabela is not None or kurs_vat is not None or tabela_v is not None:
            raise NieprawidloweDaneError(
                "Faktura w PLN nie ma kursu ani tabeli NBP — usuń je albo popraw walutę.", kod=_KOD
            )
        netto_pln = _zaokr(kwota_netto)
        netto_vat_pln = _zaokr(kwota_netto)
    else:
        if kurs is None or tabela is None:
            raise NieprawidloweDaneError(
                f"Faktura w {waluta_n} wymaga kursu średniego NBP i numeru tabeli A z ostatniego dnia "
                "roboczego przed dniem wystawienia faktury (np. 4,3100 i 173/A/NBP/2026). Program nie ma "
                "dostępu do NBP i kursu nie zgaduje.",
                kod=_KOD,
            )
        if kurs <= 0:
            raise NieprawidloweDaneError("Kurs NBP musi być większy od zera.", kod=_KOD)
        if not _TABELA_NBP.fullmatch(tabela):
            raise NieprawidloweDaneError(
                f"Numer tabeli NBP {tabela!r} nie ma postaci „173/A/NBP/2026” (tabela A kursów średnich: "
                "numer/A/NBP/rok).",
                kod=_KOD,
            )
        if kurs_vat is None or tabela_v is None:
            raise NieprawidloweDaneError(
                f"Dostawa towaru w {waluta_n} wymaga kursu VAT: średniego NBP z ostatniego dnia roboczego "
                f"przed {d_obow.isoformat()} (dzień obowiązku podatkowego, art. 31a ust. 1 ustawy o VAT), "
                "z numerem tabeli A (np. 4,2000 i 173/A/NBP/2026). Program nie ma dostępu do NBP i kursu "
                "nie zgaduje.",
                kod=_KOD,
            )
        if kurs_vat <= 0:
            raise NieprawidloweDaneError("Kurs VAT NBP musi być większy od zera.", kod=_KOD)
        if not _TABELA_NBP.fullmatch(tabela_v):
            raise NieprawidloweDaneError(
                f"Numer tabeli NBP VAT {tabela_v!r} nie ma postaci „173/A/NBP/2026” (tabela A kursów "
                "średnich: numer/A/NBP/rok).",
                kod=_KOD,
            )
        netto_pln = _zaokr(kwota_netto * kurs)
        netto_vat_pln = _zaokr(kwota_netto * kurs_vat)

    podatek = _zaokr(netto_vat_pln * procent_stawki(stawka, d_obow))
    nieodliczony = rv.vat_nieodliczony(podatek, prawo_do_odliczenia, proporcja_odliczenia)
    vat_do_odliczenia = None if prawo_do_odliczenia == "brak" else podatek - nieodliczony
    return ZakupTowaruArt17(
        numer_faktury=numer,
        nazwa_dostawcy=nazwa,
        dostawca=dostawca,
        data_wystawienia=d_wyst,
        data_dostawy=d_dostawy,
        data_zaplaty=d_zapl,
        data_obowiazku=d_obow,
        waluta=waluta_n,
        netto=kwota_netto,
        kurs=kurs,
        tabela_nbp=tabela,
        kurs_vat=kurs_vat,
        tabela_vat=tabela_v,
        netto_pln=netto_pln,
        netto_vat_pln=netto_vat_pln,
        stawka=stawka,
        podatek_pln=podatek,
        prawo_do_odliczenia=prawo_do_odliczenia,
        proporcja_odliczenia=proporcja_odliczenia,
        vat_do_odliczenia_pln=vat_do_odliczenia,
        vat_nieodliczony_pln=nieodliczony,
        opis=(opis or "").strip() or None,
        adres_dostawcy=(adres_dostawcy or "").strip() or None,
    )


def zapisz_fakture(conn: sqlite3.Connection, zakup: ZakupTowaruArt17, *, nabywca_nip: str | None) -> int:
    """Zapisuje fakturę zakupu towaru jako wiersz `faktura_zakupu` (`zrodlo = 'poza_ksef'`,
    flaga `art17_dostawa`, niezaksięgowana). Ta sama faktura tego dostawcy to odmowa."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        istnieje = conn.execute(
            "SELECT id FROM faktura_zakupu WHERE nr_ksef = ?", (zakup.nr_ksef_techniczny,)
        ).fetchone()
        if istnieje is not None:
            raise NieprawidloweDaneError(
                f"Faktura {zakup.numer_faktury} dostawcy {zakup.dostawca.nr_vat} jest już w programie "
                f"(faktura zakupu id={istnieje['id']}). Drugi raz jej nie dodaję.",
                kod=_KOD,
            )
        wystawiona = zakup.data_wystawienia.isoformat()
        cur = conn.execute(
            """
            INSERT INTO faktura_zakupu (
                nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
                data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
                data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
                zrodlo, kraj_dostawcy, dostawca_nr_vat, kurs_nbp, tabela_nbp,
                data_zaplaty, netto_pln, vat_obcy_pln, vat_obcy_do_kosztow,
                podatek_import_pln, data_wykonania, data_obowiazku, kurs_vat,
                tabela_vat, netto_vat_pln, usluga_zwolniona,
                prawo_do_odliczenia_importu, proporcja_odliczenia_importu,
                art17_dostawa, art17_stawka, sprzedawca_adres
            ) VALUES (
                ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?,
                '0', ?, ?, '', 'poza_ksef', ?, ?, ?, ?, ?, ?,
                '0', NULL, ?, ?, ?, ?, ?, ?,
                NULL, ?, ?, 1, ?, ?
            )
            """,
            (
                zakup.nr_ksef_techniczny,
                zakup.numer_faktury,
                zakup.nazwa_dostawcy,
                nabywca_nip,
                wystawiona,
                wystawiona,
                wystawiona,
                wystawiona,
                str(zakup.netto),
                str(zakup.netto),
                zakup.waluta,
                zakup.dostawca.kraj,
                zakup.dostawca.nr_vat,
                str(zakup.kurs) if zakup.kurs is not None else None,
                zakup.tabela_nbp,
                None if zakup.data_zaplaty is None else zakup.data_zaplaty.isoformat(),
                str(zakup.netto_pln),
                str(zakup.podatek_pln),
                zakup.data_dostawy.isoformat(),
                zakup.data_obowiazku.isoformat(),
                str(zakup.kurs_vat) if zakup.kurs_vat is not None else None,
                zakup.tabela_vat,
                str(zakup.netto_vat_pln),
                zakup.prawo_do_odliczenia,
                None if zakup.proporcja_odliczenia is None else str(zakup.proporcja_odliczenia),
                zakup.stawka,
                zakup.adres_dostawcy,
            ),
        )
        return wymagany_lastrowid(cur)


def zasilanie(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    srodek_trwaly: bool,
    podstawa_czesciowego: rv.PodstawaCzesciowego | None = None,
    udzial_pojazdu: Decimal | None = None,
) -> tuple[int, int]:
    """Wpisuje dostawę z faktury art. 17 po obu stronach rejestru VAT jednym zapisem:
    `rejestr_vat_dostawa_art17` (K_31/K_32) i `rejestr_vat_zakup` (K_42/K_43 albo, dla środka
    trwałego, K_40/K_41). Zwraca `(id wiersza sprzedaży, id wiersza zakupu)`.

    Okres to miesiąc dnia obowiązku podatkowego. Kwoty bierze z faktury, nie liczy ich drugi raz."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        f = conn.execute("SELECT * FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()
        if f is None or f["art17_dostawa"] != 1:
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} nie jest dostawą towaru z art. 17 ust. 1 pkt 5.",
                kod=_KOD,
            )
        dostawca = klasyfikuj_dostawce(f["kraj_dostawcy"], f["dostawca_nr_vat"])
        okres = f["data_obowiazku"][:7]
        podstawa = str(_zaokr(Decimal(f["netto_vat_pln"])))
        podatek = str(_zaokr(Decimal(f["podatek_import_pln"])))
        prawo = f["prawo_do_odliczenia_importu"]
        proporcja = None if f["proporcja_odliczenia_importu"] is None else Decimal(f["proporcja_odliczenia_importu"])
        # K_42/K_43 idzie tu przed zapisem wierszy, więc reguła metody kasowej stoi przed nimi.
        sprawdz_kasowy_zakup_faktury(conn, faktura_zakupu_id=faktura_zakupu_id, prawo=prawo)
        rv.waliduj_podstawe(prawo, podstawa_czesciowego)
        vat_do_odliczenia = None if prawo == "brak" else Decimal(podatek) - rv.vat_nieodliczony(
            Decimal(podatek), prawo, proporcja
        )
        data_dostawy = f["data_wykonania"]
        cur_sprzedaz = conn.execute(
            """
            INSERT INTO rejestr_vat_dostawa_art17 (
                okres, faktura_zakupu_id, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta,
                dowod_sprzedazy, data_wystawienia, data_sprzedazy, k_31, k_32
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres,
                faktura_zakupu_id,
                dostawca.kod_kraju_tin,
                dostawca.nr_bez_kodu,
                f["sprzedawca_nazwa"],
                f["numer_faktury"],
                f["data_wystawienia"],
                None if data_dostawy == f["data_wystawienia"] else data_dostawy,
                podstawa,
                podatek,
            ),
        )
        # Ta sama reguła co przy imporcie usług: środek trwały idzie do K_40/K_41, zwykły zakup do K_42/K_43.
        kol_netto, kol_vat = ("k_40", "k_41") if srodek_trwaly else ("k_42", "k_43")
        cur_zakup = conn.execute(
            f"""
            INSERT INTO rejestr_vat_zakup (
                okres, faktura_zakupu_id, nr_dostawcy, kod_kraju_tin, nazwa_dostawcy,
                dowod_zakupu, data_zakupu, nr_ksef, off, bfk, imp,
                prawo_do_odliczenia, proporcja_odliczenia, podstawa_czesciowego, srodek_trwaly, kurs_vat,
                tabela_vat, {kol_netto}, {kol_vat}, udzial_pojazdu
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0, 1, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres,
                faktura_zakupu_id,
                dostawca.nr_bez_kodu,
                dostawca.kod_kraju_tin,
                f["sprzedawca_nazwa"],
                f["numer_faktury"],
                f["data_wystawienia"],
                prawo,
                None if proporcja is None else str(proporcja),
                podstawa_czesciowego,
                1 if srodek_trwaly else 0,
                f["kurs_vat"],
                f["tabela_vat"],
                None if prawo == "brak" else podstawa,
                None if vat_do_odliczenia is None else str(_zaokr(vat_do_odliczenia)),
                None if udzial_pojazdu is None else str(udzial_pojazdu),
            ),
        )
        return wymagany_lastrowid(cur_sprzedaz), wymagany_lastrowid(cur_zakup)


def anuluj_dostawe(conn: sqlite3.Connection, *, faktura_zakupu_id: int, powod: str, data: date) -> None:
    """Wycofuje zakup spoza KSeF (dostawę z art. 17 albo import usług) po zapisie: wiersze rejestru VAT (jeśli są)
    i zakup dostają znacznik anulowania z powodem i datą. Wiersze zostają, bo JPK mógł już pójść, więc nic się nie kasuje ani nie przelicza.
    Faktura traci klucz `nr_ksef` (zostaje ślad z jej id), dzięki czemu ta sama faktura da się wpisać ponownie.

    Wołający otwiera transakcję, sprawdza, że dostawa nie jest już wycofana, i podaje niepusty powód."""
    tekst = powod.strip()
    wiersz = conn.execute("SELECT nr_ksef FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()
    stary_nr = wiersz[0]
    slad_nr = f"{stary_nr} (anulowana, id {faktura_zakupu_id})"
    for tabela in ("rejestr_vat_dostawa_art17", "rejestr_vat_import_uslug", "rejestr_vat_zakup"):
        conn.execute(
            f"UPDATE {tabela} SET anulowany_powod = ?, anulowano_data = ? WHERE faktura_zakupu_id = ?",
            (tekst, data.isoformat(), faktura_zakupu_id),
        )
    conn.execute(
        "UPDATE faktura_zakupu SET anulowany_powod = ?, anulowano_data = ?, nr_ksef = ? WHERE id = ?",
        (tekst, data.isoformat(), slad_nr, faktura_zakupu_id),
    )
    dziennik.zapisz(
        conn,
        operacja="rejestr_vat.dostawa_art17_anulowanie",
        encja="faktura_zakupu",
        encja_id=faktura_zakupu_id,
        dane_przed={"nr_ksef": stary_nr},
        dane_po={"anulowany_powod": tekst, "anulowano_data": data.isoformat(), "nr_ksef": slad_nr},
    )
