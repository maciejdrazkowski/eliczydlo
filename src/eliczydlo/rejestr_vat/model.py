"""Rejestr VAT sprzedaży i zakupu.

`rejestr_vat` jest CZYSTYM KONSUMENTEM: czyta
`faktura_sprzedazy`/`pozycja_faktury_sprzedazy` i
`faktura_zakupu`, zapisuje wyłącznie do WŁASNYCH tabel
(`rejestr_vat_sprzedaz`, `rejestr_vat_zakup`, migracja 0005). Nigdy nie
pisze do `kpir_wpis` — kierunek zależności.

Klasyfikacje, których program NIE wyprowadza automatycznie z treści
faktury (GTU, TP, prawo do odliczenia) są DECYZJĄ KSIĘGOWĄ przekazywaną
jawnie przez wołającego — dokładnie ten sam wzorzec co `zalacznik_15`
i `kolumna_kosztu` (`kpir.model`)."""

from __future__ import annotations

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError, VatJpkError
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, get_args

from eliczydlo.core import dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.faktury.model import metoda_kasowa_dotyczy, nabywca_sprawdzany_w_wykazie, przelicz_na_pln
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.kpir.model import NAZWA_SPRZEDAWCY_TESTOWEGO
from eliczydlo.oss.sprzedaz import rejestracja_na
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import vat_kasowy
from eliczydlo.podatki.momenty import (
    data_obowiazku_vat,
    dzien_w_polsce,
    okres_miesieczny,
    znacznik_budowlany_wiaze,
)
from eliczydlo.kursy.nbp import przelicz_na_zlote
from eliczydlo.terminarz.swieta import ostatni_dzien_roboczy_przed
from eliczydlo.zlozenia.model import WARUNEK_JPK, WARUNEK_JPK_V7K

DokumentZakupu = Literal["MK", "VAT_RR", "WEW"]
PrawoDoOdliczenia = Literal["pelne", "czesciowe", "brak"]
#: Źródło proporcji częściowego odliczenia (migracja 0407). Każdy zapis z `czesciowe` je niesie.
PodstawaCzesciowego = Literal["art90", "szacunek_ust8", "pojazd_86a", "prewspolczynnik_86_2a"]

_GROSZ = Decimal("0.01")

#: Mapowanie kodu stawki VAT (jak w `faktury.model.STAWKI_DOPUSZCZONE`) na
#: parę kolumn (K_podstawa, K_podatek) rejestru sprzedaży — wprost wg
#: `SprzedazWiersz` w `JPK_V7M(3)_schemat.xsd`. Stawka "0" i "zw" mają
#: tylko kolumnę podstawy (podatek zawsze 0, schema nie przewiduje dla
#: nich osobnego pola podatku).
#: Stawki zagraniczne (migracja 0065): "np II" (usługi z art. 100 ust. 1 pkt 4)
#: wpisuje się w K_11 i w K_12 jednocześnie. Że K_12 jest pozycją „w tym” względem
#: K_11, to wniosek z sumy P_37 (XSD nie mówi tego wprost), do potwierdzenia
#: objaśnieniami MF do JPK_V7M(3).
_KOLUMNY_STAWKI: dict[str, tuple[tuple[str, ...], str | None]] = {
    "23": (("k_19",), "k_20"),
    "8": (("k_17",), "k_18"),
    "5": (("k_15",), "k_16"),
    "0": (("k_13",), None),
    "zw": (("k_10",), None),
    "0 WDT": (("k_21",), None),
    "0 EX": (("k_22",), None),
    "np I": (("k_11",), None),
    "np II": (("k_11", "k_12"), None),
}


# Kody GTU z ust. 3 rozporządzenia MF z 15.10.2019 (JPK_V7M, pola
#: GTU_01–GTU_13) ze skróconym opisem dla kreatora faktury.
OPISY_GTU: dict[str, str] = {
    "01": "napoje alkoholowe",
    "02": "paliwa (art. 103 ust. 5aa)",
    "03": "oleje opałowe i smarowe",
    "04": "wyroby tytoniowe, susz, płyn do e-papierosów",
    "05": "odpady",
    "06": "urządzenia elektroniczne, części i materiały",
    "07": "pojazdy i części samochodowe",
    "08": "metale szlachetne i nieszlachetne",
    "09": "leki i wyroby medyczne",
    "10": "dostawa budynków, budowli i gruntów",
    "11": "przenoszenie uprawnień do emisji gazów cieplarnianych",
    "12": "usługi niematerialne: doradcze, prawne, zarządcze, marketingowe i podobne",
    "13": "usługi transportowe i gospodarki magazynowej",
}
KODY_GTU = tuple(OPISY_GTU)

_GTU_POLA = tuple(f"gtu_{kod}" for kod in KODY_GTU)


def kody_gtu(kody: str | Iterable[str]) -> frozenset[str]:
    """Kody GTU z napisu `"01,12"` albo z listy napisów -> `frozenset`
    dwucyfrowych kodów (`"1"` -> `"01"`). Nieznany kod to `ValueError`.

    Wołający sprawdza kody PRZED wystawieniem faktury: `zasilanie_sprzedaz`
    biegnie dopiero po wysyłce do KSeF, więc odmowa tam zostawiłaby fakturę
    w rejestrze krajowym bez wiersza w rejestrze VAT."""
    czesci = kody.split(",") if isinstance(kody, str) else kody
    wynik = frozenset(c.strip().zfill(2) for c in czesci if c.strip())
    nieznane = sorted(wynik - set(KODY_GTU))
    if nieznane:
        raise ValueError(
            f"Nieznane kody GTU: {', '.join(nieznane)} — dopuszczone: {', '.join(KODY_GTU)}."
        )
    return wynik


def _napis_gtu(kody: frozenset[str]) -> str:
    return ",".join(sorted(kody)) or "brak"


def gtu_i_tp_faktury(
    conn: sqlite3.Connection,
    faktura_sprzedazy_id: int,
    *,
    gtu: frozenset[str] | None = None,
    tp: bool | None = None,
) -> tuple[frozenset[str], bool]:
    """GTU i TP, którymi dokończenie zasila rejestr VAT. Tylko odczyt: zapis robi `zapisz_gtu_i_tp`.

    `None` znaczy: nie podano. Oznaczenia zapisane przy wystawieniu obowiązują, a podane inne niż
    zapisane to odmowa: rejestr i JPK_V7M poszłyby z wartościami, których nie ma na fakturze.
    Faktura bez zapisanych oznaczeń (NULL, wystawiona przed migracją 0316) bierze podane; brak
    któregokolwiek z dwóch to odmowa, bo program nie zgaduje oznaczeń trafiających do JPK_V7M."""
    wiersz = conn.execute(
        "SELECT numer, gtu, tp FROM faktura_sprzedazy WHERE id = ?", (faktura_sprzedazy_id,)
    ).fetchone()
    if wiersz is None:
        raise VatJpkError(f"Brak faktury sprzedaży id={faktura_sprzedazy_id}", kod="rejestr_vat.faktura_nieznana")
    numer = wiersz[0]
    zapisane_gtu = None if wiersz[1] is None else kody_gtu(wiersz[1])
    zapisane_tp = None if wiersz[2] is None else bool(wiersz[2])

    gtu_wynik = zapisane_gtu if zapisane_gtu is not None else gtu
    tp_wynik = zapisane_tp if zapisane_tp is not None else tp
    if gtu_wynik is None or tp_wynik is None:
        brakuje: list[str] = []
        if gtu_wynik is None:
            brakuje.append("GTU")
        if tp_wynik is None:
            brakuje.append("TP")
        raise VatJpkError(
            f"Faktura {numer} nie ma zapisanych oznaczeń: {' i '.join(brakuje)}. Wystawiono ją przed zapisem "
            "tych pól, a rejestr VAT nie przyjmie jej bez oznaczeń, których program nie zgaduje. "
            "Podaj je przy dokończeniu: w wierszu poleceń `--gtu KODY` (`--gtu \"\"` znaczy: bez GTU) "
            "i `--tp` albo `--no-tp`. Okno i strona pytają o to samo.",
            kod="rejestr_vat.gtu_nieznane",
        )

    roznice: list[str] = []
    if zapisane_gtu is not None and gtu is not None and gtu != zapisane_gtu:
        roznice.append(f"GTU zapisane {_napis_gtu(zapisane_gtu)}, podane {_napis_gtu(gtu)}")
    if zapisane_tp is not None and tp is not None and tp != zapisane_tp:
        roznice.append(f"TP zapisane {'tak' if zapisane_tp else 'nie'}, podane {'tak' if tp else 'nie'}")
    if roznice:
        raise VatJpkError(
            f"Faktura {numer} ma oznaczenia zapisane przy wystawieniu, a podano inne: {'; '.join(roznice)}. "
            "Obowiązują zapisane, program ich nie zmienia po fakturze. Pomiń opcje albo podaj zapisane wartości.",
            kod="rejestr_vat.oznaczenia_sprzeczne",
        )
    return gtu_wynik, tp_wynik


def gtu_i_tp_wiersza(wiersz: sqlite3.Row) -> tuple[frozenset[str], bool]:
    """GTU i TP zapisane na wierszu rejestru VAT sprzedaży (flagi `gtu_NN` i `tp`). Podaje je `gtu_i_tp_faktury` jako
    `gtu`/`tp` przy przeliczeniu wiersza: faktura sprzed migracji 0316 nie ma ich zapisanych, a wiersz ma."""
    return frozenset(pole[len("gtu_") :] for pole in _GTU_POLA if wiersz[pole]), bool(wiersz["tp"])


def zapisz_gtu_i_tp(conn: sqlite3.Connection, faktura_sprzedazy_id: int, gtu: frozenset[str], tp: bool) -> None:
    """Zapis oznaczeń przy fakturze, której ich brakuje. Zapisane wcześniej zostają (COALESCE).

    Wołać w tej samej transakcji co zasilenie rejestru, po `gtu_i_tp_faktury`."""
    conn.execute(
        "UPDATE faktura_sprzedazy SET gtu = COALESCE(gtu, ?), tp = COALESCE(tp, ?) WHERE id = ?",
        (",".join(sorted(gtu)), 1 if tp else 0, faktura_sprzedazy_id),
    )


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


#: Sprzedaż WSTO/TBE w kraju konsumenta w procedurze OSS (dział XII rozdział 6a ustawy o VAT) nie wchodzi
#: do K_11: § 10 ust. 1 pkt 3 rozporządzenia MF z 19.12.2019 (DU 2019 poz. 1988) w brzmieniu DU 2021 poz. 2382
#: wyłącza czynności objęte procedurami szczególnymi z rozdziału 6a. Taką pozycję poznaje się po stawce państwa
#: konsumenta, którą `oss.sprzedaz.sprawdz_sprzedaz` wymaga tylko przy sprzedaży w tej procedurze.
#: „W procedurze" to też dzień sprzedaży w rejestracji OSS (`oss.sprzedaz.rejestracja_na`), nie sam rodzaj
#: i stawka: sprzedaż przed rejestracją, po zakończeniu albo bez niej idzie do K_11 jak `np I`.
_RODZAJE_OSS_WSTO_TBE = ("wsto", "tbe")


def _dzien_sprzedazy(data_sprzedazy: str | None, data_wystawienia: str | None) -> date | None:
    dzien = data_sprzedazy or data_wystawienia
    return None if dzien is None else date.fromisoformat(dzien)


def _w_rejestracji_oss(conn: sqlite3.Connection, data_sprzedazy: str | None, data_wystawienia: str | None) -> bool:
    """Czy dzień sprzedaży leży w rejestracji OSS. Bez żadnej daty nie ma czego sprawdzić: brak daty
    wystawienia odmawia niżej, przy okresie obowiązku."""
    dzien = _dzien_sprzedazy(data_sprzedazy, data_wystawienia)
    return dzien is not None and rejestracja_na(conn, dzien) is not None


def _w_procedurze_oss(pozycja: sqlite3.Row, w_rejestracji: bool) -> bool:
    return (
        w_rejestracji
        and pozycja["oss_rodzaj"] in _RODZAJE_OSS_WSTO_TBE
        and pozycja["oss_stawka_panstwa"] is not None
    )


def czy_oss_procedura(
    conn: sqlite3.Connection,
    data_sprzedazy: str | None,
    data_wystawienia: str | None,
    pozycje: list[sqlite3.Row],
) -> bool:
    """Czy cała faktura idzie w procedurze OSS: każda pozycja WSTO/TBE ze stawką państwa i dzień sprzedaży w okresie
    rejestracji (`rejestracja_na`). Flaga `oss_procedura` wiersza i VIU-DO opierają się na tej regule, więc zmiana dat
    rejestracji zmienia jej wynik i wiersze trzeba przeliczyć (`uslugi.oss.przelicz_wiersze`)."""
    w_rejestracji = _w_rejestracji_oss(conn, data_sprzedazy, data_wystawienia)
    return bool(pozycje) and all(_w_procedurze_oss(p, w_rejestracji) for p in pozycje)


def netto_oss_w_procedurze_pln(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Netto w złotych sprzedaży w procedurze OSS, której wiersz rejestru VAT leży w roku `rok` (obrót art. 90).
    Czyta `oss_netto` z wiersza, zapisane przy zasileniu razem z wyjęciem z K: ta sama kwota nie liczy się drugi raz."""
    return sum(
        (
            _dec(wiersz[0])
            for wiersz in conn.execute(
                "SELECT oss_netto FROM rejestr_vat_sprzedaz WHERE okres >= ? AND okres <= ?",
                (f"{rok:04d}-01", f"{rok:04d}-12"),
            ).fetchall()
        ),
        Decimal("0"),
    )


def zasilanie_sprzedaz(
    conn: sqlite3.Connection,
    faktura_sprzedazy_id: int,
    *,
    gtu: frozenset[str] = frozenset(),
    tp: bool = False,
) -> int:
    """Zasila `rejestr_vat_sprzedaz` z jednej faktury sprzedaży: zapisuje wiersz z `wynik_zasilenia_sprzedaz`.

    Idempotentne: ponowne wywołanie dla tej samej faktury zwraca id już istniejącego wiersza, nie tworzy duplikatu
    (UNIQUE na faktura_sprzedazy_id). Sprawdzenie idempotencji, odczyt faktury i zapis są w JEDNEJ transakcji."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        istniejacy = conn.execute(
            "SELECT id FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
            (faktura_sprzedazy_id,),
        ).fetchone()
        if istniejacy is not None:
            return istniejacy["id"]
        wartosci = wynik_zasilenia_sprzedaz(conn, faktura_sprzedazy_id, gtu=gtu, tp=tp)
        cur = conn.execute(
            f"INSERT INTO rejestr_vat_sprzedaz ({', '.join(wartosci)}) VALUES ({', '.join('?' for _ in wartosci)})",
            tuple(wartosci.values()),
        )
        from eliczydlo.core.db import wymagany_lastrowid

        nowy_id = wymagany_lastrowid(cur)
    return nowy_id


def wynik_zasilenia_sprzedaz(
    conn: sqlite3.Connection,
    faktura_sprzedazy_id: int,
    *,
    gtu: frozenset[str] = frozenset(),
    tp: bool = False,
) -> dict[str, object]:
    """Wiersz rejestru VAT sprzedaży, który zasilenie zapisze dla faktury: kolumna -> wartość, w kolejności INSERT.

    Nic nie zapisuje i nie sprawdza, czy wiersz już jest. Przeliczenie wierszy porównuje nim zapisany stan, a zasilenie
    zapisuje ten sam wynik, więc oba widzą te same kwoty.

    Faktura do paragonu (`faktura_do_paragonu`) idzie jako TypDokumentu FP: sprzedaż
    jest już w raporcie kasy (RO), więc `jpk` nie dolicza jej do sum deklaracji. Nabywca
    bez NIP (`brak_id`) ma w JPK numer kontrahenta BRAK.

    Rozbicie kwot per stawkę VAT liczone z `pozycja_faktury_sprzedazy`
    (nie z samego zagregowanego `netto`/`vat` faktury — faktura
    wielostawkowa musi trafić do właściwych kolumn K_xx osobno).

    `gtu`: zbiór kodów GTU faktycznie dotyczących tej faktury (np.
    `frozenset({"10"})` przy sprzedaży gruntu/budynku — usługa budowlana
    jako USŁUGA zwykle nie ma żadnego GTU, GTU_10 dotyczy DOSTAWY
    budynków/budowli/gruntów, nie usługi budowlanej, patrz README modułu).

    Odczyt faktury z pozycjami odbywa się w transakcji zapisu, tej samej co zasilenie."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        faktura = conn.execute(
            "SELECT * FROM faktura_sprzedazy WHERE id = ?", (faktura_sprzedazy_id,)
        ).fetchone()
        if faktura is None:
            raise VatJpkError(f"Brak faktury sprzedaży id={faktura_sprzedazy_id}", kod="rejestr_vat.faktura_nieznana")
        if faktura["status"] not in ("przyjeta", "wyslana", "offline"):
            raise VatJpkError(
                f"Faktura {faktura['numer']} ma status {faktura['status']!r} — "
                "rejestr VAT przyjmuje tylko faktury faktycznie wystawione "
                "(przyjeta/wyslana/offline), nie robocze ani odrzucone.", kod="rejestr_vat.faktura_nieprzyjeta"
            )

        pozycje = conn.execute(
            "SELECT stawka_vat, wartosc_netto, kwota_vat, stan_przed, oss_rodzaj, oss_stawka_panstwa "
            "FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? ORDER BY lp",
            (faktura_sprzedazy_id,),
        ).fetchall()
        # Flagi wiersza: `oss_procedura` gdy cała sprzedaż idzie w procedurze OSS (wiersz bez kwot K jest poza JPK),
        # `wsto_ee` gdy WSTO/TBE zostaje w ewidencji po polskiej stawce (oznaczenie procedury, § 10 ust. 4 pkt 2a).
        w_rejestracji = _w_rejestracji_oss(conn, faktura["data_sprzedazy"], faktura["data_wystawienia"])
        oss_procedura = czy_oss_procedura(conn, faktura["data_sprzedazy"], faktura["data_wystawienia"], pozycje)
        wsto_ee = any(p["oss_rodzaj"] in _RODZAJE_OSS_WSTO_TBE and p["oss_stawka_panstwa"] is None for p in pozycje)

        # Rodzaj dokumentu, który niesie kwoty: dla korekty (seria FK) rodzaj korygowanej faktury.
        rodzaj = faktura["seria"]
        if rodzaj == "FK":
            rodzaj = conn.execute(
                "SELECT seria FROM faktura_sprzedazy WHERE id = ?",
                (faktura["koryguje_fakture_id"],),
            ).fetchone()[0]
        sumy: dict[str, tuple[Decimal, Decimal]] = {}
        if rodzaj in ("ZAL", "ROZ"):
            # Faktury zaliczkowe i rozliczeniowe, także ich korekty KOR_ZAL i KOR_ROZ, niosą kwoty
            # policzone w `faktury.model`: zaliczkę wzorem z art. 106f ust. 1 pkt 3, rozliczenie
            # proporcją z art. 106f ust. 3 (przykład 14 broszury FA(3)). Biorę je z dokumentu
            # odtworzonego z XML, czyli te same liczby co P_13_x/P_14_x, więc rejestr i dokument
            # nie mogą się rozjechać. Korekta niesie RÓŻNICĘ, którą liczy `faktury.model`.
            sumy = dict(
                faktury_odtworz.odtworz_z_bazy(conn, faktura_sprzedazy_id).sumy_per_stawka()
            )
        else:
            # Faktura korygująca (seria FK, migracja 0041) ma wiersze „przed" i
            # „po" — do rejestru idzie RÓŻNICA, czyli wiersz `stan_przed` ze
            # znakiem minus. Tak samo liczy P_13_x/P_14_x w XML
            # (`faktury.model.podsumuj_pozycje`), więc rejestr i dokument w KSeF
            # nie mogą się rozjechać. Faktura podstawowa nie ma takich wierszy.
            for p in pozycje:
                if _w_procedurze_oss(p, w_rejestracji):
                    continue
                znak = Decimal("-1") if p["stan_przed"] else Decimal("1")
                netto, vat = sumy.get(p["stawka_vat"], (Decimal("0"), Decimal("0")))
                sumy[p["stawka_vat"]] = (
                    netto + znak * _dec(p["wartosc_netto"]),
                    vat + znak * _dec(p["kwota_vat"]),
                )

        # Faktura w walucie obcej: podstawa i VAT w złotych po kursie VAT z faktury,
        # tym samym wzorem co `faktury.model.DaneFaktury.netto_pln_per_stawka` i
        # `vat_pln_per_stawka` (art. 106e ust. 11 ustawy o VAT).
        kurs = None if faktura["kurs_nbp"] is None else _dec(faktura["kurs_nbp"])
        zw = any(p["stawka_vat"] == "zw" for p in pozycje)
        # Bez XML nie wiadomo, czy zwolnienie to SME. Nabywca spoza kraju to właśnie ten przypadek
        # (krajowa sprzedaż zwolniona ma nabywcę w PL), więc odmowa zamiast cichego K_10.
        if zw and faktura["sciezka_xml"] is None and faktura["nabywca_kod_kraju"] != "PL":
            raise VatJpkError(
                f"Faktura {faktura['numer']} ma zwolnienie od VAT, nabywca jest spoza Polski, a jej XML "
                "nie jest zapisany. Bez XML nie wiadomo, czy to zwolnienie SME, a ta sprzedaż nie wchodzi "
                "do żadnej kolumny K_10, K_11 ani K_21. Rejestr VAT jej nie przyjmuje: odtwórz albo zapisz "
                "XML faktury i powtórz zasilenie.",
                kod="rejestr_vat.zw_bez_xml_ue",
            )
        # Zwolnienie SME idzie z P_19C w XML faktury, nie z samej stawki „zw”: zwykłe zwolnienie
        # krajowe zostaje w K_10. Sprzedaż SME jest poza terytorium kraju bez prawa do odliczenia
        # (art. 86 ust. 8 pkt 1 ustawy o VAT), więc nie wchodzi do żadnej kolumny sprzedaży JPK:
        # wiersz zostaje (ewidencja, idempotencja), kwot K nie ma.
        zw_sme = zw and faktury_odtworz.zwolnienie_sme_z_bazy(conn, faktura_sprzedazy_id) is not None
        wartosci_kolumn_dec: dict[str, Decimal] = {}
        for stawka, (netto, vat) in sumy.items():
            kol_podstawy, kol_podatek = _KOLUMNY_STAWKI[stawka]
            if zw_sme and stawka == "zw":
                continue
            podstawa = _zaokr(netto) if kurs is None else przelicz_na_pln(netto, kurs)
            for kol_podstawa in kol_podstawy:
                wartosci_kolumn_dec[kol_podstawa] = (
                    wartosci_kolumn_dec.get(kol_podstawa, Decimal("0")) + podstawa
                )
            if kol_podatek is not None:
                wartosci_kolumn_dec[kol_podatek] = (
                    _zaokr(vat) if kurs is None else przelicz_na_pln(vat, kurs)
                )
        wartosci_kolumn: dict[str, str] = {
            kol: str(wartosc) for kol, wartosc in wartosci_kolumn_dec.items()
        }

        # Netto OSS wyjęte z K_xx: ta sama reguła co pominięcie pozycji w `sumy`, w złotych po kursie faktury jak K.
        # Zapisane na wierszu, żeby uzgodnienie i proporcja art. 90 czytały je z wiersza, a nie z dat rejestracji.
        # Korekta niesie różnicę (`stan_przed` ze znakiem minus). ZAL i ROZ niesie kwoty z dokumentu, więc nic z nich
        # nie jest wyjęte z K i ich `oss_netto` jest zerem.
        oss_netto_wyjete = Decimal("0")
        if rodzaj not in ("ZAL", "ROZ"):
            for pozycja in pozycje:
                if _w_procedurze_oss(pozycja, w_rejestracji):
                    znak = Decimal("-1") if pozycja["stan_przed"] else Decimal("1")
                    oss_netto_wyjete += znak * _dec(pozycja["wartosc_netto"])
        oss_netto = _zaokr(oss_netto_wyjete) if kurs is None else przelicz_na_pln(oss_netto_wyjete, kurs)

        # Okres deklaracji wyznacza MOMENT POWSTANIA OBOWIĄZKU
        # PODATKOWEGO, a ten przy usługach budowlanych na rzecz
        # podatnika zależy od daty wystawienia, nie od daty sprzedaży
        # (art. 19a ust. 5 pkt 3 lit. a ustawy o VAT). Do brany
        # był zawsze dzień sprzedaży — przy przełomie miesiąca faktura
        # trafiała do JPK_V7M o miesiąc za wcześnie.
        # Regułę budowlaną (okres z wystawienia) stosuje się tylko do faktur z art. 106b ust. 1: nabywca to
        # podatnik albo osoba prawna (NIP, VAT UE, nr_id). Konsument (brak_id) wpada w zasadę ogólną z art. 19a ust. 1;
        # o tym rozstrzyga `podatki.momenty.budowlana_na_rzecz_podatnika`.
        if faktura["data_wystawienia"] is None:
            raise VatJpkError(
                f"Faktura {faktura['numer']} (id={faktura_sprzedazy_id}) nie ma "
                "daty wystawienia, a z niej liczy się okres obowiązku "
                "podatkowego. Uzupełnij datę wystawienia, potem powtórz "
                "zasilenie rejestru VAT.", kod="rejestr_vat.bez_daty_wystawienia"
            )

        data_wykonania = date.fromisoformat(
            faktura["data_sprzedazy"] or faktura["data_wystawienia"]
        )
        data_wystawienia = date.fromisoformat(faktura["data_wystawienia"])
        # WDT (stawka 0 WDT) ma obowiązek z art. 20 ust. 1: okres to miesiąc wystawienia
        # albo 15. dzień następnego miesiąca, a nie miesiąc dostawy.
        wdt = any(p["stawka_vat"] == "0 WDT" for p in pozycje)
        # Ta sama funkcja, którą pyta wystawienie: WDT nie idzie na metodzie kasowej, więc nie dostaje
        # wiersza kasowego, nawet gdy profil ma metodę kasową.
        kasowa = (
            metoda_kasowa_dotyczy(p["stawka_vat"] for p in pozycje)
            and podatki_profil.metoda_kasowa_w_dniach(conn, [data_wykonania]) is True
        )
        nabywca_czynny: int | None = None
        if kasowa:
            # Metoda kasowa: obowiązek idzie z zapłat (`podatki.vat_kasowy`), a wiersz niesie kwoty
            # całej faktury i okres wykonania, do którego liczy się limit małego podatnika.
            if rodzaj in ("FK", "ZAL", "ROZ") or faktura["seria"] in ("FK", "ZAL", "ROZ"):
                raise VatJpkError(
                    f"Faktura {faktura['numer']} jest na metodzie kasowej, a jej seria {faktura['seria']} "
                    "nie ma jeszcze rozliczenia kasowego. Rejestr VAT jej nie przyjmuje.",
                    kod="rejestr_vat.kasowa_seria",
                )
            if not nabywca_sprawdzany_w_wykazie(faktura["nabywca_rodzaj_id"]):
                nabywca_czynny = 0
            else:
                czynny = vat_kasowy.czynny_nabywca_z_wykazu(conn, faktura["nabywca_nip"], data_wykonania)
                if czynny is None:
                    raise VatJpkError(
                        f"Faktura {faktura['numer']} na metodzie kasowej: nie wiadomo, czy nabywca "
                        f"jest czynnym podatnikiem VAT na dzień dostawy {data_wykonania.isoformat()} (brak takiego "
                        "sprawdzenia w wykazie). Od tego zależy termin 180 dni.",
                        kod="rejestr_vat.kasowa_nabywca_nieznany",
                    )
                nabywca_czynny = 1 if czynny else 0
            okres = okres_miesieczny(data_wykonania)
        else:
            okres = _okres_z_obowiazku(faktura, data_wykonania, data_wystawienia, wdt=wdt)
        if faktura["seria"] == "FK":
            okres, gtu, tp = _okres_i_oznaczenia_korekty(conn, faktura, gtu=gtu, tp=tp)
        gtu_wybrane = {f"gtu_{kod}" for kod in kody_gtu(gtu)}
        gtu_wartosci = {pole: (1 if pole in gtu_wybrane else 0) for pole in _GTU_POLA}

        kolumny = [
            "okres", "faktura_sprzedazy_id", "nr_kontrahenta", "nazwa_kontrahenta",
            "dowod_sprzedazy", "data_wystawienia", "data_sprzedazy", "nr_ksef", "off",
            "typ_dokumentu", "tp", "kasowa", "nabywca_czynny", "oss_procedura", "wsto_ee",
            "oss_netto",
            *_GTU_POLA,
            *wartosci_kolumn.keys(),
        ]
        wartosci: list[object] = [
            okres,
            faktura_sprzedazy_id,
            "BRAK" if faktura["nabywca_rodzaj_id"] == "brak_id" else faktura["nabywca_nip"],
            faktura["nabywca_nazwa"],
            faktura["numer"],
            faktura["data_wystawienia"],
            faktura["data_sprzedazy"],
            faktura["nr_ksef"],
            1 if faktura["status"] == "offline" else 0,
            "FP" if faktura["faktura_do_paragonu"] else None,
            1 if tp else 0,
            1 if kasowa else 0,
            nabywca_czynny,
            1 if oss_procedura else 0,
            1 if wsto_ee else 0,
            str(oss_netto),
            *[gtu_wartosci[pole] for pole in _GTU_POLA],
            *wartosci_kolumn.values(),
        ]
        return dict(zip(kolumny, wartosci))


def _okres_z_obowiazku(
    faktura: sqlite3.Row, data_wykonania: date, data_wystawienia: date, *, wdt: bool
) -> str:
    """Miesiąc momentu powstania obowiązku poza metodą kasową, wspólny dla zasilenia rejestru i bramki JPK."""
    return okres_miesieczny(
        data_obowiazku_vat(
            data_wykonania,
            data_wystawienia,
            usluga_budowlana=znacznik_budowlany_wiaze(
                usluga_budowlana=bool(faktura["usluga_budowlana"]), tryb_vat=faktura["tryb_vat"]
            ),
            nabywca_rodzaj_id=faktura["nabywca_rodzaj_id"],
            wewnatrzwspolnotowa_dostawa=wdt,
            usluga_art19a_5pkt4=bool(faktura["usluga_art19a_5pkt4"]),
            termin_platnosci=(
                date.fromisoformat(faktura["termin_platnosci"]) if faktura["termin_platnosci"] else None
            ),
        )
    )


def okres_sprzedazy(conn: sqlite3.Connection, faktura_sprzedazy_id: int) -> str:
    """Miesiąc deklaracji, w którym `zasilanie_sprzedaz` wpisałoby fakturę do rejestru VAT.

    Ta sama reguła co przy zasilaniu, bez zapisu: metoda kasowa liczy okres z dnia dostawy, reszta z momentu
    obowiązku (`data_obowiazku_vat`, budowlana z wystawienia). Korekta FK idzie za okresem korygowanej. Bramka
    JPK bierze okres stąd, a nie z daty sprzedaży, bo tylko ta reguła daje miesiąc, w którym rejestr wpisał sprzedaż.
    """
    # Wiersz z kursora, nie z połączenia: `okres_sprzedazy` działa w bramce JPK i nie zmienia `row_factory` wywołującego.
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    faktura = kursor.execute(
        "SELECT * FROM faktura_sprzedazy WHERE id = ?", (faktura_sprzedazy_id,)
    ).fetchone()
    if faktura is None:
        raise VatJpkError(f"Brak faktury sprzedaży id={faktura_sprzedazy_id}", kod="rejestr_vat.faktura_nieznana")
    if faktura["data_wystawienia"] is None:
        raise VatJpkError(
            f"Faktura {faktura['numer']} (id={faktura_sprzedazy_id}) nie ma daty wystawienia, a z niej liczy się "
            "okres obowiązku podatkowego.",
            kod="rejestr_vat.bez_daty_wystawienia",
        )
    if faktura["seria"] == "FK":
        return _okres_i_oznaczenia_korekty(conn, faktura, gtu=frozenset(), tp=False)[0]
    data_wykonania = date.fromisoformat(faktura["data_sprzedazy"] or faktura["data_wystawienia"])
    stawki = [
        str(w[0])
        for w in conn.execute(
            "SELECT stawka_vat FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?", (faktura_sprzedazy_id,)
        ).fetchall()
    ]
    if metoda_kasowa_dotyczy(stawki) and podatki_profil.metoda_kasowa_w_dniach(conn, [data_wykonania]) is True:
        return okres_miesieczny(data_wykonania)
    return _okres_z_obowiazku(
        faktura, data_wykonania, date.fromisoformat(faktura["data_wystawienia"]), wdt="0 WDT" in stawki
    )


def okres_zamkniety_jpk(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy JPK za `okres` (albo za późniejszy, który go niesie) jest już złożony albo wysłany bez znanego
    wyniku. Taki okres nie przyjmie zmiany wiersza, bo urząd ma albo może mieć ten plik."""
    return powod_zamkniecia_okresu(conn, okres) is not None


def jpk_zlozony_za_okres(conn: sqlite3.Connection, miesiac: str) -> bool:
    """Czy urząd przyjął JPK obejmujący `miesiac`. Plik JPK_V7M obejmuje tylko swój miesiąc. Plik JPK_V7K
    wysłany przez program niesie ewidencję tylko swojego miesiąca, a plik za ostatni miesiąc kwartału niesie też
    deklarację kwartalną, więc obejmuje cały kwartał. Wpis ręczny (kanał inny) nie mówi, za który miesiąc jest,
    więc obejmuje cały kwartał."""
    pierwszy, ostatni = podatki_postepowania.okres_kwartalu(miesiac)
    wiersz = conn.execute(
        "SELECT 1 FROM v_zlozenie WHERE status = 'przyjete' AND ("
        "((kanal = 'jpk_v7m' OR rodzaj = 'JPK_V7M') AND okres = :miesiac) "
        "OR (kanal = 'jpk_v7k' AND okres IN (:miesiac, :ostatni)) "
        "OR (kanal <> 'jpk_v7k' AND rodzaj = 'JPK_V7K' AND okres BETWEEN :pierwszy AND :ostatni)) LIMIT 1",
        {"miesiac": miesiac, "ostatni": ostatni, "pierwszy": pierwszy},
    ).fetchone()
    return wiersz is not None


def jpk_blokuje_wiersz(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy JPK za `okres` blokuje wiersz nabycia: wpis do rejestru i jego usunięcie zmieniłyby plik, który urząd ma
    albo może mieć. Jedna reguła dla zapisu (`rejestr_vat.nabycie`) i usunięcia (`uslugi.towary_ue`): złożony plik
    (`okres_zamkniety_jpk`) albo złożony plik odnotowany ręcznie, także kwartalny (`jpk_zlozony_za_okres`)."""
    return okres_zamkniety_jpk(conn, okres) or jpk_zlozony_za_okres(conn, okres)


def okres_wiersza_zamkniety_jpk(conn: sqlite3.Connection, faktura_sprzedazy_id: int) -> str | None:
    """Okres wiersza rejestru VAT tej faktury, gdy jego JPK jest zamknięty (`okres_zamkniety_jpk`), inaczej `None`.

    Zdjęcie takiego wiersza zmieniłoby okres, który urząd już ma lub może mieć, więc wołający odmawia przed numerem."""
    wiersz = conn.execute(
        "SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (faktura_sprzedazy_id,),
    ).fetchone()
    if wiersz is None:
        return None
    okres = str(wiersz[0])
    return okres if okres_zamkniety_jpk(conn, okres) else None


def wycofaj_sprzedaz(conn: sqlite3.Connection, faktura_sprzedazy_id: int) -> int | None:
    """Usuwa wiersz rejestru VAT sprzedaży faktury, którą KSeF odrzucił po wystawieniu offline.

    Faktury nie ma w KSeF, więc nie ma jej też w rejestrze. Pełna treść wiersza idzie do
    dziennika (`dane_przed`), żeby ślad sprzedaży został. Zwraca id usuniętego wiersza albo
    `None`, gdy go nie ma (faktura odrzucona online nigdy nie była zasilona). Okres sprawdza
    wołający przed rezerwacją numeru zastępczej, bo wiersza z wysłanym JPK_V7M nie wolno usunąć."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        wiersz = conn.execute(
            "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
            (faktura_sprzedazy_id,),
        ).fetchone()
        if wiersz is None:
            return None
        conn.execute("DELETE FROM rejestr_vat_sprzedaz WHERE id = ?", (wiersz["id"],))
        dziennik.zapisz(
            conn,
            operacja="rejestr_vat_sprzedaz_wycofany",
            encja="rejestr_vat_sprzedaz",
            encja_id=int(wiersz["id"]),
            dane_przed={k: wiersz[k] for k in wiersz.keys()},
        )
        return int(wiersz["id"])


def _okres_i_oznaczenia_korekty(
    conn: sqlite3.Connection,
    faktura: sqlite3.Row,
    *,
    gtu: frozenset[str],
    tp: bool,
) -> tuple[str, frozenset[str], bool]:
    """Okres i oznaczenia GTU/TP wiersza rejestru faktury KORYGUJĄCEJ.

    Okres wyznacza `TypKorekty` z XML (kopia w `faktura_sprzedazy
    .typ_korekty`, migracja 0041):
    * 1 — skutek w dacie ujęcia faktury pierwotnej: okres wiersza rejestru
      faktury korygowanej (ten, w którym ją wykazano, nie przeliczany);
    * 2 — skutek w dacie wystawienia korekty: miesiąc daty wystawienia;
    * 3 — w dacie innej: odmowa, bo tej daty FA(3) nie niesie, a program
      jej nie zgaduje (reguła 5).

    GTU i TP przechodzą z wiersza rejestru faktury korygowanej — korekta
    dotyczy tej samej transakcji. Wołający, który podał wartości domyślne
    (brak GTU, `tp=False`), dostaje oznaczenia faktury korygowanej; podane
    jawnie i różne od nich to sprzeczność, nie wybór — odmowa."""
    korygowana = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (faktura["koryguje_fakture_id"],),
    ).fetchone()
    if korygowana is None:
        raise VatJpkError(
            f"Faktura korygująca {faktura['numer']} wskazuje fakturę "
            f"id={faktura['koryguje_fakture_id']}, która nie ma wiersza w rejestrze "
            "VAT sprzedaży — nie ma z czego wziąć okresu ani oznaczeń GTU/TP.", kod="rejestr_vat.korekta_bez_podstawy"
        )
    gtu_korygowanej = frozenset(
        pole[-2:] for pole in _GTU_POLA if korygowana[pole] == 1
    )
    tp_korygowanej = bool(korygowana["tp"])
    podane = kody_gtu(gtu)
    if (podane or tp) and (podane != gtu_korygowanej or tp != tp_korygowanej):
        raise VatJpkError(
            f"Oznaczenia podane dla korekty {faktura['numer']} (GTU {sorted(podane)}, "
            f"TP={tp}) różnią się od oznaczeń faktury korygowanej "
            f"{korygowana['dowod_sprzedazy']} (GTU {sorted(gtu_korygowanej)}, "
            f"TP={tp_korygowanej}). Korekta przejmuje je z faktury korygowanej.", kod="rejestr_vat.korekta_bez_podstawy"
        )

    typ = faktura["typ_korekty"]
    if typ == 1:
        okres = str(korygowana["okres"])
    elif typ == 2:
        okres = okres_miesieczny(date.fromisoformat(faktura["data_wystawienia"]))
    else:
        raise VatJpkError(
            f"Faktura korygująca {faktura['numer']} ma TypKorekty={typ}. Rejestr VAT "
            "obsługuje 1 (okres faktury pierwotnej) i 2 (okres wystawienia korekty); "
            "dla 3 („data inna”) FA(3) nie niesie daty, a program jej nie zgaduje.", kod="rejestr_vat.korekta_bez_podstawy"
        )
    return okres, gtu_korygowanej, tp_korygowanej


def _waliduj_odliczenie(prawo_do_odliczenia: PrawoDoOdliczenia, proporcja: Decimal | None) -> None:
    """Spójność prawa do odliczenia z proporcją. Jedno miejsce dla rejestru
    VAT i dla kosztu KPiR (`vat_nieodliczony`)."""
    if prawo_do_odliczenia == "czesciowe":
        if proporcja is None or not (Decimal("0") < proporcja < Decimal("1")):
            raise NieprawidloweDaneError(
                "prawo_do_odliczenia='czesciowe' wymaga 'proporcja' w przedziale "
                "(0, 1) — dla 0 użyj 'brak', dla 1 użyj 'pelne'."
            )
    elif proporcja is not None:
        raise NieprawidloweDaneError(
            "'proporcja' ma sens wyłącznie z prawo_do_odliczenia='czesciowe'."
        )


def vat_nieodliczony(
    vat: Decimal, prawo_do_odliczenia: PrawoDoOdliczenia, proporcja: Decimal | None = None
) -> Decimal:
    """Kwota VAT z faktury, której program NIE odlicza: cała przy `'brak'`,
    reszta po proporcji przy `'czesciowe'` (dla pojazdu art. 86a ust. 1:
    50%), zero przy `'pelne'`.

    Ta sama zaokrąglona kwota, którą `zasilanie_zakup` zostawia poza K_41/
    K_43. Art. 22g ust. 3 ustawy o PIT wlicza ją do wartości początkowej
    środka trwałego, a art. 22d ust. 1 porównuje wartość początkową z progiem.
    Poza środkiem trwałym koszt KPiR czerpi tę samą kwotę: art. 23 ust. 1
    pkt 43 lit. a tiret drugie ustawy o PIT (Dz.U. 2026 poz. 592).
    """
    _waliduj_odliczenie(prawo_do_odliczenia, proporcja)
    kwota = _zaokr(_dec(vat))
    if prawo_do_odliczenia == "pelne":
        return Decimal("0")
    if prawo_do_odliczenia == "brak":
        return kwota
    assert proporcja is not None
    return kwota - _zaokr(kwota * proporcja)


@dataclass(frozen=True)
class DniKursuVatZakupu:
    """Dni, z których bierze się kursy zakupu w walucie (art. 31a ust. 1 i 2 ustawy o VAT
    oraz art. 11a ust. 2 ustawy o PIT)."""

    #: Dzień powstania obowiązku podatkowego (art. 19a ustawy o VAT) z dat faktury.
    obowiazek: date
    #: Dzień, przed którym liczy się kurs VAT: wcześniejszy z obowiązku i wystawienia.
    dzien_powstania: date
    #: Dzień tabeli NBP kursu VAT: ostatni dzień roboczy przed `dzien_powstania`.
    dzien_tabeli_vat: date
    #: Dzień tabeli NBP kursu PIT: ostatni dzień roboczy przed wystawieniem.
    dzien_tabeli_pit: date


def dni_kursu_vat_zakupu(wystawienie: date, wykonanie: date, zaplata: date | None) -> DniKursuVatZakupu:
    """Liczy dni kursów zakupu z dat faktury. Zakup nie jest budowlany, więc obowiązek
    to wcześniejsza z dat wykonania i zapłaty (`data_obowiazku_vat`)."""
    # Nabywca zakupu to nasza firma, podatnik z NIP. Zakup nie jest budowlany (`usluga_budowlana=False`),
    # więc rodzaj nabywcy nie zmienia wyniku; wartość jest tu tylko wymagana przez `data_obowiazku_vat`.
    obowiazek = data_obowiazku_vat(
        wykonanie, wystawienie, usluga_budowlana=False, nabywca_rodzaj_id="nip", data_zaplaty=zaplata
    )
    dzien_powstania = min(obowiazek, wystawienie)
    return DniKursuVatZakupu(
        obowiazek=obowiazek,
        dzien_powstania=dzien_powstania,
        dzien_tabeli_vat=ostatni_dzien_roboczy_przed(dzien_powstania),
        dzien_tabeli_pit=ostatni_dzien_roboczy_przed(wystawienie),
    )


#: Kolumny `faktura_zakupu`, z których liczy się kurs VAT zakupu w walucie.
_KOLUMNY_KURSU_VAT = (
    "id", "numer_faktury", "waluta", "netto", "vat", "data_wystawienia", "data_wykonania",
    "data_zaplaty", "kurs_nbp", "kurs_vat", "data_obowiazku", "tabela_nbp", "tabela_vat", "oryginal_kurs_vat",
)

def _kurs_z_tekstu(tekst: str) -> Decimal:
    """Kurs zapisany w bazie z przecinkiem (`4,3100`) jako liczba."""
    return Decimal(tekst.replace(",", "."))


#: Co czyta data wykonania zakupu: kurs VAT i okres VAT (art. 31a i art. 86 ust. 10 ustawy o VAT).
_CEL_DATY_WYKONANIA_ZAKUPU = "jaki kurs i okres VAT ma zakup (dzień wykonania)"


def data_wykonania_zakupu(
    conn: sqlite3.Connection, faktura_zakupu_id: int, *, wymagaj_xml: bool = True
) -> date:
    """Dzień wykonania zakupu, z którego liczy się kurs VAT i okres VAT. To jedno miejsce odczytu dla obu.

    Zakup z KSeF pobrany przed migracją 0121 ma `data_wykonania` NULL. Dopóki zakup nie jest w księgach, datę
    bierze się z jego XML (P_6, a przy OkresFa jego koniec), bo tak liczy się kurs i okres od początku. XML bez
    P_6 daje dzień wystawienia. Zakup zapisany w księgach zostaje przy dacie wystawienia, bo jego kurs i okres
    są już zapisane w rejestrze i w KPiR. Brak albo zepsuty XML to odmowa, nie domyślna data. Z `wymagaj_xml`
    równym fałsz zostaje dzień wystawienia: tak księguje się zakup z prawem `brak`, który nie wchodzi do JPK."""
    wiersz = conn.execute(
        "SELECT zrodlo, data_wystawienia, data_wykonania FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
    if wiersz[2] is not None:
        return date.fromisoformat(str(wiersz[2]))
    wystawienie = date.fromisoformat(str(wiersz[1]))
    if wiersz[0] != "ksef" or dokumenty_model.zapisany_w_ksiegach(
        conn, encja_typ="faktura_zakupu", encja_id=faktura_zakupu_id
    ):
        return wystawienie
    try:
        wykonanie = faktury_odtworz.data_wykonania_zakupu_z_xml(conn, faktura_zakupu_id, _CEL_DATY_WYKONANIA_ZAKUPU)
    except faktury_odtworz.ZakupXmlError:
        if wymagaj_xml:
            raise
        return wystawienie
    return wystawienie if wykonanie is None else wykonanie


def utrwal_data_wykonania_zakupu(
    conn: sqlite3.Connection, faktura_zakupu_id: int, *, wymagaj_xml: bool = True
) -> None:
    """Zapisuje datę wykonania z XML do starego zakupu z KSeF, zanim cokolwiek zapisze się w księgach.

    Wejścia księgowania (KPiR, dekret, rejestr VAT) wołają to przed pierwszym zapisem. Po nim zakup jest zapisany
    i `data_wykonania_zakupu` czytałby już datę wystawienia, więc kurs i okres w różnych zapisach by się rozjechały.
    Zapis dotyczy tylko kolumny z NULL i tylko zakupu niezapisanego w księgach. XML bez P_6 nic nie zapisuje.
    Brak albo zepsuty XML to odmowa przed każdym zapisem, chyba że `wymagaj_xml` jest fałszem: zakup z prawem
    `brak` nie wchodzi do JPK, więc brak pliku go nie zatrzymuje, a data zostaje pusta."""
    wiersz = conn.execute(
        "SELECT zrodlo, data_wykonania FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if wiersz is None:
        raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
    if wiersz[1] is not None or wiersz[0] != "ksef":
        return
    if dokumenty_model.zapisany_w_ksiegach(conn, encja_typ="faktura_zakupu", encja_id=faktura_zakupu_id):
        return
    try:
        wykonanie = faktury_odtworz.data_wykonania_zakupu_z_xml(conn, faktura_zakupu_id, _CEL_DATY_WYKONANIA_ZAKUPU)
    except faktury_odtworz.ZakupXmlError:
        if wymagaj_xml:
            raise
        return
    if wykonanie is None:
        return
    with transakcja(conn):
        conn.execute(
            "UPDATE faktura_zakupu SET data_wykonania = ? WHERE id = ? AND data_wykonania IS NULL",
            (wykonanie.isoformat(), faktura_zakupu_id),
        )
        dziennik.zapisz(
            conn,
            operacja="zakup_data_wykonania_z_xml",
            encja="faktura_zakupu",
            encja_id=faktura_zakupu_id,
            dane_po={"data_wykonania": wykonanie.isoformat()},
        )


#: Rodzaje korekty zakupu, które przelicza się po kursie faktury pierwotnej (art. 31b ust. 1 ustawy o VAT).
_RODZAJE_KOREKTY_PO_KURSIE_ORYGINALU = ("KOR", "KOR_ROZ")


def opis_braku_oryginalu(kod: str) -> str:
    """Co dokładnie brakuje przy korekcie w walucie, po kodzie `KsiegiError` z `oryginal_korekty_waluty`. Zdanie
    pasuje do komunikatów banków i skrzynki; każdy kod ma inną przyczynę i inną poradę."""
    if kod == "ksiegi.korekta_waluta_bez_xml":
        return "brakuje pliku XML tej korekty"
    if kod == "ksiegi.korekta_waluta_inna_waluta":
        return "faktura pierwotna jest w innej walucie niż korekta"
    return "brakuje faktury pierwotnej tej korekty"


def oryginal_korekty_waluty(conn: sqlite3.Connection, faktura_id: int) -> int | None:
    """Id faktury pierwotnej, po której kursie przelicza się korekta zakupu w walucie obcej, albo `None`.

    `None` znaczy, że tej reguły nie ma: faktura w PLN, rodzaj inny niż KOR i KOR_ROZ, albo korekta zbiorcza
    z kilkoma oryginałami (art. 31b ust. 2 ustawy o VAT), która dalej liczy się po własnym kursie. Pojedynczy
    oryginał znany w programie w tej samej walucie daje jego id. Pusta lista, brak numeru KSeF, nieznany numer
    albo inna waluta to odmowa: kursu nie ma skąd wziąć, a program go nie zgaduje."""
    wiersz = conn.execute(
        "SELECT numer_faktury, waluta, rodzaj_faktury FROM faktura_zakupu WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None:
        raise VatJpkError(f"Brak faktury zakupu id={faktura_id}", kod="rejestr_vat.faktura_nieznana")
    numer, waluta, rodzaj = wiersz
    if waluta == "PLN" or rodzaj not in _RODZAJE_KOREKTY_PO_KURSIE_ORYGINALU:
        return None
    try:
        numery = faktury_odtworz.nr_ksef_korygowanych_zakupu(conn, faktura_id)
    except faktury_odtworz.ZakupXmlError as blad:
        raise KsiegiError(
            f"Korekta {numer} w walucie {waluta} przelicza się po kursie faktury pierwotnej (art. 31b ust. 1 ustawy o VAT), "
            "a program nie ma jej pliku XML z KSeF albo plik się nie czyta, więc nie wie, która faktura jest pierwotna. "
            "Nic nie zostało zapisane. Pobierz XML tej korekty z KSeF i zaksięguj ją ponownie.",
            kod="ksiegi.korekta_waluta_bez_xml",
        ) from blad
    if len(numery) > 1:
        return None
    if not numery or numery[0] is None:
        raise KsiegiError(
            f"Korekta {numer} w walucie {waluta} nie wskazuje w XML numeru KSeF faktury pierwotnej, więc program nie "
            "zna jej kursu. Nic nie zostało zapisane. Gdy faktury pierwotnej nie ma w programie, wpisz kurs z tabeli NBP "
            "poleceniem `kurs oryginal-korekty`.",
            kod="ksiegi.korekta_waluta_bez_oryginalu",
        )
    nr_ksef = numery[0]
    oryginal = conn.execute(
        "SELECT id, waluta, numer_faktury FROM faktura_zakupu WHERE nr_ksef = ?", (nr_ksef,)
    ).fetchone()
    if oryginal is None:
        raise KsiegiError(
            f"Korekta {numer} w walucie {waluta} przelicza się po kursie faktury pierwotnej {nr_ksef} (art. 31b ust. 1 "
            "ustawy o VAT), a program jej nie zna. Nic nie zostało zapisane. Pobierz fakturę pierwotną z KSeF i zaksięguj ją "
            "przed korektą. Gdy nie da się jej mieć w programie, wpisz kurs z tabeli NBP poleceniem `kurs oryginal-korekty`. "
            "Spółka prowadząca księgi może zapisać korektę dekretem ręcznym (`ksiegi dekret ksieguj`), który nie zasila "
            "rejestru VAT.",
            kod="ksiegi.korekta_waluta_bez_oryginalu",
        )
    if oryginal[1] != waluta:
        raise KsiegiError(
            f"Korekta {numer} jest w walucie {waluta}, a jej faktura pierwotna {oryginal[2]} w walucie {oryginal[1]}. "
            "Korekta przelicza się po kursie faktury pierwotnej w tej samej walucie, więc program jej nie "
            "przeliczy. Nic nie zostało zapisane.",
            kod="ksiegi.korekta_waluta_inna_waluta",
        )
    return int(oryginal[0])


def korekty_srodka_w_zlotych(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    do_roku: int | None = None,
    do_dnia: date | None = None,
    do_okresu: str | None = None,
) -> tuple[Decimal, Decimal]:
    """(netto, VAT) w złotych korekt zaksięgowanych do środka z tej faktury: KOR i KOR_ROZ ze znacznikiem środka w rejestrze,
    które w XML wskazują jej numer KSeF. Wiersz korekty nie jest osobnym środkiem: jego kwoty wchodzą do wartości
    początkowej i VAT oryginału (art. 22g ust. 3 ustawy o PIT, art. 91 ust. 1 ustawy o VAT). Faktura bez numeru KSeF nie ma
    korekt w tej drodze.

    `do_roku` ogranicza korekty do okresu rejestru do końca tego roku (wyliczenie K_44 za rok): korekta z późniejszego roku
    nie zmienia wartości za rok wcześniejszy. `None` to wszystkie korekty (bieżąca wartość środka). Korekta bez pliku XML
    odmawia, bo bez XML nie wiadomo, któremu środkowi służy. `do_okresu` (`RRRR-MM`) bierze korekty z okresem rejestru
    do tego okresu włącznie: jednorazowa korekta do 15 000 zł i pojazd liczą VAT do okresu zmiany, nie do końca roku.
    `do_dnia` bierze korekty wpłynięte do tego dnia
    (przyjęcie środka, art. 91 ust. 7a): korekta późniejsza nie zmienia wartości, z którą przyjęto środek."""
    netto = vat = Decimal("0")
    nr_ksef = conn.execute("SELECT nr_ksef FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()[0]
    if nr_ksef is None:
        return netto, vat
    kandydaci = conn.execute(
        "SELECT f.id, r.okres, f.sciezka_xml, r.data_wplywu, f.numer_faktury FROM faktura_zakupu f "
        "JOIN rejestr_vat_zakup r ON r.faktura_zakupu_id = f.id "
        "WHERE f.rodzaj_faktury IN ('KOR', 'KOR_ROZ') AND r.srodek_trwaly = 1 AND r.anulowany_powod IS NULL "
        "AND f.anulowany_powod IS NULL AND f.id <> ? ORDER BY f.id",
        (faktura_zakupu_id,),
    ).fetchall()
    for korekta_id, okres, sciezka, wplyw, numer in kandydaci:
        if do_roku is not None and int(okres[:4]) > do_roku:
            continue
        if do_okresu is not None and str(okres) > do_okresu:
            continue
        if do_dnia is not None and str(wplyw)[:10] > do_dnia.isoformat():
            continue
        if not sciezka or not Path(sciezka).is_file():
            raise faktury_odtworz.ZakupXmlError(
                f"Korekta środka id={korekta_id} (numer {numer}) nie ma pliku XML, więc nie wiadomo, który środek koryguje. "
                "Pobierz XML tej korekty z KSeF.",
                kod="faktury.zakup_bez_xml",
            )
        if nr_ksef in faktury_odtworz.korygowane_zakupu_z_xml(conn, int(korekta_id)):
            netto_korekty, vat_korekty = netto_i_vat_zakupu_pln(conn, int(korekta_id))
            netto += netto_korekty
            vat += vat_korekty
    return netto, vat


@dataclass(frozen=True)
class KursKorekty:
    """Kursy, po których przelicza się korekta zakupu w walucie obcej (art. 31b ust. 1 ustawy o VAT): kurs PIT z
    `kurs_nbp` i jego tabela, kurs VAT z dnia obowiązku faktury pierwotnej (art. 31a) i tabela tego kursu, oraz netto
    korekty w złotych, które wchodzi do kosztu, rejestru VAT i różnic kursowych."""

    kurs_pit: str
    tabela_pit: str
    kurs_vat: str
    tabela_vat: str
    data_kursu_vat: date
    netto_pln: Decimal


#: Kod odmowy, gdy korekta w walucie nie ma faktury pierwotnej w programie. Tylko po nim wpis człowieka zastępuje odmowę.
KOD_KOREKTA_BEZ_ORYGINALU = "ksiegi.korekta_waluta_bez_oryginalu"


def kurs_korekty_z_wpisu(conn: sqlite3.Connection, korekta_id: int, wpisany: KursOryginaluWpisany) -> KursKorekty:
    """Kursy korekty z wpisu człowieka, gdy oryginału nie ma w programie: netto w złotych liczone po kursie PIT z
    wpisu (jak koszt w KPiR). Kurs VAT i jego dzień bierze się z wpisu. Tylko odczyt, zapis robi wołający."""
    netto_korekty = Decimal(str(conn.execute("SELECT netto FROM faktura_zakupu WHERE id = ?", (korekta_id,)).fetchone()[0]))
    kurs_pit = Decimal(wpisany.kurs_pit.replace(",", "."))
    return KursKorekty(
        kurs_pit=wpisany.kurs_pit,
        tabela_pit=wpisany.tabela_pit,
        kurs_vat=wpisany.kurs_vat,
        tabela_vat=wpisany.tabela_vat,
        data_kursu_vat=date.fromisoformat(wpisany.data_kursu),
        netto_pln=przelicz_na_zlote(netto_korekty, kurs_pit),
    )


def kurs_korekty_z_oryginalu(conn: sqlite3.Connection, korekta_id: int) -> KursKorekty | None:
    """Kursy korekty w walucie z fakturą pierwotną w programie, albo `None`, gdy tej reguły nie ma (patrz
    `oryginal_korekty_waluty`). Kurs PIT i jego tabela są z faktury pierwotnej; brak kursu PIT to odmowa z jej numerem.
    Kurs VAT liczy `kurs_vat_zakupu` dla faktury pierwotnej, czyli z kursu VAT zapisanego albo z dnia obowiązku."""
    try:
        oryginal_id = oryginal_korekty_waluty(conn, korekta_id)
    except KsiegiError as blad:
        # Brak oryginału w programie to nie odmowa tej funkcji: decyduje, czy jest wpis człowieka. Inne odmowy zostają.
        if blad.kod == KOD_KOREKTA_BEZ_ORYGINALU:
            return None
        raise
    if oryginal_id is None:
        return None
    oryginal = dict(
        zip(
            _KOLUMNY_KURSU_VAT,
            conn.execute(
                f"SELECT {', '.join(_KOLUMNY_KURSU_VAT)} FROM faktura_zakupu WHERE id = ?", (oryginal_id,)
            ).fetchone(),
        )
    )
    if oryginal["kurs_nbp"] is None:
        raise VatJpkError(
            f"Faktura pierwotna {oryginal['numer_faktury']} (id {oryginal_id}) nie ma kursu NBP, a korekta w walucie "
            "przelicza się po jej kursie (art. 31b ust. 1 ustawy o VAT). Uzupełnij kurs poleceniem "
            f"`kurs uzupelnij --faktura {oryginal_id} --z-nbp`.",
            kod="rejestr_vat.kurs_vat_brak",
        )
    kurs_vat = kurs_vat_zakupu(conn, oryginal)
    wystawienie = date.fromisoformat(str(oryginal["data_wystawienia"]))
    wykonanie = data_wykonania_zakupu(conn, oryginal_id)
    zaplata = date.fromisoformat(str(oryginal["data_zaplaty"])) if oryginal["data_zaplaty"] else None
    dni = dni_kursu_vat_zakupu(wystawienie, wykonanie, zaplata)
    netto_korekty = Decimal(str(conn.execute("SELECT netto FROM faktura_zakupu WHERE id = ?", (korekta_id,)).fetchone()[0]))
    kurs_pit = str(oryginal["kurs_nbp"])
    return KursKorekty(
        kurs_pit=kurs_pit,
        tabela_pit=str(oryginal["tabela_nbp"]),
        kurs_vat=str(kurs_vat),
        tabela_vat=str(oryginal["tabela_vat"] if dni.dzien_tabeli_vat != dni.dzien_tabeli_pit else oryginal["tabela_nbp"]),
        data_kursu_vat=dni.dzien_tabeli_vat,
        netto_pln=przelicz_na_zlote(netto_korekty, Decimal(kurs_pit.replace(",", "."))),
    )


def zapisz_kurs_korekty(conn: sqlite3.Connection, korekta_id: int, kurs: KursKorekty) -> None:
    """Zapisuje na korekcie kursy faktury pierwotnej: kolumny `oryginal_*` (migracja 0501) oraz netto w złotych i kurs
    NBP z tabelą, czyli wartości, po których liczy się koszt, rejestr VAT, różnice kursowe i przeliczenie zapłat.
    Wołający robi to w tej samej transakcji co zapis wiersza rejestru VAT albo księgowanie."""
    conn.execute(
        "UPDATE faktura_zakupu SET oryginal_kurs_pit = ?, oryginal_tabela_pit = ?, oryginal_kurs_vat = ?, "
        "oryginal_tabela_vat = ?, oryginal_data_kursu = ?, netto_pln = ?, kurs_nbp = ?, tabela_nbp = ? WHERE id = ?",
        (
            kurs.kurs_pit, kurs.tabela_pit, kurs.kurs_vat, kurs.tabela_vat, kurs.data_kursu_vat.isoformat(),
            str(kurs.netto_pln), kurs.kurs_pit, kurs.tabela_pit, korekta_id,
        ),
    )


def rozbieznosc_wpisu_z_programem(
    conn: sqlite3.Connection, faktura_zakupu_id: int
) -> tuple[str, KursOryginaluWpisany, Decimal, Decimal] | None:
    """Czy wpis człowieka różni się od kursu oryginału z programu. Zwraca (zdanie, wpis, kurs PIT, kurs VAT) albo
    `None`, gdy wpisu nie ma, oryginału w programie nie ma, albo kursy są te same. Tylko odczyt."""
    wpisany = wpisany_kurs_oryginalu(conn, faktura_zakupu_id)
    if wpisany is None:
        return None
    try:
        oryginal = oryginal_korekty_waluty(conn, faktura_zakupu_id)
    except KsiegiError:
        return None
    if oryginal is None:
        return None
    kurs_pit, kurs_vat = _kursy_oryginalu_z_programu(conn, faktura_zakupu_id, oryginal)
    if Decimal(wpisany.kurs_pit.replace(",", ".")) == kurs_pit and Decimal(wpisany.kurs_vat.replace(",", ".")) == kurs_vat:
        return None
    zdanie = (
        f"Wpisany ręcznie kurs faktury pierwotnej (PIT {wpisany.kurs_pit}, VAT {wpisany.kurs_vat}) różni się od kursu "
        f"z programu (PIT {kurs_pit}, VAT {kurs_vat}). Zaksięgowano po kursie z programu."
    )
    return zdanie, wpisany, kurs_pit, kurs_vat


def zapisz_rozbieznosc_wpisu_z_programem(conn: sqlite3.Connection, faktura_zakupu_id: int) -> str | None:
    """Zapisuje w dzienniku rozbieżność wpisu człowieka z programem (`kurs_oryginalu_korekty_rozny_od_wpisu`) i zwraca
    zdanie dla wyniku. `None`, gdy rozbieżności nie ma."""
    rozbieznosc = rozbieznosc_wpisu_z_programem(conn, faktura_zakupu_id)
    if rozbieznosc is None:
        return None
    zdanie, wpisany, kurs_pit, kurs_vat = rozbieznosc
    dziennik.zapisz(
        conn,
        operacja="kurs_oryginalu_korekty_rozny_od_wpisu",
        encja="faktura_zakupu",
        encja_id=faktura_zakupu_id,
        dane_przed=None,
        dane_po={
            "wpisany_pit": wpisany.kurs_pit,
            "wpisany_vat": wpisany.kurs_vat,
            "program_pit": str(kurs_pit),
            "program_vat": str(kurs_vat),
        },
    )
    return zdanie


def _kursy_oryginalu_z_programu(conn: sqlite3.Connection, korekta_id: int, oryginal_id: int) -> tuple[Decimal, Decimal]:
    """Kurs PIT i kurs VAT faktury pierwotnej z programu, tak jak liczy je `kurs_korekty_z_oryginalu` dla korekty."""
    kurs = kurs_korekty_z_oryginalu(conn, korekta_id)
    if kurs is None:
        raise VatJpkError(
            f"Faktura pierwotna {oryginal_id} nie ma kursu, z którego liczy się korekta.", kod="rejestr_vat.kurs_vat_brak"
        )
    return Decimal(kurs.kurs_pit.replace(",", ".")), Decimal(kurs.kurs_vat.replace(",", "."))


def _zapisz_kurs_korekty_przed_rejestrem(conn: sqlite3.Connection, faktura_zakupu_id: int) -> None:
    """Korekta w walucie z fakturą pierwotną w programie dostaje kurs tej faktury przed zapisem wiersza rejestru VAT.
    Od tego zależą K_40 do K_43 i późniejsze odczyty wartości środka. Kurs zapisany wcześniej (księgowanie w KPiR albo
    dekret spółki) zostaje bez zmian, a korekta bez faktury pierwotnej w programie liczy się po własnym kursie."""
    zapisany = conn.execute(
        "SELECT oryginal_kurs_vat FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()[0]
    # Wiersz rejestru albo żywy dekret (spółka) znaczy, że kurs korekty już zapisano i nie wolno go przeliczyć.
    zapisany_w_ksiegach = conn.execute(
        "SELECT 1 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ? "
        "UNION ALL SELECT 1 FROM dekret AS d JOIN dokument AS k ON k.id = d.dokument_id "
        "WHERE k.encja_typ = 'faktura_zakupu' AND k.encja_id = ? AND d.storno_do_dekretu_id IS NULL "
        "AND d.status IN ('roboczy', 'zatwierdzony') LIMIT 1",
        (faktura_zakupu_id, faktura_zakupu_id),
    ).fetchone() is not None
    if zapisany is not None and zapisany_w_ksiegach:
        return
    kurs = kurs_korekty_z_oryginalu(conn, faktura_zakupu_id)
    if kurs is not None:
        zapisz_kurs_korekty(conn, faktura_zakupu_id, kurs)


@dataclass(frozen=True)
class KursOryginaluWpisany:
    """Kurs faktury pierwotnej spoza programu, wpisany przez człowieka z tabeli NBP (`kurs oryginal-korekty`).
    Wartości są napisami tak jak w `faktura_zakupu`, z kropką jako separatorem."""

    kurs_pit: str
    tabela_pit: str
    kurs_vat: str
    tabela_vat: str
    data_kursu: str


def wpisany_kurs_oryginalu(conn: sqlite3.Connection, faktura_id: int) -> KursOryginaluWpisany | None:
    """Kurs wpisany przez człowieka dla korekty, `None` gdy wpisu nie ma. Wpis to wszystkie pięć kolumn `oryginal_*`."""
    wiersz = conn.execute(
        "SELECT oryginal_kurs_pit, oryginal_tabela_pit, oryginal_kurs_vat, oryginal_tabela_vat, oryginal_data_kursu "
        "FROM faktura_zakupu WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if wiersz is None or any(wartosc is None for wartosc in wiersz):
        return None
    kurs_pit, tabela_pit, kurs_vat, tabela_vat, data_kursu = (str(wartosc) for wartosc in wiersz)
    return KursOryginaluWpisany(
        kurs_pit=kurs_pit, tabela_pit=tabela_pit, kurs_vat=kurs_vat, tabela_vat=tabela_vat, data_kursu=data_kursu
    )


def wpisany_kurs_oryginalu_lub_odmowa(
    conn: sqlite3.Connection, faktura_id: int, blad: KsiegiError
) -> KursOryginaluWpisany:
    """Kurs wpisany przez człowieka zamiast odmowy `blad`. Każda inna odmowa zostaje odmową, a brak wpisu też:
    program nie zgaduje kursu."""
    if blad.kod != KOD_KOREKTA_BEZ_ORYGINALU:
        raise blad
    wpisany = wpisany_kurs_oryginalu(conn, faktura_id)
    if wpisany is None:
        raise blad
    return wpisany


def kurs_vat_zakupu(conn: sqlite3.Connection, faktura: dict[str, str | None]) -> Decimal:
    """Kurs, którym przelicza się netto i VAT faktury zakupu w walucie na złote dla rejestru VAT.

    Korekta z oryginałem w programie bierze kurs VAT oryginału (art. 31b ust. 1 ustawy o VAT), a nie własny.
    Art. 31a ustawy o VAT: kurs ostatniego dnia roboczego przed dniem powstania obowiązku
    (albo wystawienia, gdy wcześniej). Gdy ten dzień tabeli to dzień kursu PIT, bierze się
    kurs PIT z `kurs_nbp`. Gdy różni się, potrzebny jest kurs VAT zapisany w `kurs_vat`, a
    jego dzień obowiązku (`data_obowiazku`) musi być ten, który wyliczają daty faktury, bo
    zapłata mogła go przesunąć. Brak takiego kursu to odmowa; program nie zgaduje kursu."""
    # Korekta już w rejestrze liczy się po kursie zapisanym wtedy, jak przed zmianą. Niezaksięgowana najpierw szuka
    # oryginału w programie: to on wygrywa z wpisem człowieka. Wpis człowieka wchodzi tylko, gdy oryginału nie ma.
    zaksiegowana = conn.execute(
        "SELECT 1 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (int(str(faktura["id"])),)
    ).fetchone() is not None
    if zaksiegowana and faktura.get("oryginal_kurs_vat") is not None:
        return _kurs_z_tekstu(str(faktura["oryginal_kurs_vat"]))
    try:
        oryginal = None if zaksiegowana else oryginal_korekty_waluty(conn, int(str(faktura["id"])))
    except KsiegiError as blad:
        # Oryginał spoza programu: kurs VAT wpisuje człowiek (`kurs oryginal-korekty`); brak wpisu zostaje odmową.
        return _kurs_z_tekstu(wpisany_kurs_oryginalu_lub_odmowa(conn, int(str(faktura["id"])), blad).kurs_vat)
    if oryginal is not None:
        wiersz_oryginalu = conn.execute(
            f"SELECT {', '.join(_KOLUMNY_KURSU_VAT)} FROM faktura_zakupu WHERE id = ?", (oryginal,)
        ).fetchone()
        try:
            return kurs_vat_zakupu(conn, dict(zip(_KOLUMNY_KURSU_VAT, wiersz_oryginalu)))
        except VatJpkError as blad:
            if blad.kod != "rejestr_vat.kurs_vat_brak":
                raise
            raise VatJpkError(
                f"Korekta {faktura['numer_faktury']} w walucie {faktura['waluta']} przelicza się po kursie faktury "
                f"pierwotnej, a ta nie ma kursu VAT. {blad}",
                kod="rejestr_vat.kurs_vat_brak",
            ) from blad
    wystawienie = date.fromisoformat(str(faktura["data_wystawienia"]))
    wykonanie = data_wykonania_zakupu(conn, int(str(faktura["id"])))
    zaplata = date.fromisoformat(str(faktura["data_zaplaty"])) if faktura["data_zaplaty"] else None
    dni = dni_kursu_vat_zakupu(wystawienie, wykonanie, zaplata)
    if dni.dzien_tabeli_vat == dni.dzien_tabeli_pit:
        if faktura["kurs_nbp"] is None:
            raise VatJpkError(
                f"Faktura zakupu {faktura['numer_faktury']} w walucie {faktura['waluta']} nie ma kursu NBP "
                f"z dnia {dni.dzien_tabeli_pit.isoformat()}, a z niego liczy się także VAT (art. 31a ustawy "
                "o VAT). Program nie zgaduje kursu: uzupełnij go poleceniem "
                f"`kurs uzupelnij --faktura {faktura['id']} --z-nbp`.",
                kod="rejestr_vat.kurs_vat_brak",
            )
        return _kurs_z_tekstu(str(faktura["kurs_nbp"]))
    if faktura["kurs_vat"] is None or faktura["data_obowiazku"] != dni.obowiazek.isoformat():
        raise VatJpkError(
            f"Faktura zakupu {faktura['numer_faktury']} w walucie {faktura['waluta']} ma dzień obowiązku "
            f"{dni.obowiazek.isoformat()}, a jej kurs VAT (art. 31a ustawy o VAT) z tabeli z dnia "
            f"{dni.dzien_tabeli_vat.isoformat()} nie jest zapisany, a kurs PIT jest z innego dnia. "
            "Rejestr VAT nie przyjmie zakupu w złotych po innym kursie. Uzupełnij kurs poleceniem "
            f"`kurs uzupelnij --faktura {faktura['id']} --z-nbp`.",
            kod="rejestr_vat.kurs_vat_brak",
        )
    return _kurs_z_tekstu(str(faktura["kurs_vat"]))


@dataclass(frozen=True)
class StanRR:
    """Wartości faktury VAT RR obowiązujące po korektach: netto, zwrot (VAT) i brutto."""

    netto: Decimal
    zwrot: Decimal
    brutto: Decimal


def stan_biezacy_rr(conn: sqlite3.Connection, faktura_rr_id: int) -> StanRR:
    """Stan bieżący faktury RR. Faktura pierwotna nie zmienia się po korekcie (wydruk pokazuje wystawienie),
    więc wartości po korektach są w ostatniej korekcie (najwyższe id z `korygowana_id`). Bez korekty to sama
    faktura. Zapłata, kolejna korekta, cofnięcie zapłaty, lista, JPK i VAT nieodliczony biorą stąd, a nie z
    wiersza `faktura_zakupu`, który powstał przy wystawieniu."""
    netto, zwrot, brutto = conn.execute(
        "SELECT wartosc_netto, kwota_zwrotu, wartosc_brutto FROM faktura_rr "
        "WHERE id = COALESCE((SELECT MAX(id) FROM faktura_rr WHERE korygowana_id = ?), ?)",
        (faktura_rr_id, faktura_rr_id),
    ).fetchone()
    return StanRR(netto=Decimal(str(netto)), zwrot=Decimal(str(zwrot)), brutto=Decimal(str(brutto)))


def _stan_biezacy_rr_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> StanRR | None:
    """Stan bieżący faktury VAT RR (po wszystkich korektach), gdy `faktura_zakupu_id` jest jej wystawieniem; `None`
    dla zwykłej faktury zakupu."""
    wiersz = conn.execute(
        "SELECT id FROM faktura_rr WHERE faktura_zakupu_wystawienia_id = ?", (faktura_zakupu_id,)
    ).fetchone()
    return None if wiersz is None else stan_biezacy_rr(conn, int(wiersz[0]))


def stan_rr_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> StanRR | None:
    """Wiersz `faktura_zakupu` faktury VAT RR, gdy `faktura_zakupu_id` jest jej wystawieniem; `None` dla zwykłej
    faktury zakupu.

    Lista zakupów, CSV, JPK i VAT w zwolnieniu czytają ten stan. Różnicę korekty po zapłacie z odliczeniem niesie
    dopiero wiersz VATRRK, który powstaje przy `rozlicz_korekte` (zwrot albo dopłata w okresie przepływu, art. 116
    ust. 6a pkt 1 i ust. 6b ustawy o VAT). Dlatego przy zapłacie z odliczeniem wiersz wystawienia odejmuje różnicę
    każdej korekty po zapłacie, nierozliczonej też, bo jej zwrot jeszcze nie zmniejszył odliczenia. Suma wiersza i
    VATRRK daje stan bieżący dopiero po rozliczeniu. Korekta przed zapłatą nie jest po zapłacie, więc wchodzi do wiersza wystawienia.
    Korekta po zapłacie, która nie zmienia kwoty zwrotu, nie ma wiersza VATRRK i nic do rozliczenia, więc nie jest
    odejmowana: jej różnica zostaje w wierszu wystawienia.

    Bez prawa do odliczenia zwrot idzie w KPiR od razu, więc wiersz wystawienia niesie stan bieżący. Wyjątkiem jest
    dopłata, która po rozliczeniu daje odliczenie: ma własny wiersz VATRRK (`rozliczenie_zakup_id`), więc tylko jej
    różnica jest odejmowana."""
    wiersz = conn.execute(
        "SELECT id, ma_prawo_odliczenia FROM faktura_rr WHERE faktura_zakupu_wystawienia_id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if wiersz is None:
        return None
    rr_id = int(wiersz[0])
    z_odliczeniem = wiersz[1] == 1
    biezacy = stan_biezacy_rr(conn, rr_id)
    netto, zwrot = biezacy.netto, biezacy.zwrot
    for netto_po, netto_przed, zwrot_po, zwrot_przed, rozliczenie_zakup_id in conn.execute(
        "SELECT wartosc_netto, wartosc_netto_przed, kwota_zwrotu, kwota_zwrotu_przed, rozliczenie_zakup_id "
        "FROM faktura_rr WHERE korygowana_id = ? AND rodzaj = 'korekta' AND po_zaplacie = 1",
        (rr_id,),
    ).fetchall():
        if not z_odliczeniem and rozliczenie_zakup_id is None:
            continue
        zmiana_zwrotu = Decimal(str(zwrot_po)) - Decimal(str(zwrot_przed))
        if zmiana_zwrotu == 0:
            continue
        netto -= Decimal(str(netto_po)) - Decimal(str(netto_przed))
        zwrot -= zmiana_zwrotu
    return StanRR(netto=netto, zwrot=zwrot, brutto=netto + zwrot)


def kwoty_nalezne_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> tuple[Decimal, Decimal, Decimal]:
    """(netto, VAT, brutto), które faktura zakupu ma należeć po wszystkich korektach. To czytają bank, prognoza
    gotówki, próg kontrahentów i próg MPP. Faktura VAT RR daje stan bieżący (ostatnia korekta, także ta bez
    przepływu), a zwykła faktura zapisane kwoty. Wiersz `faktura_zakupu` RR jest z wystawienia i nie nadaje się do tego."""
    stan = _stan_biezacy_rr_zakupu(conn, faktura_zakupu_id)
    if stan is not None:
        return stan.netto, stan.zwrot, stan.brutto
    wiersz = conn.execute(
        "SELECT netto, vat, brutto FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if wiersz is None:
        raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
    return Decimal(str(wiersz[0])), Decimal(str(wiersz[1])), Decimal(str(wiersz[2]))


def brutto_nalezne_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> Decimal:
    """Brutto należne faktury zakupu po korektach, patrz `kwoty_nalezne_zakupu`."""
    return kwoty_nalezne_zakupu(conn, faktura_zakupu_id)[2]


def kwota_wiersza_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> Decimal:
    """Brutto, które bank i prognoza gotówki czytają jako należność faktury zakupu.

    Wiersz wystawienia faktury VAT RR daje kwotę z chwili zapłaty (`stan_rr_zakupu`): różnice korekt po zapłacie
    wchodzą do sumy dopiero przez wiersz VATRRK po rozliczeniu, więc nie liczą się dwa razy. Przelew z wyciągu jest
    płatnością sprzed korekty, więc dopasowanie idzie po tej kwocie. Pozostałe faktury: brutto po korektach."""
    stan = stan_rr_zakupu(conn, faktura_zakupu_id)
    if stan is not None:
        return stan.brutto
    # Zwykła faktura zakupu: `stan_rr_zakupu` już wie, że nie ma wiersza VAT RR, więc brutto idzie wprost z faktury.
    wiersz = conn.execute("SELECT brutto FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()
    if wiersz is None:
        raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
    return Decimal(str(wiersz[0]))


def kwoty_zakupu_pln(conn: sqlite3.Connection, faktura_zakupu_id: int) -> tuple[Decimal, Decimal]:
    """(netto, VAT) faktury zakupu w złotych dla rejestru VAT i dla VAT nieodliczonego w KPiR.

    PLN bez przeliczenia. Waluta obca: oba kwoty po kursie VAT (`kurs_vat_zakupu`), także
    netto, bo art. 31a dotyczy podstawy i podatku. Brak kursu to odmowa przed każdym zapisem.
    Faktura VAT RR (zawsze w PLN) daje stan bieżący po korektach."""
    stan = _stan_biezacy_rr_zakupu(conn, faktura_zakupu_id)
    if stan is not None:
        return stan.netto, stan.zwrot
    kursor = conn.execute(
        f"SELECT {', '.join(_KOLUMNY_KURSU_VAT)} FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    )
    wiersz = kursor.fetchone()
    if wiersz is None:
        raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
    faktura = dict(zip(_KOLUMNY_KURSU_VAT, wiersz))
    netto, vat = Decimal(str(faktura["netto"])), Decimal(str(faktura["vat"]))
    if faktura["waluta"] == "PLN":
        return netto, vat
    kurs = kurs_vat_zakupu(conn, faktura)
    return przelicz_na_pln(netto, kurs), przelicz_na_pln(vat, kurs)


def netto_i_vat_zakupu_pln(conn: sqlite3.Connection, faktura_zakupu_id: int) -> tuple[Decimal, Decimal]:
    """(netto, VAT) faktury zakupu w złotych dla wartości środka trwałego i progów (art. 22g ust. 3
    PIT, art. 91 ust. 7a ustawy o VAT). Netto idzie po kursie PIT (`netto_pln`), VAT po kursie VAT
    (`kwoty_zakupu_pln`), tak jak koszt KPiR i rejestr. Faktura KSeF w PLN bez przeliczenia.
    Import usług spoza KSeF: netto i podatek importu już w złotych, a polski VAT sprzedawcy dolicza się do netto,
    gdy wybrano go do kosztów. Brak kursu PIT to odmowa.
    Faktura VAT RR (`poza_ksef` bez podatku importu) daje stan bieżący po korektach: netto i zwrot."""
    stan = _stan_biezacy_rr_zakupu(conn, faktura_zakupu_id)
    if stan is not None:
        return stan.netto, stan.zwrot
    wiersz = conn.execute(
        "SELECT zrodlo, waluta, netto, vat, netto_pln, podatek_import_pln, vat_obcy_pln, vat_obcy_do_kosztow "
        "FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
    zrodlo, waluta, netto, vat, netto_pln, podatek_importu, vat_obcy, vat_obcy_do_kosztow = wiersz
    if zrodlo == "poza_ksef":
        if netto_pln is None:
            raise VatJpkError(
                f"Faktura zakupu id={faktura_zakupu_id} nie ma netto w złotych (kurs NBP z dnia przed wystawieniem).",
                kod="kpir.brak_kursu_nbp",
            )
        podatek = Decimal(str(podatek_importu)) if podatek_importu is not None else Decimal("0")
        netto_zakupu = Decimal(str(netto_pln))
        if vat_obcy_do_kosztow:
            # Polski VAT sprzedawcy wybrany do kosztów jest częścią kwoty należnej zbywcy, czyli ceny nabycia
            # (art. 22g ust. 3 PIT), tak jak w koszcie KPiR (`kpir.model`).
            netto_zakupu += Decimal(str(vat_obcy))
        return netto_zakupu, podatek
    if waluta == "PLN":
        return Decimal(str(netto)), Decimal(str(vat))
    if netto_pln is None:
        raise VatJpkError(
            f"Faktura KSeF {faktura_zakupu_id} w walucie {waluta} nie ma kursu NBP z dnia przed wystawieniem, "
            "więc netto w złotych nie jest znane. Program nie zgaduje kursu.",
            kod="kpir.brak_kursu_nbp",
        )
    _, vat_pln = kwoty_zakupu_pln(conn, faktura_zakupu_id)
    return Decimal(str(netto_pln)), vat_pln


def kurs_vat_brakuje(conn: sqlite3.Connection, faktura: Mapping[str, object] | sqlite3.Row) -> bool:
    """Czy faktura zakupu w walucie potrzebuje kursu VAT (art. 31a ustawy o VAT) i go nie ma.
    Gdy dzień tabeli VAT to dzień tabeli PIT, kurs VAT to kurs PIT i nic nie brakuje. Gdy różni się,
    kurs VAT musi być zapisany dla dnia obowiązku, który wyliczają daty faktury (zapłata go przesuwa)."""
    wystawienie = date.fromisoformat(str(faktura["data_wystawienia"]))
    wykonanie = data_wykonania_zakupu(conn, int(str(faktura["id"])))
    zaplata = date.fromisoformat(str(faktura["data_zaplaty"])) if faktura["data_zaplaty"] else None
    dni = dni_kursu_vat_zakupu(wystawienie, wykonanie, zaplata)
    if dni.dzien_tabeli_vat == dni.dzien_tabeli_pit:
        return False
    return faktura["kurs_vat"] is None or faktura["data_obowiazku"] != dni.obowiazek.isoformat()


def zakup_kurs_mozna_poprawic(conn: sqlite3.Connection, faktura_zakupu_id: int) -> bool:
    """Czy zapisany kurs zakupu w walucie wolno poprawić ręcznie. Kurs wszedł do rozliczeń, gdy faktura jest
    zaksięgowana (status albo czynny dekret), ma wiersz rejestru VAT (zostaje też po storno dekretu) albo ma
    różnicę kursową zapłaty. Wtedy poprawka rozjechałaby KPiR, rejestr i JPK, więc program odmawia."""
    wiersz = conn.execute(
        """
        SELECT f.status_ksiegowania,
               EXISTS (
                   SELECT 1
                     FROM dokument AS dk
                     JOIN dekret AS d ON d.dokument_id = dk.id
                    WHERE dk.encja_typ = 'faktura_zakupu'
                      AND dk.encja_id = f.id
                      AND d.storno_do_dekretu_id IS NULL
                      AND d.status IN ('roboczy', 'zatwierdzony')
               ) AS ma_dekret,
               EXISTS (SELECT 1 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = f.id) AS ma_rejestr,
               EXISTS (SELECT 1 FROM roznica_kursowa WHERE faktura_zakupu_id = f.id) AS ma_roznice
          FROM faktura_zakupu AS f
         WHERE f.id = ?
        """,
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
    zaksiegowana = wiersz[0] == "zaksiegowana" or bool(wiersz[1]) or bool(wiersz[2]) or bool(wiersz[3])
    return not zaksiegowana


def _odmow_przy_sprzecznym_wierszu(
    wiersz: sqlite3.Row,
    faktura_zakupu_id: int,
    prawo_do_odliczenia: PrawoDoOdliczenia,
    proporcja: Decimal | None,
    srodek_trwaly: bool,
    oczekiwane_k: dict[str, Decimal | None],
    podstawa_czesciowego: str | None,
    *,
    kasowa: bool,
    dostawca_kasowy: bool,
) -> None:
    """Wiersz rejestru VAT zakupu już istnieje, a JPK i KPiR liczą z jego prawa, proporcji, znacznika
    środka trwałego i kwot K. Sprzeczny argument to odmowa: samo zwrócenie id cicho zostawiałoby 222 i K_43
    w rozjeździe, a program pisałby, że rejestr zasilono."""
    proporcja_w_wierszu = (
        None if wiersz["proporcja_odliczenia"] is None else Decimal(str(wiersz["proporcja_odliczenia"]))
    )
    srodek_w_wierszu = bool(wiersz["srodek_trwaly"])
    kwoty_rozne = any(_kwota_z_wiersza(wiersz[kolumna]) != kwota for kolumna, kwota in oczekiwane_k.items())
    uwaga_o_kwotach = (
        " Kwoty K_40 do K_43 w wierszu różnią się od tych, które wynikają z tej faktury (zaliczki, kurs)."
        if kwoty_rozne
        else ""
    )
    raise VatJpkError(
        f"Faktura zakupu id={faktura_zakupu_id} ma już wiersz rejestru VAT zakupu: prawo "
        f"{wiersz['prawo_do_odliczenia']!r}, proporcja "
        f"{'brak' if proporcja_w_wierszu is None else proporcja_w_wierszu}, środek trwały "
        f"{'tak' if srodek_w_wierszu else 'nie'}, źródło {wiersz['podstawa_czesciowego'] or 'brak'}, "
        f"metoda kasowa {'tak' if wiersz['kasowa'] else 'nie'}, DokumentZakupu MK "
        f"{'tak' if wiersz['dokument_zakupu'] == 'MK' else 'nie'}. "
        f"Podano: prawo {prawo_do_odliczenia!r}, proporcja "
        f"{'brak' if proporcja is None else proporcja}, środek trwały "
        f"{'tak' if srodek_trwaly else 'nie'}, źródło {podstawa_czesciowego or 'brak'}, "
        f"metoda kasowa {'tak' if kasowa else 'nie'}, DokumentZakupu MK {'tak' if dostawca_kasowy else 'nie'}."
        f"{uwaga_o_kwotach} "
        "Program nie nadpisuje wiersza rejestru, więc nie zapisuje ani dekretu, ani wiersza. Gdy chcesz zostawić "
        "wiersz, podaj prawo, proporcję, środek trwały i źródło jak w wierszu. Wiersz bez źródła (sprzed "
        "migracji 0407) dostaje je poleceniem `korekty-vat zrodlo uzupelnij --faktura-zakup NR --podstawa ŹRÓDŁO`. "
        "Zmiana prawa albo kwot wymaga storna (`ksiegi dekret storno`) i ponownego zadekretowania: wiersz zmieni się "
        "wtedy sam, o ile nie ma wpisu KPiR, środka trwałego, korekty przeznaczenia, wiersza pojazdu ani złożonego "
        "JPK albo nierozstrzygniętej wysyłki za okres wiersza.",
        kod="rejestr_vat.sprzeczny_wiersz",
    )


def _kwota_z_wiersza(wartosc: object) -> Decimal | None:
    return None if wartosc is None else Decimal(str(wartosc))


def _wiersz_zgodny(
    wiersz: sqlite3.Row,
    prawo_do_odliczenia: PrawoDoOdliczenia,
    proporcja: Decimal | None,
    srodek_trwaly: bool,
    oczekiwane_k: dict[str, Decimal | None],
    podstawa_czesciowego: str | None,
    *,
    kasowa: bool,
    dostawca_kasowy: bool,
) -> bool:
    """Czy istniejący wiersz niesie to samo prawo i te same K_40..K_43, co wyliczy zasilenie teraz, a także tą samą
    metodę kasową i ten sam DokumentZakupu MK. Wiersz zakupu od dostawcy kasowego sprzed tej zmiany ma kasowa = 0 albo bez MK,
    więc odmawia, zamiast przejść po cichu.

    Kwoty liczą się tak samo jak prawo: po stornie zaliczka zmienia netto i VAT bez zmiany prawa,
    a wiersz ze starą kwotą odliczyłby VAT dwa razy."""
    proporcja_w_wierszu = (
        None if wiersz["proporcja_odliczenia"] is None else Decimal(str(wiersz["proporcja_odliczenia"]))
    )
    return (
        wiersz["prawo_do_odliczenia"] == prawo_do_odliczenia
        and proporcja_w_wierszu == proporcja
        and bool(wiersz["srodek_trwaly"]) == srodek_trwaly
        and all(_kwota_z_wiersza(wiersz[kolumna]) == kwota for kolumna, kwota in oczekiwane_k.items())
        and wiersz["podstawa_czesciowego"] == podstawa_czesciowego
        and bool(wiersz["kasowa"]) == kasowa
        and (wiersz["dokument_zakupu"] == "MK") == dostawca_kasowy
    )


def _faktura_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> sqlite3.Row:
    faktura = conn.execute("SELECT * FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()
    if faktura is None:
        raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
    return faktura


def _dostawca_na_metodzie_kasowej(
    conn: sqlite3.Connection, faktura_zakupu_id: int, dokument_zakupu: DokumentZakupu | None
) -> bool:
    """Czy dostawca wystawił fakturę na metodzie kasowej (art. 21 ust. 1 ustawy o VAT), więc nabywca wykazuje ją
    jako MK. Źródłem jest `P_16` = 1 w XML z KSeF. Faktura spoza KSeF nie ma XML, więc odpowiedź daje tylko
    wołający: `dokument_zakupu='MK'`. Zakup z KSeF bez czytelnego XML przy prawie do odliczenia odmawia już zasilanie,
    więc tutaj brak odpowiedzi dotyczy zakupu spoza KSeF (bez pliku) albo nieczytelnego pliku spoza KSeF. Brak odpowiedzi
    to `False`: program nie zgaduje MK. Przy prawie `brak` ta funkcja nie jest wołana. Sprzeczne podanie (MK przy
    `P_16` = 2, inny dowód przy `P_16` = 1) to odmowa."""
    p16 = faktury_odtworz.odpowiedz_p16_zakupu(conn, faktura_zakupu_id)
    if dokument_zakupu == "MK":
        if p16 is False:
            raise VatJpkError(
                f"Faktura zakupu id={faktura_zakupu_id} ma w XML P_16 = 2 (dostawca nie rozlicza się metodą kasową), "
                "a podano DokumentZakupu MK. Program nie wybiera, która odpowiedź jest prawdziwa.",
                kod="rejestr_vat.mk_sprzeczne_z_xml",
            )
        return True
    if p16 is True and dokument_zakupu is not None:
        raise VatJpkError(
            f"Faktura zakupu id={faktura_zakupu_id} ma w XML P_16 = 1 (dostawca na metodzie kasowej), "
            f"a podano DokumentZakupu {dokument_zakupu}. Zakup od dostawcy kasowego niesie MK.",
            kod="rejestr_vat.mk_sprzeczne_z_xml",
        )
    return p16 is True


def _kwoty_pln_wiersza(
    conn: sqlite3.Connection, faktura: sqlite3.Row, kwoty_pln: tuple[Decimal, Decimal] | None
) -> tuple[Decimal, Decimal]:
    """Netto i VAT w złotych, z których liczy się wiersz. Bez kwot od wołającego idą po kursie VAT
    (`kwoty_zakupu_pln`, art. 31a ustawy o VAT); brak kursu to odmowa."""
    netto, vat = kwoty_zakupu_pln(conn, faktura["id"]) if kwoty_pln is None else kwoty_pln
    return _zaokr(netto), _zaokr(vat)


def _kolumny_kwot(
    netto: Decimal, vat: Decimal, prawo_do_odliczenia: PrawoDoOdliczenia, proporcja: Decimal | None
) -> tuple[Decimal | None, Decimal | None]:
    """Wartości K_xx (netto, VAT) dla prawa i proporcji. `brak` zostawia pustą parę, `czesciowe`
    mnoży wyłącznie VAT, netto idzie w pełnej wysokości."""
    if prawo_do_odliczenia == "brak":
        return None, None
    if prawo_do_odliczenia == "pelne":
        return netto, vat
    assert proporcja is not None
    return netto, _zaokr(vat * proporcja)


def _kolumny_k_zakupu(
    netto: Decimal,
    vat: Decimal,
    prawo_do_odliczenia: PrawoDoOdliczenia,
    proporcja: Decimal | None,
    srodek_trwaly: bool,
) -> dict[str, Decimal | None]:
    """Wszystkie cztery K_40..K_43 wiersza zakupu: para środka trwałego albo pozostałych, druga para pusta."""
    k_netto, k_vat = _kolumny_kwot(netto, vat, prawo_do_odliczenia, proporcja)
    kol_netto, kol_vat = ("k_40", "k_41") if srodek_trwaly else ("k_42", "k_43")
    kolumny: dict[str, Decimal | None] = {"k_40": None, "k_41": None, "k_42": None, "k_43": None}
    kolumny[kol_netto] = k_netto
    kolumny[kol_vat] = k_vat
    return kolumny


def jpk_zlozony_od(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy złożono JPK, który już zawiera ten wiersz: JPK_V7M za jego miesiąc albo późniejszy
    (późniejszy ważny przy metodzie kasowej, bo zapłata idzie w jego okresie), albo JPK_V7K, który niesie
    wiersz według `_V7K_NIESIE_WIERSZ`. Odrzucone złożenie nie liczy się (dokument wrócił)."""
    wiersz = conn.execute(
        "SELECT 1 FROM v_zlozenie WHERE status <> 'odrzucone' AND "
        f"((({WARUNEK_JPK}) AND okres >= ?) OR (({WARUNEK_JPK_V7K}) AND {_V7K_NIESIE_WIERSZ})) LIMIT 1",
        (okres, okres, _koniec_kwartalu(okres)),
    ).fetchone()
    return wiersz is not None


#: Plik JPK_V7K za miesiąc niesie ewidencję tego miesiąca, a deklarację za kwartał tylko w pliku za
#: ostatni miesiąc kwartału (`jpk.v7k`). Wiersz za `okres` trafia więc do pliku za własny miesiąc i do
#: plików z deklaracją kwartalną od kwartału wiersza wzwyż (metoda kasowa przenosi VAT na późniejsze
#: zapłaty). Pliki za pozostałe miesiące kwartału go nie niosą. Parametry: okres wiersza, koniec
#: kwartału wiersza.
_V7K_NIESIE_WIERSZ = "(okres = ? OR (okres >= ? AND substr(okres, 6, 2) IN ('03', '06', '09', '12')))"
_OSOBNY_ZAPIS_KORYGUJE = (
    "Program nie zmienia tego wiersza, bo ma osobny zapis, którego nie przelicza. Korekta idzie poza programem."
)


def _koniec_kwartalu(okres: str) -> str:
    rok, miesiac = (int(czesc) for czesc in okres.split("-"))
    return f"{rok}-{miesiac + (-miesiac) % 3:02d}"


def wysylka_w_drodze_od(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy wysyłka na bramkę produkcyjną, której wynik nie jest znany, może już być w urzędzie z tym
    wierszem. Próba bez `zakonczono_ts` znaczy „wyszliśmy i nie wiemy, co się stało” (migracje 0015 i
    0057), więc liczy się tak samo jak złożony plik: ta sama reguła okresów."""
    v7m = conn.execute(
        "SELECT 1 FROM proba_wysylki_jpk WHERE srodowisko = 'prod' AND zakonczono_ts IS NULL "
        "AND okres >= ? LIMIT 1",
        (okres,),
    ).fetchone()
    if v7m is not None:
        return True
    v7k = conn.execute(
        "SELECT 1 FROM proba_wysylki_jpk_v7k WHERE srodowisko = 'prod' AND zakonczono_ts IS NULL "
        f"AND {_V7K_NIESIE_WIERSZ} LIMIT 1",
        (okres, _koniec_kwartalu(okres)),
    ).fetchone()
    return v7k is not None


def powod_zamkniecia_okresu(conn: sqlite3.Connection, okres: str) -> str | None:
    """Dlaczego wiersz za `okres` nie przelicza się sam: złożono JPK, który go niesie, albo wysyłka JPK nie ma wyniku.
    `None`, gdy okres jest otwarty."""
    if jpk_zlozony_od(conn, okres):
        return f"za okres {okres} (albo jego kwartał) złożono już JPK"
    if wysylka_w_drodze_od(conn, okres):
        return f"za okres {okres} (albo jego kwartał) wysyłka JPK na bramkę produkcyjną nie ma wyniku"
    return None


def powod_braku_naprawy_mk(conn: sqlite3.Connection, faktura_zakupu_id: int, okres: str) -> str | None:
    """Dlaczego wiersz zakupu bez DokumentZakupu MK nie da się uzupełnić poleceniem `korekty-vat mk uzupelnij`,
    albo `None`, gdy się da. Ten sam warunek czytają lista, polecenie i odmowa JPK, żeby nie rozjechały się w ocenie.
    Naprawa zmienia tylko `kasowa` i `dokument_zakupu`, więc nie może to być zakup wycofany, w walucie obcej (kurs zapłaty
    nie jest znany, odliczenia z zapłat nie da się policzyć) ani za okres, który już jest w złożonym JPK albo w drodze."""
    faktura = conn.execute("SELECT waluta, anulowany_powod FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()
    if faktura is None:
        raise ValueError(f"Nie ma faktury zakupu #{faktura_zakupu_id}.")
    if faktura[1] is not None:
        return f"faktura jest wycofana ({faktura[1]})"
    if faktura[0] != "PLN":
        return (
            "zakup w walucie obcej, a kurs zapłaty program nie zna, więc odliczenie nie wejdzie z zapłat"
        )
    return powod_zamkniecia_okresu(conn, okres)


def _odmow_jesli_wiersz_zamkniety(conn: sqlite3.Connection, faktura: sqlite3.Row, okres: str) -> None:
    """Wiersz, którego nie wolno poprawić po stornie: JPK już poszedł albo jego wysyłka nie ma wyniku,
    faktura jest w KPiR, ma środek trwały w ewidencji, korektę przeznaczenia albo wiersz pojazdu. Każdy
    z tych przypadków ma własny zapis albo własny stan, którego program nie przelicza, więc zmiana
    prawa tutaj rozjechałaby go po cichu."""
    id_faktury = faktura["id"]
    numer = faktura["numer_faktury"]
    dalej = _OSOBNY_ZAPIS_KORYGUJE
    if jpk_zlozony_od(conn, okres):
        powod = f"za okres {okres} (albo jego kwartał) złożono już JPK"
        dalej = "Program nie zmienia wiersza, który jest już w złożonym pliku. Korekta idzie poza programem."
    elif wysylka_w_drodze_od(conn, okres):
        powod = f"za okres {okres} (albo jego kwartał) wysyłka JPK na bramkę produkcyjną nie ma wyniku"
        dalej = (
            "Program nie zmienia wiersza, dopóki wysyłka nie ma wyniku. Sprawdź w e-Urzędzie Skarbowym, czy "
            "deklaracja za ten okres jest zarejestrowana; gdy nie jest, zamknij próbę poleceniem "
            "`jpk zamknij-probe`."
        )
    elif conn.execute(
        "SELECT 1 FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ? LIMIT 1", (id_faktury,)
    ).fetchone():
        powod = "faktura ma wpis w KPiR"
    elif conn.execute("SELECT 1 FROM srodek_trwaly WHERE faktura_zakupu_id = ? LIMIT 1", (id_faktury,)).fetchone():
        powod = "faktura jest w ewidencji środków trwałych"
    elif conn.execute(
        "SELECT 1 FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ? LIMIT 1", (id_faktury,)
    ).fetchone():
        powod = "do faktury jest zapisana zmiana przeznaczenia"
    elif conn.execute("SELECT 1 FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ? LIMIT 1", (id_faktury,)).fetchone():
        powod = "faktura ma wiersz pojazdu z udziałem odliczenia"
    else:
        return
    raise VatJpkError(
        f"Faktury {numer} nie wolno poprawić w wierszu rejestru VAT: {powod}. {dalej}",
        kod="rejestr_vat.wiersz_nie_do_poprawy",
    )


def _popraw_wiersz_po_stornie(
    conn: sqlite3.Connection,
    *,
    wiersz: sqlite3.Row,
    faktura: sqlite3.Row,
    prawo_do_odliczenia: PrawoDoOdliczenia,
    proporcja: Decimal | None,
    srodek_trwaly: bool,
    kwoty_pln: tuple[Decimal, Decimal] | None,
    podstawa_czesciowego: str | None,
    kasowa: bool,
    dokument: DokumentZakupu | None,
) -> None:
    """Nowe prawo, proporcja, źródło proporcji, znacznik środka trwałego, metoda kasowa i DokumentZakupu w wierszu zakupu, którego dekret stornowano.

    Storno zostawia wiersz, bo JPK może już pójść, więc jedyną drogą jest ponowne zadekretowanie:
    ta sama faktura, z poprawnym prawem. Okres i data wpływu zostają, a metoda kasowa i DokumentZakupu MK idą z tej
    samej reguły co zasilenie (zmiana dostawcy na metodzie kasowej nie może zostać w wierszu sprzed poprawki). Pary
    K_40/K_41 i K_42/K_43 są wzajemnie wyłączne, więc druga para idzie na puste, inaczej VAT był by
    w K_41 i K_43 naraz. Udział pojazdu z poprzedniego wyboru (`udzial_pojazdu`) znika, bo należał do
    poprzedniego prawa, a dekret go nie podaje. Zmiana zostawia ślad w dzienniku z wartościami przed i po."""
    _odmow_jesli_wiersz_zamkniety(conn, faktura, wiersz["okres"])
    netto, vat = _kwoty_pln_wiersza(conn, faktura, kwoty_pln)
    kolumny = {
        kolumna: None if kwota is None else str(kwota)
        for kolumna, kwota in _kolumny_k_zakupu(netto, vat, prawo_do_odliczenia, proporcja, srodek_trwaly).items()
    }
    proporcja_tekst = None if proporcja is None else str(proporcja)
    przed = {
        "prawo_do_odliczenia": wiersz["prawo_do_odliczenia"],
        "proporcja_odliczenia": wiersz["proporcja_odliczenia"],
        "podstawa_czesciowego": wiersz["podstawa_czesciowego"],
        "udzial_pojazdu": wiersz["udzial_pojazdu"],
        "srodek_trwaly": bool(wiersz["srodek_trwaly"]),
        "k_40": wiersz["k_40"],
        "k_41": wiersz["k_41"],
        "k_42": wiersz["k_42"],
        "k_43": wiersz["k_43"],
        "kasowa": bool(wiersz["kasowa"]),
        "dokument_zakupu": wiersz["dokument_zakupu"],
    }
    conn.execute(
        "UPDATE rejestr_vat_zakup SET prawo_do_odliczenia = ?, proporcja_odliczenia = ?, "
        "podstawa_czesciowego = ?, udzial_pojazdu = NULL, srodek_trwaly = ?, kasowa = ?, dokument_zakupu = ?, "
        "k_40 = ?, k_41 = ?, k_42 = ?, k_43 = ? "
        "WHERE id = ?",
        (
            prawo_do_odliczenia,
            proporcja_tekst,
            podstawa_czesciowego,
            1 if srodek_trwaly else 0,
            1 if kasowa else 0,
            dokument,
            kolumny["k_40"],
            kolumny["k_41"],
            kolumny["k_42"],
            kolumny["k_43"],
            wiersz["id"],
        ),
    )
    dziennik.zapisz(
        conn,
        operacja="rejestr_vat_zakup_popraw_odliczenie",
        encja="rejestr_vat_zakup",
        encja_id=wiersz["id"],
        dane_przed=przed,
        dane_po={
            "prawo_do_odliczenia": prawo_do_odliczenia,
            "proporcja_odliczenia": proporcja_tekst,
            "podstawa_czesciowego": podstawa_czesciowego,
            "udzial_pojazdu": None,
            "srodek_trwaly": srodek_trwaly,
            "k_40": kolumny["k_40"],
            "k_41": kolumny["k_41"],
            "k_42": kolumny["k_42"],
            "k_43": kolumny["k_43"],
            "kasowa": kasowa,
            "dokument_zakupu": dokument,
        },
    )


def wycofaj_zakup(conn: sqlite3.Connection, faktura_zakupu_id: int) -> int | None:
    """Usuwa wiersz rejestru VAT zakupu faktury po stornie jej dekretu.

    Storno dekretu zostawia wiersz, bo JPK za jego okres mógł już pójść. Wycofanie to osobna decyzja
    wołającego, nie skutek storna, więc storno i zdjęcie VAT są dwoma świadomymi krokami. Wiersz wolno
    usunąć tylko wtedy, gdy `_odmow_jesli_wiersz_zamkniety` go puszcza. Pełna treść wiersza idzie do
    dziennika (`dane_przed`), żeby ślad VAT został. Zwraca id usuniętego wiersza albo `None`, gdy go nie ma.
    Ponowne zadekretowanie po wycofaniu tworzy wiersz od nowa (`zasilanie_zakup`)."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        wiersz = conn.execute(
            "SELECT * FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        if wiersz is None:
            return None
        _odmow_jesli_wiersz_zamkniety(conn, _faktura_zakupu(conn, faktura_zakupu_id), wiersz["okres"])
        conn.execute("DELETE FROM rejestr_vat_zakup WHERE id = ?", (wiersz["id"],))
        dziennik.zapisz(
            conn,
            operacja="rejestr_vat_zakup_wycofany",
            encja="rejestr_vat_zakup",
            encja_id=int(wiersz["id"]),
            dane_przed={k: wiersz[k] for k in wiersz.keys()},
        )
        return int(wiersz["id"])


def dzien_i_okres_wplywu(
    conn: sqlite3.Connection, faktura: sqlite3.Row, *, wymagaj_xml: bool = True
) -> tuple[date, str]:
    """Dzień wpływu zakupu i okres jego odliczenia (art. 86 ust. 10 i 10b pkt 1 ustawy o VAT). Jedna reguła dla
    rejestru i dla wpisu pojazdu, bo proporcja art. 90 zależy od roku tego okresu."""
    if faktura["zrodlo"] == "ksef":
        dzien_wplywu = dzien_w_polsce(faktura["data_nadania_numeru"])
        wykonanie = data_wykonania_zakupu(conn, int(faktura["id"]), wymagaj_xml=wymagaj_xml)
        return dzien_wplywu, okres_miesieczny(max(dzien_wplywu, wykonanie))
    dzien_wplywu = dzien_w_polsce(faktura["data_przyjecia_ksef"])
    return dzien_wplywu, okres_miesieczny(dzien_wplywu)


def okres_odliczenia_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> str:
    """Okres `RRRR-MM`, w którym zakup zostanie odliczony: ta sama reguła co w `zasilanie_zakup`."""
    conn.row_factory = sqlite3.Row
    return dzien_i_okres_wplywu(conn, _faktura_zakupu(conn, faktura_zakupu_id))[1]


def _lista_okresow(okresy: list[str]) -> str:
    """`2027-03`, `2027-03 i 2027-04`, `2027-03, 2027-04 i 2027-05`."""
    if len(okresy) == 1:
        return okresy[0]
    return f"{', '.join(okresy[:-1])} i {okresy[-1]}"


def _polecenia_okresu(okres: str, *, wysylka_z_programu: bool) -> str:
    """Polecenia korekty JPK za jeden okres. Bez `jpk wyslij` tam, gdzie bramka nie wysyła z programu."""
    if wysylka_z_programu:
        return (
            f"`jpk v7m --okres {okres}` i `jpk wyslij --okres {okres}`, a przy rozliczeniu kwartalnym "
            f"`jpk v7k --okres {okres}` i `jpk wyslij-v7k --okres {okres}`"
        )
    return f"`jpk v7m --okres {okres}`, a przy rozliczeniu kwartalnym `jpk v7k --okres {okres}`"


def _polecenie_deklaracji(okres: str, *, wysylka_z_programu: bool) -> str:
    """Korekta pliku za ostatni miesiąc kwartału, który niesie deklarację kwartalną (art. 99 ust. 2 ustawy o VAT)."""
    if wysylka_z_programu:
        return f"`jpk v7k --okres {okres}` i `jpk wyslij-v7k --okres {okres}`"
    return f"`jpk v7k --okres {okres}`"


def _deklaracje_zamkniete(conn: sqlite3.Connection, okresy: list[str]) -> list[str]:
    """Ostatnie miesiące kwartałów, za które złożono albo wysłano bez wyniku plik JPK_V7K z deklaracją kwartalną.

    Deklaracja kwartalna jest tylko w pliku V7K za ostatni miesiąc kwartału, więc sam plik V7M albo plik za inny miesiąc
    jej nie wywołuje. Miesiąc już na liście okresów pomija się, bo jego polecenia są w zdaniu osobno."""
    deklaracje: set[str] = set()
    for okres in okresy:
        ostatni = podatki_postepowania.okres_kwartalu(okres)[1]
        if ostatni not in okresy and _plik_v7k_zamkniety(conn, ostatni):
            deklaracje.add(ostatni)
    return sorted(deklaracje)


def _plik_v7k_zamkniety(conn: sqlite3.Connection, miesiac: str) -> bool:
    """Czy plik JPK_V7K za `miesiac` jest złożony albo wysłany bez wyniku. Złożenie czyta się z `v_zlozenie` tym samym
    warunkiem co reszta programu. Wysyłka bez wyniku to próba produkcyjna bez `zakonczono_ts`, jak w
    `wysylka_w_drodze_od`."""
    zlozony = conn.execute(
        f"SELECT 1 FROM v_zlozenie WHERE ({WARUNEK_JPK_V7K}) AND okres = ? AND status <> 'odrzucone' LIMIT 1",
        (miesiac,),
    ).fetchone()
    if zlozony is not None:
        return True
    proba = conn.execute(
        "SELECT 1 FROM proba_wysylki_jpk_v7k WHERE srodowisko = 'prod' AND zakonczono_ts IS NULL "
        "AND okres = ? LIMIT 1",
        (miesiac,),
    ).fetchone()
    return proba is not None


def _zdanie_o_deklaracji(deklaracje: list[str], *, wysylka_z_programu: bool) -> str:
    """Dopisek o deklaracji kwartalnej w pliku za ostatni miesiąc kwartału, gdy ten plik jest już złożony."""
    if len(deklaracje) == 1:
        opis = f"deklaracja jest w pliku za {deklaracje[0]}, który też jest już złożony albo wysłany bez wyniku"
        korekta = "jego korekty"
    else:
        opis = (
            f"deklaracje są w plikach za {_lista_okresow(deklaracje)}, "
            "które też są już złożone albo wysłane bez wyniku"
        )
        korekta = "ich korekt"
    polecenia = "; ".join(
        _polecenie_deklaracji(okres, wysylka_z_programu=wysylka_z_programu) for okres in deklaracje
    )
    return f" Przy rozliczeniu kwartalnym {opis}, więc zakup wejdzie też do {korekta}: {polecenia}."


def _zdanie_o_zamknietych_okresach(
    okresy: list[str], *, wysylka_z_programu: bool, kasowa: bool, korekta_zakupu: bool, deklaracje: list[str]
) -> str:
    """Zdanie dla okresów, za które JPK jest już złożony albo wysłany bez wyniku. Każdy okres dostaje swoje polecenia.

    `kasowa` mówi, że okresy to okresy zapłaty zakupu na metodzie kasowej, a nie okres wpływu. `korekta_zakupu` (przy
    `kasowa`) mówi, że wiersz ma ujemne brutto: korekta zmniejsza odliczenie od okresu swojego otrzymania i tylko
    o tyle, o ile odliczono więcej, niż wynosi należność po korekcie, więc zdanie nie mówi o okresie zapłaty.
    `deklaracje` to ostatnie miesiące kwartałów z już złożonym plikiem deklaracji (`_deklaracje_zamkniete`). `wysylka_z_programu` mówi, czy program może wysłać korektę sam: bramka JPK
    (`jpk.bramka.sprawdz_tryb_autoryzacji`) przyjmuje dane autoryzujące tylko od osoby fizycznej. Tam, gdzie tego nie ma,
    zdanie podaje tylko plik do podpisania i wysłania poza programem, bo polecenie `jpk wyslij` odmówiłoby."""
    pojedynczy = len(okresy) == 1
    lista = _lista_okresow(okresy)
    if kasowa:
        poczatek_kasowy = (
            "Korekta zakupu na metodzie kasowej zmniejsza odliczenie nie wcześniej niż w okresie jej otrzymania "
            "i tylko o tyle, o ile odliczono już więcej, niż wynosi należność po korekcie"
            if korekta_zakupu
            else "Zakup na metodzie kasowej wchodzi do JPK w okresie zapłaty"
        )
        if pojedynczy:
            poczatek = (
                f"{poczatek_kasowy}, a JPK za {lista} albo późniejszy jest już złożony albo wysłany bez wyniku."
            )
        else:
            poczatek = (
                f"{poczatek_kasowy}, a JPK za {lista} albo późniejsze są już złożone albo wysłane bez wyniku."
            )
    else:
        poczatek = (
            f"Okres odliczenia zakupu to {lista}, a JPK za ten okres albo późniejszy jest już złożony albo wysłany bez "
            "wyniku."
        )
    plik = f"plik za {lista}" if pojedynczy else f"pliki za {lista}"
    korekta = "jego korekty" if pojedynczy else "ich korekt"
    polecenia = "; ".join(_polecenia_okresu(okres, wysylka_z_programu=wysylka_z_programu) for okres in okresy)
    zdanie = (
        f"{poczatek} Wysłanego pliku program nie zmienia. Gdy urząd przyjął już {plik}, zakup wejdzie do "
        f"{korekta}: {polecenia}."
    )
    if deklaracje:
        zdanie += _zdanie_o_deklaracji(deklaracje, wysylka_z_programu=wysylka_z_programu)
    if not wysylka_z_programu:
        zdanie += " Plik korekty podpisuje się i wysyła poza programem."
    return zdanie


def _ostrzezenie_kasowe(conn: sqlite3.Connection, faktura_zakupu_id: int, *, wysylka_z_programu: bool) -> str | None:
    """Zakup na metodzie kasowej: zdanie za każdy zamknięty okres, w którym wiersz naprawdę wchodzi do JPK. O tym
    rozstrzyga ta sama reguła co JPK (`vat_kasowy.kwoty_zakupu_w_okresie`), więc zwykła faktura, korekta i wiele zapłat
    dostają jedną drogę. Wyjątek z tej reguły nie przerywa księgowania, bo zapis już się stał: zamienia się w zdanie."""
    wiersze = vat_kasowy.wiersze_kasowe_zakupu(conn)
    wiersz = next((w for w in wiersze if int(w["faktura_zakupu_id"]) == faktura_zakupu_id), None)
    if wiersz is None:
        return None
    zamkniete: list[str] = []
    for okres in vat_kasowy.okresy_mozliwe_zakupu(conn, wiersz):
        if not jpk_blokuje_wiersz(conn, okres):
            continue
        try:
            kwoty = vat_kasowy.kwoty_zakupu_w_okresie(conn, wiersz, wiersze, okres)
        except NieprawidloweDaneError as blad:
            return f"JPK za {okres} nie powstanie, dopóki zakup na metodzie kasowej nie jest wyjaśniony: {blad}"
        if kwoty:
            zamkniete.append(okres)
    if not zamkniete:
        return None
    return _zdanie_o_zamknietych_okresach(
        zamkniete,
        wysylka_z_programu=wysylka_z_programu,
        kasowa=True,
        korekta_zakupu=Decimal(wiersz["brutto_faktury"]) < 0,
        deklaracje=_deklaracje_zamkniete(conn, zamkniete),
    )


def ostrzezenie_okresu_zakupu(
    conn: sqlite3.Connection, faktura_zakupu_id: int, *, wysylka_z_programu: bool
) -> str | None:
    """Zdanie dla użytkownika, gdy okres VAT zakupu (wpływ albo wykonanie, art. 86 ust. 10 i 10b pkt 1) jest zamknięty
    w pliku JPK, albo wysyłka JPK za niego nie ma wyniku. Nie blokuje: wiersz zostaje w okresie odliczenia. Gdy urząd
    przyjął plik za okres, `jpk v7m` albo `jpk v7k` buduje korektę (CelZlozenia 2 z `jpk.dane`). Zdanie podaje oba
    polecenia, bo ten moduł nie rozstrzyga częstotliwości JPK. Okres obejmuje też późniejsze złożenia, bo wiersz trafia
    do pliku za każdy późniejszy miesiąc (metoda kasowa). Wiersz z prawem `brak` do JPK nie wchodzi, więc nie ostrzega.

    `wysylka_z_programu` podaje wołający według formy prawnej podmiotu (bez wartości domyślnej, bo od niej zależy, czy
    zdanie może obiecać `jpk wyslij`). Wiersz kasowy idzie okresem zapłaty, nie wpływu."""
    bez_odliczenia = conn.execute(
        "SELECT 1 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ? AND prawo_do_odliczenia = 'brak'",
        (faktura_zakupu_id,),
    ).fetchone()
    if bez_odliczenia is not None:
        return None
    wiersz = conn.execute(
        "SELECT okres, kasowa FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if wiersz is not None and wiersz[1]:
        return _ostrzezenie_kasowe(conn, faktura_zakupu_id, wysylka_z_programu=wysylka_z_programu)
    okres = okres_odliczenia_zakupu(conn, faktura_zakupu_id)
    if not jpk_blokuje_wiersz(conn, okres):
        return None
    return _zdanie_o_zamknietych_okresach(
        [okres],
        wysylka_z_programu=wysylka_z_programu,
        kasowa=False,
        korekta_zakupu=False,
        deklaracje=_deklaracje_zamkniete(conn, [okres]),
    )


#: Źródła proporcji częściowego odliczenia (migracja 0407). Bez źródła korekta roczna nie wie, czy proporcja
#: pochodzi z art. 90, więc wiersz bez źródła idzie do wyjaśnień, a nie do kwoty.
PODSTAWY_CZESCIOWEGO: tuple[str, ...] = get_args(PodstawaCzesciowego)

#: Opisy źródeł dla człowieka (CLI, okno, strona, zdania o zapisanym wierszu). Kody są z `PODSTAWY_CZESCIOWEGO`.
OPISY_PODSTAW_CZESCIOWEGO: dict[str, str] = {
    "art90": "art. 90 ust. 4 (proporcja roku poprzedniego)",
    "szacunek_ust8": "szacunek z art. 90 ust. 8 (podaje podatnik)",
    "pojazd_86a": "pojazd, połowa VAT (art. 86a)",
    "prewspolczynnik_86_2a": "prewspółczynnik z art. 86 ust. 2a",
}


def waliduj_podstawe(prawo_do_odliczenia: str | None, podstawa: str | None) -> None:
    """Źródło proporcji: przy `czesciowe` wymagane, przy każdym innym prawie zabronione. Program nie zgaduje
    źródła, więc brak to odmowa z podaniem, co wybrać."""
    if prawo_do_odliczenia == "czesciowe":
        if podstawa is None:
            raise VatJpkError(
                "Częściowe prawo do odliczenia wymaga źródła proporcji: art90 (proporcja z art. 90 ust. 4), "
                "szacunek_ust8 (szacunek z art. 90 ust. 8), pojazd_86a (połowa VAT z pojazdu, art. 86a ust. 1) "
                "albo prewspolczynnik_86_2a (art. 86 ust. 2a). Program nie zgaduje, skąd wzięła się proporcja.",
                kod="rejestr_vat.podstawa_brak",
            )
        if podstawa not in PODSTAWY_CZESCIOWEGO:
            raise VatJpkError(
                f"Nieznane źródło proporcji {podstawa!r}. Dozwolone: {', '.join(PODSTAWY_CZESCIOWEGO)}.",
                kod="rejestr_vat.podstawa_zla",
            )
        return
    if podstawa is not None:
        raise VatJpkError(
            f"Źródło proporcji {podstawa!r} dotyczy wyłącznie częściowego prawa do odliczenia, a podano prawo "
            f"{prawo_do_odliczenia!r}.",
            kod="rejestr_vat.podstawa_zla",
        )


def uzupelnij_podstawe_czesciowego(conn: sqlite3.Connection, faktura_zakupu_id: int, podstawa: str) -> None:
    """Dopisuje źródło proporcji wierszowi z częściowym prawem do odliczenia, który go nie ma (wiersze sprzed
    migracji 0407). Zmienia tylko pole podstawy: proporcja i kwoty zostają. Wiersz z podstawą to odmowa, bo
    źródła nie wolno nadpisać po cichu. Źródło z art. 90 znaczy, że proporcja nie jest udziałem pojazdu, więc
    udział `nieznany` (migracja 0452) znika i korekta roczna liczy wiersz."""
    waliduj_podstawe("czesciowe", podstawa)
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, prawo_do_odliczenia, podstawa_czesciowego, udzial_pojazdu FROM rejestr_vat_zakup "
            "WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL",
            (faktura_zakupu_id,),
        ).fetchone()
        if wiersz is None:
            raise VatJpkError(
                f"Faktura zakupu #{faktura_zakupu_id} nie ma aktywnego wpisu w rejestrze VAT.",
                kod="rejestr_vat.brak_wiersza",
            )
        if wiersz[1] != "czesciowe":
            raise VatJpkError(
                "Podstawa dotyczy wyłącznie częściowego prawa do odliczenia.", kod="rejestr_vat.podstawa_zla"
            )
        if wiersz[2] is not None:
            raise VatJpkError(
                f"Wiersz ma już podstawę {wiersz[2]!r}; nie nadpisuje się jej po cichu.",
                kod="rejestr_vat.podstawa_juz_jest",
            )
        przed: dict[str, str | None] = {"podstawa_czesciowego": None}
        po: dict[str, str | None] = {"podstawa_czesciowego": podstawa}
        udzial = wiersz[3]
        if udzial == "nieznany" and podstawa in ("art90", "szacunek_ust8"):
            przed["udzial_pojazdu"], po["udzial_pojazdu"], udzial = udzial, None, None
        conn.execute(
            "UPDATE rejestr_vat_zakup SET podstawa_czesciowego = ?, udzial_pojazdu = ? WHERE faktura_zakupu_id = ?",
            (podstawa, udzial, faktura_zakupu_id),
        )
        dziennik.zapisz(
            conn,
            operacja="rejestr_vat_zakup_uzupelnij_podstawe",
            encja="rejestr_vat_zakup",
            encja_id=wiersz[0],
            dane_przed=przed,
            dane_po=po,
        )


def zasilanie_zakup(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    prawo_do_odliczenia: PrawoDoOdliczenia = "pelne",
    proporcja: Decimal | None = None,
    srodek_trwaly: bool = False,
    dokument_zakupu: DokumentZakupu | None = None,
    imp: bool = False,
    kwoty_pln: tuple[Decimal, Decimal] | None = None,
    po_stornie: bool = False,
    podstawa_czesciowego: str | None = None,
) -> int | None:
    """Zasila `rejestr_vat_zakup` z jednej faktury zakupu.

    `po_stornie=True` podaje wołający, który wie, że dekret tej faktury został stornowany i zadekretowany
    na nowo (`ksiegi.zadekretuj_fakture_zakupu`). Wtedy sprzeczny wiersz się poprawia, zamiast odmawiać,
    patrz `_popraw_wiersz_po_stornie`. Bez tej flagi sprzeczność to odmowa, także dla KPiR i korekt.

    `prawo_do_odliczenia`:
    - `'pelne'` — cała kwota VAT trafia do K_41 (środek trwały) albo
      K_43 (pozostałe towary/usługi), netto bez zmian do K_40/K_42.
    - `'czesciowe'` — `proporcja` (Decimal, 0 < p < 1: prewspółczynnik
      art. 86 ust. 2a albo współczynnik art. 90 ustawy o VAT) mnoży
      wyłącznie kwotę VAT do odliczenia (K_41/K_43); netto do K_40/K_42
      wykazywane w PEŁNEJ wysokości (tak liczy to schema — K_40/K_42 to
      wartość netto zakupu, nie "netto do odliczenia").
    - `'brak'` — K_40..K_43 pozostają puste. Faktura zostaje w tym
      rejestrze (audyt), ale generator JPK (`jpk.v7m`) pomija taki wiersz
      w ewidencji zakupu — bez prawa do odliczenia nie ma podstawy do
      wykazania żadnej kwoty K_40-K_43.

    `kwoty_pln` — (netto, VAT) w złotych, już przeliczone przez wołającego (dekret
    księgi handlowej). Bez nich rejestr sam przelicza faktury w walucie kursem VAT
    (`kwoty_zakupu_pln`, art. 31a) i bez kursu odmawia, zanim cokolwiek zapisze.

    Metoda kasowa (art. 21 ust. 1 i art. 86 ust. 10e ustawy o VAT): wiersz ma `kasowa = 1`, gdy rozlicza się nabywca
    na metodzie kasowej (profil) albo dostawca wystawił fakturę na metodzie kasowej (`P_16` = 1 w XML z KSeF, a dla
    faktury spoza KSeF `dokument_zakupu='MK'` podany przez wołającego). Tylko dostawca na metodzie kasowej daje
    `DokumentZakupu` MK; zakup nabywcy z fakturą od zwykłego dostawcy idzie bez MK. Kasowy wiersz odlicza się częściami
    z zapłat (`podatki.vat_kasowy.zakupy_okresu`). Zakup z KSeF bez czytelnego XML przy prawie innym niż `brak` odmawia (`faktury.zakup_bez_xml`, `faktury.zakup_xml_nieczytelny`), a przy `brak` XML nie jest czytany. Zakup spoza KSeF bez XML idzie bez MK, bo program nie zgaduje.

    Zwraca `None` (bez zapisu), jeśli sprzedawcą jest
    `NAZWA_SPRZEDAWCY_TESTOWEGO` (syntetyczna faktura testowa z
    api-test.ksef.mf.gov.pl — analogicznie do `kpir.model.zaksieguj_fakture_zakupu`).

    Idempotentne: ponowne wywołanie dla tej samej faktury z tym samym prawem, proporcją,
    znacznikiem środka trwałego i kwotami (zaliczki, kurs) zwraca id już istniejącego wiersza.
    Sprzeczne argumenty to `VatJpkError` przed jakimkolwiek zapisem, chyba że `po_stornie`; wtedy
    wiersz się poprawia i zostawia ślad w dzienniku.

    Walidacja argumentów (`prawo_do_odliczenia`/`proporcja`) zostaje PRZED
    transakcją — jej wynik nie zależy od stanu bazy, więc nie ma po co
    trzymać blokady pisarza na czas jej wykonania. Wszystko, co bazy
    dotyka — sprawdzenie idempotencji, odczyt faktury i zapis — jest w
    jednej transakcji."""
    _waliduj_odliczenie(prawo_do_odliczenia, proporcja)
    waliduj_podstawe(prawo_do_odliczenia, podstawa_czesciowego)

    with transakcja(conn):
        # Utrwalenie w tej samej transakcji co wiersz: odmowa dalej w bloku cofa datę wykonania.
        utrwal_data_wykonania_zakupu(conn, faktura_zakupu_id, wymagaj_xml=prawo_do_odliczenia != "brak")
        conn.row_factory = sqlite3.Row
        istniejacy = conn.execute(
            "SELECT * FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        faktura = _faktura_zakupu(conn, faktura_zakupu_id)
        if istniejacy is None and faktura["sprzedawca_nazwa"] == NAZWA_SPRZEDAWCY_TESTOWEGO:
            return None
        # Zakup z KSeF bez pliku XML nie ma odpowiedzi o P_16: odmowa, a nie zgadywanie MK. Wiersz `brak` do JPK
        # nie wchodzi, więc jego XML nie jest potrzebny.
        if prawo_do_odliczenia != "brak":
            faktury_odtworz.wymagaj_xml_zakupu_z_ksef(
                conn, faktura_zakupu_id, "czy sprzedawca rozlicza VAT metodą kasową (P_16)"
            )
        # Przy prawie `brak` odpowiedź z XML nie daje ani `kasowa`, ani MK: wiersz do JPK nie wchodzi, więc XML
        # nie jest czytany, a waluta obca nie odmawia z tego powodu.
        dostawca_kasowy = prawo_do_odliczenia != "brak" and _dostawca_na_metodzie_kasowej(
            conn, faktura_zakupu_id, dokument_zakupu
        )
        dokument: DokumentZakupu | None = "MK" if dostawca_kasowy else dokument_zakupu
        # Zakup z KSeF: dzień wpływu to dzień przydzielenia numeru KSeF
        # (data_nadania_numeru, art. 106na ust. 3 ustawy o VAT), a nie moment
        # przyjęcia faktury do systemu. Okres odliczenia to późniejszy z miesiąca
        # wpływu i miesiąca wykonania (art. 86 ust. 10 i 10b pkt 1). Art. 86 ust. 11
        # dotyczy odliczenia spóźnionego, po okresie z ust. 10, więc nie odmawia wpisu.
        # Zakup spoza KSeF zostaje przy dniu przyjęcia do systemu.
        # KSeF zapisuje chwilę w UTC; rejestr i `DataWplywu` w JPK to dzień w Polsce.
        dzien_wplywu, okres = dzien_i_okres_wplywu(conn, faktura, wymagaj_xml=prawo_do_odliczenia != "brak")
        # Metoda kasowa nabywcy (art. 86 ust. 10e ustawy o VAT): odliczenie idzie w okresie zapłaty.
        kasowy_nabywca = podatki_profil.metoda_kasowa_w_dniach(conn, [dzien_wplywu]) is True
        kasowa = kasowy_nabywca or dostawca_kasowy
        if istniejacy is not None:
            netto, vat = _kwoty_pln_wiersza(conn, faktura, kwoty_pln)
            oczekiwane_k = _kolumny_k_zakupu(netto, vat, prawo_do_odliczenia, proporcja, srodek_trwaly)
            if _wiersz_zgodny(
                istniejacy,
                prawo_do_odliczenia,
                proporcja,
                srodek_trwaly,
                oczekiwane_k,
                podstawa_czesciowego,
                kasowa=kasowa,
                dostawca_kasowy=dostawca_kasowy,
            ):
                return istniejacy["id"]
            if not po_stornie:
                _odmow_przy_sprzecznym_wierszu(
                    istniejacy,
                    faktura_zakupu_id,
                    prawo_do_odliczenia,
                    proporcja,
                    srodek_trwaly,
                    oczekiwane_k,
                    podstawa_czesciowego,
                    kasowa=kasowa,
                    dostawca_kasowy=dostawca_kasowy,
                )
            _popraw_wiersz_po_stornie(
                conn,
                wiersz=istniejacy,
                faktura=faktura,
                prawo_do_odliczenia=prawo_do_odliczenia,
                proporcja=proporcja,
                srodek_trwaly=srodek_trwaly,
                kwoty_pln=kwoty_pln,
                podstawa_czesciowego=podstawa_czesciowego,
                kasowa=kasowa,
                dokument=dokument,
            )
            return istniejacy["id"]

        # faktura_zakupu.netto/vat to TEXT (Decimal) od migracji 0009 — do
        # wcześniej były REAL, co przeciekałoby jako "1000.0" zamiast "1000.00"
        # do kolumn K_xx tego modułu. Zaokrąglenie do grosza zostaje jako
        # zabezpieczenie granicy modułu, nie jako obejście typu kolumny.
        _zapisz_kurs_korekty_przed_rejestrem(conn, faktura_zakupu_id)
        netto, vat = _kwoty_pln_wiersza(conn, faktura, kwoty_pln)
        k_netto, k_vat = _kolumny_kwot(netto, vat, prawo_do_odliczenia, proporcja)

        kol_netto, kol_vat = ("k_40", "k_41") if srodek_trwaly else ("k_42", "k_43")

        # Wiersz niesie kwoty faktury, a JPK bierze z niego części z zapłat (`podatki.vat_kasowy`).
        # Przeliczenie zapłat na złote wymagałoby kursu z dnia zapłaty, którego program nie zna.
        if kasowa and faktura["waluta"] != "PLN":
            kto = "dostawca rozlicza się" if dostawca_kasowy else "nabywca rozlicza się"
            raise VatJpkError(
                f"Faktura zakupu {faktura['numer_faktury']} jest w walucie {faktura['waluta']}, a {kto} "
                "w metodzie kasowej. Program rozlicza taki zakup tylko w złotych: kurs zapłaty "
                "nie jest znany, więc wpis zakupu nie powstaje.",
                kod="rejestr_vat.kasowy_zakup_waluta",
            )
        cur = conn.execute(
            f"""
            INSERT INTO rejestr_vat_zakup (
                okres, faktura_zakupu_id, nr_dostawcy, nazwa_dostawcy, dowod_zakupu,
                data_zakupu, data_wplywu, nr_ksef, off, dokument_zakupu, imp,
                prawo_do_odliczenia, proporcja_odliczenia, podstawa_czesciowego, srodek_trwaly, kasowa,
                {kol_netto}, {kol_vat}
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres,
                faktura_zakupu_id,
                faktura["sprzedawca_nip"],
                faktura["sprzedawca_nazwa"] or faktura["sprzedawca_nip"] or "nieznany",
                faktura["numer_faktury"],
                faktura["data_wystawienia"],
                dzien_wplywu.isoformat(),
                faktura["nr_ksef"],
                0,
                dokument,
                1 if imp else 0,
                prawo_do_odliczenia,
                str(proporcja) if proporcja is not None else None,
                podstawa_czesciowego,
                1 if srodek_trwaly else 0,
                1 if kasowa else 0,
                str(k_netto) if k_netto is not None else None,
                str(k_vat) if k_vat is not None else None,
            ),
        )
        from eliczydlo.core.db import wymagany_lastrowid

        nowy_id = wymagany_lastrowid(cur)
    return nowy_id
