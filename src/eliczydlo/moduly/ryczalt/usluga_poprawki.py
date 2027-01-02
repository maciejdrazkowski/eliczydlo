"""Poprawka wpisu, zmniejszenie przychodu z dokumentu i dane nabywcy w ewidencji ryczałtu.

Każda funkcja najpierw liczy i sprawdza, a dopiero potem zapisuje, więc odmowa nie zostawia połowy zapisu.
Reguły liczy `silnik.licz.policz` w funkcjach wspólnych z zapisem ewidencji. Zapis idzie przez `silnik.baza`,
a SQL o czynnych wpisach jest tutaj, bo czynność wpisu nie jest kolumną tabeli.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt import baza
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import PozycjaPrzychodu, RodzajWpisu, RodzajZapisu, WynikWpisu
from eliczydlo.moduly.ryczalt.dane_poprawki import (
    PodgladPoprawki,
    PodgladZmniejszenia,
    PoprawPrzychod,
    UzupelnijNabywce,
    WskazanyWpis,
    ZmniejszPrzychod,
)
from eliczydlo.moduly.ryczalt.dane_stawki import DaneStawki
from eliczydlo.moduly.ryczalt.reguly_stawki import STAWKA_PRZYCHODU
from eliczydlo.moduly.ryczalt.usluga_zapis import (
    _cechy_stawki,
    _przychod,
    _sprawdz_forme,
    _sprawdz_pozycje,
    _sprawdz_stawke,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.zapis import dopnij, stornuj
from eliczydlo.silnik.firma import Cechy, Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, na_grosze
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

OPERACJA_POPRAWY = "ryczalt.przychod_popraw"
OPERACJA_ZMNIEJSZENIA = "ryczalt.przychod_zmniejsz"
OPERACJA_NABYWCY = "ryczalt.nabywca_uzupelnij"

# Kody odmów tej usługi. Kody z reguł i z wierszy `Brak` spis dokłada sam.
KODY_ODMOW_POPRAWKI: tuple[str, ...] = (
    "ryczalt.brak_wpisu",
    "ryczalt.wpis_ma_zmniejszenia",
    "ryczalt.tylko_storno",
    "ryczalt.zmniejszenie_dziedziczy",
    "ryczalt.zmniejszenie_za_duze",
    "ryczalt.najem_bez_zmniejszen",
    "ryczalt.data_dokumentu",
    "ryczalt.nabywca_juz_ustalony",
)

# Stawka punktu 4 zależy od ewidencji, więc przy tym punkcie pokazuje się cała skala, a nie jedna liczba.
_STAWKA_PUNKTU_4 = "8,5 % do limitu, dalej 12,5 % albo 15 %"

_KOLUMNY = (
    "r.id, r.rodzaj_wpisu, r.data_uzyskania, r.numer_dowodu, r.zrodlo, r.punkt, r.kwota_gr, "
    "r.podmiot_powiazany, r.dotyczy_id, r.punkt_reszty, r.stawka_przeniesiona, r.nr_ksef, "
    "r.kontrahent_kraj, r.kontrahent_numer, r.bez_kontrahenta, r.data_otrzymania, r.uwagi"
)

# Kolumny jednego wiersza ewidencji w kolejności z `_KOLUMNY`.
type _Surowy = tuple[
    int, str, str, str, str, str, int, int | None, int | None, str | None, str | None,
    str | None, str | None, str | None, int | None, str | None, str | None,
]


@dataclass(frozen=True, slots=True)
class _Wpis:
    id: int
    rodzaj_wpisu: RodzajWpisu
    data_uzyskania: date
    numer_dowodu: str
    zrodlo: ZrodloPrzychodu
    punkt: Punkt
    # Kwota wiersza w groszach, ujemna dla zmniejszenia.
    kwota_gr: int
    podmiot_powiazany: bool | None
    dotyczy_id: int | None
    punkt_reszty: Punkt | None
    stawka_przeniesiona: str | None
    nr_ksef: str | None
    kontrahent_kraj: str | None
    kontrahent_numer: str | None
    bez_kontrahenta: bool | None
    data_otrzymania: date | None
    uwagi: str | None


@dataclass(frozen=True, slots=True)
class _Nowy:
    naglowek: dict[str, SqlWartosc]
    kwota_gr: int


@dataclass(frozen=True, slots=True)
class _Zmniejszenie:
    wpis: _Wpis
    # Kwota zmniejszenia w groszach, dodatnia, bo zapis dostaje znak minus dopiero przy wierszu.
    przychod_gr: int
    punkt_reszty: Punkt | None


def popraw_przychod(k: Kontekst, p: PoprawPrzychod) -> WynikWpisu:
    with transakcja(k.conn):
        return popraw_przychod_w_transakcji(k, p)


def popraw_przychod_w_transakcji(k: Kontekst, p: PoprawPrzychod) -> WynikWpisu:
    """Ten sam zapis co `popraw_przychod`, dla wołającego, który ma już swoją transakcję."""
    wymagaj_aktywnej(k.conn, "ryczalt.popraw_przychod_w_transakcji")
    wpis = _czynny(k.conn, p.wpis_id, "wpis_id")
    _sprawdz_przed_poprawka(k.conn, wpis, p)
    dzis = k.zegar.dzis()
    nowy = None if p.kwota is None else _plan_poprawki(k, wpis, p, p.kwota, dzis)
    storno_id = stornuj(
        k.conn,
        baza.TABELA,
        wpis.id,
        naglowek={"data_wpisu": dzis.isoformat()},
        powod=p.powod,
        teraz=k.zegar.teraz(),
    )
    dziennik.zapisz(k, OPERACJA_POPRAWY, baza.TABELA, storno_id, _opis(wpis), None, powod=p.powod)
    wpisy: tuple[int, ...] = (storno_id,)
    zmiana = -wpis.kwota_gr
    if nowy is not None:
        nowy_id = baza.dodaj(k.conn, nowy.naglowek, k.zegar.teraz())
        dziennik.zapisz(k, OPERACJA_POPRAWY, baza.TABELA, nowy_id, None, nowy.naglowek)
        wpisy = (storno_id, nowy_id)
        zmiana += nowy.kwota_gr
    return _wynik(wpis, wpisy, wpis.data_uzyskania, zmiana)


def podglad_popraw(k: Kontekst, p: PoprawPrzychod) -> PodgladPoprawki:
    wpis = _czynny(k.conn, p.wpis_id, "wpis_id")
    _sprawdz_przed_poprawka(k.conn, wpis, p)
    skutki: list[str] = [f"Storno kasuje wpis na {kwota_tekst(_zl(abs(wpis.kwota_gr)))} zł."]
    if p.kwota is not None:
        skutki.append(f"Poprawka zapisuje kwotę z dowodu {kwota_tekst(p.kwota)} zł.")
    return PodgladPoprawki(
        wpis=_wskazany(k, wpis),
        nowa_kwota=p.kwota,
        nowy_punkt=p.punkt,
        nowe_zrodlo=p.zrodlo,
        skutki=tuple(skutki),
    )


def zmniejsz_przychod(k: Kontekst, p: ZmniejszPrzychod) -> WynikWpisu:
    with transakcja(k.conn):
        return zmniejsz_przychod_w_transakcji(k, p)


def zmniejsz_przychod_w_transakcji(k: Kontekst, p: ZmniejszPrzychod) -> WynikWpisu:
    """Ten sam zapis co `zmniejsz_przychod`, dla wołającego, który ma już swoją transakcję."""
    wymagaj_aktywnej(k.conn, "ryczalt.zmniejsz_przychod_w_transakcji")
    data, plan = _plan_zmniejszen(k, p)
    dzis = k.zegar.dzis()
    wpisy: list[int] = []
    for zmniejszenie in plan:
        naglowek = _naglowek_zmniejszenia(p.numer_dokumentu, zmniejszenie, data, dzis)
        wiersz_id = baza.dodaj(k.conn, naglowek, k.zegar.teraz())
        dziennik.zapisz(k, OPERACJA_ZMNIEJSZENIA, baza.TABELA, wiersz_id, None, naglowek)
        wpisy.append(wiersz_id)
    return WynikWpisu(
        wpisy=tuple(wpisy),
        numer_dowodu=p.numer_dokumentu,
        data_uzyskania=data,
        miesiac=Okres.miesiac(data.year, data.month),
        kwota_razem=_zl(-sum(z.przychod_gr for z in plan)),
        uwagi=(),
    )


def podglad_zmniejsz(k: Kontekst, p: ZmniejszPrzychod) -> PodgladZmniejszenia:
    data, plan = _plan_zmniejszen(k, p)
    return PodgladZmniejszenia(
        wpisy=tuple(_wskazany(k, z.wpis) for z in plan),
        razem=_zl(-sum(z.przychod_gr for z in plan)),
        data_zapisu=data,
        skutki=tuple(
            f"Wpis z {z.wpis.data_uzyskania:%d.%m.%Y}, dowód {z.wpis.numer_dowodu}: "
            f"zmniejszenie o {kwota_tekst(_zl(z.przychod_gr))} zł."
            for z in plan
        ),
    )


def uzupelnij_nabywce(k: Kontekst, p: UzupelnijNabywce) -> WynikWpisu:
    with transakcja(k.conn):
        wpis = _czynny(k.conn, p.wpis_id, "wpis_id")
        # Dane nabywcy zapisuje się raz. Numer albo brak nabywcy już ustalony zostaje odmową, nie zmianą.
        if wpis.kontrahent_numer is not None or wpis.bez_kontrahenta is not None:
            raise Odmowa(
                "ryczalt.nabywca_juz_ustalony",
                "Ten wpis ma już dane nabywcy.",
                "Zły numer nabywcy zmień poprawką wpisu.",
                pole="kontrahent_numer",
            )
        wartosci: dict[str, SqlWartosc] = {
            "kontrahent_kraj": p.kontrahent_kraj,
            "kontrahent_numer": p.kontrahent_numer,
            "bez_kontrahenta": 0,
        }
        if p.nr_ksef is not None:
            wartosci["nr_ksef"] = p.nr_ksef
        dopnij(k.conn, baza.TABELA, wpis.id, wartosci)
        dziennik.zapisz(k, OPERACJA_NABYWCY, baza.TABELA, wpis.id, None, wartosci)
    return _wynik(wpis, (wpis.id,), wpis.data_uzyskania, 0)


def wpisy_dowodu(k: Kontekst, wpis_id: int) -> tuple[WskazanyWpis, ...]:
    """Czynne wpisy działalności z tym samym numerem dowodu co wpis, a więc kandydaci na zmniejszenie."""
    wpis = _czynny(k.conn, wpis_id, "wpis_id")
    wiersze: list[tuple[int]] = k.conn.execute(
        f"SELECT r.id FROM {baza.TABELA} AS r "
        f"WHERE r.rodzaj_wpisu = 'przychod' AND r.numer_dowodu = ? AND r.zrodlo = ? "
        f"AND substr(r.data_uzyskania, 1, 4) = ? AND {baza.CZYNNY} ORDER BY r.id",
        (wpis.numer_dowodu, wpis.zrodlo.value, f"{wpis.data_uzyskania.year:04d}"),
    ).fetchall()
    return tuple(_wskazany(k, _czynny(k.conn, rid, "wpis_id")) for (rid,) in wiersze)


def _czynny(conn: sqlite3.Connection, wpis_id: int, pole: str) -> _Wpis:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM {baza.TABELA} AS r WHERE r.id = ? AND {baza.CZYNNY}", (wpis_id,)
    ).fetchone()
    if wiersz is None:
        raise Odmowa(
            "ryczalt.brak_wpisu",
            "Nie ma takiego czynnego wpisu.",
            "Odśwież ewidencję i wybierz wpis jeszcze raz.",
            pole=pole,
        )
    return _z_wiersza(wiersz)


def _wiersz_po_id(conn: sqlite3.Connection, wiersz_id: int) -> _Wpis:
    """Wiersz bez sprawdzenia czynności, dla wpisu, który zmniejszenie wskazuje i musi być w bazie."""
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM {baza.TABELA} AS r WHERE r.id = ?", (wiersz_id,)
    ).fetchone()
    if wiersz is None:
        raise ValueError(f"Wiersz ewidencji {wiersz_id} nie istnieje, a zmniejszenie na niego wskazuje.")
    return _z_wiersza(wiersz)


def _z_wiersza(wiersz: _Surowy) -> _Wpis:
    (
        wiersz_id,
        rodzaj,
        data,
        numer,
        zrodlo,
        punkt,
        kwota_gr,
        powiazany,
        dotyczy_id,
        reszta,
        przeniesiona,
        nr_ksef,
        kraj,
        numer_nabywcy,
        bez,
        otrzymania,
        uwagi,
    ) = wiersz
    return _Wpis(
        id=wiersz_id,
        rodzaj_wpisu=RodzajWpisu(rodzaj),
        data_uzyskania=date.fromisoformat(data),
        numer_dowodu=numer,
        zrodlo=ZrodloPrzychodu(zrodlo),
        punkt=Punkt(punkt),
        kwota_gr=kwota_gr,
        podmiot_powiazany=_bool(powiazany),
        dotyczy_id=dotyczy_id,
        punkt_reszty=None if reszta is None else Punkt(reszta),
        stawka_przeniesiona=przeniesiona,
        nr_ksef=nr_ksef,
        kontrahent_kraj=kraj,
        kontrahent_numer=numer_nabywcy,
        bez_kontrahenta=_bool(bez),
        data_otrzymania=None if otrzymania is None else date.fromisoformat(otrzymania),
        uwagi=uwagi,
    )


def _suma_zmniejszen(conn: sqlite3.Connection, wpis_id: int) -> int:
    # Storno zeruje zmniejszenie i jego poprawki, więc suma dotyczy tylko zmniejszeń, które są czynne.
    wynik: tuple[int] = conn.execute(
        f"SELECT COALESCE(SUM(kwota_gr), 0) FROM {baza.TABELA} WHERE dotyczy_id = ?", (wpis_id,)
    ).fetchone()
    return wynik[0]


def _sprawdz_przed_poprawka(conn: sqlite3.Connection, wpis: _Wpis, p: PoprawPrzychod) -> None:
    if wpis.rodzaj_wpisu is RodzajWpisu.PRZYCHOD and _suma_zmniejszen(conn, wpis.id) != 0:
        raise Odmowa(
            "ryczalt.wpis_ma_zmniejszenia",
            "Ten wpis ma zapisane zmniejszenia.",
            "Najpierw wycofaj zmniejszenia.",
            pole="wpis_id",
        )
    if wpis.rodzaj_wpisu in (RodzajWpisu.ZBYCIE, RodzajWpisu.ROZNICA_KURSOWA) and p.kwota is not None:
        raise Odmowa(
            "ryczalt.tylko_storno",
            "Tego wpisu nie da się poprawić, można go tylko wycofać.",
            "Wycofaj wpis i dodaj go od nowa.",
            pole="kwota",
        )


def _plan_poprawki(k: Kontekst, wpis: _Wpis, p: PoprawPrzychod, kwota: Decimal, dzis: date) -> _Nowy:
    if wpis.rodzaj_wpisu is RodzajWpisu.ZMNIEJSZENIE:
        return _plan_poprawki_zmniejszenia(k, wpis, p, kwota, dzis)
    return _plan_poprawki_przychodu(k, wpis, p, kwota, dzis)


def _plan_poprawki_przychodu(k: Kontekst, wpis: _Wpis, p: PoprawPrzychod, kwota: Decimal, dzis: date) -> _Nowy:
    zrodlo = wpis.zrodlo if p.zrodlo is None else p.zrodlo
    punkt = wpis.punkt if p.punkt is None else p.punkt
    powiazany = wpis.podmiot_powiazany if p.powiazany is None else p.powiazany
    data = wpis.data_uzyskania
    cechy = _cechy_zmniejszenia(k, data, data)
    _sprawdz_forme(cechy, zrodlo)
    poz = PozycjaPrzychodu(punkt=punkt, kwota=kwota, vat_nalezny=p.vat_nalezny, powiazany=powiazany)
    try:
        _sprawdz_pozycje(k, 0, poz, data)
    except Odmowa as odmowa:
        raise _bez_indeksu(odmowa) from odmowa
    przychod = _przychod_poprawki(k, poz, zrodlo, cechy, data)
    _sprawdz_stawke_poprawki(k, poz, zrodlo, przychod, cechy, data)
    grosze = na_grosze(przychod)
    kraj, numer, bez = _nabywca_poprawki(p, wpis)
    naglowek = _naglowek_poprawki(
        wpis,
        dzis,
        p.powod,
        kwota_gr=grosze,
        zrodlo=zrodlo,
        punkt=punkt,
        powiazany=powiazany,
        kontrahent_kraj=kraj,
        kontrahent_numer=numer,
        bez_kontrahenta=bez,
    )
    return _Nowy(naglowek, grosze)


def _plan_poprawki_zmniejszenia(k: Kontekst, wpis: _Wpis, p: PoprawPrzychod, kwota: Decimal, dzis: date) -> _Nowy:
    # Zmniejszenie dziedziczy źródło, punkt i podmiot po wpisie, którego dotyczy, więc zmiany tych pól tu nie wchodzą.
    for pole, podane in (("punkt", p.punkt), ("powiazany", p.powiazany), ("zrodlo", p.zrodlo)):
        if podane is not None:
            raise Odmowa(
                "ryczalt.zmniejszenie_dziedziczy",
                "Zmniejszenie ma źródło i stawkę wpisu, którego dotyczy.",
                "Popraw tylko kwotę.",
                pole=pole,
            )
    if wpis.dotyczy_id is None:
        raise ValueError(f"Zmniejszenie {wpis.id} nie wskazuje wpisu, którego dotyczy.")
    przychod = _wiersz_po_id(k.conn, wpis.dotyczy_id)
    data = wpis.data_uzyskania
    # VAT do odjęcia liczy się z dnia sprzedaży, a nie z dnia zmniejszenia, więc status bierze się z wpisu.
    cechy = _cechy_zmniejszenia(k, data, przychod.data_uzyskania)
    _sprawdz_forme(cechy, wpis.zrodlo)
    poz = PozycjaPrzychodu(punkt=wpis.punkt, kwota=kwota, vat_nalezny=p.vat_nalezny, powiazany=wpis.podmiot_powiazany)
    grosze = na_grosze(_przychod_poprawki(k, poz, wpis.zrodlo, cechy, data))
    # Poprawka zastępuje obecne zmniejszenie, więc do dostępnej kwoty wpisu wraca jego kwota, a reszta zmniejszeń zostaje.
    dostepne = przychod.kwota_gr + _suma_zmniejszen(k.conn, przychod.id) - wpis.kwota_gr
    if grosze > dostepne:
        raise Odmowa(
            "ryczalt.zmniejszenie_za_duze",
            "Zmniejszenie jest większe niż to, co zostało z wpisu.",
            "Sprawdź kwotę i wcześniejsze zmniejszenia.",
            pole="kwota",
        )
    kraj, numer, bez = _nabywca_poprawki(p, wpis)
    naglowek = _naglowek_poprawki(
        wpis,
        dzis,
        p.powod,
        kwota_gr=-grosze,
        zrodlo=wpis.zrodlo,
        punkt=wpis.punkt,
        powiazany=wpis.podmiot_powiazany,
        kontrahent_kraj=kraj,
        kontrahent_numer=numer,
        bez_kontrahenta=bez,
    )
    return _Nowy(naglowek, -grosze)


def _plan_zmniejszen(k: Kontekst, p: ZmniejszPrzychod) -> tuple[date, tuple[_Zmniejszenie, ...]]:
    if not p.pozycje:
        raise Odmowa(
            "ryczalt.brak_pozycji",
            "Wpis nie ma żadnej pozycji.",
            "Dodaj co najmniej jedną kwotę.",
            pole="pozycje",
        )
    if p.dzien_dokumentu > k.zegar.dzis():
        raise _odmowa_daty()
    wpisy: list[_Wpis] = []
    for n, poz in enumerate(p.pozycje):
        pole = f"pozycje.{n}.wpis_id"
        wpis = _czynny(k.conn, poz.wpis_id, pole)
        if wpis.rodzaj_wpisu is not RodzajWpisu.PRZYCHOD:
            raise Odmowa(
                "ryczalt.brak_wpisu",
                "Nie ma takiego czynnego wpisu.",
                "Odśwież ewidencję i wybierz wpis jeszcze raz.",
                pole=pole,
            )
        if wpis.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY:
            raise Odmowa(
                "ryczalt.najem_bez_zmniejszen",
                "Zmniejszenie dotyczy tylko przychodów z działalności.",
                "Pomyłkę w najmie popraw we wpisie.",
                pole=pole,
            )
        if p.dzien_dokumentu < wpis.data_uzyskania:
            raise _odmowa_daty()
        wpisy.append(wpis)
    data = _dzien_zmniejszenia(k, p.dzien_dokumentu)
    if baza.dowod_juz_jest(k.conn, p.numer_dokumentu, ZrodloPrzychodu.DZIALALNOSC, data.year):
        raise Odmowa(
            "ryczalt.dowod_juz_jest",
            "Dowód o tym numerze jest już w ewidencji tego roku.",
            "Otwórz istniejący wpis i go popraw.",
            pole="numer_dokumentu",
        )
    plan: list[_Zmniejszenie] = []
    uzyte: dict[int, int] = {}
    for n, (poz, wpis) in enumerate(zip(p.pozycje, wpisy, strict=True)):
        cechy = _cechy_zmniejszenia(k, data, wpis.data_uzyskania)
        _sprawdz_forme(cechy, ZrodloPrzychodu.DZIALALNOSC)
        przychod = _przychod(
            k,
            n,
            PozycjaPrzychodu(
                punkt=wpis.punkt, kwota=poz.kwota, vat_nalezny=poz.vat_nalezny, powiazany=wpis.podmiot_powiazany
            ),
            ZrodloPrzychodu.DZIALALNOSC,
            cechy,
            data,
        )
        grosze = na_grosze(przychod)
        # Zmniejszenia z tej samej pozycji polecenia liczą się od razu, żeby suma dwóch pozycji nie przekroczyła wpisu.
        dostepne = wpis.kwota_gr + _suma_zmniejszen(k.conn, wpis.id) - uzyte.get(wpis.id, 0)
        if grosze > dostepne:
            raise Odmowa(
                "ryczalt.zmniejszenie_za_duze",
                "Zmniejszenie jest większe niż to, co zostało z wpisu.",
                "Sprawdź kwotę i wcześniejsze zmniejszenia.",
                pole=f"pozycje.{n}.kwota",
            )
        uzyte[wpis.id] = uzyte.get(wpis.id, 0) + grosze
        plan.append(_Zmniejszenie(wpis, grosze, poz.punkt_reszty))
    return data, tuple(plan)


def _dzien_zmniejszenia(k: Kontekst, dzien: date) -> date:
    """Dzień dokumentu, a gdy firma w tym dniu nie ma ewidencji, ostatni dzień najbliższego okna z ewidencją."""
    ewidencja = [o for o in k.firma.okresy if o.cechy.ksiega is Ksiega.EWIDENCJA_RYCZALTU]
    if any(o.okno.zawiera(dzien) for o in ewidencja):
        return dzien
    konce: list[date] = []
    for okres in ewidencja:
        do = okres.okno.do
        if do is not None and do < dzien:
            konce.append(do)
    if not konce:
        raise _odmowa_daty()
    return max(konce)


def _cechy_zmniejszenia(k: Kontekst, dzien: date, data_wpisu: date) -> Cechy:
    # Formę i księgę bierze się z dnia zmniejszenia, a status VAT z dnia wpisu, bo od niego zależy VAT do odjęcia.
    return replace(k.firma.na_dzien(dzien), vat=k.firma.na_dzien(data_wpisu).vat)


def _przychod_poprawki(
    k: Kontekst, poz: PozycjaPrzychodu, zrodlo: ZrodloPrzychodu, cechy: Cechy, dzien: date
) -> Decimal:
    try:
        return _przychod(k, 0, poz, zrodlo, cechy, dzien)
    except Odmowa as odmowa:
        raise _bez_indeksu(odmowa) from odmowa


def _sprawdz_stawke_poprawki(
    k: Kontekst, poz: PozycjaPrzychodu, zrodlo: ZrodloPrzychodu, przychod: Decimal, cechy: Cechy, dzien: date
) -> None:
    # Stawkę sprawdza ta sama reguła co przy zapisie, więc poprawka nie zapisze punktu, którego zapis by nie przyjął.
    try:
        _sprawdz_stawke(k, 0, poz, zrodlo, przychod, _cechy_stawki(k, cechy, dzien), dzien)
    except Odmowa as odmowa:
        raise _bez_indeksu(odmowa) from odmowa


def _bez_indeksu(odmowa: Odmowa) -> Odmowa:
    # Funkcje wspólne z zapisem numerują pola pozycji, a poprawka ma pola płaskie.
    pole = odmowa.pole
    if pole is None or pole == "pozycje.0":
        return odmowa
    return odmowa.z_polem(pole.removeprefix("pozycje.0."))


def _nabywca_poprawki(p: PoprawPrzychod, wpis: _Wpis) -> tuple[str | None, str | None, bool | None]:
    kraj = wpis.kontrahent_kraj if p.kontrahent_kraj is None else p.kontrahent_kraj
    numer = wpis.kontrahent_numer if p.kontrahent_numer is None else p.kontrahent_numer
    # Podany numer nabywcy znaczy, że nabywca jest znany, więc brak nabywcy z wpisu przestaje obowiązywać.
    bez = False if p.kontrahent_numer is not None else wpis.bez_kontrahenta
    return kraj, numer, bez


def _naglowek_poprawki(
    wpis: _Wpis,
    dzis: date,
    powod: str,
    *,
    kwota_gr: int,
    zrodlo: ZrodloPrzychodu,
    punkt: Punkt,
    powiazany: bool | None,
    kontrahent_kraj: str | None,
    kontrahent_numer: str | None,
    bez_kontrahenta: bool | None,
) -> dict[str, SqlWartosc]:
    return {
        "data_wpisu": dzis.isoformat(),
        "data_uzyskania": wpis.data_uzyskania.isoformat(),
        "numer_dowodu": wpis.numer_dowodu,
        "rodzaj_wpisu": wpis.rodzaj_wpisu.value,
        "zrodlo": zrodlo.value,
        "punkt": punkt.value,
        "kwota_gr": kwota_gr,
        "podmiot_powiazany": _na_liczbe(powiazany),
        "dotyczy_id": wpis.dotyczy_id,
        "punkt_reszty": None if wpis.punkt_reszty is None else wpis.punkt_reszty.value,
        "stawka_przeniesiona": wpis.stawka_przeniesiona,
        "nr_ksef": wpis.nr_ksef,
        "kontrahent_kraj": kontrahent_kraj,
        "kontrahent_numer": kontrahent_numer,
        "bez_kontrahenta": _na_liczbe(bez_kontrahenta),
        "data_otrzymania": None if wpis.data_otrzymania is None else wpis.data_otrzymania.isoformat(),
        "uwagi": wpis.uwagi,
        "rodzaj_zapisu": RodzajZapisu.POPRAWKA.value,
        "koryguje_id": wpis.id,
        "powod_korekty": powod,
    }


def _naglowek_zmniejszenia(numer: str, zmniejszenie: _Zmniejszenie, data: date, dzis: date) -> dict[str, SqlWartosc]:
    wpis = zmniejszenie.wpis
    return {
        "data_wpisu": dzis.isoformat(),
        "data_uzyskania": data.isoformat(),
        "numer_dowodu": numer,
        "rodzaj_wpisu": RodzajWpisu.ZMNIEJSZENIE.value,
        "zrodlo": wpis.zrodlo.value,
        "punkt": wpis.punkt.value,
        "kwota_gr": -zmniejszenie.przychod_gr,
        "podmiot_powiazany": _na_liczbe(wpis.podmiot_powiazany),
        "dotyczy_id": wpis.id,
        "punkt_reszty": None if zmniejszenie.punkt_reszty is None else zmniejszenie.punkt_reszty.value,
        "stawka_przeniesiona": None,
        "nr_ksef": None,
        "kontrahent_kraj": None,
        "kontrahent_numer": None,
        "bez_kontrahenta": None,
        "data_otrzymania": None,
        "uwagi": None,
        "rodzaj_zapisu": RodzajZapisu.PIERWOTNY.value,
        "koryguje_id": None,
        "powod_korekty": None,
    }


def _wskazany(k: Kontekst, wpis: _Wpis) -> WskazanyWpis:
    return WskazanyWpis(
        id=wpis.id,
        data_uzyskania=wpis.data_uzyskania,
        numer_dowodu=wpis.numer_dowodu,
        kwota=_zl(abs(wpis.kwota_gr)),
        stawka=_stawka_tekst(k, wpis),
    )


def _stawka_tekst(k: Kontekst, wpis: _Wpis) -> str:
    if wpis.punkt is Punkt.P4:
        return _STAWKA_PUNKTU_4
    dzien = wpis.data_uzyskania
    try:
        cechy = _cechy_stawki(k, k.firma.na_dzien(dzien), dzien)
        dane = DaneStawki(
            punkt=wpis.punkt,
            zrodlo=wpis.zrodlo,
            przychod=_zl(abs(wpis.kwota_gr)),
            wczesniej_punkt4=None,
            powiazany=wpis.podmiot_powiazany,
            limit_malzonkow=False,
        )
        wynik = policz(STAWKA_PRZYCHODU, dane, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)
    except Odmowa:
        # Po zmianie formy wstecz reguła odmawia, a storno stawki nie potrzebuje. Podgląd pokazuje punkt wpisu.
        return f"punkt {wpis.punkt.value}"
    return _procent(wynik.kwota("stawka").wartosc)


def _procent(stawka: Decimal) -> str:
    # Stawka ułamkiem, np. 0,085, pokazuje się jako „8,5 %”, bez zer na końcu.
    procent = format((stawka * 100).normalize(), "f").replace(".", ",")
    return f"{procent} %"


def _wynik(wpis: _Wpis, wpisy: tuple[int, ...], data: date, zmiana_gr: int) -> WynikWpisu:
    return WynikWpisu(
        wpisy=wpisy,
        numer_dowodu=wpis.numer_dowodu,
        data_uzyskania=data,
        miesiac=Okres.miesiac(data.year, data.month),
        kwota_razem=_zl(zmiana_gr),
        uwagi=(),
    )


def _opis(wpis: _Wpis) -> dict[str, SqlWartosc]:
    return {
        "kwota_gr": wpis.kwota_gr,
        "rodzaj_wpisu": wpis.rodzaj_wpisu.value,
        "numer_dowodu": wpis.numer_dowodu,
        "data_uzyskania": wpis.data_uzyskania.isoformat(),
    }


def _odmowa_daty() -> Odmowa:
    return Odmowa(
        "ryczalt.data_dokumentu",
        "Dokument nie może być wcześniejszy niż przychód ani z przyszłości.",
        "Popraw datę dokumentu.",
        pole="dzien_dokumentu",
    )


def _zl(grosze: int) -> Decimal:
    return Decimal(grosze).scaleb(-2)


def _bool(wartosc: int | None) -> bool | None:
    return None if wartosc is None else bool(wartosc)


def _na_liczbe(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)
