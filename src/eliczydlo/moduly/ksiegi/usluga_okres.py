"""Usługa roku obrotowego: otwieranie, zakończenie, usuwanie i odczyt lat obrotowych.

Zapis idzie przez `silnik.transakcja`, a każdy skutek ma wpis w dzienniku w tej samej transakcji.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ksiegi import baza_okres
from eliczydlo.moduly.ksiegi.baza_okres import WierszOkresu
from eliczydlo.moduly.ksiegi.dane_okres import (
    DaneRoku,
    OkresObrotowy,
    OtworzOkres,
    Poczatek,
    PokazOkresy,
    PropozycjaOkresu,
    RodzajOkresu,
    UsunOkres,
    WynikOkresow,
    ZakonczOkres,
)
from eliczydlo.moduly.ksiegi.reguly import ROK_OBROTOWY
from eliczydlo.moduly.ksiegi.reguly_okres import dodaj_miesiace
from eliczydlo.moduly.rdzen import usluga_zamkniecie
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Cechy, Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_po, dzien_przed
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "okres_obrotowy"
_KSIEGI = "handlowe"


def wymagaj_ksiag(k: Kontekst, dzien: date) -> None:
    if k.firma.na_dzien(dzien).ksiega is not Ksiega.KSIEGI_RACHUNKOWE:
        raise Odmowa(
            "ksiegi.nie_prowadzi_ksiag",
            "Firma nie prowadzi ksiąg rachunkowych w tym dniu.",
            "Jeżeli firma przeszła na księgi rachunkowe, zmień rodzaj księgi w danych firmy.",
        )


def prowadzi_ksiegi_dzis(k: Kontekst) -> bool:
    # Pozycja menu nie ma dnia, więc patrzy na dzień zegara. Firma bez cech na ten dzień ksiąg nie prowadzi.
    try:
        cechy = k.firma.na_dzien(k.zegar.dzis())
    except Odmowa:
        return False
    return cechy.ksiega is Ksiega.KSIEGI_RACHUNKOWE


def okresy_obrotowe(k: Kontekst) -> tuple[OkresObrotowy, ...]:
    return tuple(_okres(k, wiersz) for wiersz in baza_okres.lista(k.conn))


def okres_obrotowy(k: Kontekst, okres_id: int) -> OkresObrotowy:
    return _okres(k, _wczytaj(k, okres_id))


def okres_obrotowy_na_dzien(k: Kontekst, dzien: date) -> OkresObrotowy:
    wiersz = baza_okres.na_dzien(k.conn, dzien)
    if wiersz is None:
        raise _brak_okresu_na_dzien(dzien)
    return _okres(k, wiersz)


def miesiac_zamkniety(k: Kontekst, miesiac: Okres) -> bool:
    # Miesiąc bez roku obrotowego nie ma czego zamknąć, więc daje fałsz.
    if baza_okres.na_dzien(k.conn, miesiac.do) is None:
        return False
    return usluga_zamkniecie.czy_zamknieta(k, _KSIEGI, miesiac.do)


def poczatek_okresu(k: Kontekst, okres_id: int) -> Poczatek:
    # Patrzymy na dzień przed początkiem, bo tam widać, czym firma była przed tym rokiem.
    dzien = dzien_przed(_wczytaj(k, okres_id).od)
    cechy: Cechy | None = next((o.cechy for o in k.firma.okresy if o.okno.zawiera(dzien)), None)
    if cechy is None:
        return Poczatek.DZIALALNOSC
    if cechy.ksiega is not Ksiega.KSIEGI_RACHUNKOWE:
        return Poczatek.KSIEGI
    return Poczatek.BRAK


def proponuj_okres(k: Kontekst, dzien: date) -> PropozycjaOkresu | None:
    okresy = baza_okres.lista(k.conn)
    if any(wiersz.od <= dzien <= wiersz.do for wiersz in okresy):
        return None
    if not okresy:
        return PropozycjaOkresu(nazwa=None, od=dzien, do=None, wymaga_dat=True)
    ostatni = okresy[-1]
    if _rodzaj(ostatni) is RodzajOkresu.KONIEC_KSIAG:
        return None
    od = dzien_po(ostatni.do)
    if _trwal_dwanascie_miesiecy(ostatni):
        return PropozycjaOkresu(
            nazwa=_nazwa_roku(od),
            od=od,
            do=dzien_przed(dodaj_miesiace(od, 12)),
            wymaga_dat=False,
        )
    return PropozycjaOkresu(nazwa=None, od=od, do=None, wymaga_dat=True)


def pokaz_okresy(k: Kontekst, _: PokazOkresy) -> WynikOkresow:
    wiersze = okresy_obrotowe(k)
    propozycja = proponuj_okres(k, k.zegar.dzis())
    uwagi: tuple[str, ...] = ()
    if propozycja is not None and propozycja.wymaga_dat:
        uwagi = (f"Można otworzyć kolejny rok od {propozycja.od:%d.%m.%Y}.",)
    elif propozycja is not None and propozycja.do is not None:
        uwagi = (
            f"Można otworzyć rok {propozycja.nazwa} od {propozycja.od:%d.%m.%Y} do {propozycja.do:%d.%m.%Y}.",
        )
    return WynikOkresow(wiersze=wiersze, uwagi=uwagi)


def otworz_okres(k: Kontekst, p: OtworzOkres) -> OkresObrotowy:
    with transakcja(k.conn):
        return otworz_okres_w_transakcji(k, p)


def otworz_okres_w_transakcji(k: Kontekst, p: OtworzOkres) -> OkresObrotowy:
    wymagaj_ksiag(k, p.od)
    _sprawdz_zakres(p.od, p.do)
    cechy = k.firma.na_dzien(p.od)
    _policz(k, DaneRoku(Okres(p.od, p.do), p.rodzaj, p.przyjety_od, p.podstawa_zamkniecia, None), cechy)
    _sprawdz_ciaglosc(k, p.od, p.do)
    okres_id = baza_okres.dodaj(k.conn, p, k.zegar.teraz())
    dziennik.zapisz(k, "ksiegi.okres_otworz", _TABELA, okres_id, None, p)
    return okres_obrotowy(k, okres_id)


def zakoncz_okres(k: Kontekst, p: ZakonczOkres) -> OkresObrotowy:
    # Operacja kończy tylko ostatni rok, bo skrócenie wcześniejszego wymaga wypełnienia luki w tej samej transakcji.
    w = _wczytaj(k, p.okres_obrotowy_id)
    ostatni = baza_okres.lista(k.conn)[-1]
    if w.id != ostatni.id:
        raise Odmowa(
            "ksiegi.okres_nie_ostatni",
            "Zakończyć można tylko ostatni rok obrotowy.",
            "Zakończ rok, po którym nie ma następnego.",
            pole="okres_obrotowy_id",
        )
    with transakcja(k.conn):
        return zakoncz_okres_w_transakcji(k, p)


def zakoncz_okres_w_transakcji(k: Kontekst, p: ZakonczOkres) -> OkresObrotowy:
    w = _wczytaj(k, p.okres_obrotowy_id)
    _sprawdz_zakonczenie(k, w, p)
    baza_okres.zakoncz(k.conn, w.id, p.do, p.podstawa_zamkniecia)
    dziennik.zapisz(k, "ksiegi.okres_zakoncz", _TABELA, w.id, w, p)
    return okres_obrotowy(k, w.id)


def podglad_zakoncz_okres(k: Kontekst, p: ZakonczOkres) -> OkresObrotowy:
    w = _wczytaj(k, p.okres_obrotowy_id)
    _sprawdz_zakonczenie(k, w, p)
    return OkresObrotowy(
        id=w.id,
        nazwa=w.nazwa,
        okres=Okres(w.od, p.do),
        rodzaj=RodzajOkresu.KONIEC_KSIAG,
        zamkniety=_zamkniety(k, w),
    )


def usun_okres(k: Kontekst, p: UsunOkres) -> None:
    with transakcja(k.conn):
        usun_okres_w_transakcji(k, p)


def usun_okres_w_transakcji(k: Kontekst, p: UsunOkres) -> None:
    w = _wczytaj(k, p.okres_obrotowy_id)
    _sprawdz_usuniecie(k, w)
    baza_okres.usun(k.conn, w.id)
    dziennik.zapisz(k, "ksiegi.okres_usun", _TABELA, w.id, w, None)


def podglad_usun_okres(k: Kontekst, p: UsunOkres) -> OkresObrotowy:
    w = _wczytaj(k, p.okres_obrotowy_id)
    _sprawdz_usuniecie(k, w)
    return _okres(k, w)


def _wczytaj(k: Kontekst, okres_id: int) -> WierszOkresu:
    wiersz = baza_okres.wczytaj(k.conn, okres_id)
    if wiersz is None:
        raise Odmowa(
            "ksiegi.brak_okresu_obrotowego",
            f"Nie ma roku obrotowego o numerze {okres_id}.",
            "Wybierz rok z listy.",
            pole="okres_obrotowy_id",
        )
    return wiersz


def _okres(k: Kontekst, w: WierszOkresu) -> OkresObrotowy:
    return OkresObrotowy(
        id=w.id,
        nazwa=w.nazwa,
        okres=Okres(w.od, w.do),
        rodzaj=_rodzaj(w),
        zamkniety=_zamkniety(k, w),
    )


def _rodzaj(w: WierszOkresu) -> RodzajOkresu:
    # Rok zapisany przed wprowadzeniem rodzaju nie ma go w bazie, więc wynika z podstawy i długości.
    if w.rodzaj is not None:
        return w.rodzaj
    if w.podstawa_zamkniecia is not None:
        return RodzajOkresu.KONIEC_KSIAG
    if _trwal_dwanascie_miesiecy(w):
        return RodzajOkresu.ZWYKLY
    return RodzajOkresu.PIERWSZY


def _trwal_dwanascie_miesiecy(w: WierszOkresu) -> bool:
    return w.od.day == 1 and w.do == dzien_przed(dodaj_miesiace(w.od, 12))


def _nazwa_roku(od: date) -> str:
    # Rok od początku roku kalendarzowego nazywa się rokiem, a rok przesunięty nazywa się po obu latach.
    if (od.month, od.day) == (1, 1):
        return str(od.year)
    return f"{od.year}/{od.year + 1}"


def _zamkniety(k: Kontekst, w: WierszOkresu) -> bool:
    return usluga_zamkniecie.czy_zamknieta(k, _KSIEGI, w.do)


def _sprawdz_zamkniecie(k: Kontekst, w: WierszOkresu) -> None:
    if _zamkniety(k, w):
        raise Odmowa("baza.okres_zamkniety", "Okres jest zamknięty.", "Zamkniętego roku nie zmienia się.")


def _sprawdz_zakres(od: date, do: date) -> None:
    if do < od:
        raise Odmowa(
            "ksiegi.zle_granice_roku",
            f"Rok obrotowy ma skończyć się nie wcześniej niż {od:%d.%m.%Y}, a podano {do:%d.%m.%Y}.",
            "Popraw ostatni dzień roku albo wybierz inny rodzaj okresu.",
            pole="do",
        )


def _sprawdz_ciaglosc(k: Kontekst, od: date, do: date) -> None:
    # Nowy rok idzie po ostatnim albo wypełnia dokładnie lukę między dwoma latami. Nakładania baza odrzuca sama.
    okresy = baza_okres.lista(k.conn)
    if not okresy:
        return
    ostatni = okresy[-1]
    if od == dzien_po(ostatni.do):
        return
    poprzedni = any(w.do == dzien_przed(od) for w in okresy)
    nastepny = any(w.od == dzien_po(do) for w in okresy)
    if poprzedni and nastepny:
        return
    raise Odmowa(
        "ksiegi.okres_nie_przylega",
        f"Nowy rok obrotowy ma zacząć się {dzien_po(ostatni.do):%d.%m.%Y}, dzień po poprzednim.",
        "Popraw pierwszy dzień.",
        pole="od",
    )


def _sprawdz_zakonczenie(k: Kontekst, w: WierszOkresu, p: ZakonczOkres) -> None:
    _sprawdz_zamkniecie(k, w)
    _sprawdz_zakres(w.od, p.do)
    _policz(
        k,
        DaneRoku(Okres(w.od, p.do), RodzajOkresu.KONIEC_KSIAG, None, p.podstawa_zamkniecia, w.do),
        k.firma.na_dzien(w.od),
    )
    # Dekret razem ze swoim stornem nie blokuje, bo ich suma to zero. Liczy to tabela dekretów.
    if baza_okres.dekrety_po(k.conn, w.id, dzien_po(p.do)) > 0:
        raise Odmowa(
            "ksiegi.dekrety_po_koncu",
            "Są dekrety z dniem po nowym końcu roku.",
            "Wystornuj je, zmień rok i zapisz je ponownie w nowym roku.",
            pole="do",
        )


def _sprawdz_usuniecie(k: Kontekst, w: WierszOkresu) -> None:
    ostatni = baza_okres.lista(k.conn)[-1]
    if w.id != ostatni.id or _zamkniety(k, w) or baza_okres.dekrety_po(k.conn, w.id, w.od) > 0:
        raise Odmowa(
            "ksiegi.okres_nie_do_usuniecia",
            "Tego roku nie można usunąć, bo ma dekrety, jest zamknięty albo nie jest ostatni.",
            "Zostaw rok albo skróć go.",
            pole="okres_obrotowy_id",
        )


def _policz(k: Kontekst, dane: DaneRoku, cechy: Cechy) -> Obliczenie:
    return policz_regule(ROK_OBROTOWY, dane, cechy=cechy, na_dzien=dane.okres.od, przepisy=k.przepisy)


def _brak_okresu_na_dzien(dzien: date) -> Odmowa:
    return Odmowa(
        "ksiegi.brak_okresu_obrotowego",
        f"Nie ma roku obrotowego obejmującego {dzien:%d.%m.%Y}.",
        "Otwórz rok obrotowy w księgach.",
    )
