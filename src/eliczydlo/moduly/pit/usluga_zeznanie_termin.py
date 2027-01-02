"""Usługa terminu i urzędu zeznania rocznego PIT: wyjazd z oświadczenia, liczenie terminu i urzędu, zapis wyjazdu.

Odczyty nic nie zapisują, zapis idzie tylko przez `zapisz_wyjazd`.
"""

from __future__ import annotations

import json
from datetime import date

from eliczydlo.moduly.pit.dane_termin import DaneTerminuZeznania, DaneUrzeduZeznania, Rezydencja, WyjazdPodatnika
from eliczydlo.moduly.pit.dostepnosc import dostepnosc_osoby
from eliczydlo.moduly.pit.osoba import osoba_podatnika
from eliczydlo.moduly.pit.reguly_termin import TERMIN_ZEZNANIA, URZAD_ZEZNANIA
from eliczydlo.moduly.rdzen import usluga_firma, usluga_osoby, usluga_zapisy
from eliczydlo.silnik.firma import Cechy, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres, dzien_przed
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Dostepnosc

# Wyjazd trzyma się w oświadczeniach rdzenia przy osobie. Kod `rok` to nazwa pola, a rok podaje okres.
RODZAJ_WYJAZDU = "pit.zeznanie_wyjazd"
KOD_WYJAZDU = "rok"
POWOD_ZMIANY_WYJAZDU = "Zmiana wyjazdu."


def termin(
    k: Kontekst, rok: int, wspolnik_id: str | None, zlozono: date | None, rezydencja: Rezydencja
) -> Obliczenie:
    dane = DaneTerminuZeznania(
        rok=rok,
        zlozono=zlozono,
        rezydencja=rezydencja,
        wyjazd=wyjazd_zeznania(k, rok, wspolnik_id),
    )
    return policz(
        TERMIN_ZEZNANIA,
        dane,
        cechy=_cechy(k, wspolnik_id, dzien_cech(k, wspolnik_id, rok)),
        na_dzien=date(rok + 1, 4, 30),
        przepisy=k.przepisy,
    )


def urzad(
    k: Kontekst,
    rok: int,
    wspolnik_id: str | None,
    dzien: date,
    rezydencja: Rezydencja,
    urzad_zagraniczny: str | None,
) -> str:
    osoba_id = osoba_podatnika(k, rok, wspolnik_id)
    wyjazd = wyjazd_zeznania(k, rok, wspolnik_id)
    dane = DaneUrzeduZeznania(
        rezydencja=rezydencja,
        urzad_w_dniu=_kod_urzedu(k, osoba_id, dzien),
        urzad_ostatni=None if wyjazd is None else _kod_urzedu(k, osoba_id, dzien_przed(wyjazd.dzien)),
        urzad_zagraniczny=urzad_zagraniczny,
    )
    obliczenie = policz(
        URZAD_ZEZNANIA,
        dane,
        cechy=_cechy(k, wspolnik_id, dzien_cech(k, wspolnik_id, rok)),
        na_dzien=date(rok + 1, 4, 30),
        przepisy=k.przepisy,
    )
    wartosc = obliczenie.ustalenie("urzad").wartosc
    if not isinstance(wartosc, str):
        raise ValueError("Ustalenie urzędu zeznania nie jest tekstem.")
    return wartosc


def wyjazd_zeznania(k: Kontekst, rok: int, wspolnik_id: str | None) -> WyjazdPodatnika | None:
    osoba_id = osoba_podatnika(k, rok, wspolnik_id)
    wpis = usluga_zapisy.oswiadczenie(k, RODZAJ_WYJAZDU, KOD_WYJAZDU, Okres.rok(rok), osoba_id)
    return None if wpis is None else _z_json(wpis.wartosc)


def zapisz_wyjazd(k: Kontekst, rok: int, wspolnik_id: str | None, wyjazd: WyjazdPodatnika) -> int:
    osoba_id = osoba_podatnika(k, rok, wspolnik_id)
    okres = Okres.rok(rok)
    with transakcja(k.conn):
        czynny = usluga_zapisy.oswiadczenie(k, RODZAJ_WYJAZDU, KOD_WYJAZDU, okres, osoba_id)
        if czynny is not None:
            # Dwie czynne odpowiedzi za rok dałyby niejednoznaczny odczyt, więc poprzednia cofa się w tej transakcji.
            usluga_zapisy.cofnij_oswiadczenie(k, czynny.id, POWOD_ZMIANY_WYJAZDU)
        return usluga_zapisy.zapisz_oswiadczenie(
            k, RODZAJ_WYJAZDU, KOD_WYJAZDU, okres, _do_json(wyjazd), k.zegar.dzis(), osoba_id
        )


def termin_platnosci_zeznania(k: Kontekst, okres: Okres) -> date | None:
    # Termin płatności rocznego PIT to ostatni dzień zeznania, a tylko cały rok kalendarzowy ma taki termin.
    if okres != Okres.rok(okres.od.year):
        return None
    # Rezydencji nie ma w zapisanych danych firmy, więc termin płatności liczy się dla podatnika z Polski.
    obliczenie = termin(k, okres.od.year, None, None, Rezydencja.POLSKA)
    wartosc = obliczenie.ustalenie("ostatni_dzien").wartosc
    if not isinstance(wartosc, date):
        raise ValueError("Ustalenie ostatniego dnia zeznania nie jest datą.")
    return wartosc


def dostepnosc_terminu(k: Kontekst, dzien: date) -> Dostepnosc:
    # Termin za rok liczy się z cech tego roku, a dzień operacji to 30 kwietnia roku następnego.
    # Gdy firma przeszła na ryczałt dopiero w roku następnym, cechy z dnia operacji zablokowałyby zeznanie za poprzedni rok.
    cechy = k.firma.na_dzien(dzien_cech(k, None, dzien.year - 1))
    return dostepnosc_osoby(TERMIN_ZEZNANIA, cechy, dzien)


def dzien_cech(k: Kontekst, wspolnik_id: str | None, rok: int) -> date:
    # Cechy bierze się z najwcześniejszego z trzech dni: koniec roku, koniec działalności firmy, koniec okna wspólnika.
    dni = [date(rok, 12, 31)]
    koniec_firmy = _koniec_dzialalnosci(k)
    if koniec_firmy is not None:
        dni.append(koniec_firmy)
    wspolnik = _wspolnik(k, wspolnik_id)
    if wspolnik is not None and wspolnik.okno.do is not None:
        dni.append(wspolnik.okno.do)
    return min(dni)


def _koniec_dzialalnosci(k: Kontekst) -> date | None:
    # Działalność kończy się dopiero, gdy każdy okres cech firmy ma koniec.
    konce = [okres.okno.do for okres in k.firma.okresy]
    if not konce or any(koniec is None for koniec in konce):
        return None
    return max(koniec for koniec in konce if koniec is not None)


def _wspolnik(k: Kontekst, wspolnik_id: str | None) -> Wspolnik | None:
    if wspolnik_id is None:
        return None
    return next((w for w in k.firma.wspolnicy if w.id == wspolnik_id), None)


def _cechy(k: Kontekst, wspolnik_id: str | None, dzien: date) -> Cechy:
    # Termin i urząd liczą się z cech osoby, więc dla wspólnika biorą formę i opodatkowanie z jego osoby.
    if wspolnik_id is None:
        return k.firma.na_dzien(dzien)
    return k.firma.cechy_wspolnika(wspolnik_id, dzien)


def _kod_urzedu(k: Kontekst, osoba_id: int | None, dzien: date) -> str | None:
    if osoba_id is None:
        urzad_jdg = usluga_firma.urzad_firmy(k, dzien)
        return None if urzad_jdg is None else urzad_jdg.kod
    # Wspólnik płaci w urzędzie swojej osoby, nigdy w urzędzie spółki.
    return usluga_osoby.osoba(k, osoba_id).kod_urzedu_skarbowego


def _do_json(wyjazd: WyjazdPodatnika) -> str:
    return json.dumps(
        {"dzien": wyjazd.dzien.isoformat(), "zwykly_termin_7a": wyjazd.zwykly_termin_7a},
        ensure_ascii=False,
        sort_keys=True,
    )


def _z_json(tekst: str) -> WyjazdPodatnika:
    dane: object = json.loads(tekst)
    if not isinstance(dane, dict):
        raise ValueError("Zapisany wyjazd nie jest obiektem JSON.")
    dzien = dane.get("dzien")
    zwykly = dane.get("zwykly_termin_7a")
    if not isinstance(dzien, str) or not isinstance(zwykly, bool):
        raise ValueError("Zapisany wyjazd ma złe pola.")
    return WyjazdPodatnika(dzien=date.fromisoformat(dzien), zwykly_termin_7a=zwykly)
