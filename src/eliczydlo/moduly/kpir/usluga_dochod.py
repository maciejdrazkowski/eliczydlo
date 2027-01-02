"""Przychody i koszty okresu KPiR oraz dochód roczny (N03-1-5).

`przychody_i_koszty` to jedyna funkcja sum dla innych modułów. Liczy z czynnych wpisów `kpir_wpis` według dnia ujęcia,
a różnicę remanentu z czynnych spisów. `dochod_roku` składa sumy roku we wzór z `reguly_dochod`, a nie liczy ich sam.
Usługa nie zapisuje nic poza `ustal_oznaczenie`, które dopina oznaczenie tak jak poprawka numeru.
"""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.kpir import baza, usluga_ksiega, usluga_spis
from eliczydlo.moduly.kpir.dane_dochod import (
    DaneDochoduRocznego,
    PodgladOznaczenia,
    PozycjaZeSpisu,
    PrzychodDniaKsiegi,
    PrzychodyIKoszty,
    SpisZPozycjami,
    UstalOznaczenie,
    WierszBezOznaczenia,
    WynikBezOznaczenia,
)
from eliczydlo.moduly.kpir.dane_spis import RodzajSpisu
from eliczydlo.moduly.kpir.dane_wpis import KolumnaKpir, OznaczenieWpisu, RodzajDowodu
from eliczydlo.moduly.kpir.reguly_dochod import WYBOR_DOCHODU_ROCZNEGO
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

# Kody odmów tej usługi. Odmowy o wpisie i o braku księgi zgłasza usługa wpisów, więc tu ich nie ma.
KODY_ODMOW: tuple[str, ...] = (
    "kpir.brak_spisu_zamykajacego",
    "kpir.wpis_miesieczny_w_czesci",
    "kpir.oznaczenie_juz_jest",
)

OPERACJA_OZNACZENIA = "kpir.ustal_oznaczenie"
# Spisy otwierające rok nie liczą się do różnicy remanentu, bo one już są w sumach poprzedniego roku.
_OTWIERAJACE = (RodzajSpisu.POCZATEK_ROKU, RodzajSpisu.ROZPOCZECIE, RodzajSpisu.UTRATA_RYCZALTU)
_ZAMYKAJACE = (RodzajSpisu.KONIEC_ROKU, RodzajSpisu.LIKWIDACJA)
_PRZYCHOD = frozenset({KolumnaKpir.SPRZEDAZ.value, KolumnaKpir.POZOSTALE_PRZYCHODY.value})
_KOSZT = frozenset(
    {
        KolumnaKpir.ZAKUP_TOWAROW.value,
        KolumnaKpir.KOSZTY_UBOCZNE.value,
        KolumnaKpir.WYNAGRODZENIA.value,
        KolumnaKpir.POZOSTALE_WYDATKI.value,
    }
)


def _kwoty_wpisu(k: Kontekst, wpis_id: int, kolumny: frozenset[str]) -> Decimal:
    return sum((z_groszy(gr) for kol, gr in baza.kwoty(k.conn, wpis_id) if kol in kolumny), Decimal(0))


def _czynne(k: Kontekst, okres: Okres) -> tuple[baza.WierszWpisu, ...]:
    return baza.wpisy(k.conn, "czynne", okres.od, okres.do)


def _sprawdz_okres(k: Kontekst, okres: Okres) -> None:
    """Przecięty miesiąc nie może mieć raportu miesięcznego w ostatnim dniu, bo jego wpisu nie da się podzielić."""
    for rok, miesiac in {(okres.od.year, okres.od.month), (okres.do.year, okres.do.month)}:
        pierwszy = date(rok, miesiac, 1)
        koniec = date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
        if okres.od <= pierwszy and okres.do >= koniec:
            continue
        for wpis in baza.wpisy(k.conn, "czynne", koniec, koniec):
            if wpis.rodzaj_dowodu in (RodzajDowodu.RAPORT_KASY_MIESIECZNY, RodzajDowodu.VAT_OD_BRUTTO):
                raise Odmowa(
                    "kpir.wpis_miesieczny_w_czesci",
                    f"Pozycja {wpis.lp} obejmuje cały miesiąc i nie da się jej podzielić.",
                    "Raport miesięczny wycofaj w VAT i zapisz raporty dzienne; wpis VAT od brutto stornuj.",
                    pole="okres",
                )


def roznica_spisow(k: Kontekst, okres: Okres) -> Decimal:
    """Suma miesięcy równa się ostatni spis minus pierwszy. Spisy otwierające się nie liczą.

    Dla każdego spisu z dniem w okresie różnica to jego wartość minus wartość poprzedniego spisu tego roku.
    Spis z przed okresu tylko ustawia poprzednika, żeby pierwszy spis okresu miał od czego liczyć.
    """
    wynik = Decimal(0)
    for rok in range(okres.od.year, okres.do.year + 1):
        poprzedni: Decimal | None = None
        for spis in usluga_spis.spisy_roku(k, rok):
            if spis.dzien < okres.od or spis.dzien > okres.do:
                poprzedni = spis.wartosc
                continue
            if spis.rodzaj not in _OTWIERAJACE and poprzedni is not None:
                wynik += spis.wartosc - poprzedni
            poprzedni = spis.wartosc
    return wynik


def _suma_oznaczenia(k: Kontekst, okres: Okres, oznaczenie: OznaczenieWpisu, kolumny: frozenset[str]) -> Decimal:
    return sum(
        (_kwoty_wpisu(k, w.id, kolumny) for w in _czynne(k, okres) if w.oznaczenie is oznaczenie),
        Decimal(0),
    )


def _natura(k: Kontekst, okres: Okres) -> Decimal:
    return sum((z_groszy(w.w_tym_natura_gr) for w in _czynne(k, okres) if w.w_tym_natura_gr is not None), Decimal(0))


def przychody_i_koszty(k: Kontekst, okres: Okres) -> PrzychodyIKoszty:
    """Przychód, koszty i różnica remanentu okresu. Bez oznaczenia cztery pola zależne od oznaczenia są None."""
    _sprawdz_okres(k, okres)
    wpisy = _czynne(k, okres)
    przychod = sum((_kwoty_wpisu(k, w.id, _PRZYCHOD) for w in wpisy), Decimal(0))
    koszty = sum((_kwoty_wpisu(k, w.id, _KOSZT) for w in wpisy), Decimal(0)) - _natura(k, okres)
    kasowe_przychod = sum((_kwoty_wpisu(k, w.id, _PRZYCHOD) for w in wpisy if w.kasowa), Decimal(0))
    kasowe_koszt = sum((_kwoty_wpisu(k, w.id, _KOSZT) for w in wpisy if w.kasowa), Decimal(0))
    if any(w.oznaczenie is None for w in wpisy):
        zbycie_przychod = zbycie_koszt = spoleczne = zdrowotna = None
    else:
        zbycie_przychod = _suma_oznaczenia(k, okres, OznaczenieWpisu.ZBYCIE_SKLADNIKA, _PRZYCHOD)
        zbycie_koszt = _suma_oznaczenia(k, okres, OznaczenieWpisu.ZBYCIE_SKLADNIKA, _KOSZT)
        spoleczne = _suma_oznaczenia(k, okres, OznaczenieWpisu.SKLADKI_SPOLECZNE_WLASCICIELA, _KOSZT)
        zdrowotna = _suma_oznaczenia(k, okres, OznaczenieWpisu.SKLADKA_ZDROWOTNA_WLASCICIELA, _KOSZT)
    return PrzychodyIKoszty(
        przychod=przychod,
        koszty=koszty,
        roznica_remanentu=roznica_spisow(k, okres),
        w_tym_przychody_kasowe=kasowe_przychod,
        w_tym_koszty_kasowe=kasowe_koszt,
        w_tym_zbycie_przychod=zbycie_przychod,
        w_tym_zbycie_koszt=zbycie_koszt,
        w_tym_spoleczne_wlasciciela=spoleczne,
        w_tym_zdrowotna_wlasciciela=zdrowotna,
    )


def koszty_okresu(k: Kontekst, okres: Okres, *, bez_22p: bool = False) -> Decimal:
    """Koszty okresu po stornach i po korektach z art. 22p. `bez_22p` pomija wpisy `ZMNIEJSZENIE_22P`."""
    wpisy = [w for w in _czynne(k, okres) if not (bez_22p and w.rodzaj_dowodu is RodzajDowodu.ZMNIEJSZENIE_22P)]
    return sum((_kwoty_wpisu(k, w.id, _KOSZT) for w in wpisy), Decimal(0)) - sum(
        (z_groszy(w.w_tym_natura_gr) for w in wpisy if w.w_tym_natura_gr is not None), Decimal(0)
    )


def liczba_wpisow(k: Kontekst, okres: Okres) -> int:
    """Wpisy, które nie są stornem i których żadne storno nie wycofało. Poprawka się liczy."""
    return len(_czynne(k, okres))


def przychody_dni(k: Kontekst, okres: Okres) -> tuple[PrzychodDniaKsiegi, ...]:
    """Czynne wpisy przychodu po dniu ujęcia dla całej firmy. Dzień z sumą zero znika."""
    po_dniu: dict[date, Decimal] = {}
    for w in _czynne(k, okres):
        kwota = _kwoty_wpisu(k, w.id, _PRZYCHOD)
        if kwota != 0:
            po_dniu[w.data_ujecia] = po_dniu.get(w.data_ujecia, Decimal(0)) + kwota
    return tuple(PrzychodDniaKsiegi(dzien=dzien, kwota=kwota) for dzien, kwota in sorted(po_dniu.items()))


def spis_z_pozycjami(k: Kontekst, spis_id: int) -> SpisZPozycjami:
    """Pozycje spisu. Brak czynnego spisu odmawia, a spis przejęty oddaje pozycje spisu z 31 grudnia."""
    rekord = usluga_spis.czynny(k.conn, spis_id)
    zrodlo = usluga_spis.zrodlo_pozycji(k.conn, spis_id)
    if rekord is None or zrodlo is None:
        raise Odmowa("kpir.brak_spisu", "Nie ma takiego spisu.", "Wybierz spis z listy.", pole="spis_id")
    wiersze = k.conn.execute(
        "SELECT id, nazwa, stawka_vat, wartosc_gr FROM remanent_pozycja WHERE remanent_id = ? ORDER BY numer",
        (zrodlo,),
    ).fetchall()
    pozycje = tuple(
        PozycjaZeSpisu(
            id=int(id_),
            nazwa=str(nazwa),
            stawka_vat=None if stawka is None else Decimal(stawka),
            wartosc=z_groszy(int(gr)),
        )
        for id_, nazwa, stawka, gr in wiersze
    )
    return SpisZPozycjami(id=spis_id, dzien=rekord.dzien, rodzaj=rekord.rodzaj, pozycje=pozycje)


def dochod_roku(k: Kontekst, rok: int) -> Obliczenie:
    """Dochód roczny z KPiR. Składa sumy części KPiR roku, spis otwierający i zamykający, i liczy wzór z reguł."""
    czesci = [c for c in k.firma.podziel(Okres.rok(rok)) if c.cechy.ksiega is Ksiega.KPIR]
    if not czesci:
        raise Odmowa(
            "kpir.brak_ksiegi",
            "W tym roku firma nie prowadziła KPiR.",
            "Wybierz rok, w którym firma prowadziła KPiR.",
            pole="rok",
        )
    przychod = zakup = uboczne = wydatki = natura = Decimal(0)
    for czesc in czesci:
        okres = Okres(czesc.okno.od, czesc.okno.do)
        sumy = usluga_ksiega.sumy_kolumn(k, okres)
        przychod += sumy.razem_przychod
        zakup += sumy.zakup_towarow
        uboczne += sumy.koszty_uboczne
        wydatki += sumy.razem_wydatki
        natura += _natura(k, okres)
    spisy = usluga_spis.spisy_roku(k, rok)
    otwierajacy = next((s for s in spisy if s.rodzaj in _OTWIERAJACE), None)
    if otwierajacy is None:
        raise Odmowa(
            "kpir.brak_spisu_poczatkowego",
            f"Rok {rok} nie ma spisu początkowego.",
            "Zapisz go, także gdy wartość to zero.",
            pole="rok",
        )
    zamykajacy = next((s for s in reversed(spisy) if s.rodzaj in _ZAMYKAJACE), None)
    if zamykajacy is None:
        raise Odmowa(
            "kpir.brak_spisu_zamykajacego",
            f"Nie ma spisu na koniec roku {rok} albo na dzień likwidacji.",
            "Zapisz spis z natury.",
            pole="rok",
        )
    dane = DaneDochoduRocznego(
        przychod=przychod,
        spis_poczatkowy=otwierajacy.wartosc,
        zakup_towarow=zakup,
        koszty_uboczne=uboczne,
        spis_koncowy=zamykajacy.wartosc,
        razem_wydatki=wydatki,
        natura=natura,
    )
    # Cechy bierze się z ostatniego dnia KPiR w roku, bo firma mogła przestać prowadzić KPiR przed 31 grudnia.
    dzien = czesci[-1].okno.do or date(rok, 12, 31)
    return policz(WYBOR_DOCHODU_ROCZNEGO, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def bez_oznaczenia(k: Kontekst, rok: int) -> WynikBezOznaczenia:
    """Czynne wpisy roku bez oznaczenia, z przychodem i kosztem, do listy do uzupełnienia."""
    wiersze = []
    for w in _czynne(k, Okres.rok(rok)):
        if w.oznaczenie is not None:
            continue
        wiersze.append(
            WierszBezOznaczenia(
                id=w.id,
                lp=w.lp or 0,
                data=w.data_ujecia,
                opis=w.opis,
                przychod=_kwoty_wpisu(k, w.id, _PRZYCHOD),
                koszt=_kwoty_wpisu(k, w.id, _KOSZT),
            )
        )
    return WynikBezOznaczenia(wiersze=tuple(wiersze), uwagi=())


def _wiersze_do_oznaczenia(k: Kontekst, wpisy: tuple[int, ...]) -> tuple[baza.WierszWpisu, ...]:
    """Wszystkie wskazane wpisy, gdy każdy jest czynny i bez oznaczenia. Inaczej odmowa bez zmiany czegokolwiek."""
    wiersze = []
    for wpis_id in wpisy:
        wiersz = baza.czynny(k.conn, wpis_id)
        if wiersz is None:
            raise Odmowa("kpir.brak_wpisu", "Nie ma takiego wpisu.", "Wybierz wpis z księgi.", pole="wpisy")
        if wiersz.oznaczenie is not None:
            raise Odmowa(
                "kpir.oznaczenie_juz_jest",
                f"Pozycja {wiersz.lp} ma już oznaczenie.",
                "Odznacz ją na liście.",
                pole="wpisy",
            )
        wiersze.append(wiersz)
    return tuple(wiersze)


def podglad_oznaczenia(k: Kontekst, p: UstalOznaczenie) -> PodgladOznaczenia:
    """Liczba i suma wpisów, które zapis oznaczy. Sprawdza te same odmowy co zapis."""
    wiersze = _wiersze_do_oznaczenia(k, p.wpisy)
    suma = sum((_kwoty_calosc(k, w.id) for w in wiersze), Decimal(0))
    return PodgladOznaczenia(liczba=len(wiersze), suma=suma)


def _kwoty_calosc(k: Kontekst, wpis_id: int) -> Decimal:
    return sum((z_groszy(gr) for _, gr in baza.kwoty(k.conn, wpis_id)), Decimal(0))


def ustal_oznaczenie(k: Kontekst, p: UstalOznaczenie) -> int:
    """Dopina oznaczenie do wskazanych wpisów bez oznaczenia, także w zamkniętym miesiącu. Wszystkie albo żaden."""
    wiersze = _wiersze_do_oznaczenia(k, p.wpisy)
    for wiersz in wiersze:
        baza.dopnij(k.conn, wiersz.id, {"oznaczenie": p.oznaczenie.value})
        dziennik.zapisz(
            k,
            OPERACJA_OZNACZENIA,
            baza.TABELA,
            wiersz.id,
            {"oznaczenie": None},
            {"oznaczenie": p.oznaczenie.value},
        )
    return len(wiersze)
