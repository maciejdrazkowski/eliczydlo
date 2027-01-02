"""Zmniejszenia przychodu ryczałtu w okresie rozliczeniowym: wpisy po zmniejszeniach od 1 stycznia do końca okresu.

Zmniejszenia idą odcinek po odcinku. Odcinek to miesiąc albo kwartał, według sposobu wpłat danego roku. W odcinku
najpierw idą reszty z poprzedniego odcinka, od najstarszej, potem ujemne wiersze według daty. Bez sposobu wpłat
odcinek jest miesięczny, a reszta, która przechodzi między odcinkami, jest odmową: jej wynik zależałby od podziału.
Funkcja niczego nie zapisuje.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.baza import TABELA
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu
from eliczydlo.moduly.ryczalt.dane_przychod import DaneZmniejszenia
from eliczydlo.moduly.ryczalt.dane_ustalenia import SposobWplat
from eliczydlo.moduly.ryczalt.dane_zmniejszenia import (
    PoZmniejszeniach,
    ResztaZmniejszenia,
    WpisCzynny,
    WpisPoZmniejszeniach,
)
from eliczydlo.moduly.ryczalt.reguly_przychod import ZMNIEJSZENIE_PRZYCHODU
from eliczydlo.moduly.ryczalt.usluga_ustalenia import sposob_wplat
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.firma import Cechy, Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres

# Ewidencja i wpłaty sięgają od 2025 r., a wcześniejsze reszty nie są znane w tym programie.
POCZATEK = date(2025, 1, 1)
ZRODLA = (ZrodloPrzychodu.DZIALALNOSC, ZrodloPrzychodu.NAJEM_PRYWATNY)

UWAGA_PRZED_POCZATKIEM = "Reszta zmniejszeń sprzed 1 stycznia 2025 r. nie jest liczona."
UWAGA_NAJEM = "Zmniejszenie najmu przeniesiono ze starego programu."

_WierszBazy = tuple[int, str, str, str, str, str, int, int | None, int | None, str | None, str | None, str, int | None]


@dataclass(frozen=True, slots=True)
class _Reszta:
    """Kwota, której nie zmieściło się w odcinku. Wskazany punkt reszty idzie razem z nią do następnego odcinka."""

    punkt: Punkt
    zrodlo: ZrodloPrzychodu
    rodzaj: RodzajWpisu
    kwota: Decimal
    punkt_reszty: Punkt | None


@dataclass(frozen=True, slots=True)
class _Stan:
    k: Kontekst
    okres: Okres
    wpisy: tuple[WpisCzynny, ...]
    # Ile zostało z każdego wpisu dodatniego. Zmniejszenia zmieniają tylko ten słownik.
    pozostalo: dict[int, Decimal]
    uwagi: list[str]


def wpisy_po_zmniejszeniach(k: Kontekst, okres: Okres, wspolnik_id: str | None) -> PoZmniejszeniach:
    """Wpisy od 1 stycznia roku okresu do końca okresu, po zmniejszeniach, z resztami na koniec okresu i uwagami.

    Wpisy biorą cały rok do końca okresu, bo limit punktu 4 i rok rozliczeniowy liczą się od stycznia.
    """
    stan = _Stan(k=k, okres=okres, wpisy=_wczytaj(k, okres.do), pozostalo={}, uwagi=[])
    for wpis in stan.wpisy:
        if wpis.kwota > 0:
            stan.pozostalo[wpis.id] = wpis.kwota
    if _ujemny_przed_poczatkiem(k):
        stan.uwagi.append(UWAGA_PRZED_POCZATKIEM)
    reszty: tuple[_Reszta, ...] = ()
    for rok in range(POCZATEK.year, okres.do.year + 1):
        reszty = _przetworz_rok(stan, rok, sposob_wplat(k, rok, wspolnik_id), reszty)
    poczatek_roku = date(okres.od.year, 1, 1)
    wpisy = tuple(
        WpisPoZmniejszeniach(wpis=wpis, przychod=stan.pozostalo[wpis.id])
        for wpis in stan.wpisy
        if wpis.kwota > 0 and poczatek_roku <= wpis.data_uzyskania <= okres.do and stan.pozostalo[wpis.id] > 0
    )
    return PoZmniejszeniach(
        wpisy=wpisy,
        reszty=tuple(ResztaZmniejszenia(r.punkt, r.zrodlo, r.rodzaj, r.kwota) for r in reszty),
        uwagi=tuple(dict.fromkeys(stan.uwagi)),
    )


def _wczytaj(k: Kontekst, koniec: date) -> tuple[WpisCzynny, ...]:
    """Wiersze czynne od początku danych do końca okresu. Para storno i wiersz, który koryguje, znika z obu."""
    wiersze: list[_WierszBazy] = k.conn.execute(
        "SELECT r.id, r.data_uzyskania, r.numer_dowodu, r.rodzaj_wpisu, r.zrodlo, r.punkt, r.kwota_gr, "
        "r.podmiot_powiazany, r.dotyczy_id, r.punkt_reszty, r.stawka_przeniesiona, r.rodzaj_zapisu, r.koryguje_id "
        f"FROM {sql_czynne(TABELA)} AS r WHERE r.data_uzyskania BETWEEN ? AND ? ORDER BY r.data_uzyskania, r.id",
        (POCZATEK.isoformat(), koniec.isoformat()),
    ).fetchall()
    storna = [w for w in wiersze if w[11] == "storno"]
    usuniete = {w[0] for w in storna} | {w[12] for w in storna if w[12] is not None}
    return tuple(
        WpisCzynny(
            id=w[0],
            data_uzyskania=date.fromisoformat(w[1]),
            numer_dowodu=w[2],
            rodzaj=RodzajWpisu(w[3]),
            zrodlo=ZrodloPrzychodu(w[4]),
            punkt=Punkt(w[5]),
            kwota=z_groszy(w[6]),
            powiazany=None if w[7] is None else bool(w[7]),
            dotyczy_id=w[8],
            punkt_reszty=None if w[9] is None else Punkt(w[9]),
            stawka_przeniesiona=None if w[10] is None else Decimal(w[10]),
        )
        for w in wiersze
        if w[0] not in usuniete and w[6] != 0
    )


def _ujemny_przed_poczatkiem(k: Kontekst) -> bool:
    wiersz = k.conn.execute(
        f"SELECT 1 FROM {sql_czynne(TABELA)} AS r WHERE r.data_uzyskania < ? AND r.kwota_gr < 0 "
        "AND NOT EXISTS (SELECT 1 FROM "
        f"{sql_czynne(TABELA)} AS s WHERE s.koryguje_id = r.id AND s.rodzaj_zapisu = 'storno') LIMIT 1",
        (POCZATEK.isoformat(),),
    ).fetchone()
    return wiersz is not None


def _przetworz_rok(
    stan: _Stan, rok: int, sposob: SposobWplat | None, reszty: tuple[_Reszta, ...]
) -> tuple[_Reszta, ...]:
    dzien_cechy: dict[ZrodloPrzychodu, tuple[date, Cechy] | None] = {}
    for odcinek in _odcinki(rok, sposob, stan.okres.do):
        dzien_cechy = {zrodlo: _dzien_cechy(stan.k, odcinek, zrodlo) for zrodlo in ZRODLA}
        reszty = tuple(
            r for zrodlo in ZRODLA for r in _odcinek_zrodla(stan, odcinek, zrodlo, reszty, dzien_cechy[zrodlo])
        )
        if odcinek.do == date(rok, 12, 31):
            reszty = _koniec_roku(stan, rok, reszty, dzien_cechy)
        if sposob is None and reszty:
            # Bez sposobu nie wiadomo, czy odcinki są miesięczne, czy kwartalne, więc reszta między nimi nie ma wyniku.
            raise Odmowa(
                "ryczalt.brak_sposobu_wplat",
                "Nie wiadomo, czy ryczałt płacisz co miesiąc, czy co kwartał.",
                "Zapisz sposób wpłat w ustaleniach ryczałtu.",
                pole="sposob",
            )
    return reszty


def _odcinki(rok: int, sposob: SposobWplat | None, koniec: date) -> tuple[Okres, ...]:
    # Ostatni odcinek kończy się z końcem okresu, więc stan na koniec części kwartału wychodzi z tego samego rachunku.
    okno = Okno(date(rok, 1, 1), min(date(rok, 12, 31), koniec))
    if sposob is SposobWplat.KWARTALNE:
        kalendarz = tuple(Okres.kwartal(rok, kwartal) for kwartal in range(1, 5))
    else:
        kalendarz = tuple(Okres.miesiac(rok, miesiac) for miesiac in range(1, 13))
    czesci = (czesc.przytnij(okno) for czesc in kalendarz)
    return tuple(czesc for czesc in czesci if czesc is not None)


def _dzien_cechy(k: Kontekst, odcinek: Okres, zrodlo: ZrodloPrzychodu) -> tuple[date, Cechy] | None:
    """Ostatni dzień odcinka z cechami dla tego źródła i te cechy. `None`, gdy takiego dnia nie ma."""
    okresy = k.firma.podziel(odcinek)
    if zrodlo is ZrodloPrzychodu.DZIALALNOSC:
        # Działalność liczy się tylko w dniach z ewidencją ryczałtu, a najem prywatny także poza nią.
        okresy = tuple(okres for okres in okresy if okres.cechy.ksiega is Ksiega.EWIDENCJA_RYCZALTU)
    if not okresy:
        return None
    ostatni = okresy[-1]
    if ostatni.okno.do is None:
        raise ValueError("Odcinek przycięty do okresu ma koniec, a tu go nie ma.")
    return ostatni.okno.do, ostatni.cechy


def _odcinek_zrodla(
    stan: _Stan,
    odcinek: Okres,
    zrodlo: ZrodloPrzychodu,
    reszty: tuple[_Reszta, ...],
    dzien_cechy: tuple[date, Cechy] | None,
) -> tuple[_Reszta, ...]:
    """Zmniejszenia jednego źródła w odcinku. Zwraca reszty tego źródła, które idą do następnego odcinka."""
    wejscie = tuple(r for r in reszty if r.zrodlo is zrodlo)
    ujemne = tuple(
        w
        for w in stan.wpisy
        if w.kwota < 0 and w.zrodlo is zrodlo and _jest_zmniejszeniem(w) and _w_okresie(w.data_uzyskania, odcinek)
    )
    if dzien_cechy is None:
        # Bez dnia z ewidencją nic się nie liczy, więc wszystko czeka na następny odcinek jako reszta.
        return wejscie + tuple(_Reszta(w.punkt, w.zrodlo, w.rodzaj, -w.kwota, w.punkt_reszty) for w in ujemne)
    dzien, cechy = dzien_cechy
    wyjscie: list[_Reszta] = []
    for r in wejscie:
        wyjscie.extend(
            _zmniejsz(
                stan, odcinek, zrodlo, dzien, cechy,
                kwota=r.kwota, punkt=r.punkt, rodzaj=r.rodzaj, dotyczy_id=None,
                punkt_reszty=r.punkt_reszty, miesiac=None,
            )
        )
    for w in ujemne:
        if zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY and _w_okresie(w.data_uzyskania, stan.okres):
            stan.uwagi.append(UWAGA_NAJEM)
        wyjscie.extend(
            _zmniejsz(
                stan, odcinek, zrodlo, dzien, cechy,
                kwota=-w.kwota, punkt=w.punkt, rodzaj=w.rodzaj, dotyczy_id=w.dotyczy_id,
                punkt_reszty=w.punkt_reszty, miesiac=w.data_uzyskania,
            )
        )
    return tuple(wyjscie)


def _koniec_roku(
    stan: _Stan,
    rok: int,
    reszty: tuple[_Reszta, ...],
    dzien_cechy: dict[ZrodloPrzychodu, tuple[date, Cechy] | None],
) -> tuple[_Reszta, ...]:
    """Różnica kursowa nie przechodzi na następny rok. Co zostaje po końcu roku, przepada, z uwagą."""
    zostaja = tuple(r for r in reszty if r.rodzaj is not RodzajWpisu.ROZNICA_KURSOWA)
    if rok != stan.okres.od.year:
        return zostaja
    roznice = tuple(r for r in reszty if r.rodzaj is RodzajWpisu.ROZNICA_KURSOWA)
    if stan.okres.od == date(rok, 1, 1):
        # Okres to cały rok, więc różnica obniża wpisy roku, a nie tylko odcinek, w którym powstała.
        for reszta in _roczna_roznica(stan, rok, roznice, dzien_cechy):
            stan.uwagi.append(f"Ujemna różnica kursowa {kwota_tekst(reszta.kwota)} zł jest większa niż przychód roku.")
    else:
        # Okres kończy się 31 grudnia, ale nie obejmuje całego roku, więc rozliczenie roczne musi ją uwzględnić.
        for reszta in roznice:
            stan.uwagi.append(f"Ujemną różnicę kursową {kwota_tekst(reszta.kwota)} zł uwzględni rozliczenie roczne.")
    return zostaja


def _roczna_roznica(
    stan: _Stan,
    rok: int,
    roznice: tuple[_Reszta, ...],
    dzien_cechy: dict[ZrodloPrzychodu, tuple[date, Cechy] | None],
) -> tuple[_Reszta, ...]:
    """Ponowne liczenie reszty różnicy z sumami roku. Zwraca to, co zostało po wszystkich wpisach roku."""
    caly_rok = Okres.rok(rok)
    zostalo: list[_Reszta] = []
    for zrodlo in ZRODLA:
        dla_zrodla = tuple(r for r in roznice if r.zrodlo is zrodlo)
        cel = dzien_cechy[zrodlo]
        if cel is None:
            zostalo.extend(dla_zrodla)
            continue
        dzien, cechy = cel
        for r in dla_zrodla:
            zostalo.extend(
                _zmniejsz(
                    stan, caly_rok, zrodlo, dzien, cechy,
                    kwota=r.kwota, punkt=r.punkt, rodzaj=r.rodzaj, dotyczy_id=None,
                    punkt_reszty=r.punkt_reszty, miesiac=None,
                )
            )
    return tuple(zostalo)


def _zmniejsz(
    stan: _Stan,
    odcinek: Okres,
    zrodlo: ZrodloPrzychodu,
    dzien: date,
    cechy: Cechy,
    *,
    kwota: Decimal,
    punkt: Punkt,
    rodzaj: RodzajWpisu,
    dotyczy_id: int | None,
    punkt_reszty: Punkt | None,
    miesiac: date | None,
) -> tuple[_Reszta, ...]:
    """Jedno zmniejszenie w odcinku: reguła dzieli je na część z tego punktu, część z punktu reszty i resztę."""
    wpisy = _przychody(stan, odcinek, zrodlo)
    swoje = tuple(w for w in wpisy if w.punkt is punkt)
    inne = tuple(w for w in wpisy if w.punkt is not punkt)
    reszty_wpisy = tuple(w for w in wpisy if punkt_reszty is not None and w.punkt is punkt_reszty)
    dane = DaneZmniejszenia(
        zmniejszenie=kwota,
        przychod_punktu=_suma(stan, swoje),
        przychod_innych_punktow=_suma(stan, inne),
        przychod_punktu_reszty=None if punkt_reszty is None else _suma(stan, reszty_wpisy),
    )
    wynik = policz(ZMNIEJSZENIE_PRZYCHODU, dane, cechy=cechy, na_dzien=dzien, przepisy=stan.k.przepisy)
    z_punktu = wynik.kwota("z_punktu").wartosc
    z_punktu_reszty = wynik.kwota("z_punktu_reszty").wartosc
    do_przeniesienia = wynik.kwota("do_przeniesienia").wartosc
    _odejmij(stan, _kolejka(swoje, dotyczy_id, miesiac), z_punktu)
    if punkt_reszty is not None:
        _odejmij(stan, tuple(reversed(reszty_wpisy)), z_punktu_reszty)
    if do_przeniesienia > 0:
        return (_Reszta(punkt, zrodlo, rodzaj, do_przeniesienia, punkt_reszty),)
    return ()


def _przychody(stan: _Stan, odcinek: Okres, zrodlo: ZrodloPrzychodu) -> tuple[WpisCzynny, ...]:
    """Wpisy dodatnie źródła w odcinku, które mają jeszcze przychód, od najstarszego."""
    return tuple(
        w
        for w in stan.wpisy
        if w.kwota > 0 and w.zrodlo is zrodlo and stan.pozostalo[w.id] > 0 and _w_okresie(w.data_uzyskania, odcinek)
    )


def _kolejka(swoje: tuple[WpisCzynny, ...], dotyczy_id: int | None, miesiac: date | None) -> tuple[WpisCzynny, ...]:
    """Kolejność, w jakiej zmniejszenie obniża wpisy punktu.

    Najpierw wpis, którego dotyczy zmniejszenie, jeśli leży w miesiącu dokumentu. Potem reszta tego miesiąca od
    najpóźniejszego wpisu, a na końcu reszta odcinka od najpóźniejszego. Reszta przechodząca nie ma miesiąca dokumentu.
    """
    najpozniejsze = tuple(reversed(swoje))
    if miesiac is None:
        return najpozniejsze
    pierwsze = tuple(w for w in najpozniejsze if w.id == dotyczy_id and _ten_sam_miesiac(w.data_uzyskania, miesiac))
    ids = {w.id for w in pierwsze}
    miesieczne = tuple(
        w for w in najpozniejsze if w.id not in ids and _ten_sam_miesiac(w.data_uzyskania, miesiac)
    )
    ids |= {w.id for w in miesieczne}
    return pierwsze + miesieczne + tuple(w for w in najpozniejsze if w.id not in ids)


def _odejmij(stan: _Stan, kolejka: tuple[WpisCzynny, ...], kwota: Decimal) -> None:
    zostalo = kwota
    for wpis in kolejka:
        if zostalo == 0:
            break
        czesc = min(zostalo, stan.pozostalo[wpis.id])
        stan.pozostalo[wpis.id] -= czesc
        zostalo -= czesc
    if zostalo != 0:
        # Reguła nie odejmuje więcej, niż daje przychód punktu, więc resztka oznacza błąd w układzie wpisów.
        raise ValueError(f"Zmniejszenie {kwota} nie mieści się w przychodzie odcinka.")


def _suma(stan: _Stan, wpisy: tuple[WpisCzynny, ...]) -> Decimal:
    return sum((stan.pozostalo[w.id] for w in wpisy), Decimal(0))


def _jest_zmniejszeniem(wpis: WpisCzynny) -> bool:
    if wpis.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY:
        # Najem prywatny liczy tylko zmniejszenia przeniesione ze starego programu.
        return wpis.rodzaj is RodzajWpisu.ZMNIEJSZENIE and wpis.stawka_przeniesiona is not None
    return wpis.rodzaj in (RodzajWpisu.ZMNIEJSZENIE, RodzajWpisu.ROZNICA_KURSOWA)


def _w_okresie(dzien: date, okres: Okres) -> bool:
    return okres.od <= dzien <= okres.do


def _ten_sam_miesiac(a: date, b: date) -> bool:
    return (a.year, a.month) == (b.year, b.month)
