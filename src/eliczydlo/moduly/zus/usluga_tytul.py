"""Usługa tytułu podlegania: okna podlegania osoby z kartoteki i zapis rodzaju renty, od którego zależy zbieg."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place import usluga_osoba
from eliczydlo.moduly.place.dane_osoba import RodzajStatusu
from eliczydlo.moduly.rdzen import usluga_dzialalnosc, usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_kartoteka, usluga_zaplata, usluga_zasilek
from eliczydlo.moduly.zus.dane_kartoteka import (
    OkresWspolnika,
    RodzajUlgi,
    RodzajWspolnika,
    SkutekZapisu,
    Skladka,
    TytulSkladek,
    WynikZapisu,
)
from eliczydlo.moduly.zus.dane_tytul import (
    DaneOkresuTytulu,
    DaneZbiegu,
    OknoPodlegania,
    RodzajRenty,
    RodzajTytulu,
    Swiadczenie,
    ZapiszRodzajRenty,
)
from eliczydlo.moduly.zus.reguly_tytul import (
    WYBOR_OKRESU_TYTULU,
    WYBOR_ZBIEGU,
    brak_odpowiedzi,
    brak_prawa_do_swiadczenia,
    brak_rodzaju_renty,
    brak_wyboru_tytulu,
    kod_dla,
)
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okno, Okres, dzien_po, dzien_przed
from eliczydlo.silnik.slad import Obliczenie, Ustalenie
from eliczydlo.silnik.wybor import Wybor

RODZAJ_RENTY_OSWIADCZENIE = "zus.rodzaj_renty"
_KOD_RENTY = "rodzaj"


@dataclass(frozen=True, slots=True)
class _Wiersz:
    # Wiersz kartoteki w jednym kształcie: okres ubezpieczenia albo okres wspólnika.
    rodzaj: RodzajTytulu
    okres_ubezpieczenia_id: int | None
    okres_wspolnika_id: int | None
    kod: str | None
    od: date
    do: date | None
    zgloszono: date | None
    zakres: tuple[Skladka, ...]
    wspolnik: OkresWspolnika | None
    ulgi: tuple[tuple[RodzajUlgi, date, date | None], ...]


def _koniec(do: date | None, zaprzestanie: date | None) -> date | None:
    # Działalność kończy się najpóźniej dniem zaprzestania firmy, a wspólnik spółki osobowej to inna firma.
    if zaprzestanie is None:
        return do
    return zaprzestanie if do is None else min(do, zaprzestanie)


def _rodzaj_osoby(rola: Rola) -> RodzajTytulu:
    match rola:
        case Rola.OSOBA_WSPOLPRACUJACA:
            return RodzajTytulu.OSOBA_WSPOLPRACUJACA
        case Rola.WLASCICIEL | Rola.WSPOLNIK:
            return RodzajTytulu.DZIALALNOSC
        case _:
            raise ValueError(f"Okres ubezpieczenia osoby z rolą {rola.value} to błąd programu.")


def _ulgi(k: Kontekst, okres_ubezpieczenia_id: int) -> tuple[tuple[RodzajUlgi, date, date | None], ...]:
    # Ulgi czyta ten plik wprost z `ulga_skladkowa`: `usluga_ulgi` powstaje w N07-1-4, a ten krok go nie może wołać.
    wiersze: list[tuple[str, str, str | None]] = k.conn.execute(
        'SELECT rodzaj, od, "do" FROM ulga_skladkowa WHERE okres_ubezpieczenia_id = ? AND wycofano IS NULL ORDER BY od, id',
        (okres_ubezpieczenia_id,),
    ).fetchall()
    return tuple(
        (RodzajUlgi(rodzaj), date.fromisoformat(od), None if do is None else date.fromisoformat(do))
        for rodzaj, od, do in wiersze
    )


def _wiersze(k: Kontekst, osoba_id: int, okres: Okres, zaprzestanie: date | None) -> tuple[_Wiersz, ...]:
    rola = usluga_osoby.osoba(k, osoba_id).rola
    wiersze: list[_Wiersz] = []
    for okres_osoby in usluga_kartoteka.okresy(k, osoba_id, okres):
        rodzaj = _rodzaj_osoby(rola)
        ulgi = _ulgi(k, okres_osoby.id) if rodzaj is RodzajTytulu.DZIALALNOSC else ()
        wiersze.append(
            _Wiersz(
                rodzaj=rodzaj,
                okres_ubezpieczenia_id=okres_osoby.id,
                okres_wspolnika_id=None,
                kod=okres_osoby.kod_tytulu,
                od=okres_osoby.od,
                do=_koniec(okres_osoby.do, zaprzestanie),
                zgloszono=okres_osoby.zgloszono,
                zakres=okres_osoby.zakres,
                wspolnik=None,
                ulgi=ulgi,
            )
        )
    for wspolnik in usluga_kartoteka.okresy_wspolnika(k, osoba_id, okres):
        rodzaj = (
            RodzajTytulu.WSPOLNIK_JEDNOOSOBOWEJ_ZOO
            if wspolnik.rodzaj is RodzajWspolnika.JEDNOOSOBOWA_ZOO
            else RodzajTytulu.WSPOLNIK_SPOLKI_OSOBOWEJ
        )
        # Dla spółki osobowej dzień zaprzestania firmy nie obowiązuje, bo to inna firma.
        do = wspolnik.do if rodzaj is RodzajTytulu.WSPOLNIK_SPOLKI_OSOBOWEJ else _koniec(wspolnik.do, zaprzestanie)
        wiersze.append(
            _Wiersz(
                rodzaj=rodzaj,
                okres_ubezpieczenia_id=None,
                okres_wspolnika_id=wspolnik.id,
                kod=wspolnik.kod_tytulu,
                od=wspolnik.od,
                do=do,
                zgloszono=wspolnik.zgloszono,
                zakres=(),
                wspolnik=wspolnik,
                ulgi=(),
            )
        )
    return tuple(wiersze)


def _zawieszenia_wiersza(w: _Wiersz, zawieszenia: tuple[Okno, ...]) -> tuple[Okno, ...]:
    # Zawieszenie firmy dotyczy działalności i wspólnika jednoosobowej spółki, nie osoby współpracującej ani spółki osobowej.
    if w.rodzaj in (RodzajTytulu.OSOBA_WSPOLPRACUJACA, RodzajTytulu.WSPOLNIK_SPOLKI_OSOBOWEJ):
        return ()
    return zawieszenia


def _prog_zgloszenia(w: _Wiersz) -> date:
    # Brak dnia zgłoszenia w przeniesionym wierszu znaczy początek okresu, bo wniosek nie jest znany.
    return w.zgloszono if w.zgloszono is not None else w.od


def _ciecia(okres: Okres, wiersze: tuple[_Wiersz, ...], zawieszenia: tuple[Okno, ...]) -> tuple[date, ...]:
    # Wszystkie granice, także innych wierszy, dzielą okres tak, że każdy kawałek jest w całości w jednym stanie.
    koniec = dzien_po(okres.do)
    ciecia = {okres.od, koniec}
    ciecia.update(miesiac.od for miesiac in okres.miesiace())
    for w in wiersze:
        ciecia.add(w.od)
        ciecia.add(_prog_zgloszenia(w))
        if w.do is not None:
            ciecia.add(dzien_po(w.do))
        for _, uod, udo in w.ulgi:
            ciecia.add(uod)
            if udo is not None:
                ciecia.add(dzien_po(udo))
    for z in zawieszenia:
        ciecia.add(z.od)
        if z.do is not None:
            ciecia.add(dzien_po(z.do))
    return tuple(sorted(c for c in ciecia if okres.od <= c <= koniec))


def _czesci(w: _Wiersz, okres: Okres, ciecia: tuple[date, ...]) -> list[Okres]:
    start = max(w.od, okres.od)
    koniec = okres.do if w.do is None else min(w.do, okres.do)
    if start > koniec:
        return []
    granice = [c for c in ciecia if start <= c <= koniec]
    granice.append(dzien_po(koniec))
    return [Okres(granice[i], dzien_przed(granice[i + 1])) for i in range(len(granice) - 1)]


def _zachodzi(w: _Wiersz, dzien: date) -> bool:
    return w.od <= dzien and (w.do is None or dzien <= w.do)


def _ulga_na(ulgi: tuple[tuple[RodzajUlgi, date, date | None], ...], dzien: date) -> RodzajUlgi | None:
    for rodzaj, od, do in ulgi:
        if od <= dzien and (do is None or dzien <= do):
            return rodzaj
    return None


def _bool(ustalenie: Ustalenie) -> bool:
    if not isinstance(ustalenie.wartosc, bool):
        raise ValueError(f"Ustalenie {ustalenie.klucz} nie jest prawdą ani fałszem.")
    return ustalenie.wartosc


def _licz[D](k: Kontekst, wybor: Wybor[D], dane: D, dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _wspolnik_id(w: _Wiersz) -> int:
    if w.okres_wspolnika_id is None:
        raise ValueError("Wiersz bez okresu wspólnika nie ma tytułu wspólnika to błąd programu.")
    return w.okres_wspolnika_id


def _tytul(k: Kontekst, w: _Wiersz, dzien: date) -> TytulSkladek:
    tytul = usluga_kartoteka.tytul_wspolnika(k, _wspolnik_id(w), dzien)
    if tytul is None:
        raise brak_wyboru_tytulu()
    return tytul


def _wybrany(k: Kontekst, w: _Wiersz, wiersze: tuple[_Wiersz, ...], dzien: date) -> bool:
    # Dwie działalności naraz: wybór tytułu siedzi w okresie wspólnika, więc każdy wiersz pyta o jego tytuł.
    if w.rodzaj is RodzajTytulu.OSOBA_WSPOLPRACUJACA:
        return True
    if w.rodzaj is RodzajTytulu.DZIALALNOSC:
        wspolnicy = [x for x in wiersze if x.okres_wspolnika_id is not None and _zachodzi(x, dzien)]
        if not wspolnicy:
            return True
        return _tytul(k, wspolnicy[0], dzien) is TytulSkladek.JDG
    dzialalnosci = [x for x in wiersze if x.rodzaj is RodzajTytulu.DZIALALNOSC and _zachodzi(x, dzien)]
    if not dzialalnosci:
        return True
    return _tytul(k, w, dzien) is TytulSkladek.WSPOLNIK


def _wniosek_er(k: Kontekst, w: _Wiersz) -> bool:
    if w.wspolnik is not None:
        if w.wspolnik.wniosek_er is None:
            raise brak_odpowiedzi("wniosek_er")
        return w.wspolnik.wniosek_er
    # Dobrowolne emerytalne i rentowe idą razem, więc wniosek to oba składniki w zakresie.
    return Skladka.EMERYTALNE in w.zakres and Skladka.RENTOWE in w.zakres


def _wniosek_chorobowe(k: Kontekst, w: _Wiersz, dzien: date) -> bool:
    if w.wspolnik is not None:
        chorobowa = usluga_kartoteka.chorobowa_wspolnika(k, _wspolnik_id(w), dzien)
        if chorobowa is None:
            raise brak_odpowiedzi("chorobowa")
        return chorobowa
    return Skladka.CHOROBOWE in w.zakres


def _swiadczenie(k: Kontekst, osoba_id: int, dzien: date) -> Swiadczenie:
    statusy = [
        status
        for status in usluga_osoba.statusy_osoby(k, osoba_id, Okres(dzien, dzien))
        if status.rodzaj is RodzajStatusu.EMERYTURA_RENTA
    ]
    if not statusy:
        raise brak_prawa_do_swiadczenia()
    wartosc = statusy[0].wartosc
    match wartosc:
        case "0":
            return Swiadczenie.BRAK
        case "1":
            return Swiadczenie.EMERYTURA
        case "2":
            rodzaj = usluga_zapisy.oswiadczenie_na_dzien(k, RODZAJ_RENTY_OSWIADCZENIE, osoba_id, dzien)
            match rodzaj:
                case None:
                    raise brak_rodzaju_renty()
                case "niezdolnosc":
                    return Swiadczenie.RENTA_NIEZDOLNOSC
                case "inna":
                    return Swiadczenie.INNA_RENTA
                case _:
                    raise ValueError(f"Rodzaj renty {rodzaj} nie jest w wykazie to błąd programu.")
        case _:
            raise ValueError(f"Status emerytury albo renty ma wartość {wartosc}, której program nie zna.")


def _macierzynski(k: Kontekst, osoba_id: int, czesc: Okres) -> bool:
    return any(
        zasilek.od <= czesc.do and zasilek.do >= czesc.od
        for zasilek in usluga_zasilek.zasilek_macierzynski(k, osoba_id, czesc)
    )


def _okno(
    k: Kontekst,
    osoba_id: int,
    w: _Wiersz,
    wiersze: tuple[_Wiersz, ...],
    zawieszenia: tuple[Okno, ...],
    czesc: Okres,
) -> OknoPodlegania:
    # Część mieści się w jednym miesiącu i w jednym stanie, więc wynik bierze się z końca tego miesiąca.
    miesiac = Okres.miesiac(czesc.od.year, czesc.od.month)
    dzien = miesiac.do
    zawieszenia_wiersza = _zawieszenia_wiersza(w, zawieszenia)
    zawieszone = any(z.od <= czesc.od and (z.do is None or czesc.od <= z.do) for z in zawieszenia_wiersza)
    ulga = _ulga_na(w.ulgi, czesc.od)
    tytul_miesiaca = DaneOkresuTytulu(
        rodzaj=w.rodzaj, miesiac=miesiac, poczatek=w.od, koniec=w.do, zawieszenia=zawieszenia_wiersza,
    )
    # Zawieszona część miesiąca nie rodzi składek, nawet gdy reszta miesiąca podlega.
    podlega = not zawieszone and _bool(_licz(k, WYBOR_OKRESU_TYTULU, tytul_miesiaca, dzien).ustalenie("podlega"))
    er_obowiazkowe = er_dobrowolne = chorobowe = wypadkowe = False
    kod: str | None = None
    if podlega:
        swiadczenie = _swiadczenie(k, osoba_id, dzien)
        zlecenia = usluga_kartoteka.zlecenia_obce(k, osoba_id, miesiac)
        zbieg = DaneZbiegu(
            rodzaj=w.rodzaj,
            tytul_od=w.od,
            wybrany_tytul=_wybrany(k, w, wiersze, czesc.od),
            swiadczenie=swiadczenie,
            macierzynski=_macierzynski(k, osoba_id, czesc),
            podstawa_etatu=usluga_kartoteka.podstawa_etatu(k, osoba_id, miesiac),
            podstawa_zlecenia=sum((z.podstawa for z in zlecenia), Decimal(0)) if zlecenia else None,
            zlecenie_od=min((z.od for z in zlecenia), default=None),
            wybor_zlecenia=any(z.wybrany_tytul for z in zlecenia),
            podstawa_ulgowa=ulga in (RodzajUlgi.PREFERENCYJNE, RodzajUlgi.MZP),
            wniosek_er=_wniosek_er(k, w),
            wniosek_chorobowe=_wniosek_chorobowe(k, w, dzien),
        )
        wynik = _licz(k, WYBOR_ZBIEGU, zbieg, dzien)
        er_obowiazkowe = _bool(wynik.ustalenie("er_obowiazkowe"))
        er_dobrowolne = _bool(wynik.ustalenie("er_dobrowolne"))
        chorobowe = _bool(wynik.ustalenie("chorobowe"))
        wypadkowe = _bool(wynik.ustalenie("wypadkowe"))
        # Dobrowolne emerytalne i rentowe nie zaczynają się przed zgłoszeniem, więc wcześniejsza część ich nie ma.
        if er_dobrowolne and czesc.od < _prog_zgloszenia(w):
            er_dobrowolne = False
            wypadkowe = er_obowiazkowe
        # Ulga na start zwalnia z ubezpieczeń społecznych, więc w jej oknie nie ma żadnego z nich (art. 8 ust. 6a).
        if ulga is RodzajUlgi.ULGA_NA_START:
            er_obowiazkowe = er_dobrowolne = chorobowe = wypadkowe = False
        # Kod zapisany w kartotece idzie do dokumentu tylko wtedy, gdy pasuje do etapu w tym oknie.
        kod_etapu = kod_dla(w.rodzaj, ulga, swiadczenie)
        kod = w.kod if w.kod == kod_etapu else None
    return OknoPodlegania(
        okres=czesc,
        okres_ubezpieczenia_id=w.okres_ubezpieczenia_id,
        okres_wspolnika_id=w.okres_wspolnika_id,
        kod_tytulu=kod,
        rodzaj=w.rodzaj,
        er_obowiazkowe=er_obowiazkowe,
        er_dobrowolne=er_dobrowolne,
        chorobowe=chorobowe,
        wypadkowe=wypadkowe,
        ulga=ulga,
        zawieszone=zawieszone,
    )


def _scal(okna: list[OknoPodlegania]) -> list[OknoPodlegania]:
    # Podział w dniu zgłoszenia nie może dawać dwóch takich samych okien w jednym miesiącu, więc sąsiednie tej samej treści się łączą.
    # Początek miesiąca zostaje granicą, bo wynik liczy się na koniec każdego miesiąca.
    scalone: list[OknoPodlegania] = []
    for okno in okna:
        if scalone and okno.okres.od.day != 1 and dzien_przed(okno.okres.od) == scalone[-1].okres.do:
            poprzednie = scalone[-1]
            if replace(poprzednie, okres=okno.okres) == okno:
                scalone[-1] = replace(poprzednie, okres=Okres(poprzednie.okres.od, okno.okres.do))
                continue
        scalone.append(okno)
    return scalone


def podleganie(k: Kontekst, osoba_id: int, okres: Okres) -> tuple[OknoPodlegania, ...]:
    """Okna podlegania osoby w okresie: tytuł, ulga, zawieszenie i zbieg liczone na koniec każdego miesiąca.

    Niczego nie zapisuje. Brak odpowiedzi i brak wyboru tytułu to odmowa, a nie zero.
    """
    zaprzestanie = usluga_dzialalnosc.dzien_zaprzestania(k)
    wiersze = _wiersze(k, osoba_id, okres, zaprzestanie)
    zawieszenia = usluga_dzialalnosc.zawieszenia(k, okres)
    ciecia = _ciecia(okres, wiersze, zawieszenia)
    okna: list[OknoPodlegania] = []
    for w in wiersze:
        for czesc in _czesci(w, okres, ciecia):
            okna.append(_okno(k, osoba_id, w, wiersze, zawieszenia, czesc))
    return tuple(sorted(_scal(okna), key=lambda okno: okno.okres.od))


def podglad_zapisz_rodzaj_renty(k: Kontekst, p: ZapiszRodzajRenty) -> SkutekZapisu:
    okres = Okres(p.od, p.do)
    skutek = usluga_zaplata.skutek_zmiany(k, p.osoba_id, okres)
    przed = usluga_zapisy.oswiadczenie_na_dzien(k, RODZAJ_RENTY_OSWIADCZENIE, p.osoba_id, p.od)
    return SkutekZapisu(
        id=None,
        przed=_opis_renty(przed),
        po=f"{_nazwa_renty(p.rodzaj)} od {p.od:%d.%m.%Y} do {p.do:%d.%m.%Y}.",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def zapisz_rodzaj_renty(k: Kontekst, p: ZapiszRodzajRenty) -> WynikZapisu:
    podglad = podglad_zapisz_rodzaj_renty(k, p)
    potwierdzenie.sprawdz(k, podglad)
    wpis = usluga_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_RENTY_OSWIADCZENIE, _KOD_RENTY, Okres(p.od, p.do), p.rodzaj.value, k.zegar.dzis(), p.osoba_id,
    )
    return WynikZapisu(id=wpis, do_korekty=podglad.do_korekty, uwagi=podglad.uwagi)


def _nazwa_renty(rodzaj: RodzajRenty) -> str:
    return "Renta z tytułu niezdolności do pracy" if rodzaj is RodzajRenty.NIEZDOLNOSC else "Inna renta"


def _opis_renty(wartosc: str | None) -> str:
    match wartosc:
        case None:
            return "Nie wpisano rodzaju renty."
        case "niezdolnosc":
            return "Renta z tytułu niezdolności do pracy."
        case "inna":
            return "Inna renta."
        case _:
            raise ValueError(f"Rodzaj renty {wartosc} nie jest w wykazie to błąd programu.")
