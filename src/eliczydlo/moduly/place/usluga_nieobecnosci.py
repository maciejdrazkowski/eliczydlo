"""Zapis nieobecności: przerwy, zasiłki z obliczeń 2-4 do 2-6, dzień wypłaty, wniosek o wyrównanie i cofnięcia.

Każdy zapis idzie w jednej transakcji z dziennikiem. Liczby biorą z usług zasiłków, a SQL siedzi w baza_nieobecnosci.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.place import baza_nieobecnosci as baza
from eliczydlo.moduly.place.dane_choroba import PolecenieChoroby
from eliczydlo.moduly.place.dane_macierzynski import PolecenieMacierzynskiego, PolecenieWyrownania, Wniosek30a
from eliczydlo.moduly.place.dane_nieobecnosci import KodNieobecnosci, WierszNieobecnosci
from eliczydlo.moduly.place.dane_opieka import PolecenieOpieki
from eliczydlo.moduly.place.dane_platnik import DaneWyplacajacego, Wyplacajacy
from eliczydlo.moduly.place.usluga_choroba import licz_chorobe
from eliczydlo.moduly.place.usluga_lista_wejscia import dodaj_nieobecnosc_331, sprawdz_robocza
from eliczydlo.moduly.place.usluga_macierzynski import licz_macierzynski, licz_wyrownanie
from eliczydlo.moduly.place.usluga_opieka import licz_opieke
from eliczydlo.moduly.place.usluga_platnik import kto_wyplaca
from eliczydlo.moduly.place.usluga_umowy import umowa
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.obliczenie import zapisz_obliczenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

# Przerwy bez świadczenia: kody z listy przerw w N06-place-2-7.
_PRZERWY = (
    KodNieobecnosci.K111,
    KodNieobecnosci.K121,
    KodNieobecnosci.K122,
    KodNieobecnosci.K131,
    KodNieobecnosci.K151,
    KodNieobecnosci.K152,
)
_RODZAJ_CHOROBY = "place.swiadczenie_chorobowe"
_RODZAJ_MACIERZYNSKIEGO = "place.zasilek_macierzynski"
_RODZAJ_OPIEKI = "place.zasilek_opiekunczy"
_OPERACJA_ZAPISU = "place.nieobecnosc_zapisz"


@dataclass(frozen=True, slots=True)
class DodajPrzerwe:
    umowa_id: int
    kod: KodNieobecnosci
    okres: Okres


@dataclass(frozen=True, slots=True)
class ZapiszChorobe:
    polecenie: PolecenieChoroby
    wyplacajacy: DaneWyplacajacego
    lista_id: int | None


@dataclass(frozen=True, slots=True)
class ZapiszMacierzynski:
    polecenie: PolecenieMacierzynskiego
    wyplacajacy: DaneWyplacajacego
    lista_id: int | None


@dataclass(frozen=True, slots=True)
class ZapiszOpieke:
    polecenie: PolecenieOpieki
    wyplacajacy: DaneWyplacajacego
    lista_id: int | None


@dataclass(frozen=True, slots=True)
class OznaczWyplate:
    nieobecnosc_id: int
    dzien: date


@dataclass(frozen=True, slots=True)
class CofnijNieobecnosc:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZlozWniosek:
    umowa_id: int
    porod: date
    zlozono: date
    miesiac: Okres
    lista_id: int | None
    rodzicielski_poza_firma: bool


@dataclass(frozen=True, slots=True)
class CofnijWniosek:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WynikZapisuNieobecnosci:
    """Co zapisano: wiersze zasiłków, wiersze 331 z listy i suma kwot zapisanych do wypłaty."""

    wiersze: tuple[int, ...]
    wynagrodzenia_331: tuple[int, ...]
    kwota: Decimal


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


def dodaj_przerwe(k: Kontekst, p: DodajPrzerwe) -> tuple[int, ...]:
    if p.kod not in _PRZERWY:
        raise Odmowa(
            "place.kod_nie_jest_przerwa",
            "Ten kod oznacza zasiłek, a nie przerwę.",
            "Wpisz zasiłek w jego formularzu.",
            pole="kod",
        )
    with _zapis(k):
        _sprawdz_w_umowie(k, p.umowa_id, p.okres)
        ids: list[int] = []
        for miesiac in p.okres.miesiace():
            ids.append(
                _zapisz_wiersz(
                    k,
                    WierszNieobecnosci(
                        umowa_placowa_id=p.umowa_id,
                        miesiac_naleznosci=_miesiac(miesiac),
                        kod=p.kod,
                        okres=miesiac,
                        utworzono=k.zegar.teraz(),
                    ),
                    "place.dodaj_przerwe",
                )
            )
        return tuple(ids)


def zapisz_chorobe(k: Kontekst, p: ZapiszChorobe) -> WynikZapisuNieobecnosci:
    pol = p.polecenie
    with _zapis(k):
        _sprawdz_w_umowie(k, pol.umowa_id, pol.okres)
        _sprawdz_lista(k, p.lista_id)
        obliczenia = licz_chorobe(k, pol)
        miesiace = pol.okres.miesiace()
        if p.lista_id is None and any(_dni(o, "dni_wynagrodzenia") > 0 for o in obliczenia):
            raise Odmowa(
                "place.chorobowe_wymaga_listy",
                "Wynagrodzenie chorobowe wypłaca się na liście płac.",
                "Wybierz roboczą listę.",
                pole="lista_id",
            )
        osoba_id = umowa(k, pol.umowa_id, pol.okres.od).osoba_id
        wiersze: list[int] = []
        wynagrodzenia: list[int] = []
        kwota = Decimal(0)
        for miesiac, o in zip(miesiace, obliczenia, strict=True):
            wyplaca = _wyplaca(k, pol.umowa_id, miesiac, p.wyplacajacy)
            obliczenie_id = zapisz_obliczenie(
                k.conn, o, rodzaj=_RODZAJ_CHOROBY, okres=miesiac, teraz=k.zegar.teraz(), osoba_id=osoba_id
            )
            podstawa = o.kwota("podstawa_wymiaru").wartosc
            dni_wynagrodzenia = _dni(o, "dni_wynagrodzenia")
            dni_zasilku = _dni(o, "dni_zasilku")
            # Bez prawa i wyczekiwanie stoją na początku części, potem wynagrodzenie, zasiłek i dni ponad okres.
            poczatek = miesiac.od + timedelta(days=_dni(o, "dni_wyczekiwania") + _dni(o, "dni_utraty"))
            zasilek_od = poczatek + timedelta(days=dni_wynagrodzenia)
            if dni_wynagrodzenia > 0:
                wynagrodzenie = o.kwota("wynagrodzenie_chorobowe").wartosc
                # Wczesniej sprawdzono, że lista jest podana, gdy są dni wynagrodzenia.
                wynagrodzenia.append(
                    dodaj_nieobecnosc_331(
                        k,
                        _lista(p.lista_id),
                        pol.umowa_id,
                        Okres(poczatek, poczatek + timedelta(days=dni_wynagrodzenia - 1)),
                        dni_wynagrodzenia,
                        wynagrodzenie,
                        podstawa,
                    )
                )
                kwota += wynagrodzenie
            if dni_zasilku > 0:
                zasilek = o.kwota("zasilek_chorobowy").wartosc
                platnik = wyplaca is Wyplacajacy.PLATNIK
                wiersze.append(
                    _zapisz_wiersz(
                        k,
                        WierszNieobecnosci(
                            umowa_placowa_id=pol.umowa_id,
                            miesiac_naleznosci=_miesiac(miesiac),
                            kod=KodNieobecnosci(str(o.ustalenie("kod_zasilku").wartosc)),
                            okres=Okres(zasilek_od, zasilek_od + timedelta(days=dni_zasilku - 1)),
                            utworzono=k.zegar.teraz(),
                            wyplaca=wyplaca,
                            dni=dni_zasilku if platnik else None,
                            kwota=zasilek if platnik else None,
                            podstawa_wymiaru=podstawa,
                            lista_plac_id=p.lista_id if platnik else None,
                            obliczenie_id=obliczenie_id,
                            przyczyna=pol.przyczyna,
                        ),
                        _OPERACJA_ZAPISU,
                    )
                )
                if platnik:
                    kwota += zasilek
        return WynikZapisuNieobecnosci(tuple(wiersze), tuple(wynagrodzenia), kwota)


def zapisz_macierzynski(k: Kontekst, p: ZapiszMacierzynski) -> WynikZapisuNieobecnosci:
    pol = p.polecenie
    with _zapis(k):
        _sprawdz_w_umowie(k, pol.umowa_id, pol.okres)
        _sprawdz_lista(k, p.lista_id)
        wiersze: list[int] = []
        kwota = Decimal(0)
        for miesiac, o in zip(pol.okres.miesiace(), licz_macierzynski(k, pol), strict=True):
            wyplaca = _wyplaca(k, pol.umowa_id, miesiac, p.wyplacajacy)
            platnik = wyplaca is Wyplacajacy.PLATNIK
            do_wyplaty = o.kwota("do_wyplaty").wartosc
            wiersze.append(
                _zapisz_wiersz(
                    k,
                    WierszNieobecnosci(
                        umowa_placowa_id=pol.umowa_id,
                        miesiac_naleznosci=_miesiac(miesiac),
                        kod=KodNieobecnosci(str(o.ustalenie("kod").wartosc)),
                        okres=miesiac,
                        utworzono=k.zegar.teraz(),
                        wyplaca=wyplaca,
                        dni=_dni(o, "dni_zasilku") if platnik else None,
                        kwota=do_wyplaty if platnik else None,
                        w_tym_podwyzszenie=o.kwota("podwyzszenie").wartosc if platnik else None,
                        podstawa_wymiaru=o.kwota("podstawa").wartosc,
                        lista_plac_id=p.lista_id if platnik else None,
                        obliczenie_id=zapisz_obliczenie(
                            k.conn,
                            o,
                            rodzaj=_RODZAJ_MACIERZYNSKIEGO,
                            okres=miesiac,
                            teraz=k.zegar.teraz(),
                            osoba_id=umowa(k, pol.umowa_id, miesiac.od).osoba_id,
                        ),
                        rodzicielski_w_pierwszym_roku=pol.rodzicielski_w_pierwszym_roku,
                        wymiar_pracy=pol.wymiar_pracy,
                        zasilek_bezrobotnej=pol.zasilek_bezrobotnej,
                        data_porodu=_porod(pol.wniosek),
                        wniosek_30a_data=_zlozono(pol.wniosek),
                    ),
                    _OPERACJA_ZAPISU,
                )
            )
            if platnik:
                kwota += do_wyplaty
        return WynikZapisuNieobecnosci(tuple(wiersze), (), kwota)


def zapisz_opieke(k: Kontekst, p: ZapiszOpieke) -> WynikZapisuNieobecnosci:
    pol = p.polecenie
    with _zapis(k):
        _sprawdz_w_umowie(k, pol.umowa_id, pol.okres)
        _sprawdz_lista(k, p.lista_id)
        wiersze: list[int] = []
        kwota = Decimal(0)
        for miesiac, o in zip(pol.okres.miesiace(), licz_opieke(k, pol), strict=True):
            wyplaca = _wyplaca(k, pol.umowa_id, miesiac, p.wyplacajacy)
            platnik = wyplaca is Wyplacajacy.PLATNIK
            zasilek = o.kwota("zasilek_opiekunczy").wartosc
            wiersze.append(
                _zapisz_wiersz(
                    k,
                    WierszNieobecnosci(
                        umowa_placowa_id=pol.umowa_id,
                        miesiac_naleznosci=_miesiac(miesiac),
                        kod=KodNieobecnosci.K312,
                        okres=miesiac,
                        utworzono=k.zegar.teraz(),
                        wyplaca=wyplaca,
                        dni=_dni(o, "dni_zasilku") if platnik else None,
                        kwota=zasilek if platnik else None,
                        podstawa_wymiaru=o.kwota("podstawa_zasilku").wartosc,
                        lista_plac_id=p.lista_id if platnik else None,
                        obliczenie_id=zapisz_obliczenie(
                            k.conn,
                            o,
                            rodzaj=_RODZAJ_OPIEKI,
                            okres=miesiac,
                            teraz=k.zegar.teraz(),
                            osoba_id=umowa(k, pol.umowa_id, miesiac.od).osoba_id,
                        ),
                        rodzaj_opieki=pol.rodzaj,
                        urodzenie_dziecka=pol.urodzenie_dziecka,
                        inni_moga_zapewnic_opieke=pol.inni_moga_zapewnic_opieke,
                    ),
                    _OPERACJA_ZAPISU,
                )
            )
            if platnik:
                kwota += zasilek
        return WynikZapisuNieobecnosci(tuple(wiersze), (), kwota)


def oznacz_wyplate_recznie(k: Kontekst, p: OznaczWyplate) -> None:
    with _zapis(k):
        wiersz = _czynny_wiersz(k, p.nieobecnosc_id)
        if wiersz.wyplaca is Wyplacajacy.ZUS:
            raise Odmowa(
                "place.wyplate_oznacza_platnik",
                "Ten zasiłek wypłaca ZUS.",
                "Nie wpisuj dnia wypłaty.",
                pole="nieobecnosc_id",
            )
        if wiersz.wyplaca is None:
            raise Odmowa(
                "place.przerwa_bez_wyplaty",
                "Przerwa nie ma wypłaty, więc nie ma dnia wypłaty.",
                "Wybierz wpis zasiłku.",
                pole="nieobecnosc_id",
            )
        if wiersz.data_wyplaty is not None:
            raise Odmowa(
                "place.wyplata_juz_oznaczona",
                "Dzień wypłaty jest już zapisany.",
                "Aby go zmienić, cofnij wpis i dodaj nowy.",
                pole="dzien",
            )
        baza.ustaw_wyplate(k.conn, p.nieobecnosc_id, p.dzien)
        dziennik.zapisz(
            k,
            "place.oznacz_wyplate_zasilku",
            baza.TABELA,
            p.nieobecnosc_id,
            _slad(wiersz),
            _slad(replace(wiersz, data_wyplaty=p.dzien)),
        )


def oznacz_wyplate(k: Kontekst, lista_id: int, dzien: date) -> int:
    """Dzień wypłaty dla płatnika na tej liście i na listach wcześniejszych w łańcuchu korekt. Wpisanego dnia nie zmienia."""
    with _zapis(k):
        ids = baza.platnik_bez_wyplaty(k.conn, baza.lancuch_list(k.conn, lista_id))
        for wiersz_id in ids:
            przed = _wiersz(k, wiersz_id)
            baza.ustaw_wyplate(k.conn, wiersz_id, dzien)
            dziennik.zapisz(
                k,
                "place.oznacz_wyplate_listy",
                baza.TABELA,
                wiersz_id,
                _slad(przed),
                _slad(replace(przed, data_wyplaty=dzien)),
            )
        return len(ids)


def cofnij_nieobecnosc(k: Kontekst, p: CofnijNieobecnosc) -> int:
    _sprawdz_powod(p.powod)
    with _zapis(k):
        wiersz = _czynny_wiersz(k, p.id)
        return _cofnij_wiersz(k, wiersz, p.powod, "place.cofnij_nieobecnosc")


def zloz_wniosek_wyrownania(k: Kontekst, p: ZlozWniosek) -> int:
    """Wiersz 315 za miesiąc i wniosek w jednej transakcji. Zwraca numer wniosku."""
    with _zapis(k):
        okno = umowa(k, p.umowa_id, p.miesiac.od).okno
        if okno.od > p.miesiac.do or (okno.do is not None and okno.do < p.miesiac.od):
            raise Odmowa(
                "place.nieobecnosc_poza_umowa",
                "Okres wychodzi poza daty umowy.",
                "Popraw okres.",
                pole="miesiac",
            )
        if baza.czynny_wniosek(k.conn, p.umowa_id, p.porod) is not None:
            raise Odmowa(
                "place.wniosek_juz_zlozony",
                "Wniosek o wyrównanie za to dziecko jest już zapisany.",
                "Cofnij go, jeśli chcesz zapisać inny.",
                pole="porod",
            )
        _sprawdz_lista(k, p.lista_id)
        o = licz_wyrownanie(
            k,
            PolecenieWyrownania(
                umowa_id=p.umowa_id,
                porod=p.porod,
                zlozono=p.zlozono,
                rodzicielski_poza_firma=p.rodzicielski_poza_firma,
            ),
        )
        zasilek_id = _zapisz_wiersz(
            k,
            WierszNieobecnosci(
                umowa_placowa_id=p.umowa_id,
                miesiac_naleznosci=_miesiac(p.miesiac),
                kod=KodNieobecnosci.K315,
                okres=p.miesiac,
                utworzono=k.zegar.teraz(),
                wyplaca=Wyplacajacy.PLATNIK,
                kwota=o.kwota("wyrownanie").wartosc,
                lista_plac_id=p.lista_id,
                data_porodu=p.porod,
            ),
            "place.zloz_wniosek_wyrownania",
        )
        wniosek_id = baza.dodaj_wniosek(
            k.conn,
            umowa_id=p.umowa_id,
            porod=p.porod,
            zlozono=p.zlozono,
            miesiac=_miesiac(p.miesiac),
            zasilek_id=zasilek_id,
            utworzono=k.zegar.teraz(),
        )
        dziennik.zapisz(k, "place.zloz_wniosek_wyrownania", baza.TABELA_WNIOSKU, wniosek_id, None, {"zasilek": zasilek_id})
        return wniosek_id


def cofnij_wniosek_wyrownania(k: Kontekst, p: CofnijWniosek) -> int:
    """Cofa wniosek i jego wiersz 315. Zwraca numer wiersza cofającego wniosek."""
    _sprawdz_powod(p.powod)
    with _zapis(k):
        wniosek = baza.wniosek_po_id(k.conn, p.id)
        if wniosek is None or wniosek.cofa_id is not None:
            raise Odmowa("place.nieobecnosc_nie_istnieje", "Nie ma takiego wpisu.", "Odśwież listę.", pole="id")
        if wniosek.cofniety:
            raise Odmowa("place.nieobecnosc_cofnieta", "Ten wpis jest już cofnięty.", "Nic nie trzeba robić.", pole="id")
        if wniosek.zasilek_nieobecnosc_id is not None and baza.czynny(k.conn, wniosek.zasilek_nieobecnosc_id):
            _cofnij_wiersz(
                k,
                _czynny_wiersz(k, wniosek.zasilek_nieobecnosc_id),
                p.powod,
                "place.cofnij_wniosek_wyrownania",
            )
        wniosek_id = baza.dodaj_wniosek(
            k.conn,
            umowa_id=wniosek.umowa_placowa_id,
            porod=wniosek.data_porodu,
            zlozono=wniosek.zlozono,
            miesiac=wniosek.miesiac_naleznosci,
            zasilek_id=wniosek.zasilek_nieobecnosc_id,
            utworzono=k.zegar.teraz(),
            cofa_id=p.id,
            powod=p.powod,
        )
        dziennik.zapisz(k, "place.cofnij_wniosek_wyrownania", baza.TABELA_WNIOSKU, wniosek_id, None, {"cofa": p.id})
        return wniosek_id


def _sprawdz_w_umowie(k: Kontekst, umowa_id: int, okres: Okres) -> None:
    okno = umowa(k, umowa_id, okres.od).okno
    if okno.od > okres.od or (okno.do is not None and okres.do > okno.do):
        raise Odmowa(
            "place.nieobecnosc_poza_umowa",
            "Okres wychodzi poza daty umowy.",
            "Popraw okres.",
            pole="okres",
        )


def _sprawdz_lista(k: Kontekst, lista_id: int | None) -> None:
    if lista_id is not None:
        sprawdz_robocza(k, lista_id)


def _lista(lista_id: int | None) -> int:
    # Wołający sprawdził wcześniej, że lista jest podana, gdy są dni wynagrodzenia.
    if lista_id is None:
        raise ValueError("Dni wynagrodzenia bez listy: błąd programu, kontrola została pominięta.")
    return lista_id


def _sprawdz_powod(powod: str) -> None:
    if not powod.strip():
        raise Odmowa("place.powod_pusty", "Nie podano powodu.", "Wpisz powód cofnięcia.", pole="powod")


def _wiersz(k: Kontekst, wiersz_id: int) -> WierszNieobecnosci:
    wiersz = baza.wiersz_po_id(k.conn, wiersz_id)
    if wiersz is None:
        raise ValueError(f"Brak wiersza nieobecności {wiersz_id}: błąd programu.")
    return wiersz


def _czynny_wiersz(k: Kontekst, wiersz_id: int) -> WierszNieobecnosci:
    wiersz = baza.wiersz_po_id(k.conn, wiersz_id)
    if wiersz is None or wiersz.cofa_id is not None:
        raise Odmowa("place.nieobecnosc_nie_istnieje", "Nie ma takiego wpisu.", "Odśwież listę.", pole="id")
    if not baza.czynny(k.conn, wiersz_id):
        raise Odmowa("place.nieobecnosc_cofnieta", "Ten wpis jest już cofnięty.", "Nic nie trzeba robić.", pole="id")
    return wiersz


def _cofnij_wiersz(k: Kontekst, wiersz: WierszNieobecnosci, powod: str, operacja: str) -> int:
    # Wiersz cofający kopiuje pola wskazanego, więc zostaje ślad tego, co było.
    kopia = replace(wiersz, id=None, cofa_id=wiersz.id, powod_cofniecia=powod, utworzono=k.zegar.teraz())
    wiersz_id = baza.dodaj(k.conn, kopia)
    dziennik.zapisz(k, operacja, baza.TABELA, wiersz_id, _slad(wiersz), _slad(kopia))
    return wiersz_id


def _zapisz_wiersz(k: Kontekst, wiersz: WierszNieobecnosci, operacja: str) -> int:
    # Wyrównanie 315 nie wchodzi w kontrolę nakładania, bo idzie obok zasiłku tego samego miesiąca.
    if wiersz.kod is not KodNieobecnosci.K315:
        baza.sprawdz_nakladanie(k, wiersz.umowa_placowa_id, wiersz.okres)
    wiersz_id = baza.dodaj(k.conn, wiersz)
    dziennik.zapisz(k, operacja, baza.TABELA, wiersz_id, None, _slad(replace(wiersz, id=wiersz_id)))
    return wiersz_id


def _wyplaca(k: Kontekst, umowa_id: int, miesiac: Okres, d: DaneWyplacajacego) -> Wyplacajacy:
    o = kto_wyplaca(k, umowa_id, miesiac.od, d)
    return Wyplacajacy(str(o.ustalenie("wyplaca").wartosc))


def _dni(o: Obliczenie, klucz: str) -> int:
    return int(o.kwota(klucz).wartosc)


def _miesiac(okres: Okres) -> str:
    return f"{okres.od:%Y-%m}"


def _porod(wniosek: Wniosek30a | None) -> date | None:
    return None if wniosek is None else wniosek.porod


def _zlozono(wniosek: Wniosek30a | None) -> date | None:
    return None if wniosek is None else wniosek.zlozono


def _slad(w: WierszNieobecnosci) -> dict[str, str]:
    return {
        "kod": w.kod.value,
        "od": w.okres.od.isoformat(),
        "do": w.okres.do.isoformat(),
        "wyplaca": "" if w.wyplaca is None else w.wyplaca.value,
    }


__all__ = [
    "CofnijNieobecnosc",
    "CofnijWniosek",
    "DodajPrzerwe",
    "OznaczWyplate",
    "WynikZapisuNieobecnosci",
    "ZapiszChorobe",
    "ZapiszMacierzynski",
    "ZapiszOpieke",
    "ZlozWniosek",
    "cofnij_nieobecnosc",
    "cofnij_wniosek_wyrownania",
    "dodaj_przerwe",
    "oznacz_wyplate",
    "oznacz_wyplate_recznie",
    "zapisz_chorobe",
    "zapisz_macierzynski",
    "zapisz_opieke",
    "zloz_wniosek_wyrownania",
]
