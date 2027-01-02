"""Składki zapłacone przez właściciela JDG, wspólnika albo osobę współpracującą: wpłaty do ZUS z rdzenia, wpisy ręczne wspólnika i podział wpłat rat ZUS_DRA."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja import usluga_raty_dra
from eliczydlo.moduly.ordynacja.dane_raty_dra import CzescDra, SkladkiZRat
from eliczydlo.moduly.rdzen import usluga_firma, usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_osoby import Rola, WierszWspolnika
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajZapisu, Wplata
from eliczydlo.moduly.zus import baza
from eliczydlo.moduly.zus.dane_kartoteka import RodzajSkladki
from eliczydlo.moduly.zus.dane_zdrowotna import PytanieWplat, SkladkaZaplacona
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

# Rodzaje wpłat z rdzenia, które są składkami. `zus_platnika` to składka pracowników, więc tu nie wchodzi.
_SKLADKI_WPLAT: dict[str, RodzajSkladki] = {
    "zus_spoleczne": RodzajSkladki.SPOLECZNE,
    "zus_zdrowotna": RodzajSkladki.ZDROWOTNA,
    "zus_fp_fs": RodzajSkladki.FP_FS,
}
_NAZWY_WPLAT: dict[RodzajSkladki, str] = {rodzaj: nazwa for nazwa, rodzaj in _SKLADKI_WPLAT.items()}
_BEZ_PODZIALU = "zus_bez_podzialu"
_SKLADKI_NAZWY: tuple[str, ...] = tuple(_SKLADKI_WPLAT)
_WSZYSTKIE_NAZWY: tuple[str, ...] = (*_SKLADKI_NAZWY, _BEZ_PODZIALU)
# Wpis ręczny wspólnika zapisuje się tylko dla tych rodzajów, bo tabela `skladka_reczna` nie zna FP i FS.
_RECZNE: tuple[RodzajSkladki, ...] = (RodzajSkladki.SPOLECZNE, RodzajSkladki.ZDROWOTNA)
# Części podziału raty ZUS_DRA, które są składkami. `PLATNIKA` to część płatnika, więc tu nie wchodzi.
_RODZAJE_DRA: dict[CzescDra, RodzajSkladki] = {
    CzescDra.SPOLECZNE: RodzajSkladki.SPOLECZNE,
    CzescDra.ZDROWOTNA: RodzajSkladki.ZDROWOTNA,
    CzescDra.FP_FS: RodzajSkladki.FP_FS,
}


@dataclass(frozen=True, slots=True)
class _Klucz:
    # `zapytanie` to osoba_id w wierszach wpłat, `None` to wpłaty bez osoby, czyli całej firmy.
    zapytanie: int | None
    # Osoba w wyniku. `None` znaczy osobę, o którą pytano, a liczba osobę współpracującą właściciela.
    osoba: int | None
    rodzaje: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Wiersz:
    wplata: Wplata
    osoba: int | None


def skladki_zaplacone(k: Kontekst, pytanie: PytanieWplat) -> tuple[SkladkaZaplacona, ...]:
    if pytanie.zaplacone is None and pytanie.naleznosc is None:
        raise Odmowa(
            kod="zus.wplaty_bez_okresu",
            komunikat="Nie podano okresu wpłat.",
            co_dalej="Podaj okres zapłaty albo miesiąc należności.",
            pole="zaplacone",
        )
    lata = _lata(k, pytanie)
    osoba_wspolnika_id = None if pytanie.wspolnik_id is None else _osoba_wspolnika(k, pytanie.wspolnik_id)
    klucze = _klucze_jdg(k) if osoba_wspolnika_id is None else _klucze_wspolnika(osoba_wspolnika_id)
    wiersze = _wiersze(k, lata, klucze)
    stornowane = {w.wplata.koryguje_id for w in wiersze if w.wplata.rodzaj_zapisu is RodzajZapisu.STORNO}
    wybrane = sorted(
        (w for w in wiersze if _w_zakresie(w.wplata, pytanie)),
        key=lambda w: (w.wplata.data, w.wplata.id),
    )
    for w in wybrane:
        if w.wplata.rodzaj == _BEZ_PODZIALU and _czynna(w.wplata, stornowane):
            raise Odmowa(
                kod="zus.wplata_bez_podzialu",
                komunikat=f"Wpłata do ZUS z dnia {w.wplata.data:%d.%m.%Y} nie ma podziału na składki.",
                co_dalej="Cofnij ją i zapisz jeszcze raz z podziałem.",
                pole="wplata_id",
            )
    z_rat = usluga_raty_dra.skladki_z_rat(k, pytanie.zaplacone, pytanie.naleznosc, pytanie.wspolnik_id)
    if z_rat.bez_podzialu:
        pierwsza = min(z_rat.bez_podzialu, key=lambda w: (w.data, w.id))
        raise Odmowa(
            kod="zus.wplata_bez_podzialu",
            komunikat=f"Wpłata do ZUS z dnia {pierwsza.data:%d.%m.%Y} nie ma podziału na składki.",
            co_dalej="Popraw wpłatę na racie i podaj podział na składki.",
            pole="wplata_id",
        )
    wynik = [_skladka(w) for w in wybrane if w.wplata.rodzaj in _SKLADKI_WPLAT]
    wynik.extend(_z_rat(z_rat))
    if osoba_wspolnika_id is not None:
        wynik.extend(_przeniesione(k, pytanie, osoba_wspolnika_id, wiersze, stornowane))
    return tuple(sorted(wynik, key=lambda s: s.data))


def skladka_reczna(
    k: Kontekst, *, osoba_id: int | None, wspolnik_id: int | None, miesiac: Okres, rodzaj: RodzajSkladki
) -> Decimal | None:
    grosze = baza.skladka_reczna_gr(k.conn, osoba_id, wspolnik_id, f"{miesiac.od:%Y-%m}", rodzaj.value)
    return None if grosze is None else z_groszy(grosze)


def _lata(k: Kontekst, pytanie: PytanieWplat) -> range:
    koniec = max(okres.do.year for okres in (pytanie.zaplacone, pytanie.naleznosc) if okres is not None)
    # Zapłata za miesiąc z końca okresu może przyjść w następnym roku, więc zakres sięga o rok dalej.
    return range(usluga_firma.poczatek_dzialalnosci(k).year, koniec + 2)


def _klucze_jdg(k: Kontekst) -> tuple[_Klucz, ...]:
    wlasciciel = _wlasciciel(k)
    wspolpracujace = tuple(
        _Klucz(o.id, o.id, _SKLADKI_NAZWY) for o in usluga_osoby.osoby(k, Rola.OSOBA_WSPOLPRACUJACA)
    )
    # Wpłaty bez osoby to składki firmy, więc należą do właściciela. Przelew bez podziału bierze się tylko stąd.
    return (
        _Klucz(wlasciciel, None, _SKLADKI_NAZWY),
        _Klucz(None, None, _WSZYSTKIE_NAZWY),
        *wspolpracujace,
    )


def _klucze_wspolnika(osoba_id: int) -> tuple[_Klucz, ...]:
    return (_Klucz(osoba_id, None, _WSZYSTKIE_NAZWY), _Klucz(None, None, (_BEZ_PODZIALU,)))


def _osoba_wspolnika(k: Kontekst, wspolnik_id: str) -> int:
    osoba_id = usluga_osoby.osoba_wspolnika(k, wspolnik_id)
    if osoba_id is None:
        raise Odmowa(
            kod="zus.brak_osoby",
            komunikat="Nie ma takiej osoby w kartotece.",
            co_dalej="Wybierz wspólnika z listy.",
            pole="wspolnik_id",
        )
    return osoba_id


def _wlasciciel(k: Kontekst) -> int:
    czynni = [o for o in usluga_osoby.osoby(k, Rola.WLASCICIEL) if not o.wycofana]
    if not czynni:
        raise Odmowa(
            kod="zus.brak_osoby",
            komunikat="Nie ma właściciela firmy.",
            co_dalej="Dodaj właściciela w danych firmy.",
            pole="osoba_id",
        )
    return czynni[0].id


def _wiersze(k: Kontekst, lata: range, klucze: tuple[_Klucz, ...]) -> tuple[_Wiersz, ...]:
    wiersze: list[_Wiersz] = []
    widziane: set[int] = set()
    for klucz in klucze:
        for rok in lata:
            for rodzaj in klucz.rodzaje:
                for wplata in usluga_zapisy.wplaty(k, rodzaj, rok, osoba_id=klucz.zapytanie):
                    # Ten sam wiersz może przyjść z dwóch kluczy, więc liczy się raz.
                    if wplata.id in widziane:
                        continue
                    widziane.add(wplata.id)
                    wiersze.append(_Wiersz(wplata, klucz.osoba))
    return tuple(wiersze)


def _przeniesione(
    k: Kontekst,
    pytanie: PytanieWplat,
    osoba_id: int,
    wiersze: tuple[_Wiersz, ...],
    stornowane: set[int | None],
) -> list[SkladkaZaplacona]:
    okresy = pytanie.zaplacone if pytanie.zaplacone is not None else pytanie.naleznosc
    if okresy is None:
        return []
    # Miesiące bierze się pełne, bo zapłata wpisu ręcznego to ostatni dzień miesiąca, a nie koniec okresu.
    miesiace = tuple(Okres.miesiac(m.od.year, m.od.month) for m in okresy.miesiace())
    okna = _okna(k, osoba_id, miesiace)
    wynik: list[SkladkaZaplacona] = []
    for miesiac in miesiace:
        for rodzaj in _RECZNE:
            for okno in okna:
                if not _okno_zachodzi(okno, miesiac):
                    continue
                kwota = skladka_reczna(k, osoba_id=None, wspolnik_id=int(okno.id), miesiac=miesiac, rodzaj=rodzaj)
                if kwota is None:
                    continue
                if pytanie.zaplacone is not None and not pytanie.zaplacone.od <= miesiac.do <= pytanie.zaplacone.do:
                    continue
                if _wplacono(wiersze, rodzaj, miesiac, stornowane):
                    raise Odmowa(
                        kod="zus.wplata_i_reczna",
                        komunikat="Ta składka jest wpisana dwa razy.",
                        co_dalej="Cofnij wpis ręczny.",
                        pole="miesiac",
                    )
                if pytanie.naleznosc is not None:
                    # Wpis ręczny nie ma okresu należności, więc przy pytaniu o należność odmawiamy zamiast pominąć go po cichu.
                    if _zachodzi(miesiac, pytanie.naleznosc):
                        raise Odmowa(
                            kod="zus.wplaty_wspolnika_miesiac",
                            komunikat="Dla wspólnika przeniesiono tylko miesiąc zapłaty składek.",
                            co_dalej="Zapytaj o okres zapłaty.",
                            pole="naleznosc",
                        )
                    continue
                wynik.append(
                    SkladkaZaplacona(rodzaj=rodzaj, data=miesiac.do, okres_naleznosci=None, kwota=kwota, osoba_id=None)
                )
    return wynik


def _okna(k: Kontekst, osoba_id: int, miesiace: tuple[Okres, ...]) -> tuple[WierszWspolnika, ...]:
    okna: dict[str, WierszWspolnika] = {}
    for rok in sorted({m.od.year for m in miesiace}):
        for okno in usluga_osoby.okna_osoby(k, osoba_id, rok):
            okna.setdefault(okno.id, okno)
    return tuple(okna.values())


def _okno_zachodzi(okno: WierszWspolnika, miesiac: Okres) -> bool:
    return okno.od <= miesiac.do and (okno.do is None or okno.do >= miesiac.od)


def _wplacono(
    wiersze: tuple[_Wiersz, ...], rodzaj: RodzajSkladki, miesiac: Okres, stornowane: set[int | None]
) -> bool:
    nazwa = _NAZWY_WPLAT[rodzaj]
    return any(
        w.wplata.rodzaj == nazwa and miesiac.od <= w.wplata.data <= miesiac.do and _czynna(w.wplata, stornowane)
        for w in wiersze
    )


def _czynna(wplata: Wplata, stornowane: set[int | None]) -> bool:
    return wplata.rodzaj_zapisu is not RodzajZapisu.STORNO and wplata.id not in stornowane


def _w_zakresie(wplata: Wplata, pytanie: PytanieWplat) -> bool:
    if pytanie.zaplacone is not None and not pytanie.zaplacone.od <= wplata.data <= pytanie.zaplacone.do:
        return False
    if pytanie.naleznosc is not None and not _zachodzi(_okres_wiersza(wplata.okres), pytanie.naleznosc):
        return False
    return True


def _zachodzi(a: Okres, b: Okres) -> bool:
    return a.od <= b.do and b.od <= a.do


def _okres_wiersza(okres: str) -> Okres:
    # Okres wiersza wpłaty to RRRR-MM, więc miesiąc bierze się z tekstu.
    return Okres.miesiac(int(okres[:4]), int(okres[5:7]))


def _z_rat(z_rat: SkladkiZRat) -> list[SkladkaZaplacona]:
    return [
        SkladkaZaplacona(
            rodzaj=_RODZAJE_DRA[s.rodzaj],
            data=s.data,
            okres_naleznosci=s.okres_naleznosci,
            kwota=s.kwota,
            osoba_id=s.osoba_id,
        )
        for s in z_rat.skladki
        if s.rodzaj in _RODZAJE_DRA
    ]


def _skladka(w: _Wiersz) -> SkladkaZaplacona:
    return SkladkaZaplacona(
        rodzaj=_SKLADKI_WPLAT[w.wplata.rodzaj],
        data=w.wplata.data,
        okres_naleznosci=_okres_wiersza(w.wplata.okres),
        kwota=w.wplata.kwota,
        osoba_id=w.osoba,
    )
