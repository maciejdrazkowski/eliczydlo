"""Zobowiązania ryczałtu: oświadczenie o ryczałcie, oświadczenie małżonków i wpis do ewidencji za każdy miesiąc.

Terminy liczą reguły `reguly_oswiadczenia` i `reguly_przychod`. Usługa wybiera, które pozycje w ogóle są,
a zdarzenie, od którego liczy się termin, bierze z ewidencji i z ustaleń najmu. Załatwienie bierze z rdzenia.
"""

from __future__ import annotations

from datetime import date, timedelta

from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_osoby
from eliczydlo.moduly.rdzen import usluga_zamkniecie as rdzen_zamkniecie
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_terminy import (
    ENCJA_MIESIAC,
    ENCJA_NAJEM,
    ENCJA_ROK,
    KLUCZ_OSWIADCZENIA,
    KLUCZ_OSWIADCZENIA_MALZONKOW,
    KLUCZ_WPISU,
    KOD_RYCZALTU,
    NAZWA_OSWIADCZENIA,
    NAZWA_OSWIADCZENIA_MALZONKOW,
    RODZAJ_FORMY,
    WARTOSCI_CALOSCI_NAJMU,
    OknoRyczaltu,
)
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu, RodzajZapisu
from eliczydlo.moduly.ryczalt.dane_oswiadczenia import DaneOswiadczenia, RodzajOswiadczenia
from eliczydlo.moduly.ryczalt.dane_odczyt import PokazEwidencje, WierszEwidencji
from eliczydlo.moduly.ryczalt.dane_przychod import DaneTerminuWpisu
from eliczydlo.moduly.ryczalt.reguly_oswiadczenia import TERMIN_OSWIADCZENIA
from eliczydlo.moduly.ryczalt.reguly_przychod import TERMIN_WPISU
from eliczydlo.moduly.ryczalt.usluga_odczyt import ewidencja
from eliczydlo.moduly.ryczalt.usluga_ustalenia import RODZAJ_NAJMU
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

# Ewidencję ryczałtu zamyka się pod tym kodem księgi.
KSIEGA_EWIDENCJI = "ryczalt"
JEDEN_DZIEN = timedelta(days=1)


def zobowiazania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    return (
        *_oswiadczenia_ryczaltu(k, okres),
        *_oswiadczenia_malzonkow(k, okres),
        *_wpisy_ewidencji(k, okres),
    )


def _oswiadczenia_ryczaltu(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wynik: list[Zobowiazanie] = []
    for okna in _okna_wg_osob(k, okres).values():
        for poczatek in _poczatki_ryczaltu(okna):
            if not okres.od.year <= poczatek.od.year <= okres.do.year:
                continue
            przychod = _pierwszy_przychod(k, ZrodloPrzychodu.DZIALALNOSC, poczatek.od, poczatek.do)
            # Okno bez wpisu działalności nie ma zobowiązania, a dzień przed początkiem reguły nie ma terminu.
            if przychod is None or przychod < TERMIN_OSWIADCZENIA.od:
                continue
            cechy = _cechy(k, poczatek.wspolnik_id, przychod)
            termin = _termin(
                policz(
                    TERMIN_OSWIADCZENIA,
                    DaneOswiadczenia(
                        rodzaj=RodzajOswiadczenia.RYCZALT, pierwszy_przychod=przychod, zlozono=None, rozpoczyna=True
                    ),
                    cechy=cechy,
                    na_dzien=przychod,
                    przepisy=k.przepisy,
                ),
                "termin",
            )
            if not okres.od <= termin.dzien <= okres.do:
                continue
            rok = poczatek.od.year
            encja_id = str(rok) if poczatek.osoba_id is None else f"{rok}/{poczatek.osoba_id}"
            wynik.append(
                Zobowiazanie(
                    klucz=KLUCZ_OSWIADCZENIA,
                    nazwa=NAZWA_OSWIADCZENIA,
                    kwota=None,
                    termin=termin,
                    encja=ENCJA_ROK,
                    encja_id=encja_id,
                    zalatwiono=_zlozono_forme(k, rok, poczatek.osoba_id),
                )
            )
    return tuple(wynik)


def _okna_wg_osob(k: Kontekst, okres: Okres) -> dict[int | None, list[OknoRyczaltu]]:
    # Firma JDG ma jedną grupę pod kluczem `None`. Spółka ma grupę na każdą osobę, bo okna liczy się na osobę.
    grupy: dict[int | None, list[OknoRyczaltu]] = {
        None: [
            OknoRyczaltu(
                osoba_id=None,
                wspolnik_id=None,
                od=cecha.okno.od,
                do=cecha.okno.do,
                ryczalt=cecha.cechy.opodatkowanie is Opodatkowanie.RYCZALT,
            )
            for cecha in k.firma.okresy
            if cecha.cechy.forma is Forma.JDG
        ]
    }
    osoby: set[int] = set()
    for wspolnik in k.firma.wspolnicy:
        osoba = rdzen_osoby.osoba_wspolnika(k, wspolnik.id)
        if osoba is not None:
            osoby.add(osoba)
    for osoba in sorted(osoby):
        okna: dict[tuple[str, date], OknoRyczaltu] = {}
        # Okno zaczęte rok wcześniej też wchodzi, bo to ono zamyka poprzedni ciąg ryczałtu.
        for rok in range(okres.od.year - 1, okres.do.year + 1):
            for wiersz in rdzen_osoby.okna_osoby(k, osoba, rok):
                okna[(wiersz.id, wiersz.od)] = OknoRyczaltu(
                    osoba_id=osoba,
                    wspolnik_id=wiersz.id,
                    od=wiersz.od,
                    do=wiersz.do,
                    ryczalt=wiersz.forma is Opodatkowanie.RYCZALT,
                )
        grupy[osoba] = list(okna.values())
    return grupy


def _poczatki_ryczaltu(okna: list[OknoRyczaltu]) -> list[OknoRyczaltu]:
    """Okna, w których zaczyna się ciąg ryczałtu. Sąsiednie okna ryczałtu to jeden ciąg, więc nie dają nowego oświadczenia."""
    poczatki: list[OknoRyczaltu] = []
    w_ciagu = False
    koniec: date | None = None
    for okno in sorted(okna, key=lambda o: o.od):
        if not okno.ryczalt:
            w_ciagu = False
            continue
        ciagly = w_ciagu and (koniec is None or koniec >= okno.od - JEDEN_DZIEN)
        if not ciagly:
            poczatki.append(okno)
        w_ciagu = True
        koniec = okno.do
    return poczatki


def _pierwszy_przychod(
    k: Kontekst, zrodlo: ZrodloPrzychodu, od: date, do: date | None
) -> date | None:
    """Najwcześniejszy czynny wpis zrodła od `od`. Szukamy w roku początku i w następnym, nie dalej."""
    koniec = date(od.year + 1, 12, 31) if do is None else min(do, date(od.year + 1, 12, 31))
    wiersze = ewidencja(k, PokazEwidencje(Okres(od, koniec))).wiersze
    daty = [w.data_uzyskania for w in wiersze if _czynny_przychod(w, zrodlo) and w.data_uzyskania >= od]
    return min(daty, default=None)


def _czynny_przychod(w: WierszEwidencji, zrodlo: ZrodloPrzychodu) -> bool:
    return (
        w.zrodlo is zrodlo
        and w.rodzaj_wpisu is RodzajWpisu.PRZYCHOD
        and not w.wycofany
        and w.rodzaj_zapisu is not RodzajZapisu.STORNO
    )


def _zlozono_forme(k: Kontekst, rok: int, osoba_id: int | None) -> date | None:
    """Data czynnego oświadczenia o ryczałcie za rok tej osoby, a `None`, gdy go nie ma."""
    daty = [
        wpis.data_oswiadczenia
        for wpis in rdzen_zapisy.oswiadczenia(k, RODZAJ_FORMY, Okres.rok(rok))
        if wpis.kod == KOD_RYCZALTU and wpis.osoba_id == osoba_id and wpis.data_oswiadczenia is not None
    ]
    return min(daty, default=None)


def _oswiadczenia_malzonkow(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wynik: list[Zobowiazanie] = []
    okres_lat = Okres(date(okres.od.year, 1, 1), date(okres.do.year, 12, 31))
    for ustalenie in rdzen_zapisy.oswiadczenia(k, RODZAJ_NAJMU, okres_lat):
        # Pozycja jest tylko dla ustalenia CALOSC_* z początkiem w roku, w którym leży okres.
        if ustalenie.wartosc not in WARTOSCI_CALOSCI_NAJMU or not okres.od.year <= ustalenie.od.year <= okres.do.year:
            continue
        rok = ustalenie.od.year
        przychod = _pierwszy_przychod(k, ZrodloPrzychodu.NAJEM_PRYWATNY, ustalenie.od, date(rok, 12, 31))
        if przychod is None or przychod < TERMIN_OSWIADCZENIA.od:
            continue
        cechy = k.firma.na_dzien(przychod)
        # Formy, które nie mają oświadczenia małżonków (spółka), odpadają tu, a nie w terminie.
        if TERMIN_OSWIADCZENIA.dostepnosc(cechy, przychod).stan is not Stan.LICZY:
            continue
        termin = _termin(
            policz(
                TERMIN_OSWIADCZENIA,
                DaneOswiadczenia(
                    rodzaj=RodzajOswiadczenia.MALZONKOWIE, pierwszy_przychod=przychod, zlozono=None, rozpoczyna=False
                ),
                cechy=cechy,
                na_dzien=przychod,
                przepisy=k.przepisy,
            ),
            "termin",
        )
        if not okres.od <= termin.dzien <= okres.do:
            continue
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_OSWIADCZENIA_MALZONKOW,
                nazwa=NAZWA_OSWIADCZENIA_MALZONKOW,
                kwota=None,
                termin=termin,
                encja=ENCJA_NAJEM,
                encja_id=str(rok),
                zalatwiono=ustalenie.data_oswiadczenia,
            )
        )
    return tuple(wynik)


def _wpisy_ewidencji(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wynik: list[Zobowiazanie] = []
    for miesiac, dzien, cechy in _miesiace_z_ewidencja(k, okres):
        if dzien < TERMIN_WPISU.od:
            continue
        # Data wpisu nie zmienia terminu, a ustalenie `w_terminie` tu nie jest potrzebne, więc daje się dzień miesiąca.
        termin = _termin(
            policz(
                TERMIN_WPISU,
                DaneTerminuWpisu(data_uzyskania=miesiac.od, data_wpisu=miesiac.od),
                cechy=cechy,
                na_dzien=dzien,
                przepisy=k.przepisy,
            ),
            KLUCZ_WPISU,
        )
        if not okres.od <= termin.dzien <= okres.do:
            continue
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_WPISU,
                nazwa=f"Wpis przychodów do ewidencji za {miesiac.od:%m.%Y}",
                kwota=None,
                termin=termin,
                encja=ENCJA_MIESIAC,
                encja_id=f"{miesiac.od:%Y-%m}",
                zalatwiono=_zamknieto(k, miesiac),
            )
        )
    return tuple(wynik)


def _miesiace_z_ewidencja(k: Kontekst, okres: Okres) -> list[tuple[Okres, date, Cechy]]:
    """Miesiące z ewidencją ryczałtu w firmie, od miesiąca przed okresem, z dniem i cechami pierwszej części."""
    przed = okres.od.replace(day=1) - JEDEN_DZIEN
    zakres = Okres(przed.replace(day=1), okres.do)
    wg_poczatku: dict[date, tuple[Okres, date, Cechy]] = {}
    for cecha in sorted(k.firma.okresy, key=lambda c: c.okno.od):
        if cecha.cechy.ksiega is not Ksiega.EWIDENCJA_RYCZALTU:
            continue
        czesc = zakres.przytnij(cecha.okno)
        if czesc is None:
            continue
        for czesc_miesiaca in czesc.miesiace():
            # Miesiąc dzieli się między okresy firmy, więc bierze się pierwszy z nich. Zamknięcie liczy się za cały miesiąc.
            miesiac = Okres.miesiac(czesc_miesiaca.od.year, czesc_miesiaca.od.month)
            wg_poczatku.setdefault(miesiac.od, (miesiac, czesc_miesiaca.od, cecha.cechy))
    return [(miesiac, dzien, cechy) for miesiac, dzien, cechy in wg_poczatku.values()]


def _zamknieto(k: Kontekst, miesiac: Okres) -> date | None:
    """Dzień czynnego zamknięcia tego miesiąca w ewidencji ryczałtu, a `None`, gdy go nie ma."""
    zamkniecia = [z for z in rdzen_zamkniecie.zamkniecia(k, KSIEGA_EWIDENCJI, miesiac) if z.okres == miesiac]
    if not zamkniecia:
        return None
    return max(z.utworzono for z in zamkniecia).astimezone(WARSZAWA).date()


def _cechy(k: Kontekst, wspolnik_id: str | None, dzien: date) -> Cechy:
    if wspolnik_id is None:
        return k.firma.na_dzien(dzien)
    return k.firma.cechy_wspolnika(wspolnik_id, dzien)


def _termin(obliczenie: Obliczenie, klucz: str) -> Termin:
    termin = obliczenie.termin(klucz)
    # Reguła terminu zawsze zapisuje swój termin, więc brak jest błędem programu.
    assert termin is not None, f"Reguła nie zapisała terminu {klucz}."
    return termin
