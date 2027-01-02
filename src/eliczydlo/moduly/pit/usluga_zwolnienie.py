"""Usługa zwolnienia z zaliczek: zapis odpowiedzi i utraty prawa oraz odczyt stanu roku.

Zapis i odczyt liczą tą samą regułą. Odmowa w trakcie zapisu cofa cały zapis, więc przy odmowie
w bazie nic nie zostaje.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_termin import Rezydencja
from eliczydlo.moduly.pit.dane_zapis_zwolnienia import (
    KOD_BRAK_ODPOWIEDZI,
    KOD_ETATY_PRZED,
    KOD_UTRATA_BEZ_ZWOLNIENIA,
    KOD_UTRATA_PRZED_ZWOLNIENIEM,
    StanZwolnienia,
    ZapiszUtrate,
    ZapiszZwolnienie,
)
from eliczydlo.moduly.pit.dane_zwolnienie import DaneUtraty, DaneZwolnieniaZZaliczek
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_ryczalt, brak_spolka
from eliczydlo.moduly.pit.reguly_zwolnienie import (
    OD as OD_REGULY,
)
from eliczydlo.moduly.pit.reguly_zwolnienie import (
    UTRATA_ZWOLNIENIA,
    ZWOLNIENIE_Z_ZALICZEK,
    brak_liniowy_zwolnienia,
)
from eliczydlo.moduly.pit.usluga_zeznanie_termin import termin as termin_zeznania
from eliczydlo.moduly.place.usluga_umowy import etaty as etaty_z_umow
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.usluga_firma import poczatek_dzialalnosci
from eliczydlo.moduly.rdzen.usluga_kurs import kurs_nbp
from eliczydlo.moduly.rdzen.usluga_osoby import osoba_wspolnika
from eliczydlo.silnik.firma import Cechy, Ksiega, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Brak

RODZAJ_ZWOLNIENIA = "pit.zwolnienie_zaliczek"
RODZAJ_UTRATY = "pit.zwolnienie_utrata"
KOD_ZLOZONO = "zlozono"
KOD_PIERWSZY_RAZ = "pierwszy_raz"
KOD_MALY_PRZEDSIEBIORCA = "maly_przedsiebiorca"
KOD_MAJATEK = "majatek"
KOD_PRZYCHOD_PRZED = "przychod_przed"
PREFIKS_ETATOW_PRZED = "etaty:"
KOD_DZIEN = "dzien"
KOD_LIKWIDACJA = "likwidacja_lub_upadlosc"
KOD_ZALEGLOSC = "zaleglosc"
KOD_PRZYCHOD_ROKU = "przychod_roku"
KOD_ETATY_NAJWYZSZE = "etaty_najwyzsze"
KOD_ETATY = "etaty"
_TAK = "tak"
_NIE = "nie"
_ZRODLO_UZYTKOWNIKA = "uzytkownik"
_POWOD_ZMIANY = "Zmiana danych zwolnienia z zaliczek."
# Program liczy od 2026 r. Wcześniejsze miesiące mają dane, których program nie czyta z ksiąg ani z umów.
_OD_PROGRAMU = date(2026, 1, 1)


def zapisz_zwolnienie(k: Kontekst, p: ZapiszZwolnienie) -> StanZwolnienia:
    dzien = date(p.rok, 12, 31)
    _sprawdz_forme(k, p.wspolnik_id, dzien)
    osoba_id = osoba_wspolnika(k, p.wspolnik_id)
    okres = Okres.rok(p.rok)
    przed = _przed_programem(_miesiace_zwolnienia(poczatek_dzialalnosci(k), p.rok))
    if p.etaty_przed is not None:
        miesiace = {wpis.miesiac for wpis in p.etaty_przed}
        if len(p.etaty_przed) != len(przed) or miesiace != set(przed):
            raise Odmowa(
                KOD_ETATY_PRZED,
                "Zatrudnienie trzeba podać za każdy miesiąc sprzed programu, bez powtórzeń.",
                "Wpisz etaty za brakujące miesiące.",
                pole="etaty_przed",
            )
    with transakcja(k.conn):
        if p.oswiadczenie is not None:
            _zastap_oswiadczenie(
                k, RODZAJ_ZWOLNIENIA, KOD_ZLOZONO, okres, p.oswiadczenie.isoformat(), p.oswiadczenie, osoba_id
            )
        if p.pierwszy_raz is not None:
            _zastap_oswiadczenie(
                k, RODZAJ_ZWOLNIENIA, KOD_PIERWSZY_RAZ, okres, _tak_nie(p.pierwszy_raz), None, osoba_id
            )
        if p.maly_przedsiebiorca is not None:
            _zastap_oswiadczenie(
                k, RODZAJ_ZWOLNIENIA, KOD_MALY_PRZEDSIEBIORCA, okres, _tak_nie(p.maly_przedsiebiorca), None, osoba_id
            )
        if p.majatek_rodziny is not None:
            _zastap_kwote(k, RODZAJ_ZWOLNIENIA, KOD_MAJATEK, okres, p.majatek_rodziny, osoba_id)
        if p.przychod_przed is not None:
            _zastap_kwote(k, RODZAJ_ZWOLNIENIA, KOD_PRZYCHOD_PRZED, okres, p.przychod_przed, osoba_id)
        if p.etaty_przed is not None:
            for wpis in p.etaty_przed:
                _zastap_oswiadczenie(
                    k, RODZAJ_ZWOLNIENIA, _kod_etatow(wpis.miesiac), wpis.miesiac, str(wpis.etaty), None, osoba_id
                )
        return zwolnienie_roku_podatnika(k, p.rok, p.wspolnik_id)


def zapisz_utrate(k: Kontekst, p: ZapiszUtrate) -> StanZwolnienia:
    osoba_id = osoba_wspolnika(k, p.wspolnik_id)
    okres = Okres.rok(p.rok_zwolnienia)
    if _tekst(k, RODZAJ_ZWOLNIENIA, KOD_ZLOZONO, okres, osoba_id) is None:
        raise Odmowa(
            KOD_UTRATA_BEZ_ZWOLNIENIA,
            "W tym roku nie zgłoszono zwolnienia z zaliczek.",
            "Sprawdź rok zwolnienia.",
            pole="rok_zwolnienia",
        )
    if p.dzien_utraty.year < p.rok_zwolnienia:
        raise Odmowa(
            KOD_UTRATA_PRZED_ZWOLNIENIEM,
            "Dzień utraty jest wcześniejszy niż rok zwolnienia.",
            "Popraw dzień.",
            pole="dzien_utraty",
        )
    with transakcja(k.conn):
        # Odpowiedzi utraty trzymają się roku zwolnienia, bo każda osoba ma jedną utratę na to zwolnienie.
        _zastap_oswiadczenie(
            k, RODZAJ_UTRATY, KOD_DZIEN, okres, p.dzien_utraty.isoformat(), p.dzien_utraty, osoba_id
        )
        _zastap_oswiadczenie(
            k, RODZAJ_UTRATY, KOD_LIKWIDACJA, okres, _tak_nie(p.likwidacja_lub_upadlosc), None, osoba_id
        )
        _zastap_oswiadczenie(k, RODZAJ_UTRATY, KOD_ZALEGLOSC, okres, _tak_nie(p.zaleglosc), None, osoba_id)
        if p.przychod_roku is not None:
            _zastap_kwote(k, RODZAJ_UTRATY, KOD_PRZYCHOD_ROKU, okres, p.przychod_roku, osoba_id)
        if p.etaty_najwyzsze is not None:
            _zastap_kwote(k, RODZAJ_UTRATY, KOD_ETATY_NAJWYZSZE, okres, p.etaty_najwyzsze, osoba_id)
        if p.etaty is not None:
            _zastap_kwote(k, RODZAJ_UTRATY, KOD_ETATY, okres, p.etaty, osoba_id)
        return zwolnienie_roku_podatnika(k, p.rok_zwolnienia, p.wspolnik_id)


def zwolnienie_roku_podatnika(k: Kontekst, rok: int, wspolnik_id: str | None) -> StanZwolnienia:
    osoba_id = osoba_wspolnika(k, wspolnik_id)
    okres = Okres.rok(rok)
    zlozono = _data(k, RODZAJ_ZWOLNIENIA, KOD_ZLOZONO, okres, osoba_id)
    if zlozono is None:
        # Brak oświadczenia to zwykła zaliczka, a nie odpowiedź „nie”, więc nic się nie liczy.
        return StanZwolnienia(rok=rok, zgloszone=False, obliczenie=None, utrata=None)
    dzien = date(rok, 12, 31)
    dane = _dane_zwolnienia(k, rok, wspolnik_id, osoba_id, zlozono)
    obliczenie = policz(
        ZWOLNIENIE_Z_ZALICZEK, dane, cechy=_cechy(k, wspolnik_id, dzien), na_dzien=dzien, przepisy=k.przepisy
    )
    return StanZwolnienia(
        rok=rok,
        zgloszone=True,
        obliczenie=obliczenie,
        utrata=_stan_utraty(k, rok, wspolnik_id, osoba_id),
    )


def _sprawdz_forme(k: Kontekst, wspolnik_id: str | None, dzien: date) -> None:
    match _cechy(k, wspolnik_id, dzien).opodatkowanie:
        case Opodatkowanie.SKALA:
            return
        case Opodatkowanie.LINIOWY:
            # Liniowy płaci zaliczki według własnych zasad, więc zwolnienia nie zapisuje się nawet przed liczeniem.
            raise _odmowa_z_brak(brak_liniowy_zwolnienia(OD_REGULY))
        case Opodatkowanie.RYCZALT:
            raise _odmowa_z_brak(brak_ryczalt(dzien))
        case Opodatkowanie.CIT | Opodatkowanie.CIT_ESTONSKI:
            raise _odmowa_z_brak(brak_nie_osoba(dzien))
        case Opodatkowanie.U_WSPOLNIKOW:
            # Zwolnienie należy do wspólnika, więc bez wspólnika spółka cywilna nie ma czego zapisać.
            if wspolnik_id is None:
                raise _odmowa_z_brak(brak_spolka(dzien))
        case _ as nieznana:
            assert_never(nieznana)


def _dane_zwolnienia(
    k: Kontekst, rok: int, wspolnik_id: str | None, osoba_id: int | None, zlozono: date
) -> DaneZwolnieniaZZaliczek:
    r0 = poczatek_dzialalnosci(k)
    okres = Okres.rok(rok)
    miesiace = _miesiace_zwolnienia(r0, rok)
    przed = _przed_programem(miesiace)
    program = _od_programu(miesiace)
    etaty = tuple(_etaty_przed(k, miesiac, osoba_id) for miesiac in przed)
    przychod = Decimal(0)
    if przed:
        przychod += _wymagana_kwota(k, RODZAJ_ZWOLNIENIA, KOD_PRZYCHOD_PRZED, okres, osoba_id, "przychod_przed")
    if program:
        zakres = Okres(program[0].od, program[-1].do)
        etaty = (*etaty, *etaty_z_umow(k, zakres))
        przychod += _przychod_ksiegi(k, zakres, wspolnik_id)
    return DaneZwolnieniaZZaliczek(
        rok=rok,
        rozpoczecie=r0,
        pierwszy_raz=_odpowiedz(k, RODZAJ_ZWOLNIENIA, KOD_PIERWSZY_RAZ, okres, osoba_id, KOD_PIERWSZY_RAZ),
        przychod=przychod,
        miesiace=len(miesiace),
        kurs_przychodu=_kurs_eur(k, date(r0.year - 1, 12, 31)),
        maly_przedsiebiorca=_odpowiedz(
            k, RODZAJ_ZWOLNIENIA, KOD_MALY_PRZEDSIEBIORCA, okres, osoba_id, KOD_MALY_PRZEDSIEBIORCA
        ),
        etaty=etaty,
        majatek_rodziny=_wymagana_kwota(k, RODZAJ_ZWOLNIENIA, KOD_MAJATEK, okres, osoba_id, KOD_MAJATEK),
        kurs_majatku=_kurs_eur(k, date(rok - 1, 12, 31)),
        oswiadczenie=zlozono,
    )


def _stan_utraty(k: Kontekst, rok: int, wspolnik_id: str | None, osoba_id: int | None) -> Obliczenie | None:
    okres = Okres.rok(rok)
    dzien = _data(k, RODZAJ_UTRATY, KOD_DZIEN, okres, osoba_id)
    if dzien is None:
        return None
    przychod = _przychod_roku(k, rok, wspolnik_id, osoba_id)
    dane = DaneUtraty(
        dzien_utraty=dzien,
        rok_zwolnienia=rok,
        termin_zeznania_roku=_termin_zeznania(k, rok, wspolnik_id),
        termin_zeznania_nastepnego=_termin_zeznania(k, rok + 1, wspolnik_id),
        likwidacja_lub_upadlosc=_odpowiedz(
            k, RODZAJ_UTRATY, KOD_LIKWIDACJA, okres, osoba_id, KOD_LIKWIDACJA
        ),
        przychod=przychod,
        miesiace=None if przychod is None else _miesiace_dzialalnosci(poczatek_dzialalnosci(k), rok),
        kurs=None if przychod is None else _kurs_eur(k, date(rok - 1, 12, 31)),
        etaty_najwyzsze=_etaty_najwyzsze(k, rok, dzien, osoba_id),
        etaty=_etaty_biezace(k, rok, dzien, osoba_id),
        zaleglosc=_odpowiedz(k, RODZAJ_UTRATY, KOD_ZALEGLOSC, okres, osoba_id, KOD_ZALEGLOSC),
    )
    return policz(
        UTRATA_ZWOLNIENIA,
        dane,
        cechy=_cechy(k, wspolnik_id, dzien),
        na_dzien=date(dzien.year, 12, 31),
        przepisy=k.przepisy,
    )


def _przychod_roku(k: Kontekst, rok: int, wspolnik_id: str | None, osoba_id: int | None) -> Decimal | None:
    okres = Okres.rok(rok)
    zapisany = usluga_zapisy.kwota_wpisana(k, RODZAJ_UTRATY, KOD_PRZYCHOD_ROKU, okres, osoba_id)
    if zapisany is not None:
        return zapisany
    if k.zegar.dzis() <= date(rok, 12, 31):
        # Przychód znany dopiero po zamknięciu roku, więc w trwającym roku powód utraty po prostu nie działa.
        return None
    if rok < _OD_PROGRAMU.year:
        raise _brak("przychod_roku")
    return _przychod_ksiegi(k, okres, wspolnik_id)


def _etaty_najwyzsze(k: Kontekst, rok: int, dzien: date, osoba_id: int | None) -> Decimal:
    zapisany = usluga_zapisy.kwota_wpisana(k, RODZAJ_UTRATY, KOD_ETATY_NAJWYZSZE, Okres.rok(rok), osoba_id)
    if zapisany is not None:
        return zapisany
    poprzedni = dzien.year - 1
    if poprzedni < _OD_PROGRAMU.year:
        raise _brak("etaty_najwyzsze")
    return max(etaty_z_umow(k, Okres.rok(poprzedni)), default=Decimal(0))


def _etaty_biezace(k: Kontekst, rok: int, dzien: date, osoba_id: int | None) -> Decimal:
    zapisany = usluga_zapisy.kwota_wpisana(k, RODZAJ_UTRATY, KOD_ETATY, Okres.rok(rok), osoba_id)
    if zapisany is not None:
        return zapisany
    if dzien.year < _OD_PROGRAMU.year:
        raise _brak("etaty")
    return sum(etaty_z_umow(k, Okres.miesiac(dzien.year, dzien.month)), Decimal(0))


def _etaty_przed(k: Kontekst, miesiac: Okres, osoba_id: int | None) -> Decimal:
    wartosc = _tekst(k, RODZAJ_ZWOLNIENIA, _kod_etatow(miesiac), miesiac, osoba_id)
    if wartosc is None:
        raise _brak("etaty_przed")
    return Decimal(wartosc)


def _przychod_ksiegi(k: Kontekst, okres: Okres, wspolnik_id: str | None) -> Decimal:
    return _przychod_wedlug_udzialu(k, wspolnik_id, _przychody_dni(k, okres, wspolnik_id))


def _przychody_dni(k: Kontekst, okres: Okres, wspolnik_id: str | None) -> tuple[tuple[date, Decimal], ...]:
    # Księgi importuje się dopiero tutaj, bo usługi ksiąg wołają pit i odwrotny import zamknąłby cykl.
    match _cechy(k, wspolnik_id, okres.do).ksiega:
        case Ksiega.KPIR:
            from eliczydlo.moduly.kpir import usluga as usluga_kpir

            dni = usluga_kpir.przychody_dni(k, okres)
        case Ksiega.KSIEGI_RACHUNKOWE:
            from eliczydlo.moduly.ksiegi import usluga_podatek

            dni = usluga_podatek.przychody_dni(k, okres)
        case Ksiega.EWIDENCJA_RYCZALTU:
            raise _odmowa_z_brak(brak_ryczalt(okres.do))
        case _ as nieznana:
            assert_never(nieznana)
    return tuple((przychod.dzien, przychod.kwota) for przychod in dni)


def _przychod_wedlug_udzialu(
    k: Kontekst, wspolnik_id: str | None, dni: tuple[tuple[date, Decimal], ...]
) -> Decimal:
    # Każdy przychód mnoży się przez udział z okna wspólnika obejmującego jego dzień, bo udział mógł się zmienić w roku.
    suma = Decimal(0)
    for dzien, kwota in dni:
        licznik, mianownik = _udzial(k, wspolnik_id, dzien)
        suma += kwota * licznik / mianownik
    return suma


def _udzial(k: Kontekst, wspolnik_id: str | None, dzien: date) -> tuple[int, int]:
    if wspolnik_id is None:
        return 1, 1
    wspolnik = next((w for w in k.firma.wspolnicy if w.id == wspolnik_id and w.okno.zawiera(dzien)), None)
    if wspolnik is None:
        raise Odmowa(
            "firma.brak_wspolnika",
            f"Brak wspólnika {wspolnik_id} na dzień {dzien:%d.%m.%Y}.",
            "Dopisz wspólnika, którego okres obejmuje ten dzień.",
        )
    return wspolnik.udzial_licznik, wspolnik.udzial_mianownik


def _miesiace_zwolnienia(r0: date, rok: int) -> tuple[Okres, ...]:
    # Od miesiąca rozpoczęcia do końca roku poprzedniego, z pełnymi miesiącami kalendarzowymi.
    koniec = date(rok - 1, 12, 31)
    if r0 > koniec:
        return ()
    return Okres(date(r0.year, r0.month, 1), koniec).miesiace()


def _miesiace_dzialalnosci(r0: date, rok: int) -> int:
    if r0.year > rok:
        return 0
    if r0.year < rok:
        return 12
    return 13 - r0.month


def _przed_programem(miesiace: tuple[Okres, ...]) -> tuple[Okres, ...]:
    return tuple(miesiac for miesiac in miesiace if miesiac.do < _OD_PROGRAMU)


def _od_programu(miesiace: tuple[Okres, ...]) -> tuple[Okres, ...]:
    return tuple(miesiac for miesiac in miesiace if miesiac.od >= _OD_PROGRAMU)


def _kod_etatow(miesiac: Okres) -> str:
    return f"{PREFIKS_ETATOW_PRZED}{miesiac.od:%Y-%m}"


def _cechy(k: Kontekst, wspolnik_id: str | None, dzien: date) -> Cechy:
    if wspolnik_id is None:
        return k.firma.na_dzien(dzien)
    return k.firma.cechy_wspolnika(wspolnik_id, dzien)


def _termin_zeznania(k: Kontekst, rok: int, wspolnik_id: str | None) -> date:
    wartosc = termin_zeznania(k, rok, wspolnik_id, None, Rezydencja.POLSKA).ustalenie("ostatni_dzien").wartosc
    if not isinstance(wartosc, date):
        raise ValueError("Ustalenie ostatniego dnia zeznania nie jest datą.")
    return wartosc


def _kurs_eur(k: Kontekst, dzien: date) -> Decimal:
    return kurs_nbp(k, "EUR", dzien).kurs


def _tekst(k: Kontekst, rodzaj: str, kod: str, okres: Okres, osoba_id: int | None) -> str | None:
    wpis = usluga_zapisy.oswiadczenie(k, rodzaj, kod, okres, osoba_id)
    return None if wpis is None else wpis.wartosc


def _data(k: Kontekst, rodzaj: str, kod: str, okres: Okres, osoba_id: int | None) -> date | None:
    wartosc = _tekst(k, rodzaj, kod, okres, osoba_id)
    return None if wartosc is None else date.fromisoformat(wartosc)


def _odpowiedz(k: Kontekst, rodzaj: str, kod: str, okres: Okres, osoba_id: int | None, pole: str) -> bool:
    # Brak wpisu to brak odpowiedzi, a nie „nie”, więc program nie liczy z domysłu.
    wartosc = _tekst(k, rodzaj, kod, okres, osoba_id)
    if wartosc is None:
        raise _brak(pole)
    if wartosc == _TAK:
        return True
    if wartosc == _NIE:
        return False
    raise ValueError(f"Nieznana odpowiedź w polu {pole}: {wartosc}.")


def _wymagana_kwota(
    k: Kontekst, rodzaj: str, kod: str, okres: Okres, osoba_id: int | None, pole: str
) -> Decimal:
    kwota = usluga_zapisy.kwota_wpisana(k, rodzaj, kod, okres, osoba_id)
    if kwota is None:
        raise _brak(pole)
    return kwota


def _zastap_oswiadczenie(
    k: Kontekst,
    rodzaj: str,
    kod: str,
    okres: Okres,
    wartosc: str,
    data_oswiadczenia: date | None,
    osoba_id: int | None,
) -> None:
    # Dwie czynne odpowiedzi na ten sam kod i okres dałyby niejednoznaczny odczyt, więc poprzednia cofa się tutaj.
    czynne = usluga_zapisy.oswiadczenie(k, rodzaj, kod, okres, osoba_id)
    if czynne is not None:
        usluga_zapisy.cofnij_oswiadczenie(k, czynne.id, _POWOD_ZMIANY)
    usluga_zapisy.zapisz_oswiadczenie(k, rodzaj, kod, okres, wartosc, data_oswiadczenia, osoba_id)


def _zastap_kwote(k: Kontekst, rodzaj: str, kod: str, okres: Okres, kwota: Decimal, osoba_id: int | None) -> None:
    for wpis in usluga_zapisy.kwoty_wpisane(k, rodzaj, okres, osoba_id):
        if wpis.kod == kod and wpis.okres == okres:
            usluga_zapisy.cofnij_kwote(k, wpis.id, _POWOD_ZMIANY)
    usluga_zapisy.wpisz_kwote(k, rodzaj, kod, okres, kwota, _ZRODLO_UZYTKOWNIKA, osoba_id)


def _tak_nie(wartosc: bool) -> str:
    return _TAK if wartosc else _NIE


def _brak(pole: str) -> Odmowa:
    return Odmowa(
        KOD_BRAK_ODPOWIEDZI,
        f"Do zwolnienia z zaliczek brakuje odpowiedzi: {pole}.",
        "Uzupełnij dane zwolnienia.",
        pole=pole,
    )


def _odmowa_z_brak(brak: Brak) -> Odmowa:
    return Odmowa(brak.kod, brak.komunikat, brak.co_dalej, przepisy=brak.przepisy)
