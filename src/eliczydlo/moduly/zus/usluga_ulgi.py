"""Usługa ulgi na start i składek preferencyjnych: sprawdzenie i zapis ulgi, koniec jej okna i okna ulg osoby."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import assert_never

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import baza, baza_ulgi, usluga_kartoteka, usluga_zaplata
from eliczydlo.moduly.zus.dane_kartoteka import OkresOsoby, RodzajUlgi, Skladka, SkutekZapisu, WynikZapisu
from eliczydlo.moduly.zus.dane_tytul import RodzajTytulu
from eliczydlo.moduly.zus.dane_ulgi import (
    DaneKoncaUlgi,
    DanePreferencji,
    DaneUlgiNaStart,
    OknoUlgi,
    WierszUlgi,
    ZapiszUlge,
)
from eliczydlo.moduly.zus.reguly_tytul import brak_odpowiedzi
from eliczydlo.moduly.zus.reguly_ulgi import WYBOR_KONIEC_ULGI, WYBOR_PREFERENCJI, WYBOR_ULGA_NA_START
from eliczydlo.silnik import dziennik, potwierdzenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_przed
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Wybor

_OPERACJA = "zus.ulga_zapisz"
_TABELA = "ulga_skladkowa"
_KONIEC_HORYZONTU = date(9999, 12, 31)
_POCZATEK_HORYZONTU = date(1, 1, 1)
_NAZWY = {
    RodzajUlgi.ULGA_NA_START: "Ulga na start",
    RodzajUlgi.PREFERENCYJNE: "Składki preferencyjne",
    RodzajUlgi.MZP: "Mały ZUS Plus",
}


@dataclass(frozen=True, slots=True)
class _Przygotowana:
    # Dzień końca po sprawdzeniu, `None` znaczy okno bez końca (tylko Mały ZUS Plus), i podgląd.
    do: date | None
    podglad: SkutekZapisu


def _okres(k: Kontekst, okres_id: int) -> OkresOsoby:
    okres = baza.wczytaj_okres(k.conn, okres_id)
    if okres is None:
        raise KeyError(f"Brak okresu ubezpieczenia {okres_id}.")
    return okres


def _rodzaj_osoby(k: Kontekst, osoba_id: int) -> RodzajTytulu:
    rola = usluga_osoby.osoba(k, osoba_id).rola
    match rola:
        case Rola.OSOBA_WSPOLPRACUJACA:
            return RodzajTytulu.OSOBA_WSPOLPRACUJACA
        case Rola.WLASCICIEL | Rola.WSPOLNIK:
            return RodzajTytulu.DZIALALNOSC
        case _:
            raise ValueError(f"Okres ubezpieczenia osoby z rolą {rola.value} to błąd programu.")


def _objecie(k: Kontekst, osoba_id: int, poczatek: date) -> date | None:
    # Objęcie to pierwszy okres osoby z emerytalnym, zaczynający się od podjęcia działalności. Brak takiego okresu
    # znaczy, że osoba nie została jeszcze zgłoszona.
    okresy = usluga_kartoteka.okresy(k, osoba_id, Okres(poczatek, _KONIEC_HORYZONTU))
    return min((o.od for o in okresy if o.od >= poczatek and Skladka.EMERYTALNE in o.zakres), default=None)


def _licz[D](k: Kontekst, wybor: Wybor[D], dane: D, dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _dane_start(
    k: Kontekst,
    osoba_id: int,
    rodzaj: RodzajTytulu,
    p: ZapiszUlge,
) -> DaneUlgiNaStart:
    return DaneUlgiNaStart(
        rodzaj=rodzaj,
        poczatek_dzialalnosci=p.poczatek_dzialalnosci,
        pierwsza_dzialalnosc=p.pierwsza_dzialalnosc,
        koniec_poprzedniej_dzialalnosci=p.koniec_poprzedniej,
        praca_dla_bylego_pracodawcy=p.byly_pracodawca,
        ubezpieczenie_rolnicze_art_5a=p.rolnik_art_5a,
        objecie_ubezpieczeniami_od=_objecie(k, osoba_id, p.poczatek_dzialalnosci),
    )


def _dane_preferencji(
    k: Kontekst,
    osoba_id: int,
    rodzaj: RodzajTytulu,
    p: ZapiszUlge,
) -> DanePreferencji:
    objecie = _objecie(k, osoba_id, p.poczatek_dzialalnosci)
    if objecie is None:
        # Preferencje biegną od objęcia, więc bez zgłoszenia wynik nie istnieje.
        raise brak_odpowiedzi("objecie_ubezpieczeniami_od")
    inna = bool(usluga_kartoteka.okresy_wspolnika(k, osoba_id, Okres(p.poczatek_dzialalnosci, p.poczatek_dzialalnosci)))
    return DanePreferencji(
        rodzaj=rodzaj,
        poczatek_dzialalnosci=p.poczatek_dzialalnosci,
        objecie_ubezpieczeniami_od=objecie,
        pierwsza_dzialalnosc=p.pierwsza_dzialalnosc,
        koniec_poprzedniej_dzialalnosci=p.koniec_poprzedniej,
        inna_dzialalnosc_trwa=inna,
        praca_dla_bylego_pracodawcy=p.byly_pracodawca,
    )


def _data_ustalenia(w: Obliczenie, klucz: str) -> date:
    wartosc = w.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest dniem to błąd programu.")
    return wartosc


def sprawdz_ulge(k: Kontekst, p: ZapiszUlge, dzien: date) -> Obliczenie:
    okres = _okres(k, p.okres_id)
    rodzaj = _rodzaj_osoby(k, okres.osoba_id)
    match p.rodzaj:
        case RodzajUlgi.ULGA_NA_START:
            return _licz(k, WYBOR_ULGA_NA_START, _dane_start(k, okres.osoba_id, rodzaj, p), dzien)
        case RodzajUlgi.PREFERENCYJNE:
            return _licz(k, WYBOR_PREFERENCJI, _dane_preferencji(k, okres.osoba_id, rodzaj, p), dzien)
        case RodzajUlgi.MZP:
            # Podstawę i limit Małego ZUS Plus liczy usluga_mzp, bo ona czyta miesiące z podlegania.
            raise ValueError("Okno Małego ZUS Plus nie ma reguły ulgi, podstawę i limit liczy usluga_mzp.")
        case _:
            assert_never(p.rodzaj)


def _z_wiersza(w: WierszUlgi) -> ZapiszUlge:
    # Wiersz zapisu odtwarza dane reguły z kolumn. Podstawa prawna nie wchodzi do reguły, więc jej tu nie ma.
    return ZapiszUlge(
        id=w.id,
        okres_id=w.okres_id,
        rodzaj=w.rodzaj,
        od=w.od,
        do=w.do,
        poczatek_dzialalnosci=w.liczona_od if w.liczona_od is not None else w.od,
        pierwsza_dzialalnosc=w.pierwsza_dzialalnosc,
        koniec_poprzedniej=w.koniec_poprzedniej,
        byly_pracodawca=w.byly_pracodawca,
        rolnik_art_5a=w.rolnik_art_5a,
        podstawa_prawna="",
    )


def prawo_do_ulgi(k: Kontekst, osoba_id: int, rodzaj: RodzajUlgi, dzien: date) -> Obliczenie:
    wiersz = baza_ulgi.ostatnia(k.conn, osoba_id, rodzaj, dzien)
    if wiersz is None:
        raise Odmowa(
            "zus.brak_ulgi",
            "Ta osoba nie ma zapisanej takiej ulgi.",
            "Zapisz ulgę albo wybierz inną.",
            pole="rodzaj",
        )
    return sprawdz_ulge(k, _z_wiersza(wiersz), dzien)


def _przygotuj(k: Kontekst, p: ZapiszUlge) -> _Przygotowana:
    okres = _okres(k, p.okres_id)
    if p.rodzaj is RodzajUlgi.MZP:
        # Okno MZP nie ma reguły końca: koniec podaje usluga_mzp z limitu miesięcy, a bez końca okno trwa otwarte.
        if p.do is not None and p.do < p.od:
            raise Odmowa(
                "zus.ulga_nie_przysluguje",
                "Ta ulga nie przysługuje w podanych dniach.",
                "Sprawdź daty okna.",
                pole="do",
            )
        return _podglad(k, p, okres, p.do)
    w = sprawdz_ulge(k, p, p.od)
    match p.rodzaj:
        case RodzajUlgi.ULGA_NA_START:
            koniec_bez_do = _data_ustalenia(w, "obowiazek_od")
        case RodzajUlgi.PREFERENCYJNE:
            koniec_bez_do = _data_ustalenia(w, "po_okresie_preferencji")
        case RodzajUlgi.MZP:
            raise ValueError("Okno Małego ZUS Plus obsługuje gałąź wyżej, nie regułę końca.")
        case _:
            assert_never(p.rodzaj)
    # Bez podanego końca ulga trwa do dnia przed pierwszym dniem bez niej.
    do_auto = dzien_przed(koniec_bez_do)
    if do_auto < p.od:
        raise Odmowa(
            "zus.ulga_nie_przysluguje",
            "Ta ulga nie przysługuje w podanych dniach.",
            "Sprawdź warunki ulgi.",
            pole="rodzaj",
        )
    if p.do is not None and p.do > do_auto:
        raise Odmowa(
            "zus.ulga_nie_przysluguje",
            "Ta ulga nie przysługuje w podanych dniach.",
            f"Sprawdź warunki albo skróć okres do {do_auto:%d.%m.%Y}.",
            pole="do",
        )
    return _podglad(k, p, okres, do_auto if p.do is None else p.do)


def _podglad(k: Kontekst, p: ZapiszUlge, okres: OkresOsoby, do: date | None) -> _Przygotowana:
    nachodzace = baza_ulgi.nakladajace(k.conn, p.okres_id, p.rodzaj, p.od, _KONIEC_HORYZONTU if do is None else do, p.id)
    if nachodzace:
        n = nachodzace[0]
        koniec_n = "bez końca" if n.do is None else f"{n.do:%d.%m.%Y}"
        raise Odmowa(
            "zus.okres_nachodzi",
            f"Ten okres nachodzi na zapisany okres od {n.od:%d.%m.%Y} do {koniec_n}.",
            "Popraw daty albo wycofaj tamten wpis.",
            pole="od",
        )
    # Okno bez końca liczy korektę do końca bieżącego roku, bo rozliczone miesiące nie sięgają dalej.
    skutek_do = max(p.od, k.zegar.dzis().replace(month=12, day=31)) if do is None else do
    skutek = usluga_zaplata.skutek_zmiany(k, okres.osoba_id, Okres(p.od, skutek_do))
    koniec_tekst = "bez końca" if do is None else f"do {do:%d.%m.%Y}"
    podglad = SkutekZapisu(
        id=None,
        przed="Brak wpisu." if p.id is None else "Poprzedni wpis zostanie wycofany.",
        po=f"{_NAZWY[p.rodzaj]} od {p.od:%d.%m.%Y} {koniec_tekst}.",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )
    return _Przygotowana(do=do, podglad=podglad)


def podglad_zapisz_ulge(k: Kontekst, p: ZapiszUlge) -> SkutekZapisu:
    return _przygotuj(k, p).podglad


def zapisz_ulge(k: Kontekst, p: ZapiszUlge) -> WynikZapisu:
    przygotowana = _przygotuj(k, p)
    potwierdzenie.sprawdz(k, przygotowana.podglad)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        przed: WierszUlgi | None = None
        if p.id is not None:
            przed = baza_ulgi.wczytaj(k.conn, p.id)
            if przed is None:
                raise KeyError(f"Brak ulgi {p.id}.")
            baza_ulgi.wycofaj(k.conn, p.id, teraz)
        wpis = baza_ulgi.dodaj(
            k.conn,
            okres_id=p.okres_id,
            rodzaj=p.rodzaj,
            od=p.od,
            do=przygotowana.do,
            podstawa_prawna=p.podstawa_prawna,
            liczona_od=p.poczatek_dzialalnosci,
            pierwsza=p.pierwsza_dzialalnosc,
            koniec=p.koniec_poprzedniej,
            byly=p.byly_pracodawca,
            rolnik=p.rolnik_art_5a,
            teraz=teraz,
        )
        po = baza_ulgi.wczytaj(k.conn, wpis)
        dziennik.zapisz(k, _OPERACJA, _TABELA, wpis, przed, po)
    return WynikZapisu(
        id=wpis,
        do_korekty=przygotowana.podglad.do_korekty,
        uwagi=przygotowana.podglad.uwagi,
    )


def _poczatek_liczenia(k: Kontekst, osoba_id: int, w: WierszUlgi) -> date:
    # Koniec ulgi liczy się od dnia podjęcia, a preferencji od objęcia; bez objęcia od początku okresu.
    if w.rodzaj is RodzajUlgi.ULGA_NA_START:
        return w.liczona_od if w.liczona_od is not None else w.od
    objecie = _objecie(k, osoba_id, w.liczona_od if w.liczona_od is not None else w.od)
    return w.od if objecie is None else objecie


def _koniec_okna(k: Kontekst, osoba_id: int, w: WierszUlgi) -> date | None:
    # Wiersz przeniesiony bez końca kończy się dniem przed pierwszym dniem po ulgach z reguły końca.
    if w.do is not None or w.rodzaj is RodzajUlgi.MZP:
        return w.do
    liczona_od = _poczatek_liczenia(k, osoba_id, w)
    wynik = _licz(
        k,
        WYBOR_KONIEC_ULGI,
        DaneKoncaUlgi(rodzaj_ulgi=w.rodzaj, liczona_od=liczona_od),
        liczona_od,
    )
    return dzien_przed(_data_ustalenia(wynik, "pierwszy_dzien_po"))


def ulgi_okresu(k: Kontekst, okres_ubezpieczenia_id: int) -> tuple[OknoUlgi, ...]:
    # Okna ulg okresu: niewycofane, z końcem po przycięciu. Czyta je kartoteka przy podleganiu.
    osoba_id = _okres(k, okres_ubezpieczenia_id).osoba_id
    return tuple(
        OknoUlgi(id=w.id, rodzaj=w.rodzaj, od=w.od, do=_koniec_okna(k, osoba_id, w))
        for w in baza_ulgi.aktywne_okresu(k.conn, okres_ubezpieczenia_id)
    )


def ulgi_osoby(k: Kontekst, osoba_id: int) -> tuple[OknoUlgi, ...]:
    okna: list[OknoUlgi] = []
    for okres in usluga_kartoteka.okresy(k, osoba_id, Okres(_POCZATEK_HORYZONTU, _KONIEC_HORYZONTU)):
        okna.extend(ulgi_okresu(k, okres.id))
    return tuple(sorted(okna, key=lambda okno: okno.od))
