"""Usługa Małego ZUS Plus: historia miesięcy z podlegania, koniec okna MZP z limitu i ustalenie podstawy za rok."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, StatusZlozenia
from eliczydlo.moduly.zus import baza_ulgi, usluga_kartoteka, usluga_tytul, usluga_ulgi, usluga_zaplata
from eliczydlo.moduly.zus.dane_kartoteka import OkresOsoby, RodzajUlgi, Skladka, SkutekZapisu, WynikZapisu
from eliczydlo.moduly.zus.dane_mzp import (
    CzescRoku,
    DaneLimituMzp,
    DaneMzp,
    FormaPoprzedniegoRoku,
    InformacjaMzp,
    MiesiacMzp,
    UstalMzp,
    WynikMzp,
    ZrezygnujZMzp,
)
from eliczydlo.moduly.zus.dane_tytul import OknoPodlegania, RodzajTytulu
from eliczydlo.moduly.zus.dane_ulgi import DanePreferencji, WierszUlgi, ZapiszUlge
from eliczydlo.moduly.zus.podstawy import SUS_18C_1
from eliczydlo.moduly.zus.reguly_mzp import WYBOR_LIMIT_MZP, WYBOR_PODSTAWA_MZP
from eliczydlo.moduly.zus.reguly_tytul import brak_odpowiedzi
from eliczydlo.moduly.zus.reguly_ulgi import WYBOR_PREFERENCJI
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.baza.obliczenie import wczytaj_obliczenie, zapisz_obliczenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres, dzien_przed
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

_POCZATEK_HISTORII = date(2021, 1, 1)
_RODZAJ_KWOTY = "zus.podstawa_mzp"
_KOD_KWOTY = "podstawa"
_RODZAJ_DANYCH = "zus.mzp_dane"
_POWOD_POPRAWKI = "Poprawka podstawy Małego ZUS Plus za rok."
_PODSTAWA_PRAWNA = "DU/1998/887 art. 18c ust. 1"
_KOD_LIMITU = "zus.mzp_limit_miesiecy"
_UWAGA_LIMIT = "Limit 36 miesięcy kończy się w {miesiac}. Od następnego miesiąca zgłoś pełne składki."


@dataclass(frozen=True, slots=True)
class _Przygotowane:
    zapisz: ZapiszUlge
    podglad: SkutekZapisu
    obliczenie: Obliczenie
    wynik: WynikMzp


def _dni_dzialalnosci(okresy: tuple[OknoPodlegania, ...], okres: Okres) -> int:
    # Dni działalności bez zawieszeń: tylko okna tytułu działalności, przycięte do badanego okresu.
    dni = 0
    for okno in okresy:
        if okno.rodzaj is not RodzajTytulu.DZIALALNOSC or okno.zawieszone:
            continue
        czesc = okres.przytnij(Okno(okno.okres.od, okno.okres.do))
        if czesc is not None:
            dni += (czesc.do - czesc.od).days + 1
    return dni


def _mzp_w(okresy: tuple[OknoPodlegania, ...], okres: Okres) -> bool:
    return any(
        okno.ulga is RodzajUlgi.MZP and okres.przytnij(Okno(okno.okres.od, okno.okres.do)) is not None
        for okno in okresy
    )


def miesiace_mzp(k: Kontekst, osoba_id: int, do: Okres) -> tuple[MiesiacMzp, ...]:
    # Jedno czytanie podlegania od stycznia 2021 do końca miesiąca `do`, potem każdy miesiąc osobno.
    koniec = Okres.miesiac(do.do.year, do.do.month).do
    horyzont = Okres(_POCZATEK_HISTORII, koniec)
    okresy = usluga_tytul.podleganie(k, osoba_id, horyzont)
    return tuple(
        MiesiacMzp(
            miesiac=miesiac,
            dni_dzialalnosci=_dni_dzialalnosci(okresy, miesiac),
            mzp=1 if _mzp_w(okresy, miesiac) else 0,
        )
        for miesiac in horyzont.miesiace()
    )


def _historia(k: Kontekst, osoba_id: int, od: Okres, rok: int) -> tuple[MiesiacMzp, ...]:
    # Przed zapisem okna MZP nie ma w podleganiu, więc miesiące od `od` liczą się jako objęte MZP, jeśli działalność trwa.
    miesiace = miesiace_mzp(k, osoba_id, Okres(od.od, Okres.rok(rok).do))
    return tuple(
        replace(m, mzp=1) if m.miesiac.od >= od.od and m.dni_dzialalnosci >= 1 else m
        for m in miesiace
    )


def _koniec(
    k: Kontekst, historia: tuple[MiesiacMzp, ...], od: Okres, rok: int
) -> tuple[Okres, Obliczenie]:
    # Sprawdza limit w kolejnych miesiącach do grudnia. Odmowa w pierwszym miesiącu wychodzi bez zmian,
    # a dalsza odmowa kończy okno na poprzednim miesiącu.
    # Limit sprawdza się tylko w miesiącach roku `rok`, bo podstawa i jej okno są roczne.
    start = max(od.od, date(rok, 1, 1))
    ostatni: tuple[Okres, Obliczenie] | None = None
    for miesiac in Okres(start, Okres.rok(rok).do).miesiace():
        try:
            wynik = policz(
                WYBOR_LIMIT_MZP,
                DaneLimituMzp(miesiace=historia, badany=miesiac),
                cechy=k.firma.na_dzien(miesiac.do),
                na_dzien=miesiac.do,
                przepisy=k.przepisy,
            )
        except Odmowa as blad:
            # Odmowa limitu w którymś miesiącu kończy okno; inna odmowa albo odmowa w pierwszym miesiącu wychodzi bez zmian.
            if ostatni is None or blad.kod != _KOD_LIMITU:
                raise
            break
        ostatni = (miesiac, wynik)
    if ostatni is None:
        raise ValueError("Okres MZP nie ma miesiąca w roku to błąd programu.")
    return ostatni


def koniec_mzp(k: Kontekst, osoba_id: int, od: Okres, rok: int) -> Okres:
    return _koniec(k, _historia(k, osoba_id, od, rok), od, rok)[0]


def _rodzaj(k: Kontekst, osoba_id: int) -> RodzajTytulu:
    rola = usluga_osoby.osoba(k, osoba_id).rola
    match rola:
        case Rola.OSOBA_WSPOLPRACUJACA:
            return RodzajTytulu.OSOBA_WSPOLPRACUJACA
        case Rola.WLASCICIEL | Rola.WSPOLNIK:
            return RodzajTytulu.DZIALALNOSC
        case _:
            raise ValueError(f"Osoba z rolą {rola.value} nie ma Małego ZUS Plus to błąd programu.")


def _objecie(k: Kontekst, osoba_id: int, od: date) -> date | None:
    # Objęcie to najwcześniejszy okres z emerytalnym, który jeszcze trwa albo obejmuje `od`.
    okresy = usluga_kartoteka.okresy(k, osoba_id, Okres(date(1, 1, 1), date(9999, 12, 31)))
    return min(
        (o.od for o in okresy if Skladka.EMERYTALNE in o.zakres and (o.do is None or o.do >= od)),
        default=None,
    )


def _preferencje(k: Kontekst, p: UstalMzp, rodzaj: RodzajTytulu, od: date) -> bool:
    # Ust. 11 pkt 2 wyłącza osoby, które spełniają warunki art. 18a, czyli mają składki preferencyjne na dzień `od`.
    if baza_ulgi.ostatnia(k.conn, p.osoba_id, RodzajUlgi.PREFERENCYJNE, od) is not None:
        return usluga_ulgi.prawo_do_ulgi(k, p.osoba_id, RodzajUlgi.PREFERENCYJNE, od).ustalenie(
            "preferencja"
        ).wartosc is True
    # Bez rekordu ulgi preferencje liczy reguła z N07-1-4 z pól ustalenia. Objęcie bierze się z kartoteki.
    objecie = _objecie(k, p.osoba_id, od)
    if objecie is None:
        raise Odmowa(
            "zus.brak_objecia",
            "Brakuje okresu z ubezpieczeniem emerytalnym, od którego liczy się preferencja.",
            "Zapisz okres podlegania ubezpieczeniom.",
            pole="od",
        )
    if p.inna_dzialalnosc_w_poprzednim_roku is None:
        raise brak_odpowiedzi("inna_dzialalnosc_w_poprzednim_roku")
    dane = DanePreferencji(
        rodzaj=rodzaj,
        poczatek_dzialalnosci=objecie,
        objecie_ubezpieczeniami_od=objecie,
        pierwsza_dzialalnosc=p.pierwsza_dzialalnosc,
        koniec_poprzedniej_dzialalnosci=p.koniec_poprzedniej,
        inna_dzialalnosc_trwa=p.inna_dzialalnosc_w_poprzednim_roku,
        praca_dla_bylego_pracodawcy=p.praca_dla_bylego_pracodawcy,
    )
    obliczenie = policz(WYBOR_PREFERENCJI, dane, cechy=k.firma.na_dzien(od), na_dzien=od, przepisy=k.przepisy)
    return obliczenie.ustalenie("preferencja").wartosc is True


def _okno(k: Kontekst, osoba_id: int, od: date) -> tuple[int, int | None, date, date | None] | None:
    # Okno MZP, które obejmuje `od`, do poprawki albo przedłużenia. Zwraca (okres, wiersz, od, do).
    wiersz = baza_ulgi.ostatnia(k.conn, osoba_id, RodzajUlgi.MZP, od)
    if wiersz is None or (wiersz.do is not None and wiersz.do < od):
        return None
    return wiersz.okres_id, wiersz.id, wiersz.od, wiersz.do


def _okres_na(k: Kontekst, osoba_id: int, od: date) -> OkresOsoby:
    okresy = usluga_kartoteka.okresy(k, osoba_id, Okres(od, od))
    if not okresy:
        raise Odmowa(
            "zus.mzp_brak_okresu",
            "Na ten miesiąc nie ma okresu podlegania.",
            "Zapisz okres ubezpieczenia od tego miesiąca.",
            pole="od",
            przepisy=(SUS_18C_1,),
        )
    return okresy[0]


def _przygotuj(k: Kontekst, p: UstalMzp) -> _Przygotowane:
    od = p.od.od
    rok = od.year
    # Po rezygnacji w tym roku Mały ZUS Plus wraca dopiero od następnego roku.
    if _rezygnacja_w_roku(k, p.osoba_id, rok):
        raise Odmowa(
            "zus.mzp_po_rezygnacji",
            "Po rezygnacji Mały ZUS Plus wraca najwcześniej w następnym roku.",
            "Wybierz początek od 1 stycznia.",
            pole="od",
        )
    rodzaj = _rodzaj(k, p.osoba_id)
    if p.inna_dzialalnosc_w_poprzednim_roku is None:
        raise brak_odpowiedzi("inna_dzialalnosc_w_poprzednim_roku")
    poprzedni = Okres.rok(rok - 1)
    dane = DaneMzp(
        rodzaj=rodzaj,
        od=p.od,
        czesci=p.czesci,
        dni_dzialalnosci=_dni_dzialalnosci(usluga_tytul.podleganie(k, p.osoba_id, poprzedni), poprzedni),
        karta_ze_zwolnieniem_vat=p.karta_ze_zwolnieniem_vat,
        preferencje_przysluguja=_preferencje(k, p, rodzaj, od),
        inna_dzialalnosc_w_poprzednim_roku=p.inna_dzialalnosc_w_poprzednim_roku,
        praca_dla_bylego_pracodawcy=p.praca_dla_bylego_pracodawcy,
    )
    obliczenie = policz(WYBOR_PODSTAWA_MZP, dane, cechy=k.firma.na_dzien(od), na_dzien=od, przepisy=k.przepisy)
    historia = _historia(k, p.osoba_id, p.od, rok)
    koniec, limit = _koniec(k, historia, p.od, rok)

    rok_koniec = Okres.rok(rok).do
    koniec_okna = koniec.do if koniec.do < rok_koniec else None
    okno = _okno(k, p.osoba_id, od)
    if okno is None:
        okres = _okres_na(k, p.osoba_id, od)
        zapisz = ZapiszUlge(
            id=None, okres_id=okres.id, rodzaj=RodzajUlgi.MZP, od=od, do=koniec_okna, poczatek_dzialalnosci=od,
            pierwsza_dzialalnosc=None, koniec_poprzedniej=None, byly_pracodawca=None, rolnik_art_5a=None,
            podstawa_prawna=_PODSTAWA_PRAWNA,
        )
    else:
        okres_id, wiersz_id, od_okna, _ = okno
        zapisz = ZapiszUlge(
            id=wiersz_id, okres_id=okres_id, rodzaj=RodzajUlgi.MZP, od=od_okna, do=koniec_okna,
            poczatek_dzialalnosci=od_okna, pierwsza_dzialalnosc=None, koniec_poprzedniej=None,
            byly_pracodawca=None, rolnik_art_5a=None, podstawa_prawna=_PODSTAWA_PRAWNA,
        )
    podglad = usluga_ulgi.podglad_zapisz_ulge(k, zapisz)

    uwagi: tuple[str, ...] = (_UWAGA_LIMIT.format(miesiac=f"{koniec.od:%m.%Y}"),) if koniec_okna is not None else ()
    wynik = WynikMzp(
        podstawa=obliczenie.kwota("podstawa_mzp").wartosc,
        obliczenie=obliczenie,
        limit=limit,
        ostatni_miesiac=koniec,
        do_korekty=podglad.do_korekty,
        uwagi=(*uwagi, *podglad.uwagi),
    )
    return _Przygotowane(zapisz=zapisz, podglad=podglad, obliczenie=obliczenie, wynik=wynik)


def podglad_ustal_mzp(k: Kontekst, p: UstalMzp) -> WynikMzp:
    return _przygotuj(k, p).wynik


def ustal_mzp(k: Kontekst, p: UstalMzp) -> WynikMzp:
    przygotowane = _przygotuj(k, p)
    # Potwierdza się podgląd, który użytkownik widzi: wynik ustalenia razem z oknem.
    potwierdzenie.sprawdz(k, przygotowane.wynik)
    okres_roku = Okres.rok(p.od.od.year)
    with transakcja(k.conn):
        # Okno idzie pierwsze: jego odmowa cofa cały blok, zanim cokolwiek zmieni kwotę.
        k_okna = replace(k, potwierdzony_podglad=potwierdzenie.skrot(przygotowane.podglad))
        usluga_ulgi.zapisz_ulge(k_okna, przygotowane.zapisz)
        for stara in usluga_zapisy.kwoty_wpisane(k, _RODZAJ_KWOTY, okres_roku, p.osoba_id):
            if stara.kod == _KOD_KWOTY:
                usluga_zapisy.cofnij_kwote(k, stara.id, _POWOD_POPRAWKI)
        obliczenie_id = zapisz_obliczenie(
            k.conn, przygotowane.obliczenie, rodzaj=_RODZAJ_DANYCH, okres=okres_roku,
            teraz=k.zegar.teraz(), osoba_id=p.osoba_id,
        )
        usluga_zapisy.wpisz_kwote(
            k, _RODZAJ_KWOTY, _KOD_KWOTY, okres_roku, przygotowane.wynik.podstawa,
            f"obliczenie:{obliczenie_id}", p.osoba_id,
        )
    return przygotowane.wynik


def podstawa_mzp(k: Kontekst, osoba_id: int, rok: int) -> Decimal | None:
    return usluga_zapisy.kwota_wpisana(k, _RODZAJ_KWOTY, _KOD_KWOTY, Okres.rok(rok), osoba_id)


_RODZAJ_REZYGNACJI = "zus.rezygnacja_mzp"
_KOD_REZYGNACJI = "rezygnacja"
_PREFIKS_OBLICZENIA = "obliczenie:"
_KLUCZ_TERMINU_INFORMACJI = "zus.termin_informacji_mzp"
_KLUCZ_ZOBOWIAZANIA = "zus.informacja_mzp"
# Osoby, którym Mały ZUS Plus przysługuje: właściciel JDG, wspólnik spółki cywilnej i osoba współpracująca.
_ROLE_MZP = (Rola.WLASCICIEL, Rola.WSPOLNIK, Rola.OSOBA_WSPOLPRACUJACA)


def _rezygnacja_w_roku(k: Kontekst, osoba_id: int, rok: int) -> bool:
    return any(wpis.osoba_id == osoba_id for wpis in usluga_zapisy.oswiadczenia(k, _RODZAJ_REZYGNACJI, Okres.rok(rok)))


def miesiac_informacji(k: Kontekst, osoba_id: int, rok: int) -> Okres | None:
    # Za styczeń, a gdy Mały ZUS Plus zaczyna się później w roku, za pierwszy jego miesiąc. Bez okna nie ma informacji.
    rok_okres = Okres.rok(rok)
    poczatki = [
        okno.od
        for okno in usluga_ulgi.ulgi_osoby(k, osoba_id)
        if okno.rodzaj is RodzajUlgi.MZP and okno.od <= rok_okres.do and (okno.do is None or okno.do >= rok_okres.od)
    ]
    if not poczatki:
        return None
    start = min(poczatki)
    if start.year < rok:
        return Okres.miesiac(rok, 1)
    return Okres.miesiac(start.year, start.month)


def _czesc(obliczenie: Obliczenie, i: int, dochod: Decimal) -> CzescRoku:
    forma = obliczenie.ustalenie(f"forma_czesci.{i}").wartosc
    if not isinstance(forma, str):
        raise ValueError("Forma części w śladzie nie jest tekstem, to błąd programu.")
    klucz_skladek = f"skladki_czesci.{i}"
    # Składki w kosztach są tylko przy skali i podatku liniowym, przy ryczałcie i karcie ich w śladzie nie ma.
    skladki = obliczenie.kwota(klucz_skladek).wartosc if any(k.klucz == klucz_skladek for k in obliczenie.kwoty) else None
    return CzescRoku(
        forma=FormaPoprzedniegoRoku(forma),
        przychod=obliczenie.kwota(f"przychod_czesci.{i}").wartosc,
        dochod=dochod,
        skladki_w_kosztach=skladki,
    )


def informacja_roczna(k: Kontekst, osoba_id: int, rok: int) -> InformacjaMzp | None:
    wpis = next(
        (w for w in usluga_zapisy.kwoty_wpisane(k, _RODZAJ_KWOTY, Okres.rok(rok), osoba_id) if w.kod == _KOD_KWOTY),
        None,
    )
    # Podstawa przeniesiona ze starego programu nie ma śladu, więc informacja jej nie oddaje.
    if wpis is None or wpis.zrodlo is None or not wpis.zrodlo.startswith(_PREFIKS_OBLICZENIA):
        return None
    obliczenie = wczytaj_obliczenie(k.conn, int(wpis.zrodlo.removeprefix(_PREFIKS_OBLICZENIA)))
    if obliczenie is None:
        return None
    liczba = sum(1 for ustalenie in obliczenie.ustalenia if ustalenie.klucz.startswith("forma_czesci."))
    dochody = tuple(obliczenie.kwota(f"dochod_czesci.{i}").wartosc for i in range(liczba))
    return InformacjaMzp(
        rok=rok,
        czesci=tuple(_czesc(obliczenie, i, dochody[i]) for i in range(liczba)),
        przychod=obliczenie.kwota("przychod").wartosc,
        dochod=sum(dochody, Decimal(0)),
        dni_dzialalnosci=int(obliczenie.kwota("dni_dzialalnosci").wartosc),
        podstawa=obliczenie.kwota("podstawa_mzp").wartosc,
    )


def _zalatwiono_informacji(k: Kontekst, miesiac: Okres) -> date | None:
    # Informację załatwia najwcześniejsze nieodrzucone złożenie DRA za ten miesiąc.
    zlozone = [
        z.zlozono.date()
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.ZUS, "DRA", f"{miesiac.od:%Y-%m}")
        if z.status is not StatusZlozenia.ODRZUCONE
    ]
    return min(zlozone, default=None)


def zobowiazania_mzp(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wynik: list[Zobowiazanie] = []
    for osoba in usluga_osoby.osoby(k, None):
        if osoba.rola not in _ROLE_MZP:
            continue
        for rok in range(okres.od.year, okres.do.year + 1):
            miesiac = miesiac_informacji(k, osoba.id, rok)
            if miesiac is None or not okres.od <= miesiac.do <= okres.do:
                continue
            wynik.append(
                Zobowiazanie(
                    klucz=f"{_KLUCZ_ZOBOWIAZANIA}:{osoba.id}:{rok}",
                    nazwa=f"Informacja o Małym ZUS Plus za {rok}",
                    kwota=None,
                    termin=k.przepisy.termin(_KLUCZ_TERMINU_INFORMACJI, miesiac.do),
                    encja="ulga_skladkowa",
                    encja_id=f"{osoba.id}:{rok}",
                    zalatwiono=_zalatwiono_informacji(k, miesiac),
                )
            )
    return tuple(wynik)


def _okno_przy_rezygnacji(k: Kontekst, osoba_id: int, miesiac: Okres) -> WierszUlgi | None:
    # Okno, które jeszcze trwa w tym miesiącu albo zaczyna się w nim, zanim się skończy.
    wiersz = baza_ulgi.ostatnia(k.conn, osoba_id, RodzajUlgi.MZP, miesiac.do)
    if wiersz is None or (wiersz.do is not None and wiersz.do < miesiac.od):
        return None
    return wiersz


def _opis_okna(wiersz: WierszUlgi) -> str:
    koniec = "bez końca" if wiersz.do is None else f"do {wiersz.do:%d.%m.%Y}"
    return f"od {wiersz.od:%d.%m.%Y}, {koniec}"


def podglad_zrezygnuj_z_mzp(k: Kontekst, p: ZrezygnujZMzp) -> SkutekZapisu:
    okno = _okno_przy_rezygnacji(k, p.osoba_id, p.miesiac)
    skutek = usluga_zaplata.skutek_zmiany(k, p.osoba_id, p.miesiac)
    return SkutekZapisu(
        id=None if okno is None else okno.id,
        przed="brak okna Małego ZUS Plus" if okno is None else _opis_okna(okno),
        po=f"rezygnacja od {p.miesiac.od:%m.%Y}",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def zrezygnuj_z_mzp(k: Kontekst, p: ZrezygnujZMzp) -> WynikZapisu:
    podglad = podglad_zrezygnuj_z_mzp(k, p)
    potwierdzenie.sprawdz(k, podglad)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        okno = _okno_przy_rezygnacji(k, p.osoba_id, p.miesiac)
        if okno is not None and okno.od >= p.miesiac.od:
            # Okno zaczyna się w tym miesiącu, więc nie ma czego zamykać: wycofuje się je.
            baza_ulgi.wycofaj(k.conn, okno.id, teraz)
        elif okno is not None:
            usluga_ulgi.zapisz_ulge(
                k,
                ZapiszUlge(
                    id=okno.id,
                    okres_id=okno.okres_id,
                    rodzaj=RodzajUlgi.MZP,
                    od=okno.od,
                    do=dzien_przed(p.miesiac.od),
                    poczatek_dzialalnosci=okno.liczona_od or okno.od,
                    pierwsza_dzialalnosc=okno.pierwsza_dzialalnosc,
                    koniec_poprzedniej=okno.koniec_poprzedniej,
                    byly_pracodawca=okno.byly_pracodawca,
                    rolnik_art_5a=okno.rolnik_art_5a,
                    podstawa_prawna=_PODSTAWA_PRAWNA,
                ),
            )
        oswiadczenie_id = usluga_zapisy.zapisz_oswiadczenie(
            k,
            _RODZAJ_REZYGNACJI,
            _KOD_REZYGNACJI,
            Okres(p.miesiac.od, date(p.miesiac.od.year, 12, 31)),
            "tak",
            k.zegar.dzis(),
            p.osoba_id,
        )
    return WynikZapisu(oswiadczenie_id, podglad.do_korekty, podglad.uwagi)
