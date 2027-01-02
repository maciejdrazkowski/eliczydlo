"""Usługa księgi KPiR: odczyt wpisów, sum i listy, zamknięcie i otwarcie miesiąca, dokumenty do porównania z VAT.

Ten plik nie importuje `usluga_obowiazek` ani `vat`: VAT i PIT wołają `kpir`, więc import w drugą stronę zamknąłby pętlę.
Funkcje zapisu wymagają otwartej transakcji. Operacja ją otwiera, a `zamknij_miesiac` i `otworz_miesiac` robią to same.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.kpir import baza
from eliczydlo.moduly.kpir.dane_ksiega import (
    DokumentKsiegi,
    OtworzMiesiac,
    PodgladMiesiaca,
    PokazKsiege,
    SkladnikKwoty,
    StronaZapisu,
    SumyKolumn,
    WierszKsiegi,
    WierszListy,
    WynikKsiegi,
    ZamknijMiesiac,
)
from eliczydlo.moduly.kpir.dane_wpis import KolumnaKpir, KwotaWpisu, RodzajDowodu
from eliczydlo.moduly.rdzen import usluga_zamkniecie
from eliczydlo.moduly.rdzen.dane_zamkniecie import Zamkniecie
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_po, dzien_przed
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "kpir.miesiac_trwa",
    "kpir.poprzedni_otwarty",
    "kpir.pozniejszy_zamkniety",
    "kpir.miesiac_juz_zamkniety",
    "kpir.miesiac_nie_zamkniety",
    "kpir.miesiac_bez_ksiegi",
    "kpir.okres_listy",
    "kpir.brak_spisu_poczatkowego",
)

_KSIEGA = "kpir"
_NAJPOZNIEJ = date(9999, 12, 31)

_PRZYCHOD = frozenset({KolumnaKpir.SPRZEDAZ, KolumnaKpir.POZOSTALE_PRZYCHODY})
# Koszty składają się z zakupu, kosztów ubocznych, wynagrodzeń i pozostałych wydatków, jak w `przychody_i_koszty`.
_ZAKUPY = frozenset({KolumnaKpir.ZAKUP_TOWAROW, KolumnaKpir.KOSZTY_UBOCZNE})
_WYDATKI = frozenset({KolumnaKpir.WYNAGRODZENIA, KolumnaKpir.POZOSTALE_WYDATKI})
_KOSZTY = _ZAKUPY | _WYDATKI
_SKLADNIKI: dict[SkladnikKwoty, frozenset[KolumnaKpir]] = {
    SkladnikKwoty.PRZYCHOD: _PRZYCHOD,
    SkladnikKwoty.KOSZT: _KOSZTY,
}


def _suma(kwoty: Iterable[KwotaWpisu], kolumny: frozenset[KolumnaKpir]) -> Decimal:
    return sum((kw.kwota for kw in kwoty if kw.kolumna in kolumny), Decimal(0))


def _kwoty(k: Kontekst, okres: Okres, zrodlo: baza.Zrodlo) -> tuple[tuple[int, KwotaWpisu], ...]:
    return tuple(
        (wpis_id, KwotaWpisu(KolumnaKpir(kolumna), z_groszy(kwota_gr)))
        for wpis_id, kolumna, kwota_gr in baza.kwoty_okresu(k.conn, zrodlo, okres.od, okres.do)
    )


def _wedlug_wpisu(kwoty: tuple[tuple[int, KwotaWpisu], ...]) -> dict[int, tuple[KwotaWpisu, ...]]:
    grupy: dict[int, list[KwotaWpisu]] = {}
    for wpis_id, kwota in kwoty:
        grupy.setdefault(wpis_id, []).append(kwota)
    return {wpis_id: tuple(lista) for wpis_id, lista in grupy.items()}


def _wiersz_ksiegi(w: baza.WierszWpisu, kwoty: tuple[KwotaWpisu, ...]) -> WierszKsiegi:
    if w.lp is None:
        raise ValueError("Zatwierdzony wpis nie ma numeru w roku, to błąd bazy.")
    return WierszKsiegi(
        id=w.id,
        lp=w.lp,
        data_ujecia=w.data_ujecia,
        numer_ksef=w.numer_ksef,
        numer_dowodu=w.numer_dowodu,
        kontrahent_identyfikator=w.kontrahent_identyfikator,
        kontrahent_nazwa=w.kontrahent_nazwa,
        kontrahent_adres=w.kontrahent_adres,
        opis=w.opis,
        kwoty=kwoty,
        razem_przychod=_suma(kwoty, _PRZYCHOD),
        razem_wydatki=_suma(kwoty, _WYDATKI),
        w_tym_natura=None if w.w_tym_natura_gr is None else z_groszy(w.w_tym_natura_gr),
        opis_br=w.opis_br,
        uwagi=w.uwagi,
        rodzaj_zapisu=w.rodzaj_zapisu,
        koryguje_id=w.koryguje_id,
        oznaczenie=w.oznaczenie,
        rodzaj_dowodu=w.rodzaj_dowodu,
        zrodlo=w.zrodlo,
        zrodlo_id=w.zrodlo_id,
    )


def _wiersze(k: Kontekst, okres: Okres, zrodlo: baza.Zrodlo) -> tuple[WierszKsiegi, ...]:
    kwoty = _wedlug_wpisu(_kwoty(k, okres, zrodlo))
    return tuple(
        _wiersz_ksiegi(w, kwoty.get(w.id, ())) for w in baza.wpisy(k.conn, zrodlo, okres.od, okres.do)
    )


def wiersze_ksiegi(k: Kontekst, rok: int, *, do_wydruku: bool) -> tuple[WierszKsiegi, ...]:
    """Zatwierdzone wpisy roku, rosnąco po lp. Ekran i suma kontrolna biorą storna, wydruk i JPK bez par z miesiąca."""
    return _wiersze(k, Okres.rok(rok), "wydruk" if do_wydruku else "ekran")


def _sumy(okres: Okres, kwoty: tuple[KwotaWpisu, ...]) -> SumyKolumn:
    def jedna(kolumna: KolumnaKpir) -> Decimal:
        return _suma(kwoty, frozenset({kolumna}))

    sprzedaz = jedna(KolumnaKpir.SPRZEDAZ)
    pozostale_przychody = jedna(KolumnaKpir.POZOSTALE_PRZYCHODY)
    wynagrodzenia = jedna(KolumnaKpir.WYNAGRODZENIA)
    pozostale_wydatki = jedna(KolumnaKpir.POZOSTALE_WYDATKI)
    return SumyKolumn(
        okres=okres,
        sprzedaz=sprzedaz,
        pozostale_przychody=pozostale_przychody,
        razem_przychod=sprzedaz + pozostale_przychody,
        zakup_towarow=jedna(KolumnaKpir.ZAKUP_TOWAROW),
        koszty_uboczne=jedna(KolumnaKpir.KOSZTY_UBOCZNE),
        wynagrodzenia=wynagrodzenia,
        pozostale_wydatki=pozostale_wydatki,
        razem_wydatki=wynagrodzenia + pozostale_wydatki,
        badania_rozwoj=jedna(KolumnaKpir.BADANIA_ROZWOJ),
    )


def sumy_kolumn(k: Kontekst, okres: Okres) -> SumyKolumn:
    """Sumy kolumn wpisów według dnia ujęcia. Storno i wpis, który odwraca, sumują się do zera."""
    return _sumy(okres, tuple(kwota for _, kwota in _kwoty(k, okres, "ekran")))


def _kpir_w(k: Kontekst, miesiac: Okres) -> bool:
    return any(czesc.cechy.ksiega is Ksiega.KPIR for czesc in k.firma.podziel(miesiac))


def _pokrywa(zamkniety: Okres, okres: Okres) -> bool:
    return zamkniety.od <= okres.od and zamkniety.do >= okres.do


def miesiac_zamkniety(k: Kontekst, miesiac: Okres) -> bool:
    return any(_pokrywa(z.okres, miesiac) for z in usluga_zamkniecie.zamkniecia(k, _KSIEGA, miesiac))


def miesiace_niezamkniete(k: Kontekst, rok: int) -> tuple[Okres, ...]:
    """Miesiące roku z KPiR, których nie zamknięto. Pusta krotka znaczy, że rok jest gotowy."""
    return tuple(m for m in Okres.rok(rok).miesiace() if _kpir_w(k, m) and not miesiac_zamkniety(k, m))


def zestawienie_roczne(k: Kontekst, rok: int) -> tuple[SumyKolumn, ...]:
    """Sumy każdego miesiąca roku z KPiR, a na końcu cały rok."""
    miesiace = tuple(m for m in Okres.rok(rok).miesiace() if _kpir_w(k, m))
    return (*(sumy_kolumn(k, m) for m in miesiace), sumy_kolumn(k, Okres.rok(rok)))


def _najblizszy_otwarty_przed(k: Kontekst, miesiac: Okres) -> Okres | None:
    poczatek = min(okres.okno.od for okres in k.firma.okresy)
    if miesiac.od <= poczatek:
        return None
    for m in reversed(Okres(poczatek, dzien_przed(miesiac.od)).miesiace()):
        if _kpir_w(k, m) and not miesiac_zamkniety(k, m):
            return m
    return None


def _suma_kontrolna(k: Kontekst, miesiac: Okres) -> str:
    wiersze = _wiersze(k, miesiac, "ekran")
    return hashlib.sha256(do_json(wiersze).encode("utf-8")).hexdigest()


def _sprawdz_zamkniecie(k: Kontekst, miesiac: Okres) -> None:
    if not _kpir_w(k, miesiac):
        raise Odmowa(
            "kpir.miesiac_bez_ksiegi",
            "W tym miesiącu firma nie prowadziła KPiR.",
            "Wybierz inny miesiąc.",
            pole="miesiac",
        )
    if k.zegar.dzis() <= miesiac.do:
        raise Odmowa(
            "kpir.miesiac_trwa",
            "Ten miesiąc jeszcze się nie skończył.",
            f"Zamknij go po {miesiac.do:%d.%m.%Y}.",
            pole="miesiac",
        )
    if miesiac_zamkniety(k, miesiac):
        raise Odmowa(
            "kpir.miesiac_juz_zamkniety",
            "Ten miesiąc jest już zamknięty.",
            "Nic nie trzeba robić.",
            pole="miesiac",
        )
    otwarty = _najblizszy_otwarty_przed(k, miesiac)
    if otwarty is not None:
        raise Odmowa(
            "kpir.poprzedni_otwarty",
            f"Wcześniejszy miesiąc jest otwarty: {otwarty.od:%m.%Y}.",
            "Najpierw zamknij ten miesiąc.",
            pole="miesiac",
        )
    _sprawdz_spis_poczatkowy(k, miesiac)


def _sprawdz_spis_poczatkowy(k: Kontekst, miesiac: Okres) -> None:
    # Pierwszy miesiąc KPiR w roku zamyka się dopiero ze spisem otwierającym rok, także gdy jego wartość to zero.
    rok = miesiac.od.year
    if miesiac.od.month > 1 and _kpir_w(k, Okres(date(rok, 1, 1), dzien_przed(miesiac.od))):
        return
    # Import w czasie pracy: `usluga_spis` bierze sumy z tej usługi, więc na poziomie modułu byłby cykl.
    from eliczydlo.moduly.kpir import usluga_spis

    if usluga_spis.brak_spisu_otwierajacego(k, rok):
        raise Odmowa(
            "kpir.brak_spisu_poczatkowego",
            f"Rok {rok} nie ma spisu początkowego.",
            "Zapisz go, także gdy wartość to zero.",
            pole="miesiac",
        )


def zamknij_miesiac_w_transakcji(k: Kontekst, miesiac: Okres) -> int:
    """Zamyka miesiąc i zwraca numer zamknięcia. Wymaga otwartej transakcji."""
    wymagaj_aktywnej(k.conn, "kpir.zamknij_miesiac")
    _sprawdz_zamkniecie(k, miesiac)
    return usluga_zamkniecie.zamknij_ksiege_w_transakcji(
        k, _KSIEGA, miesiac, _suma_kontrolna(k, miesiac), k.przepisy.stan_prawny.isoformat(), None
    )


def zamknij_miesiac(k: Kontekst, p: ZamknijMiesiac) -> int:
    with transakcja(k.conn):
        return zamknij_miesiac_w_transakcji(k, p.miesiac)


def _pozniejszy_zamkniety(okres: Okres) -> Odmowa:
    return Odmowa(
        "kpir.pozniejszy_zamkniety",
        f"Późniejszy miesiąc albo rok jest zamknięty: {okres.od:%d.%m.%Y} do {okres.do:%d.%m.%Y}.",
        "Najpierw otwórz ten okres.",
        pole="miesiac",
    )


def _zamkniecie_do_otwarcia(k: Kontekst, miesiac: Okres) -> Zamkniecie:
    if not _kpir_w(k, miesiac):
        raise Odmowa(
            "kpir.miesiac_bez_ksiegi",
            "W tym miesiącu firma nie prowadziła KPiR.",
            "Wybierz inny miesiąc.",
            pole="miesiac",
        )
    pokrywajace = tuple(
        z for z in usluga_zamkniecie.zamkniecia(k, _KSIEGA, miesiac) if _pokrywa(z.okres, miesiac)
    )
    if not pokrywajace:
        raise Odmowa(
            "kpir.miesiac_nie_zamkniety",
            "Ten miesiąc nie jest zamknięty.",
            "Nic nie trzeba robić.",
            pole="miesiac",
        )
    # Zamknięty rok albo późniejszy okres trzeba otworzyć pierwszy, bo inaczej miesiąc wpadłby w zamknięty zakres.
    for zamkniecie in pokrywajace:
        if zamkniecie.okres != miesiac:
            raise _pozniejszy_zamkniety(zamkniecie.okres)
    pozniejsze = usluga_zamkniecie.zamkniecia(k, _KSIEGA, Okres(dzien_po(miesiac.do), _NAJPOZNIEJ))
    if pozniejsze:
        raise _pozniejszy_zamkniety(pozniejsze[0].okres)
    return pokrywajace[0]


def otworz_miesiac_w_transakcji(k: Kontekst, p: OtworzMiesiac) -> int:
    """Otwiera miesiąc przez cofnięcie jego zamknięcia i zwraca numer wiersza cofającego."""
    wymagaj_aktywnej(k.conn, "kpir.otworz_miesiac")
    zamkniecie = _zamkniecie_do_otwarcia(k, p.miesiac)
    return usluga_zamkniecie.otworz_ksiege_w_transakcji(k, zamkniecie.id, p.powod)


def otworz_miesiac(k: Kontekst, p: OtworzMiesiac) -> int:
    with transakcja(k.conn):
        return otworz_miesiac_w_transakcji(k, p)


def _podglad(k: Kontekst, miesiac: Okres, skutek: str) -> PodgladMiesiaca:
    suma = sumy_kolumn(k, miesiac)
    return PodgladMiesiaca(
        skutki=(skutek,),
        miesiac=f"{miesiac.od:%m.%Y}",
        suma_kontrolna=_suma_kontrolna(k, miesiac),
        sprzedaz=suma.sprzedaz,
        pozostale_przychody=suma.pozostale_przychody,
        razem_przychod=suma.razem_przychod,
        zakup_towarow=suma.zakup_towarow,
        koszty_uboczne=suma.koszty_uboczne,
        wynagrodzenia=suma.wynagrodzenia,
        pozostale_wydatki=suma.pozostale_wydatki,
        razem_wydatki=suma.razem_wydatki,
        badania_rozwoj=suma.badania_rozwoj,
    )


def podglad_zamknij_miesiac(k: Kontekst, p: ZamknijMiesiac) -> PodgladMiesiaca:
    _sprawdz_zamkniecie(k, p.miesiac)
    return _podglad(k, p.miesiac, f"Zamknięcie miesiąca {p.miesiac.od:%m.%Y}. Wpisy przestaną się zmieniać.")


def podglad_otworz_miesiac(k: Kontekst, p: OtworzMiesiac) -> PodgladMiesiaca:
    _zamkniecie_do_otwarcia(k, p.miesiac)
    return _podglad(k, p.miesiac, f"Otwarcie miesiąca {p.miesiac.od:%m.%Y}. Powód: {p.powod}")


def _okres_listy(p: PokazKsiege) -> Okres:
    if p.miesiac is not None:
        if p.narastajaco:
            return Okres(date(p.miesiac.od.year, 1, 1), p.miesiac.do)
        return p.miesiac
    if p.rok is None:
        raise ValueError("Lista KPiR bez miesiąca i roku, to błąd wołającego.")
    return Okres.rok(p.rok)


def _wiersz_listy(w: WierszKsiegi) -> WierszListy:
    return WierszListy(
        id=w.id,
        lp=w.lp,
        data=w.data_ujecia,
        opis=w.opis,
        przychod=w.razem_przychod,
        zakupy=_suma(w.kwoty, _ZAKUPY),
        wydatki=w.razem_wydatki,
        szczegoly=w,
    )


def pokaz_ksiege(k: Kontekst, p: PokazKsiege) -> WynikKsiegi:
    """Wpisy miesiąca albo roku, z narastaniem od stycznia i z filtrem składnika. Suma pod listą liczy tylko wybrany składnik."""
    if (p.miesiac is None) == (p.rok is None):
        raise Odmowa(
            "kpir.okres_listy",
            "Wybierz miesiąc albo rok, nie oba.",
            "Zostaw jedno z tych pól.",
            pole="miesiac",
        )
    okres = _okres_listy(p)
    wiersze: list[WierszListy] = []
    for wiersz in _wiersze(k, okres, "ekran"):
        if p.skladnik is not None and not any(kw.kolumna in _SKLADNIKI[p.skladnik] for kw in wiersz.kwoty):
            continue
        wiersze.append(_wiersz_listy(wiersz))
    return WynikKsiegi(
        wiersze=tuple(wiersze),
        uwagi=(),
        suma_przychodu=sum((w.przychod for w in wiersze), Decimal(0)),
        suma_kosztow=sum((w.zakupy + w.wydatki for w in wiersze), Decimal(0)),
    )


def dokumenty_miesiaca(k: Kontekst, okres: Okres) -> tuple[DokumentKsiegi, ...]:
    """Dokumenty z czynnych wpisów do porównania z VAT. Wpisy tego samego dokumentu dają jeden wiersz."""
    kwoty = _wedlug_wpisu(_kwoty(k, okres, "czynne"))
    dokumenty: dict[str, DokumentKsiegi] = {}
    for w in baza.wpisy(k.conn, "czynne", okres.od, okres.do):
        if w.faktura_sprzedazy_id is None and w.faktura_zakupu_id is None and w.rodzaj_dowodu not in (
            RodzajDowodu.FAKTURA,
            RodzajDowodu.RAPORT_FISKALNY,
        ):
            continue
        wpisy_kwot = kwoty.get(w.id, ())
        kolumny = {kw.kolumna for kw in wpisy_kwot}
        if w.faktura_sprzedazy_id is not None:
            strona, faktura_id = StronaZapisu.SPRZEDAZ, w.faktura_sprzedazy_id
        elif w.faktura_zakupu_id is not None:
            strona, faktura_id = StronaZapisu.ZAKUP, w.faktura_zakupu_id
        else:
            strona = StronaZapisu.SPRZEDAZ if kolumny & _PRZYCHOD else StronaZapisu.ZAKUP
            faktura_id = None
        kolumny_strony = _PRZYCHOD if strona is StronaZapisu.SPRZEDAZ else _KOSZTY
        numer = w.numer_dowodu or w.numer_ksef or ""
        # Dokument bez id i bez numeru nie ma po czym się scalić, więc każdy wpis jest osobnym dokumentem.
        if faktura_id is not None:
            klucz = f"faktura:{strona}:{faktura_id}"
        elif numer:
            klucz = f"numer:{strona}:{numer}"
        else:
            klucz = f"wpis:{strona}:{w.id}"
        kwota = _suma(wpisy_kwot, kolumny_strony)
        if klucz in dokumenty:
            poprzedni = dokumenty[klucz]
            dokumenty[klucz] = DokumentKsiegi(
                strona=poprzedni.strona,
                faktura_id=poprzedni.faktura_id,
                numer=poprzedni.numer,
                kontrahent=poprzedni.kontrahent,
                kwota=poprzedni.kwota + kwota,
                vat_nieodliczony=Decimal(0),
                prywatny=False,
            )
        else:
            dokumenty[klucz] = DokumentKsiegi(
                strona=strona,
                faktura_id=faktura_id,
                numer=numer,
                kontrahent=w.kontrahent_nazwa or w.kontrahent_identyfikator or "",
                kwota=kwota,
                vat_nieodliczony=Decimal(0),
                prywatny=False,
            )
    return tuple(dokumenty.values())
