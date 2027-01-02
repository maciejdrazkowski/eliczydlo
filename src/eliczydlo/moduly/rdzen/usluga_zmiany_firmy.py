"""Lista zmian danych firmy i wycofanie ostatniej zmiany.

`usluga_firma.zmien_firme` zapisuje każdą zmianę jako oświadczenie `rdzen.zmiana_firmy`, a jej wartości trafiają
do ustawień firmy. Ta usługa czyta te oświadczenia i przywraca wartości sprzed zmiany przez `usluga_zapisy`.
Zgłoszenie liczy `usluga_firma.sprawdz_zmiane`, więc reguła terminu nie jest tu powtórzona. Wycofanie działa
w jednej transakcji.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.rdzen import baza_zapisy, usluga_firma, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_firma import SprawdzZmiane, ZmianaDanych
from eliczydlo.moduly.rdzen.dane_zmiany_firmy import (
    ListaZmian,
    PodgladWycofania,
    PokazZmiany,
    WierszZmiany,
    WycofajZmiane,
    WycofanaZmiana,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = ("rdzen.zmiana_nie_ostatnia", "rdzen.zmiany_nie_ma")

_OPERACJA_WYCOFANIA = "rdzen.firma_zmiane_wycofaj"
_NIE_PODANO = "nie podano"

# Rodzaje, które zapisuje `zmien_firme`. Tylko te mają ustawienia, do których wraca się przy wycofaniu.
_OBSLUGIWANE: tuple[ZmianaDanych, ...] = (
    ZmianaDanych.NAZWA_FIRMY,
    ZmianaDanych.ADRES,
    ZmianaDanych.KONTAKT,
    ZmianaDanych.PKD,
)


@dataclass(frozen=True, slots=True)
class _Zmiana:
    id: int
    od: date
    zmiana: ZmianaDanych
    poprzednia: str
    nowa: str
    gdzie: str
    termin: date | None
    ostatnia: bool


def _rodzaj(kod: str) -> ZmianaDanych | None:
    return next((zmiana for zmiana in _OBSLUGIWANE if zmiana.name == kod), None)


def _zmiany(k: Kontekst) -> tuple[_Zmiana, ...]:
    """Czynne zmiany od najnowszej. Pierwsza zmiana danego rodzaju na tej liście jest ostatnią."""
    oswiadczenia = sorted(
        (o for o in baza_zapisy.oswiadczenia_czynne(k.conn) if o.rodzaj == usluga_firma.RODZAJ_OSWIADCZENIA_ZMIANY),
        key=lambda o: (o.od, o.id),
        reverse=True,
    )
    wyniki: list[_Zmiana] = []
    widziane: set[ZmianaDanych] = set()
    for o in oswiadczenia:
        zmiana = _rodzaj(o.kod)
        if zmiana is None:
            continue
        dane: dict[str, str | None] = json.loads(o.wartosc)
        termin = dane.get("termin")
        wyniki.append(
            _Zmiana(
                id=o.id,
                od=o.od,
                zmiana=zmiana,
                poprzednia=dane.get("poprzednia") or "",
                nowa=dane.get("nowa") or "",
                gdzie=dane.get("gdzie") or "",
                termin=None if termin is None else date.fromisoformat(termin),
                ostatnia=zmiana not in widziane,
            )
        )
        widziane.add(zmiana)
    return tuple(wyniki)


def _kontakt(wartosc: str) -> tuple[str | None, str | None]:
    dane: dict[str, str | None] = json.loads(wartosc)
    return dane.get("email"), dane.get("telefon")


def _ustawienia(zmiana: ZmianaDanych, wartosc: str) -> tuple[tuple[str, str], ...]:
    """Klucze ustawień i ich wartości, które `zmien_firme` zapisuje dla tej zmiany. Pusty napis znaczy brak wartości."""
    match zmiana:
        case ZmianaDanych.NAZWA_FIRMY:
            return ((usluga_firma.KLUCZ_NAZWY, wartosc),)
        case ZmianaDanych.ADRES:
            return ((usluga_firma.KLUCZ_ADRESU, wartosc),)
        case ZmianaDanych.PKD:
            return ((usluga_firma.KLUCZ_PKD, wartosc),)
        case ZmianaDanych.KONTAKT:
            # Brak e-maila i telefonu zapisuje się pustym napisem, tak jak przy `zmien_firme`.
            email, telefon = _kontakt(wartosc)
            return ((usluga_firma.KLUCZ_EMAILU, email or ""), (usluga_firma.KLUCZ_TELEFONU, telefon or ""))
        case _:
            raise ValueError(f"Zmiana {zmiana.name} nie ma ustawienia do odtworzenia.")


def _opis(zmiana: ZmianaDanych, wartosc: str) -> str:
    if wartosc == "":
        return _NIE_PODANO
    match zmiana:
        case ZmianaDanych.NAZWA_FIRMY:
            return wartosc
        case ZmianaDanych.ADRES:
            adres = usluga_firma._adres_z_json(wartosc)
            return _NIE_PODANO if adres is None else usluga_firma._napis_adresu(adres)
        case ZmianaDanych.PKD:
            pkd = usluga_firma._pkd_z_json(wartosc)
            return _NIE_PODANO if pkd is None else ", ".join((pkd.glowny, *pkd.pozostale))
        case ZmianaDanych.KONTAKT:
            email, telefon = _kontakt(wartosc)
            return f"e-mail: {email or _NIE_PODANO}, telefon: {telefon or _NIE_PODANO}"
        case _:
            raise ValueError(f"Zmiana {zmiana.name} nie ma opisu wartości.")


def _zdanie(k: Kontekst, zmiana: _Zmiana) -> str:
    # Zdanie liczy się na dziś tak jak w `sprawdz_zmiane`. Gdzie i termin pochodzą z zapisu zmiany.
    return usluga_firma.sprawdz_zmiane(k, SprawdzZmiane(zmiana=zmiana.zmiana, dzien_zmiany=zmiana.od)).zdanie


def zmiany_firmy(k: Kontekst, p: PokazZmiany) -> ListaZmian:
    wiersze = tuple(
        WierszZmiany(
            id=zmiana.id,
            zmiana=zmiana.zmiana,
            od=zmiana.od,
            gdzie=zmiana.gdzie,
            termin=zmiana.termin,
            zdanie=_zdanie(k, zmiana),
            ostatnia=zmiana.ostatnia,
        )
        for zmiana in _zmiany(k)
    )
    return ListaZmian(wiersze=wiersze, uwagi=())


def _nie_ostatnia() -> Odmowa:
    return Odmowa(
        "rdzen.zmiana_nie_ostatnia",
        "Po tej zmianie zapisano już następną.",
        "Najpierw wycofaj późniejszą zmianę.",
        pole="zmiana_id",
    )


def _do_wycofania(k: Kontekst, zmiana_id: int) -> _Zmiana:
    wybrana = next((zmiana for zmiana in _zmiany(k) if zmiana.id == zmiana_id), None)
    if wybrana is None:
        raise Odmowa(
            "rdzen.zmiany_nie_ma",
            "Nie ma czynnej zmiany o tym numerze.",
            "Wybierz ją z listy.",
            pole="zmiana_id",
        )
    if not wybrana.ostatnia:
        raise _nie_ostatnia()
    # Ustawienie na dzień zmiany ma wartość, którą zapisała zmiana. Inna wartość znaczy, że coś zmieniło ją później.
    for klucz, wartosc in _ustawienia(wybrana.zmiana, wybrana.nowa):
        if (usluga_zapisy.ustawienie_na(k, klucz, wybrana.od) or "") != wartosc:
            raise _nie_ostatnia()
    return wybrana


def podglad_wycofaj_zmiane(k: Kontekst, p: WycofajZmiane) -> PodgladWycofania:
    zmiana = _do_wycofania(k, p.zmiana_id)
    usluga_zapisy._sprawdz_powod(p.powod)
    return PodgladWycofania(
        zmiana=zmiana.zmiana,
        od=zmiana.od,
        jest=_opis(zmiana.zmiana, zmiana.nowa),
        wroci=_opis(zmiana.zmiana, zmiana.poprzednia),
        skutki=(f"Dane firmy od {zmiana.od:%d.%m.%Y} wrócą do wartości sprzed zmiany.",),
    )


def wycofaj_zmiane(k: Kontekst, p: WycofajZmiane) -> WycofanaZmiana:
    zmiana = _do_wycofania(k, p.zmiana_id)
    usluga_zapisy._sprawdz_powod(p.powod)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, _OPERACJA_WYCOFANIA)
        for klucz, wartosc in _ustawienia(zmiana.zmiana, zmiana.poprzednia):
            usluga_zapisy.zmien_ustawienie(k, klucz, wartosc, zmiana.od)
        usluga_zapisy.cofnij_oswiadczenie(k, p.zmiana_id, p.powod)
    return WycofanaZmiana(id=p.zmiana_id, wroci=_opis(zmiana.zmiana, zmiana.poprzednia))
