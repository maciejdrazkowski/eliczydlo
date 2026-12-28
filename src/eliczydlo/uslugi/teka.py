"""Teka dla księgowej: ZIP z jednym miesiącem księgowości.

W środku są DOWODY, nie raporty: PDF i XML każdej faktury sprzedaży miesiąca
(oryginał to XML z KSeF, PDF jego wizualizacja; faktury odrzucone przez KSeF i robocze
wypadają na listę braków), XML każdej faktury zakupu z rejestru
zakupu (PDF zakupu program nie trzyma), rejestry VAT sprzedaży
i zakupu za okres w CSV oraz wygenerowany JPK_V7M tego okresu, jeśli
istnieje. Do tego `spis.csv` z sumą kontrolną SHA-256 każdego pliku —
księgowa sprawdza nim, czy teka dojechała w całości.

Teka jest CZYSTA WZGLĘDEM BAZY: niczego w księgach nie dopisuje, niczego
nie generuje od nowa. Rejestry CSV i ZIP lądują w `dane/eksport/` (poza
gitem), JPK bierze ten, który użytkownik wygenerował wcześniej — brak
JPK wypada na listę `braki` z poleceniem, jak go zrobić, zamiast cichego
pominięcia.
"""

from __future__ import annotations

import hashlib
import io
import sqlite3
import zipfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import BladProgramuError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.pliki import pisarz_csv
from eliczydlo.core.transakcja import transakcja
from eliczydlo.jpk import v7m as jpk_v7m
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import status_vat as kartoteka_vat
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy
from eliczydlo.rejestr_vat import eksport as rv_eksport
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi.mail import nazwa_zalacznika_faktury
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class WynikTeki:
    sciezka_zip: Path
    #: Nazwy plików wewnątrz ZIP-a w kolejności zapisania.
    pliki: tuple[str, ...]
    #: Co zostało pominięte i dlaczego — faktury bez plików, brakujące JPK.
    braki: tuple[str, ...]


@dataclass(frozen=True)
class _Wpis:
    #: Nazwa pliku wewnątrz ZIP-a.
    nazwa: str
    #: Plik na dysku, którego bajty trafiają do teki.
    zrodlo: Path
    rodzaj: str


#: Statusy faktury sprzedaży, których teka nie bierze, z powodem na liście braków. Odrzucona
#: przez KSeF nie istnieje w KSeF (jej zastępcza ma własny numer), robocza nie poszła do KSeF.
_STATUSY_POZA_TEKA = {
    "odrzucona": "odrzucona przez KSeF, nie wchodzi do teki",
    "robocza": "robocza, nie wysłana do KSeF, nie wchodzi do teki",
}


def _faktury_okresu(conn: sqlite3.Connection, okres: str) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT id, numer, status, sciezka_xml, sciezka_pdf FROM faktura_sprzedazy "
        "WHERE substr(data_wystawienia, 1, 7) = ? "
        "ORDER BY data_wystawienia, numer",
        (okres,),
    ).fetchall()


def _wpisy_faktur(conn: sqlite3.Connection, okres: str) -> tuple[list[_Wpis], list[str]]:
    wpisy: list[_Wpis] = []
    braki: list[str] = []
    for w in _faktury_okresu(conn, okres):
        numer: str = w["numer"]
        if w["status"] in _STATUSY_POZA_TEKA:
            braki.append(f"faktura {numer}: {_STATUSY_POZA_TEKA[w['status']]}")
            continue
        for rodzaj, rozszerzenie, sciezka in (
            ("faktura XML", "xml", w["sciezka_xml"]),
            ("faktura PDF", "pdf", w["sciezka_pdf"]),
        ):
            if not sciezka or not Path(str(sciezka)).is_file():
                braki.append(
                    f"faktura {numer}: brak pliku {rozszerzenie.upper()}"
                    + (
                        " (ścieżka w bazie pusta)"
                        if not sciezka
                        else ""
                    )
                )
                continue
            wpisy.append(
                _Wpis(
                    nazwa=f"faktury/{nazwa_zalacznika_faktury(numer, rozszerzenie)}",
                    zrodlo=Path(str(sciezka)),
                    rodzaj=rodzaj,
                )
            )
    return wpisy, braki


def _faktury_zakupu_okresu(conn: sqlite3.Connection, okres: str) -> list[sqlite3.Row]:
    """Faktury zakupu z rejestru zakupu za okres: ten sam zbiór, który idzie do CSV rejestru."""
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT DISTINCT f.id, f.numer_faktury, f.sciezka_xml FROM rejestr_vat_zakup r "
        "JOIN faktura_zakupu f ON f.id = r.faktura_zakupu_id "
        "WHERE r.okres = ? AND r.anulowany_powod IS NULL ORDER BY f.id",
        (okres,),
    ).fetchall()


def _wpisy_faktur_zakupu(conn: sqlite3.Connection, okres: str) -> tuple[list[_Wpis], list[str]]:
    """XML każdej faktury zakupu okresu. Brak pliku idzie do `braki`, nie do cichego pominięcia."""
    wpisy: list[_Wpis] = []
    braki: list[str] = []
    for w in _faktury_zakupu_okresu(conn, okres):
        numer: str = w["numer_faktury"]
        sciezka = w["sciezka_xml"]
        if not sciezka or not Path(str(sciezka)).is_file():
            braki.append(
                f"faktura zakupu {numer}: brak pliku XML"
                + (" (ścieżka w bazie pusta)" if not sciezka else "")
            )
            continue
        wpisy.append(
            _Wpis(
                nazwa=f"faktury-zakupu/zakup-{w['id']}-{nazwa_zalacznika_faktury(numer, 'xml')}",
                zrodlo=Path(str(sciezka)),
                rodzaj="faktura zakupu XML",
            )
        )
    return wpisy, braki


def _wpisy_rejestrow(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> list[_Wpis]:
    """CSV-y obu rejestrów VAT za okres — pisane do `dane/eksport/` (ten
    sam katalog co eksporty roczne), żeby zostały na dysku także po
    skasowaniu teki."""
    katalog = cfg.sciezka("eksport")
    katalog.mkdir(parents=True, exist_ok=True)
    wpis_sprzedaz = rv_eksport.eksportuj_sprzedaz_okres(
        conn, okres, katalog / f"rejestr-vat-sprzedaz-{okres}.csv"
    )
    wpis_zakup = rv_eksport.eksportuj_zakup_okres(
        conn, okres, katalog / f"rejestr-vat-zakup-{okres}.csv"
    )
    return [
        _Wpis(f"rejestry/{wpis_sprzedaz.name}", wpis_sprzedaz, "rejestr VAT sprzedaż"),
        _Wpis(f"rejestry/{wpis_zakup.name}", wpis_zakup, "rejestr VAT zakup"),
    ]


#: Polecenie budowy JPK_V7 wg `czestotliwosc_jpk` z profilu podatkowego.
_POLECENIA_JPK = {
    "miesieczna": "`jpk v7m --okres {okres}` (rozliczenie miesięczne)",
    "kwartalna": "`jpk v7k --okres {okres}` (rozliczenie kwartalne)",
}


def _polecenie_jpk(conn: sqlite3.Connection, okres: str) -> str:
    """Polecenie dla częstotliwości z kartoteki VAT obowiązującej pierwszego dnia okresu (profil JDG
    albo kartoteka spółki). Brak kartoteki na ten dzień albo brak częstotliwości to oba polecenia:
    teka nie zgaduje, który JPK podatnik składa."""
    okres_vat = kartoteka_vat.na_dzien(conn, date.fromisoformat(f"{okres}-01"))
    if okres_vat is not None and okres_vat.czestotliwosc_jpk in _POLECENIA_JPK:
        return _POLECENIA_JPK[okres_vat.czestotliwosc_jpk].format(okres=okres)
    return " albo ".join(_POLECENIA_JPK.values()).format(okres=okres)


def _status_vat_znany(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """Czy status VAT za okres jest zapisany: w profilu albo jawnie w configu. Bez żadnego z nich
    `jpk_dotyczy_okresu` daje `False` z wartości domyślnej „niezarejestrowany”, a to nie jest wiedza o zwolnieniu
    (reguła 5). Wtedy brak JPK zostaje na liście."""
    if "status_vat" in cfg.dane_surowe.get("dzialalnosc", {}):
        return True
    dzien = max(date.fromisoformat(f"{okres}-01"), cfg.data_rozpoczecia)
    return kartoteka_vat.na_dzien(conn, dzien) is not None


def _jpk_nie_dotyczy(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """Brak JPK nie jest brakiem, gdy status VAT za okres jest znany i mówi, że JPK nie ma, a zwolnienie z VAT nie
    straciło mocy (ta sama reguła co `uslugi.rozliczenie._informacja_vat`). Zwolniony nie składa JPK_V7, więc teka
    go nie szuka."""
    return (
        _status_vat_znany(cfg, conn, okres)
        and podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, cfg.data_rozpoczecia) is False
        and not uslugi_rozliczenie.vat_utracony_w_miesiacu(cfg, conn, okres)
    )


def _braki_zgodnosci_jpk(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, rodzaj: str, sciezka: Path
) -> list[str]:
    """Plik JPK w tece ma być tym, który dałby obecny stan rejestrów: ta sama kontrola co przy wysyłce. Plik,
    którego nie da się odczytać jako JPK, dostaje brak zamiast wywrócić tekę; zostaje w tece, bo tyle wyszło."""
    bajty = sciezka.read_bytes()
    try:
        jpk_v7m.czas_wytworzenia_z_pliku(bajty)
    except (etree.LxmlError, AttributeError, ValueError):
        return [
            f"{rodzaj} za {okres} ({sciezka.name}): plik nie da się odczytać jako JPK "
            "(brak DataWytworzeniaJPK albo to nie XML)."
        ]
    try:
        if rodzaj == "JPK_V7M":
            uslugi_jpk.wymagaj_zgodnosci_pliku_v7m(cfg, conn, okres, bajty)
        else:
            uslugi_jpk.wymagaj_zgodnosci_pliku_v7k(cfg, conn, okres, bajty)
    except BladProgramuError as blad:
        return [f"{rodzaj} za {okres} ({sciezka.name}): plik JPK nie zgadza się z bieżącymi danymi: {blad}"]
    return []


def _wpis_jpk(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[_Wpis | None, list[str]]:
    """JPK_V7M albo JPK_V7K za okres, ten plik, który użytkownik wygenerował (`jpk v7m`, `jpk v7k`).
    Teka nie generuje deklaracji: zapis deklaracji to mutacja, a teka ma być zbieraniem dowodów."""
    for rodzaj, tabela in (("JPK_V7M", "jpk_v7m_deklaracja"), ("JPK_V7K", "jpk_v7k_deklaracja")):
        wiersz = conn.execute(f"SELECT sciezka_xml FROM {tabela} WHERE okres = ?", (okres,)).fetchone()
        if wiersz is None or not wiersz["sciezka_xml"]:
            continue
        sciezka = Path(str(wiersz["sciezka_xml"]))
        if not sciezka.is_file():
            return None, [f"{rodzaj} za {okres}: baza wskazuje {sciezka}, ale pliku tam nie ma."]
        return _Wpis(f"jpk/{sciezka.name}", sciezka, rodzaj), _braki_zgodnosci_jpk(cfg, conn, okres, rodzaj, sciezka)
    if _jpk_nie_dotyczy(cfg, conn, okres):
        return None, []
    return None, [
        f"JPK_V7 za {okres} nie jest wygenerowany. Zbuduj go poleceniem {_polecenie_jpk(conn, okres)} "
        "i dołóż do kolejnej teki."
    ]


#: Ewidencja VAT, której plik rejestru z `rejestr_vat.eksport` nie zawiera, albo którą JPK zbiera
#: inaczej niż CSV. Czyta je ten sam warunek co `jpk.dane.zbierz`. Każdy rodzaj z wierszami w okresie
#: idzie na listę braków z liczbą, żeby księgowa nie wzięła tekę za pełny rejestr.
_RODZAJE_POZA_REJESTREM: tuple[tuple[str, str], ...] = (
    (
        "import usług: w CSV rejestru ich nie ma, JPK zbiera je osobno",
        "SELECT COUNT(*) FROM rejestr_vat_import_uslug WHERE okres = ? AND anulowany_powod IS NULL",
    ),
    (
        "dostawy z art. 17 ust. 1 pkt 5 ustawy o VAT: w CSV rejestru ich nie ma, JPK zbiera je osobno",
        "SELECT COUNT(*) FROM rejestr_vat_dostawa_art17 WHERE okres = ? AND anulowany_powod IS NULL",
    ),
    (
        "zakupy na metodzie kasowej: CSV ma je całą kwotą w miesiącu wpływu, JPK bierze części z zapłat",
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE okres = ? AND kasowa = 1",
    ),
    (
        "sprzedaż na metodzie kasowej: CSV ma całą kwotę w miesiącu wystawienia, JPK wykazuje części z zapłat",
        "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE okres = ? AND kasowa = 1",
    ),
    (
        "WDT i eksport z K_21/K_22: CSV ma je w miesiącu wystawienia, JPK wykazuje je według dowodu wywozu",
        "SELECT COUNT(*) FROM rejestr_vat_sprzedaz w "
        "LEFT JOIN faktura_sprzedazy f ON f.id = w.faktura_sprzedazy_id "
        "WHERE w.okres = ? AND w.kasowa = 0 AND (w.k_21 IS NOT NULL OR w.k_22 IS NOT NULL) "
        "AND f.koryguje_fakture_id IS NULL",
    ),
)


def _braki_nabyc(conn: sqlite3.Connection, okres: str) -> list[str]:
    """WNT i import towarów z rejestru nabyc: CSV rejestru ich nie ma, JPK zbiera je osobno. Wycofane wpisy
    nie wchodzą do `wiersze_okresu`, więc nie są liczone."""
    braki: list[str] = []
    wiersze = rv_nabycie.wiersze_okresu(conn, okres)
    for rodzaj, opis in (("WNT", "WNT"), ("IMP", "import towarów")):
        grupa = [w for w in wiersze if w.rodzaj == rodzaj]
        if not grupa:
            continue
        netto = sum((w.netto_pln for w in grupa), Decimal("0"))
        vat = sum((w.podatek_pln for w in grupa), Decimal("0"))
        braki.append(
            f"rejestr VAT za {okres}, {opis}: w CSV rejestru ich nie ma, JPK zbiera je osobno "
            f"(wierszy: {len(grupa)}, netto {formatuj_kwote(netto)} zł, VAT {formatuj_kwote(vat)} zł)."
        )
    return braki


def _braki_czesci_z_innych_okresow(conn: sqlite3.Connection, okres: str) -> list[str]:
    """Części z zapłat metody kasowej za faktury z INNYCH okresów: JPK wykazuje je w tym miesiącu, CSV nie ma
    ich wcale. Części za faktury tego miesiąca są w CSV jako wiersze kasowe (`_RODZAJE_POZA_REJESTREM`)."""
    try:
        sprzedaz = sum(1 for w, _ in podatki_vat_kasowy.wiersze_okresu(conn, okres) if w["okres"] != okres)
        zakup = sum(1 for w, _ in podatki_vat_kasowy.zakupy_okresu(conn, okres) if w["okres"] != okres)
    except NieprawidloweDaneError as blad:
        return [f"rejestr VAT za {okres}, części z zapłat metody kasowej: nie da się ich policzyć: {blad}"]
    braki: list[str] = []
    if sprzedaz:
        braki.append(
            f"rejestr VAT za {okres}, części z zapłat metody kasowej za faktury sprzedaży z innych okresów: "
            f"w CSV rejestru ich nie ma, JPK zbiera je osobno (wierszy: {sprzedaz})."
        )
    if zakup:
        braki.append(
            f"rejestr VAT za {okres}, części z zapłat metody kasowej za zakupy z innych okresów: "
            f"w CSV rejestru ich nie ma, JPK zbiera je osobno (wierszy: {zakup})."
        )
    return braki


def _braki_rejestru(conn: sqlite3.Connection, okres: str) -> list[str]:
    """Braki teki wynikające z ewidencji VAT, której pliki rejestru nie pokazują tak jak JPK."""
    braki: list[str] = []
    for opis, zapytanie in _RODZAJE_POZA_REJESTREM:
        liczba = int(conn.execute(zapytanie, (okres,)).fetchone()[0])
        if liczba:
            braki.append(f"rejestr VAT za {okres}, {opis} (wierszy: {liczba}).")
    braki.extend(_braki_nabyc(conn, okres))
    braki.extend(_braki_czesci_z_innych_okresow(conn, okres))
    return braki


def _spis(wpisy: list[_Wpis]) -> str:
    bufor = io.StringIO()
    writer = pisarz_csv(bufor, lineterminator="\n")
    writer.writerow(("plik", "rodzaj", "sha256"))
    for wpis in wpisy:
        suma = hashlib.sha256(wpis.zrodlo.read_bytes()).hexdigest()
        writer.writerow((wpis.nazwa, wpis.rodzaj, suma))
    return bufor.getvalue()


def zbuduj_teke_ksiegowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: int,
    kontekst: Kontekst,
) -> WynikTeki:
    """Składa ZIP jednego miesiąca do `dane/eksport/teka-ksiegowa-{okres}.zip`.

    Miesiąc BEZ faktur nie jest odmawiany: puste rejestry w spisie mówią
    więcej niż odmowa, a księgowa dostaje spójny miesiąc, nie wyjątek.
    Czego wygenerować nie da się przez zbieranie (brak JPK, faktury bez
    plików), idzie na listę `braki` i do dziennika zdarzeń — ciche
    pominięcie wyglądałoby w biurze jak kompletna teka."""
    if not 1 <= miesiac <= 12:
        raise NieprawidloweDaneError(
            f"Miesiąc {miesiac} nie istnieje — podaj liczbę od 1 do 12.",
            kod="teka.zly_miesiac",
        )
    okres = f"{rok}-{miesiac:02d}"
    with operacja(conn, kontekst):
        wpisy_faktur, braki_faktur = _wpisy_faktur(conn, okres)
        wpisy_zakupow, braki_zakupow = _wpisy_faktur_zakupu(conn, okres)
        wpisy_rejestrow = _wpisy_rejestrow(cfg, conn, okres)
        wpis_jpk, braki_jpk = _wpis_jpk(cfg, conn, okres)
        wpisy = [
            *wpisy_faktur,
            *wpisy_zakupow,
            *wpisy_rejestrow,
            *( [wpis_jpk] if wpis_jpk is not None else [] ),
        ]
        braki = (*braki_faktur, *braki_zakupow, *_braki_rejestru(conn, okres), *braki_jpk)

        sciezka_zip = cfg.sciezka("eksport") / f"teka-ksiegowa-{okres}.zip"
        bufor = io.BytesIO()
        with zipfile.ZipFile(bufor, "w", compression=zipfile.ZIP_DEFLATED) as teka:
            for wpis in wpisy:
                teka.write(wpis.zrodlo, arcname=wpis.nazwa)
            teka.writestr("spis.csv", _spis(wpisy))
        nazwy = (*[wpis.nazwa for wpis in wpisy], "spis.csv")

        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn,
                operacja="teka_ksiegowa",
                encja="teka_ksiegowa",
                sciezka=sciezka_zip,
                bajty=bufor.getvalue(),
                dane_po={
                    "okres": okres,
                    "pliki": list(nazwy),
                    "braki": list(braki),
                    "sciezka_zip": str(sciezka_zip),
                },
            )
        return WynikTeki(sciezka_zip=sciezka_zip, pliki=nazwy, braki=braki)
