"""Przychody podatnika ryczałtu: wpisy od 1 stycznia do końca okresu po zmniejszeniach, udziale i stawce.

Wpis liczy się najpierw po udziale wspólnika, potem stawką. Punkt 4 idzie w kolejności dni razem z kwotami spoza firmy,
bo limit jest jeden dla wszystkich firm podatnika. Stawki i udziały liczy `silnik.licz.policz`. Dane biorą usługi
zmniejszeń, ustaleń i rdzenia, a tutaj jest tylko składanie tych danych.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit import usluga as pit_usluga
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_osoby
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen.dane_osoby import WierszWspolnika
from eliczydlo.moduly.rdzen.dane_zapisy import KwotaWpisana, Oswiadczenie
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu
from eliczydlo.moduly.ryczalt.dane_podatnik import CzescPrzychodu, CzescWpisu, PrzychodyPodatnika, PytaniePrzychodu
from eliczydlo.moduly.ryczalt.dane_przychod import DaneUdzialu
from eliczydlo.moduly.ryczalt.dane_stawki import DaneStawki
from eliczydlo.moduly.ryczalt.dane_ustalenia import KolejnoscDnia, RozliczenieNajmu
from eliczydlo.moduly.ryczalt.dane_zmniejszenia import ResztaZmniejszenia, WpisCzynny, WpisPoZmniejszeniach
from eliczydlo.moduly.ryczalt.podstawy import SPOLKA_ZOO, U_WSPOLNIKA
from eliczydlo.moduly.ryczalt.reguly_przychod_wpisu import PRZYCHOD_UDZIALU
from eliczydlo.moduly.ryczalt.reguly_stawki import STAWKA_PRZYCHODU
from eliczydlo.moduly.ryczalt.usluga_ustalenia import RODZAJ_KWOT_POZA_FIRMA, RODZAJ_POTWIERDZENIA, rozliczenie_najmu
from eliczydlo.moduly.ryczalt.usluga_zmniejszenia import POCZATEK, wpisy_po_zmniejszeniach
from eliczydlo.silnik.firma import Cechy, Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie

# Kody odmów tej usługi. Kody z reguł i z wierszy `Brak` spis dokłada sam.
KODY_ODMOW_PODATNIKA: tuple[str, ...] = (
    "ryczalt.zly_okres",
    "ryczalt.wspolnik_w_jdg",
    "ryczalt.brak_rozliczenia_najmu",
    "ryczalt.najem_zmiana_w_roku",
    "ryczalt.brak_odpowiedzi_punkt4",
)

# Kolejność w tym samym dniu: wpis firmy jest między kwotami spoza firmy przed nim i po nim.
_RANGA_WPISU = 1
_RANGA_KOLEJNOSCI: dict[KolejnoscDnia, int] = {KolejnoscDnia.PRZED: 0, KolejnoscDnia.PO: 2}


@dataclass(frozen=True, slots=True)
class _Przyjety:
    # Wpis po udziale, z cechami dnia, których używa stawka. Wpisy pominięte do tego nie trafiają.
    wpis: WpisCzynny
    przychod: Decimal
    cechy: Cechy
    limit_malzonkow: bool


@dataclass(frozen=True, slots=True)
class _Wynik:
    czesci: tuple[CzescWpisu, ...]
    reszty: tuple[ResztaZmniejszenia, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Zawieszenie:
    # Okna zawieszenia zachodzące na okres, od najwcześniejszego. Okna nie są przycięte do okresu.
    okna: tuple[Okno, ...]
    # Brak odpowiedzi o metodzie kasowej nie jest „nie”, więc go nie wyklucza.
    kasowa_nie_wykluczona: bool


def przychody_podatnika(k: Kontekst, p: PytaniePrzychodu) -> PrzychodyPodatnika:
    wynik = _przychody(k, p)
    zawieszenie = _zawieszenie(k, p.okres)
    return PrzychodyPodatnika(
        czesci=_zlicz(wynik.czesci, zawieszenie),
        do_przeniesienia=sum((reszta.kwota for reszta in wynik.reszty), Decimal(0)),
        reszty=wynik.reszty,
        uwagi=wynik.uwagi,
    )


def czesci_wpisow(k: Kontekst, p: PytaniePrzychodu) -> tuple[CzescWpisu, ...]:
    return _przychody(k, p).czesci


def _przychody(k: Kontekst, p: PytaniePrzychodu) -> _Wynik:
    okres = p.okres
    _sprawdz_okres(okres)
    _sprawdz_forme(k, okres, p.wspolnik_id)
    osoba_id = rdzen_osoby.osoba_wspolnika(k, p.wspolnik_id)
    okna: tuple[WierszWspolnika, ...] = (
        () if osoba_id is None else rdzen_osoby.okna_osoby(k, osoba_id, okres.od.year)
    )
    _sprawdz_sposob_najmu(k, okres.od.year, p.wspolnik_id)
    po = wpisy_po_zmniejszeniach(k, okres, p.wspolnik_id)
    przyjete = [
        przyjety
        for przyjety in (_przyjmij(k, wpis, osoba_id, okna) for wpis in po.wpisy)
        if przyjety is not None
    ]
    uwagi = list(po.uwagi)
    czesci: list[CzescWpisu] = []
    for zrodlo in ZrodloPrzychodu:
        firmowe = [przyjety for przyjety in przyjete if przyjety.wpis.zrodlo is zrodlo]
        if any(przyjety.wpis.punkt is Punkt.P4 for przyjety in firmowe):
            _sprawdz_potwierdzenie(k, zrodlo, osoba_id, okres)
        czesci.extend(_czesci_zrodla(k, okres, firmowe, _kwoty_poza(k, zrodlo, osoba_id, okres), uwagi))
    czesci.sort(key=lambda czesc: (czesc.data_uzyskania, czesc.wpis_id))
    return _Wynik(tuple(czesci), po.reszty, tuple(dict.fromkeys(uwagi)))


def _sprawdz_okres(okres: Okres) -> None:
    koniec_miesiaca = calendar.monthrange(okres.do.year, okres.do.month)[1]
    pelne_miesiace = (
        okres.od.day == 1
        and okres.do.day == koniec_miesiaca
        and okres.od.year == okres.do.year
        and okres.od >= POCZATEK
    )
    if not pelne_miesiace:
        raise Odmowa(
            "ryczalt.zly_okres",
            "Okres musi obejmować pełne miesiące jednego roku, od stycznia 2025.",
            "Zmień okres.",
            pole="okres",
        )


def _sprawdz_forme(k: Kontekst, okres: Okres, wspolnik_id: str | None) -> None:
    for okres_cech in k.firma.podziel(okres):
        forma = okres_cech.cechy.forma
        if forma is Forma.SPOLKA_CYWILNA and wspolnik_id is None:
            raise Odmowa(U_WSPOLNIKA.kod, U_WSPOLNIKA.komunikat, U_WSPOLNIKA.co_dalej, pole="wspolnik_id")
        if forma is Forma.SPOLKA_ZOO:
            raise Odmowa(SPOLKA_ZOO.kod, SPOLKA_ZOO.komunikat, SPOLKA_ZOO.co_dalej)
        if forma is Forma.JDG and wspolnik_id is not None:
            raise Odmowa(
                "ryczalt.wspolnik_w_jdg",
                "Jednoosobowa działalność nie ma wspólników.",
                "Usuń wspólnika z pytania.",
                pole="wspolnik_id",
            )


def _sprawdz_sposob_najmu(k: Kontekst, rok: int, wspolnik_id: str | None) -> None:
    # Limit małżonków działa przez cały rok, więc sposób liczy się z dni wpisów całego roku, nie tylko okresu.
    sposoby: set[RozliczenieNajmu] = set()
    for wpis in wpisy_po_zmniejszeniach(k, Okres.rok(rok), wspolnik_id).wpisy:
        if wpis.wpis.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY:
            rozliczenie = rozliczenie_najmu(k, wpis.wpis.data_uzyskania)
            if rozliczenie is not None:
                sposoby.add(rozliczenie.sposob)
    if RozliczenieNajmu.CALOSC_PODATNIK in sposoby and len(sposoby) > 1:
        raise Odmowa(
            "ryczalt.najem_zmiana_w_roku",
            "W jednym roku są dwa sposoby rozliczenia najmu z różnymi limitami.",
            "Zapytaj doradcę podatkowego o limit za ten rok.",
            pole="okres",
        )


def _przyjmij(
    k: Kontekst, w: WpisPoZmniejszeniach, osoba_id: int | None, okna: tuple[WierszWspolnika, ...]
) -> _Przyjety | None:
    wpis = w.wpis
    dzien = wpis.data_uzyskania
    okno: WierszWspolnika | None = None
    if osoba_id is None:
        cechy = k.firma.na_dzien(dzien)
    else:
        # Wpis spoza wszystkich okien osoby nie jest jej przychodem.
        okno = _okno_na_dzien(okna, dzien)
        if okno is None:
            return None
        cechy = k.firma.cechy_wspolnika(okno.id, dzien)
    przychod = w.przychod
    limit_malzonkow = False
    if wpis.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY:
        rozliczenie = rozliczenie_najmu(k, dzien)
        if rozliczenie is None:
            raise Odmowa(
                "ryczalt.brak_rozliczenia_najmu",
                "Nie wiadomo, kto rozlicza najem prywatny.",
                "Zapisz w ustaleniach, czy rozliczasz go sam, czy z małżonkiem.",
                pole="wspolnik_id",
            )
        # Małżonek rozlicza całość najmu sam, więc ten wpis nie jest przychodem podatnika.
        if rozliczenie.sposob is RozliczenieNajmu.CALOSC_MALZONEK:
            return None
        limit_malzonkow = rozliczenie.sposob is RozliczenieNajmu.CALOSC_PODATNIK
        if rozliczenie.sposob is RozliczenieNajmu.WEDLUG_UDZIALU:
            licznik, mianownik = rozliczenie.udzial_licznik, rozliczenie.udzial_mianownik
            if licznik is None or mianownik is None:
                raise ValueError("Najem według udziału bez udziału to błąd programu.")
            przychod = _udzial(k, przychod, cechy, dzien, licznik, mianownik)
    elif okno is not None:
        przychod = _udzial(k, przychod, cechy, dzien, okno.licznik, okno.mianownik)
    return _Przyjety(wpis, przychod, cechy, limit_malzonkow)


def _okno_na_dzien(okna: tuple[WierszWspolnika, ...], dzien: date) -> WierszWspolnika | None:
    return next((okno for okno in okna if okno.od <= dzien and (okno.do is None or dzien <= okno.do)), None)


def _udzial(
    k: Kontekst, przychod: Decimal, cechy: Cechy, dzien: date, licznik: int, mianownik: int
) -> Decimal:
    wynik = policz(
        PRZYCHOD_UDZIALU,
        DaneUdzialu(przychod=przychod, udzial_licznik=licznik, udzial_mianownik=mianownik),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    return wynik.kwota("przychod_podatnika").wartosc


def _kwoty_poza(
    k: Kontekst, zrodlo: ZrodloPrzychodu, osoba_id: int | None, okres: Okres
) -> tuple[KwotaWpisana, ...]:
    # Kwoty spoza firmy idą od 1 stycznia, bo limit punktu 4 liczy się od początku roku.
    poczatek = date(okres.od.year, 1, 1)
    return tuple(
        kwota
        for kwota in rdzen_zapisy.kwoty_wpisane(k, RODZAJ_KWOT_POZA_FIRMA, Okres(poczatek, okres.do), osoba_id)
        if kwota.kod.split("/", 1)[0] == zrodlo.value
    )


def _kolejnosc(kwota: KwotaWpisana) -> KolejnoscDnia:
    return KolejnoscDnia(kwota.kod.split("/")[1])


def _sprawdz_potwierdzenie(k: Kontekst, zrodlo: ZrodloPrzychodu, osoba_id: int | None, okres: Okres) -> None:
    poczatek = date(okres.od.year, 1, 1)
    potwierdzenia = [
        wiersz
        for wiersz in rdzen_zapisy.oswiadczenia(k, RODZAJ_POTWIERDZENIA, Okres(poczatek, okres.do))
        if wiersz.kod == zrodlo.value and wiersz.osoba_id == osoba_id and wiersz.od <= poczatek
    ]
    najpozniejsze = max(potwierdzenia, key=_koniec_potwierdzenia, default=None)
    if najpozniejsze is None or _koniec_potwierdzenia(najpozniejsze) < okres.do:
        raise Odmowa(
            "ryczalt.brak_odpowiedzi_punkt4",
            "Limit punktu 4 jest wspólny dla wszystkich firm podatnika, "
            "a brakuje odpowiedzi o przychodach spoza tej firmy.",
            "Odpowiedz w ustaleniach ryczałtu.",
            pole="okres",
        )


def _koniec_potwierdzenia(wiersz: Oswiadczenie) -> date:
    return date.max if wiersz.do is None else wiersz.do


def _czesci_zrodla(
    k: Kontekst,
    okres: Okres,
    firmowe: list[_Przyjety],
    poza: tuple[KwotaWpisana, ...],
    uwagi: list[str],
) -> list[CzescWpisu]:
    # Wpisy firmy i kwoty spoza firmy idą jedną osią, a wczesniej punktu 4 rośnie o obie.
    pozycje: list[tuple[tuple[date, int, int], _Przyjety | KwotaWpisana]] = [
        ((przyjety.wpis.data_uzyskania, _RANGA_WPISU, przyjety.wpis.id), przyjety) for przyjety in firmowe
    ]
    pozycje.extend(((kwota.okres.od, _RANGA_KOLEJNOSCI[_kolejnosc(kwota)], kwota.id), kwota) for kwota in poza)
    pozycje.sort(key=lambda para: para[0])
    wyjscie: list[CzescWpisu] = []
    wczesniej = Decimal(0)
    for _, pozycja in pozycje:
        if isinstance(pozycja, KwotaWpisana):
            wczesniej += pozycja.kwota
            continue
        punkt4 = pozycja.wpis.punkt is Punkt.P4
        w_okresie = pozycja.wpis.data_uzyskania >= okres.od
        if not punkt4 and not w_okresie:
            continue
        wynik = _stawka(k, pozycja, wczesniej if punkt4 else None)
        if punkt4:
            wczesniej += pozycja.przychod
        if w_okresie:
            czesci = _czesci_wpisu(pozycja.wpis, wynik)
            _uwaga_stawki(pozycja.wpis, czesci, uwagi)
            wyjscie.extend(czesci)
    return wyjscie


def _stawka(k: Kontekst, przyjety: _Przyjety, wczesniej: Decimal | None) -> Obliczenie:
    dane = DaneStawki(
        punkt=przyjety.wpis.punkt,
        zrodlo=przyjety.wpis.zrodlo,
        przychod=przyjety.przychod,
        wczesniej_punkt4=wczesniej,
        powiazany=przyjety.wpis.powiazany,
        limit_malzonkow=przyjety.limit_malzonkow,
    )
    return policz(
        STAWKA_PRZYCHODU, dane, cechy=przyjety.cechy, na_dzien=przyjety.wpis.data_uzyskania, przepisy=k.przepisy
    )


def _czesci_wpisu(wpis: WpisCzynny, wynik: Obliczenie) -> list[CzescWpisu]:
    # Punkt 4 przecinający limit daje dwie części o tym samym numerze wpisu: podstawową i nadwyżkę.
    czesci: list[CzescWpisu] = []
    for klucz_przychodu, klucz_stawki in (
        ("przychod_podstawowy", "stawka"),
        ("przychod_nadwyzka", "stawka_nadwyzki"),
    ):
        przychod = wynik.kwota(klucz_przychodu).wartosc
        if przychod > 0:
            czesci.append(
                CzescWpisu(
                    wpis_id=wpis.id,
                    data_uzyskania=wpis.data_uzyskania,
                    rodzaj=wpis.rodzaj,
                    punkt=wpis.punkt,
                    zrodlo=wpis.zrodlo,
                    stawka=wynik.kwota(klucz_stawki).wartosc,
                    przychod=przychod,
                )
            )
    return czesci


def _uwaga_stawki(wpis: WpisCzynny, czesci: list[CzescWpisu], uwagi: list[str]) -> None:
    # Uwaga mówi tylko o wpisie, którego stawka przeniesiona ze starego programu różni się od wyliczonej.
    przeniesiona = wpis.stawka_przeniesiona
    if przeniesiona is None or not czesci:
        return
    wyliczone = sorted({czesc.stawka for czesc in czesci})
    if wyliczone == [przeniesiona]:
        return
    uwagi.append(
        f"Wpis {wpis.numer_dowodu} miał w starym programie stawkę {wartosc_tekst(przeniesiona, Jednostka.ULAMEK)}, "
        f"a z przepisu wychodzi {' i '.join(wartosc_tekst(stawka, Jednostka.ULAMEK) for stawka in wyliczone)}."
    )


def _zawieszenie(k: Kontekst, okres: Okres) -> _Zawieszenie:
    okna = rdzen_usluga.zawieszenia(k, okres)
    if not okna:
        return _Zawieszenie(okna=(), kasowa_nie_wykluczona=False)
    kasowa = pit_usluga.metoda_kasowa(k, okres.od.year)
    return _Zawieszenie(okna=okna, kasowa_nie_wykluczona=kasowa is not False)


def _w_zawieszeniu(czesc: CzescWpisu, zawieszenie: _Zawieszenie) -> Decimal | None:
    # Najem prywatny to inne źródło, więc dni działalności go nie dotyczą.
    if czesc.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY or not zawieszenie.okna:
        return Decimal(0)
    if zawieszenie.kasowa_nie_wykluczona:
        return None
    # Zbycie składnika majątku nie wlicza się do przychodu z dni zawieszenia.
    if czesc.rodzaj is RodzajWpisu.ZBYCIE:
        return Decimal(0)
    if any(okno.zawiera(czesc.data_uzyskania) for okno in zawieszenie.okna):
        return czesc.przychod
    return Decimal(0)


def _suma_zawieszenia(a: Decimal | None, b: Decimal | None) -> Decimal | None:
    # Jedna część bez wartości sprawia, że suma też jej nie ma.
    return None if a is None or b is None else a + b


def _zlicz(czesci: tuple[CzescWpisu, ...], zawieszenie: _Zawieszenie) -> tuple[CzescPrzychodu, ...]:
    # Części o tej samej trójce punkt, źródło i stawka sumują się w jedną pozycję.
    sumy: dict[tuple[ZrodloPrzychodu, Punkt, Decimal], tuple[Decimal, Decimal, Decimal | None]] = {}
    for czesc in czesci:
        klucz = (czesc.zrodlo, czesc.punkt, czesc.stawka)
        przychod, zbycie, w_zawieszeniu = sumy.get(klucz, (Decimal(0), Decimal(0), Decimal(0)))
        zbyte = czesc.przychod if czesc.rodzaj is RodzajWpisu.ZBYCIE else Decimal(0)
        sumy[klucz] = (
            przychod + czesc.przychod,
            zbycie + zbyte,
            _suma_zawieszenia(w_zawieszeniu, _w_zawieszeniu(czesc, zawieszenie)),
        )
    posortowane = sorted(
        sumy.items(),
        key=lambda para: (list(ZrodloPrzychodu).index(para[0][0]), list(Punkt).index(para[0][1]), para[0][2]),
    )
    return tuple(
        CzescPrzychodu(
            punkt=punkt,
            zrodlo=zrodlo,
            stawka=stawka,
            przychod=przychod,
            w_tym_zbycie=zbycie,
            w_tym_zawieszenie=w_zawieszenie,
        )
        for (zrodlo, punkt, stawka), (przychod, zbycie, w_zawieszenie) in posortowane
    )
