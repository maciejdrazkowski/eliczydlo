"""Usługa umów płacowych: dodanie, zmiana warunków od dnia, odczyt okien, tytuł ubezpieczeń, zgłoszenia i etaty.

Zapis idzie w jednej transakcji z dziennikiem. Odmowy bazy wracają jako `Odmowa`, a reguły sprawdza `reguly_umowa`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from fractions import Fraction

from eliczydlo.moduly.place import baza_umowa as baza
from eliczydlo.moduly.place import reguly_umowa
from eliczydlo.moduly.place.dane_tytul import DaneStudenta
from eliczydlo.moduly.place.dane_umowa import (
    DodajUmowe,
    InnyTytul,
    Kup,
    ListaUmow,
    OknoEtatu,
    PokazUmowy,
    RodzajUmowy,
    WarunkiUmowy,
    WierszUmowy,
    ZapisanaUmowa,
    ZgloszeniMiesiaca,
    ZmienUmowe,
    UmowaPlacowa,
    ZwolnienieFp,
)
from eliczydlo.moduly.place.reguly_student import WYBOR_STUDENTA
from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "umowa_placowa"
_KLUCZ_TYTULU = "place.tytul_ubezpieczenia"
_KLUCZ_WIEKU_UCZNIA = "place.wiek_ucznia_zlecenie"
_ROLE_BEZ_SKLADEK = (Rola.WLASCICIEL, Rola.OSOBA_WSPOLPRACUJACA)


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`, a obcy błąd idzie dalej bez zmiany."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def dodaj_umowe(k: Kontekst, p: DodajUmowe) -> ZapisanaUmowa:
    if p.kontrakt_menedzerski:
        # Odmowa przed transakcją: taka umowa nie trafia do bazy ani do dziennika.
        raise Odmowa(
            "place.kontrakt_menedzerski",
            "Program nie liczy wypłat z kontraktu menedżerskiego.",
            "Rozlicz ten kontrakt poza programem.",
            pole="kontrakt_menedzerski",
        )
    reguly_umowa.sprawdz(p.rodzaj, p)
    uwagi = _sprawdz_student(k, p.osoba_id, p.inny_tytul, p.od, p.do)
    naglowek = _naglowek(p.osoba_id, p.rodzaj, p.od, p.do, p)
    teraz = k.zegar.teraz()
    with _zapis(k):
        numer = baza.dodaj_pierwsze_okno(k.conn, teraz, naglowek)
        baza.ustaw_zakres(k.conn, teraz, numer, p.skladki)
        dziennik.zapisz(k, "place.umowa_dodaj", _TABELA, numer, None, _stan(numer, p.od, p.do))
    return ZapisanaUmowa(numer, uwagi)


def zmien_umowe(k: Kontekst, p: ZmienUmowe) -> ZapisanaUmowa:
    okna = _okna_umowy(k, p.umowa_id)
    pierwsze = okna[0]
    rodzaj = RodzajUmowy[pierwsze.rodzaj.upper()]
    reguly_umowa.sprawdz(rodzaj, p)
    uwagi = _sprawdz_student(k, pierwsze.osoba_id, p.inny_tytul, p.zmiana_od, None)
    obecne = baza.okno_na_dzien(k.conn, p.umowa_id, p.zmiana_od)
    wartosci = {"osoba_id": pierwsze.osoba_id, "rodzaj": pierwsze.rodzaj, **_kolumny(p)}
    teraz = k.zegar.teraz()
    with _zapis(k):
        okno_id = baza.zmien_okno(k.conn, teraz, p.umowa_id, p.zmiana_od, wartosci)
        baza.ustaw_zakres(k.conn, teraz, okno_id, p.skladki)
        przed = _stan(p.umowa_id, date.fromisoformat(obecne.od), _dzien(obecne.do)) if obecne else None
        dziennik.zapisz(k, "place.umowa_zmien", _TABELA, okno_id, przed, _stan(p.umowa_id, p.zmiana_od, None))
    return ZapisanaUmowa(p.umowa_id, uwagi)


def umowa(k: Kontekst, umowa_id: int, dzien: date | None = None) -> UmowaPlacowa:
    """Warunki na dzień. Dzień poza oknami daje okno najbliższe, a wołający sprawdza `okno`. Bez dnia: ostatnie okno."""
    okna = _okna_umowy(k, umowa_id)
    wybrane = okna[-1] if dzien is None else _najblizsze(okna, dzien)
    return _umowa(k, okna, wybrane)


def umowy(k: Kontekst, okres: Okres) -> tuple[UmowaPlacowa, ...]:
    """Jedna pozycja na umowę: warunki z ostatniego okna, które nachodzi na okres."""
    nakladajace = baza.okna_w_okresie(k.conn, okres)
    numery = dict.fromkeys(okno.umowa_nr for okno in nakladajace)
    wynik = [
        _umowa(k, baza.okna(k.conn, numer), [okno for okno in nakladajace if okno.umowa_nr == numer][-1])
        for numer in numery
    ]
    return tuple(sorted(wynik, key=lambda u: (u.osoba_id, u.okno.od, u.id)))


def tytul_umowy(k: Kontekst, u: UmowaPlacowa, dzien: date) -> str | None:
    """Cztery cyfry tytułu z tabeli na dzień. `None`, gdy umowa nie rodzi ubezpieczeń."""
    if u.rodzaj is RodzajUmowy.UMOWA_O_DZIELO:
        return None
    if u.rodzaj is RodzajUmowy.POWOLANIE and not u.wynagradzany and Skladka.ZDROWOTNE not in u.skladki:
        return None
    if (
        u.rodzaj is RodzajUmowy.UMOWA_ZLECENIA
        and u.inny_tytul is InnyTytul.STUDENT_DO_26
        and _student(k, u.osoba_id, dzien)
    ):
        return None
    kod = u.rodzaj.name.lower()
    for wiersz in k.przepisy.tabela(_KLUCZ_TYTULU, dzien).wiersze:
        if wiersz.kod == kod:
            return wiersz.symbol
    raise ValueError(f"Tabela {_KLUCZ_TYTULU} nie ma tytułu dla rodzaju {kod} na {dzien}.")


def zgloszeni_miesiaca(k: Kontekst, miesiac: Okres) -> ZgloszeniMiesiaca:
    """Liczba osób i wypadkowych z umów, które na ostatni dzień umowy w miesiącu mają tytuł. Liczy umowy, nie wypłaty."""
    ubezpieczeni: set[int] = set()
    wypadkowe: set[int] = set()
    for u in umowy(k, miesiac):
        ostatni = miesiac.do if u.okno.do is None else min(miesiac.do, u.okno.do)
        na_dzien = umowa(k, u.id, ostatni)
        if tytul_umowy(k, na_dzien, ostatni) is None or _rola_bez_skladek(k, u.osoba_id):
            continue
        if na_dzien.skladki:
            ubezpieczeni.add(u.osoba_id)
        if Skladka.WYPADKOWE in na_dzien.skladki:
            wypadkowe.add(u.osoba_id)
    return ZgloszeniMiesiaca(len(ubezpieczeni), len(wypadkowe))


def etaty(k: Kontekst, okres: Okres) -> tuple[Decimal, ...]:
    """Jedna liczba na każdy miesiąc okresu: suma wymiarów umów o pracę obejmujących dzień, po dniach miesiąca."""
    wynik: list[Decimal] = []
    for miesiac in okres.miesiace():
        okna = tuple(
            OknoEtatu(
                okno.osoba_id,
                Okno(date.fromisoformat(okno.od), _dzien(okno.do)),
                _wymiar_pracy(okno.wymiar_licznik),
                _wymiar_pracy(okno.wymiar_mianownik),
            )
            for okno in baza.okna_w_okresie(k.conn, miesiac, RodzajUmowy.UMOWA_O_PRACE.name.lower())
        )
        wynik.append(srednia_etatow(okna, miesiac))
    return tuple(wynik)


def srednia_etatow(okna: tuple[OknoEtatu, ...], miesiac: Okres) -> Decimal:
    """Suma wymiarów dni wszystkich okien, podzielona przez dni miesiąca. Ułamki liczy się dokładnie, bez zaokrąglenia."""
    dni_miesiaca = (miesiac.do - miesiac.od).days + 1
    suma = Fraction(0)
    for okno in okna:
        czesc = miesiac.przytnij(okno.okno)
        if czesc is None:
            continue
        suma += Fraction(okno.licznik, okno.mianownik) * ((czesc.do - czesc.od).days + 1)
    wynik = suma / dni_miesiaca
    return Decimal(wynik.numerator) / Decimal(wynik.denominator)


def lista_umow(k: Kontekst, p: PokazUmowy) -> ListaUmow:
    """Lista umów za miesiąc dla ekranu: warunki na ostatni dzień miesiąca albo na dzień umowy."""
    miesiac = Okres.miesiac(p.rok, p.miesiac)
    wiersze: list[WierszUmowy] = []
    for u in umowy(k, miesiac):
        dzien = miesiac.do if u.okno.do is None else min(miesiac.do, u.okno.do)
        na_dzien = umowa(k, u.id, dzien)
        tytul = tytul_umowy(k, na_dzien, dzien)
        wiersze.append(
            WierszUmowy(
                id=u.id,
                osoba=_nazwa_osoby(k, u.osoba_id),
                rodzaj=u.rodzaj,
                od=u.okno.od,
                do=u.okno.do,
                wymiar=_tekst_wymiaru(na_dzien.wymiar_licznik, na_dzien.wymiar_mianownik),
                tytul=tytul or "",
            )
        )
    return ListaUmow(tuple(wiersze))


def _naglowek(
    osoba_id: int, rodzaj: RodzajUmowy, od: date, do: date | None, p: WarunkiUmowy
) -> dict[str, int | str | None]:
    return {
        "osoba_id": osoba_id,
        "rodzaj": rodzaj.name.lower(),
        "od": od.isoformat(),
        "do": _iso(do),
        **_kolumny(p),
    }


def _kolumny(p: WarunkiUmowy) -> dict[str, int | str | None]:
    """Warunki w nazwach kolumn tabeli. Spójność pól pilnuje `reguly_umowa`, zanim dojdzie tu wartość."""
    return {
        "wynagradzany": int(p.wynagradzany),
        "kup": p.kup.name.lower(),
        "pit2": int(p.pit2),
        "pit2_platnikow": p.pit2_platnikow,
        "wniosek_31c": int(p.wniosek_31c),
        "oswiadczenie_innego_tytulu": None if p.inny_tytul is None else p.inny_tytul.name.lower(),
        "oswiadczenie_data": _iso(p.inny_tytul_data),
        "zarzad_inny_platnik": None if p.zarzad_inny_platnik is None else int(p.zarzad_inny_platnik),
        "wymiar_licznik": p.wymiar_licznik,
        "wymiar_mianownik": p.wymiar_mianownik,
        "norma_dobowa": None if p.norma_dobowa is None else str(p.norma_dobowa),
        "dzielo_na_rzecz_pracodawcy": None
        if p.dzielo_na_rzecz_pracodawcy is None
        else int(p.dzielo_na_rzecz_pracodawcy),
        "zwolnienie_fp": None if p.zwolnienie_fp is None else p.zwolnienie_fp.name.lower(),
        "zwolnienie_fp_data": _iso(p.zwolnienie_fp_data),
        "naleznosc_umowy_gr": None if p.naleznosc_umowy is None else _grosze(p.naleznosc_umowy),
        "naleznosc_nieokreslona": int(p.naleznosc_nieokreslona),
        "dzialalnosc_oswiadczenie_data": _iso(p.dzialalnosc_oswiadczenie_data),
    }


def _sprawdz_student(k: Kontekst, osoba_id: int, inny_tytul: InnyTytul | None, od: date, do: date | None) -> tuple[str, ...]:
    """Zwolnienie studenta ze składek tylko do 26. urodzin. Gdy urodziny wypadają w trakcie umowy, wynik niesie uwagę."""
    if inny_tytul is not InnyTytul.STUDENT_DO_26:
        return ()
    if not _student(k, osoba_id, od):
        raise Odmowa(
            "place.student_26",
            "Osoba ma w tym dniu ukończone 26 lat, więc zwolnienie studenta ze składek jej nie dotyczy.",
            "Usuń oświadczenie studenta albo popraw datę umowy.",
            pole="inny_tytul",
        )
    osoba = rdzen_osoby.osoba(k, osoba_id)
    wiek = int(k.przepisy.wartosc(_KLUCZ_WIEKU_UCZNIA, od).wartosc)
    dzien_wieku = _rocznica(osoba.data_urodzenia, wiek)
    if od < dzien_wieku and (do is None or dzien_wieku <= do):
        return (
            f"{osoba.imie} {osoba.nazwisko} kończy {wiek} lat {dzien_wieku:%d.%m.%Y}. "
            "Od tego dnia program naliczy składki.",
        )
    return ()


def _student(k: Kontekst, osoba_id: int, dzien: date) -> bool:
    osoba = rdzen_osoby.osoba(k, osoba_id)
    obliczenie = policz(
        WYBOR_STUDENTA,
        DaneStudenta(data_urodzenia=osoba.data_urodzenia, dzien=dzien),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    return bool(obliczenie.ustalenie("student_do_26").wartosc)


def _rola_bez_skladek(k: Kontekst, osoba_id: int) -> bool:
    return rdzen_osoby.osoba(k, osoba_id).rola in _ROLE_BEZ_SKLADEK


def _okna_umowy(k: Kontekst, umowa_id: int) -> tuple[baza.WierszOkna, ...]:
    okna = baza.okna(k.conn, umowa_id)
    if not okna:
        raise Odmowa("place.brak_umowy", "Nie ma umowy o tym numerze.", "Wybierz umowę z listy.", pole="umowa_id")
    return okna


def _umowa(k: Kontekst, okna: tuple[baza.WierszOkna, ...], wybrane: baza.WierszOkna) -> UmowaPlacowa:
    pierwsze, ostatnie = okna[0], okna[-1]
    return UmowaPlacowa(
        id=pierwsze.umowa_nr,
        osoba_id=pierwsze.osoba_id,
        rodzaj=RodzajUmowy[pierwsze.rodzaj.upper()],
        okno=Okno(date.fromisoformat(pierwsze.od), _dzien(ostatnie.do)),
        warunki=Okno(date.fromisoformat(wybrane.od), _dzien(wybrane.do)),
        wynagradzany=bool(wybrane.wynagradzany),
        kup=Kup[wybrane.kup.upper()],
        pit2=bool(wybrane.pit2),
        pit2_platnikow=wybrane.pit2_platnikow,
        wniosek_31c=bool(wybrane.wniosek_31c),
        inny_tytul=None if wybrane.oswiadczenie_innego_tytulu is None else InnyTytul[wybrane.oswiadczenie_innego_tytulu.upper()],
        inny_tytul_data=_dzien(wybrane.oswiadczenie_data),
        zarzad_inny_platnik=_bool(wybrane.zarzad_inny_platnik),
        wymiar_licznik=wybrane.wymiar_licznik,
        wymiar_mianownik=wybrane.wymiar_mianownik,
        norma_dobowa=None if wybrane.norma_dobowa is None else Decimal(wybrane.norma_dobowa),
        dzielo_na_rzecz_pracodawcy=_bool(wybrane.dzielo_na_rzecz_pracodawcy),
        zwolnienie_fp=None if wybrane.zwolnienie_fp is None else ZwolnienieFp[wybrane.zwolnienie_fp.upper()],
        zwolnienie_fp_data=_dzien(wybrane.zwolnienie_fp_data),
        naleznosc_umowy=None if wybrane.naleznosc_umowy_gr is None else Decimal(wybrane.naleznosc_umowy_gr).scaleb(-2),
        naleznosc_nieokreslona=bool(wybrane.naleznosc_nieokreslona),
        dzialalnosc_oswiadczenie_data=_dzien(wybrane.dzialalnosc_oswiadczenie_data),
        skladki=baza.zakres_okna(k.conn, wybrane.id),
    )


def _najblizsze(okna: tuple[baza.WierszOkna, ...], dzien: date) -> baza.WierszOkna:
    def odleglosc(okno: baza.WierszOkna) -> int:
        od = date.fromisoformat(okno.od)
        do = _dzien(okno.do)
        if dzien < od:
            return (od - dzien).days
        if do is not None and dzien > do:
            return (dzien - do).days
        return 0

    return min(okna, key=odleglosc)


def _wymiar_pracy(wartosc: int | None) -> int:
    if wartosc is None:
        raise Odmowa(
            "place.brak_wymiaru",
            "Umowa o pracę nie ma wymiaru czasu pracy, więc nie wiadomo, ile etatu liczyć.",
            "Wpisz wymiar umowy.",
            pole="wymiar_licznik",
        )
    return wartosc


def _tekst_wymiaru(licznik: int | None, mianownik: int | None) -> str:
    return "" if licznik is None or mianownik is None else f"{licznik}/{mianownik}"


def _nazwa_osoby(k: Kontekst, osoba_id: int) -> str:
    osoba = rdzen_osoby.osoba(k, osoba_id)
    return f"{osoba.nazwisko} {osoba.imie}"


def _stan(umowa_nr: int, od: date, do: date | None) -> dict[str, object]:
    return {"umowa_nr": umowa_nr, "od": od.isoformat(), "do": _iso(do)}


def _rocznica(urodziny: date, lat: int) -> date:
    # Osoba urodzona 29 lutego dostaje rocznicę w roku zwykłym 28 lutego, tak jak w regule wieku.
    try:
        return urodziny.replace(year=urodziny.year + lat)
    except ValueError:
        return date(urodziny.year + lat, 2, 28)


def _grosze(kwota: Decimal) -> int:
    grosze = kwota.scaleb(2)
    if grosze != grosze.to_integral_value():
        raise ValueError(f"Należność {kwota} ma więcej niż dwa miejsca po przecinku.")
    return int(grosze)


def _dzien(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _bool(wartosc: int | None) -> bool | None:
    return None if wartosc is None else bool(wartosc)


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()
