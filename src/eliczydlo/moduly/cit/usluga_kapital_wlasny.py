"""Usługa kosztu dopłat i zatrzymanego zysku CIT: wkłady, ujęcie kosztu roku i zwroty.

Każdy zapis idzie w transakcji i zostaje w dzienniku. Reguły liczy `reguly_kapital_wlasny`, SQL jest w `baza_kapital_wlasny`.
Koszt roku ujmuje się jako różnica spoza ksiąg bez kategorii. Jej numer zapisuje `cit_koszt_kapitalu`, żeby ponowne
ujęcie roku wiedziało, którą różnicę cofnąć.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit import baza_kapital_wlasny as baza
from eliczydlo.moduly.cit.baza_kapital_wlasny import WkladZapis
from eliczydlo.moduly.cit.dane_kapital_wlasny import (
    CofnietyWklad,
    CofnijWklad,
    DaneKosztuKapitalu,
    DaneZwrotuDoplaty,
    DodajWklad,
    KosztKapitalu,
    UjmijKosztKapitalu,
    WkladKapitalu,
    WynikZwrotu,
    ZapisanyWklad,
    ZwrocDoplate,
)
from eliczydlo.moduly.cit.dane_roznice import CofnijRoznice, DodajRoznice, RodzajRoznicy, ZrodloPrzychodow
from eliczydlo.moduly.cit.reguly_kapital_wlasny import WYBOR_KOSZTU, WYBOR_ZWROTU
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy
from eliczydlo.moduly.cit.usluga_roznice import cofnij_roznice, dodaj_roznice
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Zaokraglenie, zaokraglij
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_po
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Wybor

_TABELA_WKLAD = "cit_wklad_kapitalu"
_TABELA_KOSZT = "cit_koszt_kapitalu"
_TABELA_ZWROT = "cit_zwrot_doplaty"
_OP_WKLAD_DODAJ = "cit.wklad_kapitalu_dodaj"
_OP_WKLAD_COFNIJ = "cit.wklad_kapitalu_cofnij"
_OP_KOSZT = "cit.koszt_kapitalu_ujmij"
_OP_ZWROT = "cit.doplata_zwrot"
_POWOD_PONOWNEGO_UJECIA = "Koszt roku ujęto ponownie."

KODY_ODMOW: tuple[str, ...] = (
    "cit.kapital_brak_stopy",
    "cit.kapital_przejecie_nieobslugiwane",
    "cit.kapital_kwota_zero",
    "cit.kapital_wklad_nieznany",
)


def _sprawdz_spolke(k: Kontekst, dzien: date) -> None:
    # Bramka formy przed czymkolwiek innym: JDG i spółka cywilna nie mają tego kosztu, więc dostają odmowę tabeli.
    odmowa = WYBOR_KOSZTU.dostepnosc(k.firma.na_dzien(dzien), dzien).odmowa
    if odmowa is not None:
        raise Odmowa(
            kod=odmowa.kod,
            komunikat=odmowa.komunikat,
            co_dalej=odmowa.co_dalej,
            pole=None,
            przepisy=odmowa.przepisy,
        )


def _policz[D](k: Kontekst, wybor: Wybor[D], dane: D, dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _grosze(wartosc: Decimal) -> Decimal:
    return zaokraglij(wartosc, Zaokraglenie.GROSZ_OD_POLOWY)


def _numer_roku(k: Kontekst, wplyw: date, rok: Okres) -> int:
    """Numer roku od roku wpływu: 1 w roku wpływu, 2 i 3 w kolejnych, 4 gdy dalej, 0 gdy wpływ jest po roku.

    Wpływ po końcu roku nie ma numeru, więc jego rok podatkowy nie jest w ogóle sprawdzany.
    """
    if wplyw > rok.do:
        return 0
    biezacy = rok_podatkowy(k, wplyw)
    numer = 1
    while biezacy.od < rok.od and numer < 4:
        biezacy = rok_podatkowy(k, dzien_po(biezacy.do))
        numer += 1
    return numer


def _wklad_dane(k: Kontekst, w: WkladZapis) -> WkladKapitalu:
    rok = rok_podatkowy(k, w.data_wplywu)
    return WkladKapitalu(
        id=w.id,
        rodzaj=w.rodzaj,
        kwota=w.kwota,
        rok_od=rok.od,
        rok_do=rok.do,
        na_pokrycie_straty=w.na_pokrycie_straty,
        bez_uzasadnienia=w.bez_uzasadnienia,
    )


def _wklady_do(k: Kontekst, zapisy: tuple[WkladZapis, ...], dzien: date) -> tuple[WkladKapitalu, ...]:
    # Wkłady wpłynięte po `dzien` nie mają roku w tym rozliczeniu, więc ich rok podatkowy nie jest potrzebny.
    return tuple(_wklad_dane(k, w) for w in zapisy if w.data_wplywu <= dzien)


def _objety_rokiem(k: Kontekst, w: WkladKapitalu, rok: Okres) -> bool:
    return w.objety_kosztem() and 1 <= _numer_roku(k, w.rok_od, rok) <= 3


def _odliczone(k: Kontekst, wklad: WkladKapitalu, zapisy: tuple[WkladZapis, ...]) -> Decimal:
    """Koszt odliczony od wkładu: w każdym roku objętym kosztem jego część, proporcjonalna do kwoty wkładu."""
    suma = Decimal(0)
    for koszt in baza.koszty_czynne(k.conn):
        rok = rok_podatkowy(k, koszt.rok)
        if not _objety_rokiem(k, wklad, rok):
            continue
        razem = sum(
            (w.kwota for w in _wklady_do(k, zapisy, rok.do) if _objety_rokiem(k, w, rok)),
            Decimal(0),
        )
        suma += _grosze(koszt.kwota * wklad.kwota / razem)
    return suma


def dodaj_wklad(k: Kontekst, p: DodajWklad) -> ZapisanyWklad:
    _sprawdz_spolke(k, p.data_wplywu)
    if p.kwota <= 0:
        raise Odmowa(
            kod="cit.kapital_kwota_zero",
            komunikat="Wkład musi być większy od zera.",
            co_dalej="Wpisz kwotę wkładu.",
            pole="kwota",
        )
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        wklad_id = baza.dodaj_wklad(
            k.conn,
            rodzaj=p.rodzaj,
            kwota=p.kwota,
            data_wplywu=p.data_wplywu,
            na_pokrycie_straty=p.na_pokrycie_straty,
            bez_uzasadnienia=p.bez_uzasadnienia,
            dekret_id=p.dekret_id,
            teraz=teraz,
        )
        dziennik.zapisz(k, _OP_WKLAD_DODAJ, _TABELA_WKLAD, wklad_id, None, p)
    return ZapisanyWklad(id=wklad_id, rodzaj=p.rodzaj, kwota=p.kwota)


def cofnij_wklad(k: Kontekst, p: CofnijWklad) -> CofnietyWklad:
    _sprawdz_spolke(k, k.zegar.dzis())
    wklad = baza.wczytaj_wklad(k.conn, p.wklad_id)
    if wklad is None or wklad.nieczynny:
        raise Odmowa(
            kod="cit.kapital_wklad_nieznany",
            komunikat="Nie ma czynnego wkładu o tym numerze.",
            co_dalej="Wybierz wkład, który nie został cofnięty.",
            pole="wklad_id",
        )
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        cofniecie_id = baza.cofnij_wklad(k.conn, p.wklad_id, p.powod, teraz)
        dziennik.zapisz(k, _OP_WKLAD_COFNIJ, _TABELA_WKLAD, cofniecie_id, None, p)
    return CofnietyWklad(id=cofniecie_id, wklad_id=p.wklad_id)


def ujmij_koszt_kapitalu(k: Kontekst, p: UjmijKosztKapitalu) -> KosztKapitalu:
    """Koszt roku z wkładów objętych kosztem. Ponowne ujęcie roku cofa poprzednie i zapisuje nowe."""
    _sprawdz_spolke(k, p.rok_koniec)
    if p.stopa_referencyjna is None:
        raise Odmowa(
            kod="cit.kapital_brak_stopy",
            komunikat="Brakuje stopy referencyjnej NBP.",
            co_dalej="Wpisz stopę z ostatniego dnia roboczego poprzedniego roku.",
            pole="stopa_referencyjna",
        )
    rok = rok_podatkowy(k, p.rok_koniec)
    wklady = _wklady_do(k, baza.czynne_wklady(k.conn), rok.do)
    numery = tuple(_numer_roku(k, w.rok_od, rok) for w in wklady)
    wynik = _policz(
        k,
        WYBOR_KOSZTU,
        DaneKosztuKapitalu(numer_roku=numery, wklady=wklady, stopa_referencyjna=p.stopa_referencyjna),
        rok.do,
    )
    kwota = wynik.kwota("koszt").wartosc
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        poprzedni = baza.koszt_roku(k.conn, rok.do)
        zastapiono = poprzedni is not None
        if poprzedni is not None:
            cofnij_roznice(k, CofnijRoznice(roznica_id=poprzedni.roznica_id, powod=_POWOD_PONOWNEGO_UJECIA))
            cofniecie_id = baza.cofnij_koszt(k.conn, poprzedni.id, _POWOD_PONOWNEGO_UJECIA, teraz)
            dziennik.zapisz(k, _OP_KOSZT, _TABELA_KOSZT, cofniecie_id, None, p)
        wiersz_id: int | None = None
        if kwota > 0:
            roznica = dodaj_roznice(
                k,
                DodajRoznice(
                    rodzaj=RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG,
                    zrodlo=ZrodloPrzychodow.INNE,
                    kategoria=None,
                    data_ujecia=rok.do,
                    kwota=kwota,
                    opis=f"Koszt dopłat i zysku zatrzymanego za rok do {rok.do:%d.%m.%Y}",
                ),
            )
            wiersz_id = baza.dodaj_koszt(k.conn, rok=rok.do, roznica_id=roznica.id, kwota=kwota, teraz=teraz)
            dziennik.zapisz(k, _OP_KOSZT, _TABELA_KOSZT, wiersz_id, None, p)
    return KosztKapitalu(id=wiersz_id, rok_koniec=rok.do, kwota=kwota, zastapiono=zastapiono)


def zwroc_doplate(k: Kontekst, p: ZwrocDoplate) -> WynikZwrotu:
    """Zwrot wkładu: przychód z odliczonego kosztu, gdy zwrot wypada przed upływem 3 lat. Suma zwrotów nie przekracza wkładu."""
    _sprawdz_spolke(k, p.dzien_zwrotu)
    if p.przejecie:
        raise Odmowa(
            kod="cit.kapital_przejecie_nieobslugiwane",
            komunikat="Program nie rozlicza przejęcia ani przekształcenia spółki.",
            co_dalej="Ustal przychód z doradcą i wpisz różnicę.",
            pole="przejecie",
        )
    if p.zwrocono <= 0:
        raise Odmowa(
            kod="cit.kapital_kwota_zero",
            komunikat="Zwrot musi być większy od zera.",
            co_dalej="Wpisz kwotę zwrotu.",
            pole="zwrocono",
        )
    zapis_wkladu = baza.wczytaj_wklad(k.conn, p.wklad_id)
    if zapis_wkladu is None or zapis_wkladu.nieczynny:
        raise Odmowa(
            kod="cit.kapital_wklad_nieznany",
            komunikat="Nie ma czynnego wkładu o tym numerze.",
            co_dalej="Wybierz wkład, który nie został cofnięty.",
            pole="wklad_id",
        )
    zapisy = baza.czynne_wklady(k.conn)
    wklad = _wklad_dane(k, zapis_wkladu)
    zwrocono_dotad = sum(baza.zwrocone(k.conn, wklad.id), Decimal(0))
    if p.zwrocono > wklad.kwota - zwrocono_dotad:
        raise Odmowa(
            kod="cit.kapital_zwrot_ponad_kwote",
            komunikat="Zwrot jest większy niż wniesiona kwota.",
            co_dalej="Popraw kwotę zwrotu.",
            pole="zwrocono",
        )
    dane = DaneZwrotuDoplaty(
        rodzaj=wklad.rodzaj,
        kwota=wklad.kwota,
        zwrocono=p.zwrocono,
        odliczone_koszty=_odliczone(k, wklad, zapisy),
        koniec_roku_wniesienia=wklad.rok_do,
        dzien_zwrotu=p.dzien_zwrotu,
    )
    wynik = _policz(k, WYBOR_ZWROTU, dane, p.dzien_zwrotu)
    przychod = wynik.kwota("przychod").wartosc
    niejasne = wynik.ustalenie("niejasne").wartosc is True
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        przychod_id: int | None = None
        if przychod > 0:
            roznica = dodaj_roznice(
                k,
                DodajRoznice(
                    rodzaj=RodzajRoznicy.PRZYCHOD_PODATKOWY_SPOZA_KSIAG,
                    zrodlo=ZrodloPrzychodow.INNE,
                    kategoria=None,
                    data_ujecia=p.dzien_zwrotu,
                    kwota=przychod,
                    opis="Przychód ze zwrotu dopłaty albo zysku zatrzymanego",
                ),
            )
            przychod_id = roznica.id
        zwrot_id = baza.dodaj_zwrot(
            k.conn,
            wklad_id=wklad.id,
            dzien_zwrotu=p.dzien_zwrotu,
            zwrocono=p.zwrocono,
            przychod_roznica_id=przychod_id,
            teraz=teraz,
        )
        dziennik.zapisz(k, _OP_ZWROT, _TABELA_ZWROT, zwrot_id, None, p)
    return WynikZwrotu(id=zwrot_id, przychod=przychod, niejasne=niejasne)
