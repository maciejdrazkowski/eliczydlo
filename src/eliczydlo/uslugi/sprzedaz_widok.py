"""Sprzedaż miesiąca, karta faktury i dane faktury zastępczej: odczyt dla okna, strony i CLI.

Moduł tylko czyta. Filtry, stany i klucze czynności liczy tutaj, a okno i strona rysują to, co dostały.
Braki w księgach idą z tego samego odczytu co lista faktur sprzedaży (tor KPiR albo księgi spółki),
więc miesiąc, lista i karta nie mogą się rozjechać.

Miesiąc wyznacza data wystawienia. Dzień przychodu KPiR nie wchodzi tu do filtra, bo odczyt listy go nie niesie.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from lxml import etree

from eliczydlo.bank import rozrachunki
from eliczydlo.bledy import BladProgramuError, FakturyError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote_z_waluta
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury.widok import PozycjaZal15, WierszFaktury, pozycje_zal15
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.oss.sprzedaz import STATUSY_WYSTAWIONE
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import mail as uslugi_mail
from eliczydlo.uslugi import vat_kasowy as uslugi_vat_kasowy
from eliczydlo.uslugi import wezwania as uslugi_wezwania

#: Serie, których zastępstwo wystawia się tym samym formularzem co fakturę (FK ma własną ścieżkę korekty).
_SERIE_ZASTEPOWALNE = ("FV", "ZAL", "ROZ")


@dataclass(frozen=True)
class WierszSprzedazy:
    faktura_id: int
    numer: str
    data: str
    nabywca: str
    kwota_tekst: str
    stan_tekst: str
    #: `zwykla` bez uwagi, `uwaga` do załatwienia, `blad` gdy KSeF odmówił albo nie wiadomo, czy doszło.
    waga: Literal["zwykla", "uwaga", "blad"]
    #: Podzbiór `wszystkie`, `zaliczki`, `do_zalatwienia`, `po_terminie`, do których wiersz należy.
    filtry: tuple[str, ...]
    #: Klucze czynności; okno i strona rysują tylko te, które dostały.
    czynnosci: tuple[str, ...]


@dataclass(frozen=True)
class Liczniki:
    wszystkie: int
    zaliczki: int
    do_zalatwienia: int
    po_terminie: int


@dataclass(frozen=True)
class SprzedazMiesiaca:
    okres: str
    wiersze: tuple[WierszSprzedazy, ...]
    liczniki: Liczniki


@dataclass(frozen=True)
class DaneZastepczej:
    """Dane odrzuconej faktury, z których formularz wystawia zastępczą. Nic nie zapisuje i nie otwiera XML."""

    faktura_id: int
    numer: str
    seria: str
    rok: int
    nabywca_nip: str | None
    nabywca_nazwa: str | None
    nabywca_adres_l1: str
    nabywca_adres_l2: str
    nabywca_kod_kraju: str
    nabywca_rodzaj_id: str
    data_sprzedazy: str | None
    zaliczki: tuple[str, ...]


@dataclass(frozen=True)
class PozycjaPanelu:
    """Pozycja faktury z XML w postaci napisów do wyświetlenia."""

    lp: int
    nazwa: str
    ilosc: str
    jm: str
    cena_netto_tekst: str
    stawka_vat: str


@dataclass(frozen=True)
class WpisPanelu:
    """Wpis dziennika zdarzeń o tej fakturze. `dane_po` to surowy JSON; rozpakowuje go ekran."""

    ts: str
    operacja: str
    dane_po: str


@dataclass(frozen=True)
class PrzebiegProby:
    """Ostatnia próba wysyłki faktury. `otwarta` znaczy, że KSeF jeszcze nie odpowiedział."""

    proba_id: int
    srodowisko: str
    wynik: str | None
    szczegoly: str | None
    otwarta: bool


@dataclass(frozen=True)
class PanelFaktury:
    """Karta jednej faktury sprzedaży. `pozycje` idą z XML; gdy XML nie da się odtworzyć, są puste, a `powod_pozycji`
    mówi dlaczego. `czynnosci` to klucze, które okno i strona rysują."""

    wiersz: WierszFaktury
    brutto_tekst: str
    termin: date | None
    reszta_tekst: str
    pozycje: tuple[PozycjaPanelu, ...]
    powod_pozycji: str | None
    zaplaty: tuple[uslugi_vat_kasowy.ZaplataReczna, ...]
    historia: tuple[WpisPanelu, ...]
    pozycje_zal15: tuple[PozycjaZal15, ...]
    termin_dosylki: date | None
    proba: PrzebiegProby | None
    odbiorcy: tuple[str, ...]
    wezwanie_pdf: uslugi_wezwania.OstatnieWezwanie | None
    czynnosci: tuple[str, ...]


@dataclass(frozen=True)
class _Fakty:
    """Co wiadomo o fakturze przed wyborem kluczy. Każde pytanie o bazę wykonuje się raz, przed tym obiektem."""

    wiersz: WierszFaktury
    srodowisko: str
    #: Otwarta próba wysyłki (bez wyniku), jeśli jest.
    proba: sqlite3.Row | None
    odrzucona_niezastapiona: bool
    #: Dni po terminie z `przeterminowanie_dni`; `None`, gdy faktury nie ma czego wezwać.
    przeterminowanie: int | None
    #: Uwaga o pokryciu z raportu rozrachunków; `None`, gdy pokrycie jest znane.
    uwaga: str | None
    zaliczka_nierozliczona: bool
    #: Metoda kasowa VAT (`rejestr_vat_sprzedaz.kasowa`).
    kasowa: bool
    #: Suma ręcznych zapłat kasowych tej faktury.
    zaplacono_kasowo: Decimal
    #: Reszta do zapłaty z raportu rozrachunków (po wpłatach i zapłatach kasowych); `None`, gdy faktury tam nie ma.
    reszta: Decimal | None
    ma_zal15: bool
    #: Przypadek offline `komunikat`: stan końcowy, bez dosyłki.
    komunikat: bool
    #: Księgi handlowe spółki: tam przychód zaliczki idzie dekretem, a `zapisz_przychod` odmawia.
    handlowe: bool


def przeterminowanie_dni(zal: rozrachunki.FakturaNieoplacona | None) -> int | None:
    """Dni po terminie, gdy faktura jest naprawdę zaległa. Nadpłata (do_zaplaty <= 0) i uwaga o pokryciu wyłączają
    wezwanie, bo raport liczy dni także dla faktury, której firma jest winna pieniądze."""
    if zal is None or zal.uwaga_pokrycia is not None or zal.do_zaplaty <= 0:
        return None
    dni = zal.dni_po_terminie
    return dni if dni is not None and dni > 0 else None


def reszta_tekst(zal: rozrachunki.FakturaNieoplacona) -> str:
    """Reszta faktury do pokazania: zaległość, nadpłata jako „do zwrotu” albo uwaga o nieznanym pokryciu."""
    if zal.uwaga_pokrycia is not None:
        return f"reszta nieznana: {zal.uwaga_pokrycia}"
    if zal.do_zaplaty < 0:
        return f"do zwrotu {formatuj_kwote_z_waluta(-zal.do_zaplaty, zal.waluta)}"
    return formatuj_kwote_z_waluta(zal.do_zaplaty, zal.waluta)


def _klucze(f: _Fakty) -> tuple[str, ...]:
    """Klucze czynności faktury. Warunki pochodzą z tego samego odczytu co lista i karta, a nie z klienta."""
    w = f.wiersz
    wystawiona = w.status in STATUSY_WYSTAWIONE
    offline_z_dosylka = w.status == "offline" and not f.komunikat
    proba = f.proba
    warunki: tuple[tuple[bool, str], ...] = (
        (w.status in ("wyslana", "przyjeta", "offline"), "wyslij_mail"),
        (bool(w.sciezka_pdf), "pdf"),
        (wystawiona and f.przeterminowanie is not None, "wezwanie"),
        (w.status == "robocza", "popraw_cene"),
        (wystawiona, "wystaw_podobna"),
        (wystawiona and w.seria == "FV", "powtarzaj"),
        (wystawiona and w.seria == "FV" and f.kasowa and f.reszta is not None and f.reszta > 0, "gotowka"),
        (wystawiona and f.zaplacono_kasowo > 0, "cofnij_gotowke"),
        (bool(w.braki_ksiegowania) and not w.potrzebuje_kursu, "dopisz_do_ksiag"),
        (w.potrzebuje_kursu, "pobierz_kurs"),
        (proba is not None, "zapytaj_ksef"),
        (proba is not None, "sprawdzilem_w_ksef"),
        (proba is not None and ksef_proba.dostala_duplikat(proba), "numer_zajety"),
        (w.ponowienie_mozliwe, "wyslij_ponownie"),
        (w.zamkniecie_mozliwe, "zamknij_fakture"),
        (offline_z_dosylka and w.srodowisko_offline == f.srodowisko, "doslij"),
        (offline_z_dosylka, "powod_awarii"),
        (offline_z_dosylka and not w.srodowisko_offline, "gdzie_wystawiono"),
        (wystawiona and f.ma_zal15, "rodzaj_zal15"),
        (w.seria == "ZAL" and f.zaliczka_nierozliczona, "wystaw_rozliczeniowa"),
        (w.seria == "ZAL" and f.zaliczka_nierozliczona and not f.handlowe, "zapisz_przychod"),
        (w.status == "robocza", "dokoncz_szkic"),
        (f.odrzucona_niezastapiona and w.seria in _SERIE_ZASTEPOWALNE, "wystaw_zastepcza"),
    )
    return tuple(klucz for warunek, klucz in warunki if warunek)


def _stan(f: _Fakty) -> str:
    """Napis stanu w kolumnie listy i na karcie."""
    w = f.wiersz
    if f.proba is not None:
        return "Nie wiadomo, czy doszła do KSeF"
    if w.status == "robocza":
        return "Niedokończona"
    if w.status == "odrzucona":
        if w.seria == "FK":
            return "Odrzucona przez KSeF. Wystaw korektę jeszcze raz z faktury korygowanej."
        return "Odrzucona przez KSeF"
    if w.status == "wyslana" and w.nr_ksef is None:
        return "Wysyłka w toku, KSeF jeszcze nie odpowiedział"
    if w.status == "offline" and f.komunikat:
        return "Offline, bez dosyłki (przypadek komunikat)"
    if w.status == "offline":
        return "Do dosłania do KSeF"
    if f.uwaga is not None:
        return f"Reszta nieznana: {f.uwaga}"
    if f.przeterminowanie is not None:
        return f"po terminie {f.przeterminowanie} dni"
    if f.zaliczka_nierozliczona:
        return "Czeka na fakturę rozliczeniową"
    if w.braki_ksiegowania:
        return f"Brakuje: {w.braki_ksiegowania}"
    return "komplet"


def _roki_faktur(conn: sqlite3.Connection, faktura_ids: set[int]) -> set[int]:
    if not faktura_ids:
        return set()
    znaki = ",".join("?" for _ in faktura_ids)
    return {
        int(w[0])
        for w in conn.execute(f"SELECT rok FROM faktura_sprzedazy WHERE id IN ({znaki})", tuple(faktura_ids)).fetchall()
    }


def _ids_faktur(conn: sqlite3.Connection, warunek: str) -> set[int]:
    """Id faktur spełniających stały warunek z kodu (nigdy z danych użytkownika)."""
    return {int(w[0]) for w in conn.execute(f"SELECT id FROM faktura_sprzedazy WHERE {warunek}").fetchall()}


def _otwarte_proby(conn: sqlite3.Connection) -> dict[int, sqlite3.Row]:
    """Otwarta próba każdej faktury, najwyżej jedna (indeks `uq_proba_wysylki_ksef_otwarta`)."""
    poprzednia = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute("SELECT * FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL ORDER BY id").fetchall()
    finally:
        conn.row_factory = poprzednia
    return {int(w["faktura_id"]): w for w in wiersze}


def _zaplacone_kasowo(conn: sqlite3.Connection) -> dict[int, Decimal]:
    """Suma ręcznych zapłat kasowych sprzedaży, po fakturze."""
    suma: dict[int, Decimal] = {}
    for z in uslugi_vat_kasowy.lista_zaplat(conn):
        if z.rodzaj == "sprzedaz":
            suma[z.faktura_id] = suma.get(z.faktura_id, Decimal("0")) + z.kwota_brutto
    return suma


def _faktury_z_zal15(conn: sqlite3.Connection) -> set[int]:
    return {int(w[0]) for w in conn.execute("SELECT DISTINCT faktura_id FROM pozycja_faktury_sprzedazy WHERE zalacznik_15 = 1")}


def wiersz_faktury(cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int) -> WierszFaktury | None:
    """Jedna faktura sprzedaży z brakami, ten sam wiersz co lista roku. Tor księgowy (KPiR albo księgi spółki)
    wybiera tutaj konfiguracja, a nie adapter okna, bo adapter nie może rozgałęziać toru."""
    if ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ksiegi_dokumenty.wiersz_z_brakami_w_ksiegach(cfg, conn, faktura_id)
    return uslugi_faktury.wiersz_z_brakami(cfg, conn, faktura_id)


def sprzedaz_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, dzisiaj: date, srodowisko: str
) -> SprzedazMiesiaca:
    """Faktury sprzedaży okresu `okres` (`RRRR-MM`) oraz te z innych miesięcy, które czekają na załatwienie albo są
    po terminie. Każdy rok z kandydatów czyta się raz. `dzisiaj` liczy przeterminowanie, a `srodowisko` idzie do
    klucza `doslij`: dosyłka wysyła fakturę tylko do środowiska, które zapisano przy wystawieniu."""
    handlowe = ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    niezaksiegowane = (
        ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) if handlowe else uslugi_faktury.niezaksiegowane(cfg, conn)
    )
    otwarte = _otwarte_proby(conn)
    offline = _ids_faktur(conn, "status = 'offline'")
    komunikat = _ids_faktur(conn, "offline_przypadek = 'komunikat'")
    robocze = _ids_faktur(conn, "status = 'robocza'")
    raport = {f.faktura_id: f for f in rozrachunki.zbuduj_raport(conn, dzisiaj).nieoplacone_faktury}
    odrzucone = {o.faktura_id: o for o in uslugi_faktury.odrzucone(conn)}
    zaliczki = {z.faktura_id for z in uslugi_faktury.zaliczki_nierozliczone(conn)}
    zaplacone = _zaplacone_kasowo(conn)
    kasowe = _ids_faktur(conn, "id IN (SELECT faktura_sprzedazy_id FROM rejestr_vat_sprzedaz WHERE kasowa = 1)")
    zal15 = _faktury_z_zal15(conn)
    kandydaci = (
        {f.faktura_id for f in niezaksiegowane} | set(otwarte) | offline | set(raport) | set(odrzucone)
        | zaliczki | robocze
    )
    lata = {int(okres[:4])} | _roki_faktur(conn, kandydaci)

    listy: list[WierszFaktury] = []
    for rok in sorted(lata):
        if handlowe:
            listy += ksiegi_dokumenty.wiersze_roku_z_brakami_w_ksiegach(cfg, conn, rok)
        else:
            listy += uslugi_faktury.wiersze_roku_z_brakami(cfg, conn, rok)

    wiersze: list[WierszSprzedazy] = []
    for w in listy:
        odrzucona = odrzucone.get(w.id)
        zal = raport.get(w.id)
        przeterminowanie = przeterminowanie_dni(zal)
        fakty = _Fakty(
            wiersz=w,
            srodowisko=srodowisko,
            proba=otwarte.get(w.id),
            odrzucona_niezastapiona=odrzucona is not None and odrzucona.do_zalatwienia,
            przeterminowanie=przeterminowanie,
            uwaga=zal.uwaga_pokrycia if zal is not None else None,
            zaliczka_nierozliczona=w.id in zaliczki,
            kasowa=w.id in kasowe,
            zaplacono_kasowo=zaplacone.get(w.id, Decimal("0")),
            reszta=zal.do_zaplaty if zal is not None else None,
            ma_zal15=w.id in zal15,
            komunikat=w.id in komunikat,
            handlowe=handlowe,
        )
        wszystkie = w.data_wystawienia is not None and w.data_wystawienia[:7] == okres
        po_terminie = przeterminowanie is not None
        do_zal = (
            w.status == "robocza"
            or (w.status == "offline" and not fakty.komunikat)
            or fakty.odrzucona_niezastapiona
            or (w.status == "wyslana" and w.nr_ksef is None)
            or fakty.proba is not None
            or bool(w.braki_ksiegowania)
            or fakty.zaliczka_nierozliczona
        )
        if not (wszystkie or do_zal or po_terminie):
            continue
        filtry = tuple(
            nazwa
            for nazwa, warunek in (
                ("wszystkie", wszystkie),
                ("zaliczki", wszystkie and w.seria in ("ZAL", "ROZ")),
                ("do_zalatwienia", do_zal),
                ("po_terminie", po_terminie),
            )
            if warunek
        )
        waga: Literal["zwykla", "uwaga", "blad"]
        if fakty.proba is not None or fakty.odrzucona_niezastapiona:
            waga = "blad"
        elif do_zal or po_terminie:
            waga = "uwaga"
        else:
            waga = "zwykla"
        wiersze.append(
            WierszSprzedazy(
                faktura_id=w.id,
                numer=w.numer,
                data=w.data_wystawienia or "",
                nabywca=w.nabywca_nazwa or "",
                kwota_tekst=formatuj_kwote_z_waluta(w.brutto, w.waluta) if w.brutto is not None else "",
                stan_tekst=_stan(fakty),
                waga=waga,
                filtry=filtry,
                czynnosci=_klucze(fakty),
            )
        )

    liczniki = Liczniki(
        wszystkie=sum(1 for z in wiersze if "wszystkie" in z.filtry),
        zaliczki=sum(1 for z in wiersze if "zaliczki" in z.filtry),
        do_zalatwienia=sum(1 for z in wiersze if "do_zalatwienia" in z.filtry),
        po_terminie=sum(1 for z in wiersze if "po_terminie" in z.filtry),
    )
    return SprzedazMiesiaca(okres=okres, wiersze=tuple(wiersze), liczniki=liczniki)


def _pozycje(
    conn: sqlite3.Connection, faktura_id: int, waluta: str
) -> tuple[tuple[PozycjaPanelu, ...], str | None]:
    """Pozycje z XML. Gdy XML nie daje się odtworzyć, wynik to pusta krotka i powód. Brak pliku sprawdza się przed
    odtworzeniem, bo `odtworz` dla brakującego pliku rzuca zwykły `ValueError`, a uszkodzony XML daje lxml."""
    wiersz = conn.execute("SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    if wiersz is None or not wiersz[0]:
        return (), "faktura nie ma zapisanej ścieżki pliku XML"
    if not Path(wiersz[0]).is_file():
        return (), f"plik XML faktury nie istnieje: {wiersz[0]}"
    try:
        dane = faktury_odtworz.odtworz_z_bazy(conn, faktura_id)
    except (BladProgramuError, OSError, ValueError, etree.XMLSyntaxError) as blad:
        return (), str(blad)
    return (
        tuple(
            PozycjaPanelu(
                lp=lp,
                nazwa=p.nazwa,
                ilosc=str(p.ilosc),
                jm=p.jm,
                cena_netto_tekst=formatuj_kwote_z_waluta(p.cena_netto, waluta),
                stawka_vat=p.stawka_vat,
            )
            for lp, p in enumerate(dane.pozycje, start=1)
        ),
        None,
    )


def _historia(conn: sqlite3.Connection, faktura_id: int) -> tuple[WpisPanelu, ...]:
    wiersze = conn.execute(
        "SELECT ts, operacja, dane_po FROM dziennik_zdarzen "
        "WHERE encja = 'faktura_sprzedazy' AND encja_id = ? ORDER BY id",
        (faktura_id,),
    ).fetchall()
    return tuple(WpisPanelu(ts=str(ts), operacja=str(operacja), dane_po=str(dane or "")) for ts, operacja, dane in wiersze)


def _ostatnia_proba(conn: sqlite3.Connection, faktura_id: int) -> PrzebiegProby | None:
    poprzednia = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT id, srodowisko, wynik, szczegoly, zakonczono_ts FROM proba_wysylki_ksef "
            "WHERE faktura_id = ? ORDER BY id DESC LIMIT 1",
            (faktura_id,),
        ).fetchone()
    finally:
        conn.row_factory = poprzednia
    if wiersz is None:
        return None
    return PrzebiegProby(
        proba_id=int(wiersz["id"]),
        srodowisko=str(wiersz["srodowisko"]),
        wynik=wiersz["wynik"],
        szczegoly=wiersz["szczegoly"],
        otwarta=wiersz["zakonczono_ts"] is None,
    )


def _termin_z_xml(conn: sqlite3.Connection, faktura_id: int) -> date | None:
    """Termin płatności z XML, gdy faktury nie ma w raporcie rozrachunków. Brak pliku albo błąd odczytu to brak terminu."""
    try:
        return faktury_odtworz.termin_platnosci_z_xml(conn, faktura_id)
    except (BladProgramuError, ValueError, OSError, etree.XMLSyntaxError):
        return None


def panel_faktury(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int, *, dzisiaj: date, srodowisko: str
) -> PanelFaktury | None:
    """Karta jednej faktury: wiersz z brakami (ten sam co lista), termin, reszta, pozycje z XML, zapłaty, historia,
    załącznik 15, termin dosyłki, ostatnia próba KSeF, odbiorcy, wezwanie i klucze czynności.
    `None`, gdy faktury nie ma. Nic nie zapisuje."""
    w = wiersz_faktury(cfg, conn, faktura_id)
    if w is None:
        return None
    handlowe = ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    zal = next(
        (f for f in rozrachunki.zbuduj_raport(conn, dzisiaj).nieoplacone_faktury if f.faktura_id == faktura_id),
        None,
    )
    if zal is not None:
        reszta = reszta_tekst(zal)
    elif w.status in STATUSY_WYSTAWIONE:
        reszta = "nie ma zaległości"
    else:
        reszta = ""
    pozycje, powod = _pozycje(conn, faktura_id, w.waluta)
    zaplaty = tuple(
        z for z in uslugi_vat_kasowy.lista_zaplat(conn) if z.rodzaj == "sprzedaz" and z.faktura_id == faktura_id
    )
    zal15 = pozycje_zal15(conn, faktura_id)
    kasowa = conn.execute(
        "SELECT 1 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ? AND kasowa = 1", (faktura_id,)
    ).fetchone()
    komunikat = conn.execute(
        "SELECT 1 FROM faktura_sprzedazy WHERE id = ? AND offline_przypadek = 'komunikat'", (faktura_id,)
    ).fetchone()
    fakty = _Fakty(
        wiersz=w,
        srodowisko=srodowisko,
        proba=ksef_proba.otwarta_proba(conn, faktura_id),
        odrzucona_niezastapiona=any(
            o.faktura_id == faktura_id and o.do_zalatwienia for o in uslugi_faktury.odrzucone(conn)
        ),
        przeterminowanie=przeterminowanie_dni(zal),
        uwaga=zal.uwaga_pokrycia if zal is not None else None,
        zaliczka_nierozliczona=any(z.faktura_id == faktura_id for z in uslugi_faktury.zaliczki_nierozliczone(conn)),
        kasowa=kasowa is not None,
        zaplacono_kasowo=sum((z.kwota_brutto for z in zaplaty), Decimal("0")),
        reszta=zal.do_zaplaty if zal is not None else None,
        ma_zal15=bool(zal15),
        komunikat=komunikat is not None,
        handlowe=handlowe,
    )
    termin_dosylki: date | None = None
    if w.status == "offline":
        przypadek = uslugi_ksef.zadeklarowany_przypadek(conn, faktura_id)
        termin_dosylki = uslugi_ksef.termin_dosylki_faktury(conn, faktura_id) or (
            przypadek.termin_dosylki if przypadek is not None else None
        )
    return PanelFaktury(
        wiersz=w,
        brutto_tekst=formatuj_kwote_z_waluta(w.brutto, w.waluta) if w.brutto is not None else "",
        termin=zal.termin_platnosci if zal is not None else _termin_z_xml(conn, faktura_id),
        reszta_tekst=reszta,
        pozycje=pozycje,
        powod_pozycji=powod,
        zaplaty=zaplaty,
        historia=_historia(conn, faktura_id),
        pozycje_zal15=zal15,
        termin_dosylki=termin_dosylki,
        proba=_ostatnia_proba(conn, faktura_id),
        odbiorcy=uslugi_mail.poprzedni_odbiorcy(conn, w.nabywca_nip or ""),
        wezwanie_pdf=uslugi_wezwania.ostatnie_wezwanie(conn, faktura_id),
        czynnosci=_klucze(fakty),
    )


def dane_zastepczej(conn: sqlite3.Connection, faktura_id: int) -> DaneZastepczej:
    """Dane odrzuconej faktury do formularza zastępczej. Odmawia, gdy faktury nie ma, nie jest odrzucona, jest już
    zastąpiona albo jej seria nie ma zastępstwa. Nie otwiera XML: dane idą z kolumn faktury."""
    odrzucona = next((o for o in uslugi_faktury.odrzucone(conn) if o.faktura_id == faktura_id), None)
    if odrzucona is None or not odrzucona.do_zalatwienia or odrzucona.seria not in _SERIE_ZASTEPOWALNE:
        raise FakturyError(
            "Tej faktury nie można zastąpić: nie jest odrzucona przez KSeF, jest już zastąpiona albo jej seria "
            "nie ma zastępstwa w tym formularzu.",
            kod="faktury.wystaw_faktury",
        )
    wiersz = conn.execute(
        "SELECT numer, seria, rok, nabywca_nip, nabywca_nazwa, nabywca_adres, nabywca_kod_kraju, "
        "nabywca_rodzaj_id, data_sprzedazy FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    czesci = (wiersz[5] or "").split(", ", 1)
    zaliczki: tuple[str, ...] = ()
    if wiersz[1] == "ROZ":
        ids = faktury_odtworz.zaliczki_rozliczenia_ids(conn, faktura_id)
        zaliczki = tuple(
            str(conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zal_id,)).fetchone()[0])
            for zal_id in ids
        )
    return DaneZastepczej(
        faktura_id=faktura_id,
        numer=wiersz[0],
        seria=wiersz[1],
        rok=int(wiersz[2]),
        nabywca_nip=wiersz[3],
        nabywca_nazwa=wiersz[4],
        nabywca_adres_l1=czesci[0],
        nabywca_adres_l2=czesci[1] if len(czesci) > 1 else "",
        nabywca_kod_kraju=wiersz[6],
        nabywca_rodzaj_id=wiersz[7],
        data_sprzedazy=wiersz[8],
        zaliczki=zaliczki,
    )
