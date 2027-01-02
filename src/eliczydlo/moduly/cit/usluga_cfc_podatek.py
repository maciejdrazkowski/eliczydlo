"""Usługa podatku od dochodów zagranicznych jednostek kontrolowanych CIT: obliczenie, przydział wpłat, nieodliczone kwoty,
zeznanie i pozycje zobowiązań.

Wpłaty rodzaju `cit_cfc` nie mają numeru jednostki. Przydzielają się w kolejności numeru jednostki, każdej do wysokości
jej podatku, a wpłata ponad sumę podatków zostaje w osobnej nadwyżce. Reguły są w `reguly_cfc_podatek`, SQL w `baza_cfc`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal

from eliczydlo.moduly.cit import baza_cfc
from eliczydlo.moduly.cit.dane_cfc import JednostkaCfc, PokazCfc
from eliczydlo.moduly.cit.dane_cfc_podatek import (
    DanePodatkuCfc,
    KwotaZLat,
    ListaPodatkuCfc,
    OdnotujZeznanieCfc,
    WierszPodatkuCfc,
    WynikZapisuCfc,
    ZapiszNieodliczoneCfc,
)
from eliczydlo.moduly.cit.podstawy import OD_ROKU_PODATKOWEGO
from eliczydlo.moduly.cit.reguly_cfc import WYBOR_CFC
from eliczydlo.moduly.cit.reguly_cfc_podatek import KLUCZ_TERMINU_ZEZNANIA, KOD_ROK_POWSTANIA, WYBOR_PODATEK_CFC
from eliczydlo.moduly.cit.usluga_cfc import KOD_NIEZNANA, jednostki_cfc
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy
from eliczydlo.moduly.ordynacja import usluga_zaliczenie
from eliczydlo.moduly.ordynacja.dane_zaliczenie import WplataNaDlug
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen import usluga_zlozenia as rdzen_zlozenia
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajWplaty, RodzajZapisu
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

RODZAJ_NIEODLICZONE = "cit.cfc_nieodliczone"
ZRODLO_ZAPISU = "ręcznie"
RODZAJ_ZEZNANIA = "cit.zeznanie_cfc"
KLUCZ_ZOBOWIAZANIA = "cit.cfc"
ENCJA_ZOBOWIAZANIA = "cfc"


@dataclass(frozen=True, slots=True)
class _Rozliczenie:
    jednostka: JednostkaCfc
    termin: Termin
    podatek: Decimal | None
    odmowa: OpisOdmowy | None
    wplacono: Decimal
    zostalo: Decimal | None
    zlozono: date | None
    zalatwiono: date | None


@dataclass(frozen=True, slots=True)
class _Roczne:
    rozliczenia: tuple[_Rozliczenie, ...]
    nadwyzka: Decimal


def podatek_cfc_roku(k: Kontekst, rok: Okres) -> tuple[Obliczenie, ...]:
    """Obliczenie podatku dla każdej kontrolowanej jednostki roku. Odmowa reguły idzie do wołającego."""
    wynik: list[Obliczenie] = []
    for jednostka in sorted(jednostki_cfc(k, rok), key=lambda j: j.id):
        punkt = _numer_punktu(k, jednostka)
        if punkt is not None:
            wynik.append(_obliczenie(k, jednostka, punkt))
    return tuple(wynik)


def zapisz_nieodliczone(k: Kontekst, p: ZapiszNieodliczoneCfc) -> WynikZapisuCfc:
    if p.rok_powstania > p.rok_stanu:
        raise Odmowa(
            kod=KOD_ROK_POWSTANIA,
            komunikat="Rok powstania kwoty jest późniejszy niż rok, po którym kwota została.",
            co_dalej="Popraw rok powstania albo rok stanu.",
            pole="rok_powstania",
        )
    with transakcja(k.conn):
        wpis = rdzen_zapisy.wpisz_kwote(
            k, RODZAJ_NIEODLICZONE, _kod_nieodliczonej(p.rok_powstania, p.jednostka.strip()),
            Okres.rok(p.rok_stanu), p.kwota, ZRODLO_ZAPISU,
        )
    return WynikZapisuCfc(wpis, f"Zapisano nieodliczoną kwotę {kwota_tekst(p.kwota)} zł.")


def odnotuj_zeznanie_cfc(k: Kontekst, p: OdnotujZeznanieCfc) -> WynikZapisuCfc:
    wiersz = baza_cfc.wczytaj(k.conn, p.cfc_id)
    if wiersz is None or wiersz.cofnieta or wiersz.cofa_id is not None:
        raise Odmowa(
            kod=KOD_NIEZNANA,
            komunikat="Nie ma czynnej jednostki o tym numerze.",
            co_dalej="Wybierz jednostkę z listy.",
            pole="cfc_id",
        )
    with transakcja(k.conn):
        zlozenie_id = rdzen_zlozenia.zapisz_zlozenie(
            k,
            NoweZlozenie(
                kanal=KanalZlozenia.URZAD,
                rodzaj=RODZAJ_ZEZNANIA,
                okres=_okres(p.cfc_id),
                zlozono=datetime.combine(p.dzien, time(0, 0), tzinfo=WARSZAWA),
                status=StatusZlozenia.WYSLANE,
                zrodlo=ZrodloZlozenia.RECZNIE,
                identyfikator=p.numer,
            ),
        )
    return WynikZapisuCfc(zlozenie_id, f"Odnotowano złożenie zeznania dla jednostki {wiersz.nazwa}.")


def pokaz_podatek_cfc(k: Kontekst, p: PokazCfc) -> ListaPodatkuCfc:
    roczne = _roczne(k, rok_podatkowy(k, p.dzien), k.zegar.dzis())
    wiersze = tuple(
        WierszPodatkuCfc(
            id=r.jednostka.id,
            nazwa=r.jednostka.nazwa,
            podatek=r.podatek,
            wplacono=r.wplacono,
            zostalo=r.zostalo,
            zlozono=r.zlozono,
            powod="" if r.odmowa is None else r.odmowa.komunikat,
        )
        for r in roczne.rozliczenia
    )
    uwagi: list[str] = []
    if roczne.nadwyzka > 0:
        uwagi.append(f"Wpłaty ponad podatki jednostek: {kwota_tekst(roczne.nadwyzka)} zł, nie przypisane do jednostki.")
    if any(r.odmowa is not None for r in roczne.rozliczenia):
        uwagi.append("Jednostka bez policzonego podatku nie dostała przydziału wpłat.")
    return ListaPodatkuCfc(wiersze=wiersze, nadwyzka=roczne.nadwyzka, uwagi=tuple(uwagi))


def zobowiazania_cfc(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Pozycje podatku z terminem zeznania w okresie, jedna na jednostkę. Lata sprzed początku przepisów pomija się."""
    dzis = k.zegar.dzis()
    pozycje: list[Zobowiazanie] = []
    # Termin wypada 9 miesięcy po końcu roku, więc zeznanie za rok sprzed okresu może leżeć w okresie.
    for rok_numer in range(okres.od.year - 2, okres.do.year + 1):
        rok = Okres.rok(rok_numer)
        if rok.do < OD_ROKU_PODATKOWEGO:
            continue
        for rozliczenie in _roczne(k, rok, dzis).rozliczenia:
            if okres.od <= rozliczenie.termin.dzien <= okres.do:
                pozycje.append(_zobowiazanie(rozliczenie))
    return tuple(pozycje)


def _roczne(k: Kontekst, rok: Okres, dzis: date) -> _Roczne:
    jednostki = sorted(jednostki_cfc(k, rok), key=lambda j: j.id)
    wyniki: list[tuple[JednostkaCfc, Termin, Decimal | None, OpisOdmowy | None]] = []
    for jednostka in jednostki:
        termin = k.przepisy.termin(KLUCZ_TERMINU_ZEZNANIA, jednostka.rok.do)
        try:
            punkt = _numer_punktu(k, jednostka)
            if punkt is None:
                continue
            podatek = _obliczenie(k, jednostka, punkt).kwota("podatek").wartosc
            wyniki.append((jednostka, termin, podatek, None))
        except Odmowa as blad:
            wyniki.append((jednostka, termin, None, blad.opis()))
    przydzial, nadwyzka = _przydziel(
        _wplaty_roku(k, rok.od.year),
        tuple((j.id, podatek) for j, _, podatek, _ in wyniki if podatek is not None and podatek > 0),
    )
    rozliczenia: list[_Rozliczenie] = []
    for jednostka, termin, podatek, odmowa in wyniki:
        wplaty = przydzial.get(jednostka.id, ())
        zlozono = _zlozono(k, jednostka.id)
        if podatek is None:
            zostalo: Decimal | None = None
            zalatwiono: date | None = None
        else:
            zostalo = usluga_zaliczenie.stan_dlugu(k, podatek, termin.dzien, wplaty, dzis).pozostalo
            zalatwiono = _zalatwiono(podatek, zostalo, zlozono, wplaty)
        rozliczenia.append(
            _Rozliczenie(
                jednostka=jednostka,
                termin=termin,
                podatek=podatek,
                odmowa=odmowa,
                wplacono=sum((w.kwota for w in wplaty), Decimal(0)),
                zostalo=zostalo,
                zlozono=zlozono,
                zalatwiono=zalatwiono,
            ),
        )
    return _Roczne(tuple(rozliczenia), nadwyzka)


def _przydziel(
    wplaty: tuple[WplataNaDlug, ...], podatki: tuple[tuple[int, Decimal], ...],
) -> tuple[dict[int, tuple[WplataNaDlug, ...]], Decimal]:
    """Wpłaty w kolejności dnia i numeru idą do jednostek w kolejności numeru, każdej najwyżej do jej podatku.

    Zwraca przydział na jednostkę i nadwyżkę, czyli wpłaty, które nie weszły w żaden podatek.
    """
    pozostalo = [w.kwota for w in wplaty]
    kolejnosc = sorted(range(len(wplaty)), key=lambda i: (wplaty[i].dzien, i))
    przydzial: dict[int, tuple[WplataNaDlug, ...]] = {}
    for jednostka_id, podatek in podatki:
        potrzeba = podatek
        czesci: list[WplataNaDlug] = []
        for i in kolejnosc:
            if potrzeba <= 0:
                break
            if pozostalo[i] <= 0:
                continue
            wziete = min(pozostalo[i], potrzeba)
            czesci.append(WplataNaDlug(dzien=wplaty[i].dzien, kwota=wziete))
            pozostalo[i] -= wziete
            potrzeba -= wziete
        przydzial[jednostka_id] = tuple(czesci)
    return przydzial, sum(pozostalo, Decimal(0))


def _wplaty_roku(k: Kontekst, rok: int) -> tuple[WplataNaDlug, ...]:
    # Storno i stornowana wpłata się znoszą, tak jak przy podatku wpłacanym poza rachunkiem.
    wiersze = rdzen_zapisy.wplaty(k, RodzajWplaty.CIT_CFC, rok)
    stornujace = {w.koryguje_id for w in wiersze if w.rodzaj_zapisu is RodzajZapisu.STORNO}
    return tuple(
        WplataNaDlug(dzien=w.data, kwota=w.kwota)
        for w in wiersze
        if w.rodzaj_zapisu is not RodzajZapisu.STORNO and w.id not in stornujace
    )


def _zalatwiono(podatek: Decimal, zostalo: Decimal, zlozono: date | None, wplaty: tuple[WplataNaDlug, ...]) -> date | None:
    # Bez złożenia nic nie jest załatwione. Podatek zero załatwia samo złożenie, a inny dopiero pełna wpłata.
    if zlozono is None or zostalo != 0:
        return None
    if podatek == 0:
        return zlozono
    return max(zlozono, _dzien_pelnej_wplaty(podatek, wplaty))


def _dzien_pelnej_wplaty(podatek: Decimal, wplaty: tuple[WplataNaDlug, ...]) -> date:
    suma = Decimal(0)
    for wplata in sorted(wplaty, key=lambda w: w.dzien):
        suma += wplata.kwota
        if suma >= podatek:
            return wplata.dzien
    raise ValueError("Zostało zero, a wpłat nie starcza na podatek. To błąd programu.")


def _zlozono(k: Kontekst, jednostka_id: int) -> date | None:
    zlozone = tuple(
        z
        for z in rdzen_zlozenia.zlozenia(k, KanalZlozenia.URZAD, RODZAJ_ZEZNANIA, _okres(jednostka_id))
        if z.status is not StatusZlozenia.ODRZUCONE
    )
    return min((z.zlozono.date() for z in zlozone), default=None)


def _numer_punktu(k: Kontekst, jednostka: JednostkaCfc) -> int | None:
    # Status liczy się na koniec roku jednostki, tak jak w `usluga_cfc`. Jednostka poza CFC nie ma podatku CFC.
    obliczenie = policz(
        WYBOR_CFC, jednostka.status, cechy=k.firma.na_dzien(jednostka.rok.do), na_dzien=jednostka.rok.do, przepisy=k.przepisy,
    )
    if obliczenie.ustalenie("jest_cfc").wartosc is not True:
        return None
    punkt = obliczenie.ustalenie("punkt").wartosc
    if not isinstance(punkt, str) or not punkt.startswith("pkt "):
        raise ValueError("Jednostka kontrolowana bez punktu art. 24a ust. 3. To błąd programu.")
    return int(punkt.removeprefix("pkt "))


def _obliczenie(k: Kontekst, jednostka: JednostkaCfc, punkt: int) -> Obliczenie:
    return policz(
        WYBOR_PODATEK_CFC,
        _dane(k, jednostka, punkt),
        cechy=k.firma.na_dzien(jednostka.rok.do),
        na_dzien=jednostka.rok.do,
        przepisy=k.przepisy,
    )


def _dane(k: Kontekst, jednostka: JednostkaCfc, punkt: int) -> DanePodatkuCfc:
    s = jednostka.status
    t = jednostka.podatek
    return DanePodatkuCfc(
        panstwo=s.panstwo,
        punkt=punkt,
        dochod=s.dochod,
        aktywa_pasywne=s.aktywa_pasywne,
        udzial_w_zysku=t.udzial_w_zysku,
        dni_kontroli=t.dni_kontroli,
        dni_roku=t.dni_roku,
        liczba_podatnikow=t.liczba_podatnikow,
        udzial_wykazany=t.udzial_wykazany,
        udzial_dowiedziony=t.udzial_dowiedziony,
        dywidenda=t.dywidenda,
        dochod_ze_zbycia=t.dochod_ze_zbycia,
        nieodliczone_z_lat=_nieodliczone_z_lat(k, jednostka),
        podatek_zagraniczny=t.podatek_zagraniczny,
        podatek_jednostki_zaleznej=t.podatek_jednostki_zaleznej,
        koniec_roku=jednostka.rok.do,
        dochod_uwzgledniony_wczesniej=_dochod_uwzgledniony_wczesniej(k, jednostka),
    )


# Pkt 1 do 3 i 5 to przypadki ust. 3 pkt 1 do 3 i pkt 5, o których mowa w zdaniu drugim ust. 6a.
_PUNKTY_DOCHODU_W_PODSTAWIE = frozenset({1, 2, 3, 5})


def _dochod_uwzgledniony_wczesniej(k: Kontekst, jednostka: JednostkaCfc) -> bool:
    # Ta sama jednostka (nazwa i kraj) z wcześniejszego roku, której dochód wszedł do podstawy z pkt 1 do 3 albo 5.
    for wczesniejsza in baza_cfc.czynne_przed(k.conn, jednostka.nazwa, jednostka.kraj, jednostka.rok.do):
        if _numer_punktu(k, wczesniejsza) in _PUNKTY_DOCHODU_W_PODSTAWIE:
            return True
    return False


def _nieodliczone_z_lat(k: Kontekst, jednostka: JednostkaCfc) -> tuple[KwotaZLat, ...]:
    # Rok N czyta tylko wpisy po roku N-1, więc ponowne liczenie roku nie zależy od późniejszych zapisów.
    wpisy = rdzen_zapisy.kwoty_wpisane(k, RODZAJ_NIEODLICZONE, Okres.rok(jednostka.rok.do.year - 1))
    lata: dict[int, KwotaZLat] = {}
    for wpis in wpisy:
        rok_powstania, nazwa = _rozbij_kod(wpis.kod)
        if nazwa != jednostka.nazwa:
            continue
        if rok_powstania in lata:
            raise ValueError("Dwa wpisy tej samej kwoty CFC po tym samym roku. To błąd programu.")
        lata[rok_powstania] = KwotaZLat(rok_powstania=rok_powstania, kwota=wpis.kwota)
    return tuple(lata[rok] for rok in sorted(lata))


def _zobowiazanie(r: _Rozliczenie) -> Zobowiazanie:
    nazwa = f"Podatek od zagranicznej jednostki kontrolowanej {r.jednostka.nazwa}"
    if r.podatek is None:
        return Zobowiazanie(
            klucz=KLUCZ_ZOBOWIAZANIA,
            nazwa=nazwa,
            kwota=None,
            termin=r.termin,
            encja=ENCJA_ZOBOWIAZANIA,
            encja_id=str(r.jednostka.id),
            powod_braku_kwoty=r.odmowa,
        )
    return Zobowiazanie(
        klucz=KLUCZ_ZOBOWIAZANIA,
        nazwa=nazwa,
        kwota=r.podatek,
        termin=r.termin,
        encja=ENCJA_ZOBOWIAZANIA,
        encja_id=str(r.jednostka.id),
        zostalo=r.zostalo,
        zalatwiono=r.zalatwiono,
    )


def _okres(jednostka_id: int) -> str:
    # Każda jednostka ma własne zeznanie, więc okres złożenia to numer jednostki, nie rok.
    return f"cfc:{jednostka_id}"


def _kod_nieodliczonej(rok_powstania: int, nazwa: str) -> str:
    # Rok powstania idzie przed dwukropkiem, a nazwa jednostki za nim, więc każda nazwa, także z dwukropkiem, rozbija się jednoznacznie.
    return f"{rok_powstania}:{nazwa}"


def _rozbij_kod(kod: str) -> tuple[int, str]:
    rok, dwukropek, nazwa = kod.partition(":")
    if not dwukropek or not rok.isdigit():
        raise ValueError("Kod nieodliczonej kwoty CFC nie ma roku powstania. To błąd programu.")
    return int(rok), nazwa
