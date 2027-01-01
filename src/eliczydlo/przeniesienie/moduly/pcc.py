"""Przeniesienie czynności cywilnoprawnych z modułu pcc.

Stara tabela `czynnosc_cywilnoprawna` ma tylko czynności, których nie cofnięto, bo cofnięcie było DELETE.
Treść cofniętej czynności zostaje w dzienniku, w `dane_przed` wpisu `czynnosc_cywilnoprawna.wycofaj`.
Taka czynność wchodzi jako wiersz z tym samym numerem, a jej cofnięcie jako drugi wiersz z `cofa_id`,
tak jak w nowym programie. Żaden z nich nie ma obliczenia, więc podatek i termin zostają puste.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.pcc.usluga import ZDANIE_PRZENIESIONEJ
from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.budowa import CO_DALEJ_OBCY_PODMIOT
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.wartosci import wiersz_starej
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc

TABELA = "czynnosc_cywilnoprawna"
TABELA_DZIENNIKA = "dziennik_zdarzen"
OPERACJA_ZAPISU = "czynnosc_cywilnoprawna.zapisz"
OPERACJA_WYCOFANIA = "czynnosc_cywilnoprawna.wycofaj"
POWOD_WYCOFANIA = "Wycofane w starym programie"
# Ostrzeżenie w raporcie: czynności bez podatku nie ma na liście terminów, więc trzeba je sprawdzić ręcznie.
KOD_BEZ_PODATKU = "przeniesienie.pcc_bez_podatku"
POZYCZKA_ZACIAGNIETA = "pozyczka_zaciagnieta"
# Stara baza zapisywała rodzaj i pożyczkodawcę małymi literami, nowa zapisuje nazwy z Enum (`Rodzaj.name`).
# Rodzaj spoza tej mapy nie istniał w starym programie, więc nie powstaje z domysłu.
RODZAJE: Mapping[str, str] = {
    "zakup_od_osoby_prywatnej": "ZAKUP_OD_OSOBY_PRYWATNEJ",
    POZYCZKA_ZACIAGNIETA: "POZYCZKA_ZACIAGNIETA",
    "pozyczka_udzielona": "POZYCZKA_UDZIELONA",
}
POZYCZKODAWCY: Mapping[str, str] = {"inny": "INNY", "wspolnik": "WSPOLNIK"}
_DATA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CZAS = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")


@dataclass(frozen=True, slots=True)
class _Wycofanie:
    # Wpis `wycofaj` w dzienniku, jego numer czynności i treść przed cofnięciem.
    nr: int
    czynnosc: int
    przed: Mapping[str, object]
    entity: str | None
    utworzono: str


def czynnosci(z: Zrodlo, c: Cel) -> None:
    podmiot = _entity_id_podmiotu(z)
    zywe = sorted(z.wiersze(TABELA), key=lambda w: _nr(w["id"]))
    zywe_nr = {_nr(w["id"]) for w in zywe}
    zapisy = _czasy_zapisow(z, c)
    wycofane: list[tuple[_Wycofanie, dict[str, SqlWartosc]]] = []
    przeniesione = 0
    for w in zywe:
        nr = _nr(w["id"])
        zrodla = (Pochodzenie(TABELA, str(nr)),)
        wiersz: dict[str, SqlWartosc] | None = None
        # Zła wartość czytana z tego wiersza kończy się jego odmową, a nie przerwaniem całego ładowania.
        with wiersz_starej(c, TABELA, w["id"]):
            wiersz = _wiersz(
                c, zrodla, podmiot, odczyt.tekst(w["entity_id"]), dict(w), odczyt.tekst(w["wpisano_ts"])
            )
        if wiersz is not None:
            c.wstaw(TABELA, wiersz, zrodla=zrodla, id=nr)
            przeniesione += 1
    for wycofanie in _wycofania(z, c):
        zrodla = (Pochodzenie(TABELA, str(wycofanie.czynnosc)),)
        if wycofanie.czynnosc in zywe_nr:
            c.odmowa(
                "przeniesienie.zapis_odrzucony",
                zrodla,
                "Czynność ma wiersz w tabeli i wpis wycofania w dzienniku.",
                "Popraw wpisy czynności w starym programie.",
            )
            continue
        zapisane = zapisy.get(wycofanie.czynnosc, ())
        if len(zapisane) != 1:
            c.odmowa(
                "przeniesienie.zapis_odrzucony",
                (Pochodzenie(TABELA_DZIENNIKA, str(wycofanie.nr)),),
                "Wycofana czynność nie ma dokładnie jednego wpisu zapisu w dzienniku, więc nie wiadomo, kiedy ją wpisano.",
                "Popraw wpisy czynności w starym programie.",
            )
            continue
        wiersz = _wiersz(
            c,
            zrodla,
            podmiot,
            wycofanie.entity,
            wycofanie.przed,
            zapisane[0],
        )
        if wiersz is not None:
            c.wstaw(TABELA, wiersz, zrodla=zrodla, id=wycofanie.czynnosc)
            wycofane.append((wycofanie, wiersz))
    # Cofnięcia idą po czynnościach, bo każde wskazuje wiersz, który już ma numer w nowej bazie.
    for wycofanie, wiersz in wycofane:
        cofniety = c.nowe_id(Pochodzenie(TABELA, str(wycofanie.czynnosc)), TABELA)
        if cofniety is None:
            continue
        cofniecie: dict[str, SqlWartosc] = {
            **wiersz,
            "cofa_id": cofniety,
            "powod_cofniecia": POWOD_WYCOFANIA,
            "utworzono": wycofanie.utworzono,
        }
        c.wstaw(TABELA, cofniecie, zrodla=(Pochodzenie(TABELA_DZIENNIKA, str(wycofanie.nr)),))
    if przeniesione:
        # Każda przeniesiona czynność nie ma podatku, więc nie wchodzi na listę terminów. Raport ma to pokazać.
        c.ostrzezenie(
            KOD_BEZ_PODATKU,
            TABELA,
            przeniesione,
            f"Przeniesiono bez kwoty podatku czynności: {przeniesione}. {ZDANIE_PRZENIESIONEJ}",
        )


def _wiersz(
    c: Cel,
    zrodla: tuple[Pochodzenie, ...],
    podmiot: str | None,
    entity: str | None,
    dane: Mapping[str, object],
    utworzono: str | None,
) -> dict[str, SqlWartosc] | None:
    """Kolumny nowego wiersza albo `None`, gdy czynności nie da się przenieść. Odmowa zawiera numer wiersza."""
    if entity and entity != podmiot:
        c.odmowa(
            "przeniesienie.obcy_podmiot",
            zrodla,
            "Czynność należy do innego podmiotu niż ten przenoszony.",
            CO_DALEJ_OBCY_PODMIOT,
        )
        return None
    rodzaj = dane.get("rodzaj")
    nowy_rodzaj = RODZAJE.get(rodzaj) if isinstance(rodzaj, str) else None
    if nowy_rodzaj is None:
        _odrzuc(c, zrodla, f"Czynność ma rodzaj {rodzaj!r}, którego nowy program nie zna.")
        return None
    dzien = _data(dane.get("data"))
    if dzien is None:
        _odrzuc(c, zrodla, f"Czynność nie ma poprawnej daty: {dane.get('data')!r}.")
        return None
    grosze = dane.get("wartosc_grosze")
    if isinstance(grosze, bool) or not isinstance(grosze, int) or grosze <= 0:
        _odrzuc(c, zrodla, f"Czynność nie ma wartości większej od zera: {grosze!r}.")
        return None
    pozyczkodawca = dane.get("pozyczkodawca")
    if rodzaj == POZYCZKA_ZACIAGNIETA:
        if not isinstance(pozyczkodawca, str) or pozyczkodawca not in POZYCZKODAWCY:
            _odrzuc(c, zrodla, f"Pożyczka zaciągnięta ma pożyczkodawcę {pozyczkodawca!r}.")
            return None
        nowy_pozyczkodawca: str | None = POZYCZKODAWCY[pozyczkodawca]
    elif pozyczkodawca is not None:
        _odrzuc(c, zrodla, f"Czynność {rodzaj} ma pożyczkodawcę, a jej rodzaj go nie ma.")
        return None
    else:
        nowy_pozyczkodawca = None
    if utworzono is None or not _CZAS.fullmatch(utworzono):
        _odrzuc(c, zrodla, "Czynność nie ma czasu zapisu w UTC z milisekundami.")
        return None
    return {
        "rodzaj": nowy_rodzaj,
        "dzien": dzien,
        "wartosc_gr": grosze,
        "pozyczkodawca": nowy_pozyczkodawca,
        "obliczenie_id": None,
        "cofa_id": None,
        "powod_cofniecia": None,
        "utworzono": utworzono,
    }


def _wycofania(z: Zrodlo, c: Cel) -> list[_Wycofanie]:
    wynik: list[_Wycofanie] = []
    for w in sorted(z.wiersze(TABELA_DZIENNIKA), key=lambda r: _nr(r["id"])):
        with wiersz_starej(c, "dziennik_zdarzen", w["id"]):
            if odczyt.tekst(w["operacja"]) != OPERACJA_WYCOFANIA:
                continue
            nr = _nr(w["id"])
            zrodla = (Pochodzenie(TABELA_DZIENNIKA, str(nr)),)
            czynnosc = w["encja_id"]
            if not isinstance(czynnosc, int) or isinstance(czynnosc, bool):
                c.odmowa(
                    "przeniesienie.zapis_odrzucony",
                    zrodla,
                    "Wycofanie czynności nie wskazuje jej numeru.",
                    "Popraw wpis wycofania w starym programie.",
                )
                continue
            przed = _slownik(w["dane_przed"])
            if przed is None:
                c.odmowa(
                    "przeniesienie.zapis_odrzucony",
                    zrodla,
                    "Wycofanie czynności nie ma danych z chwili cofnięcia.",
                    "Popraw wpis wycofania w starym programie.",
                )
                continue
            utworzono = odczyt.tekst(w["ts"])
            if utworzono is None or not _CZAS.fullmatch(utworzono):
                c.odmowa(
                    "przeniesienie.zapis_odrzucony",
                    zrodla,
                    "Wycofanie czynności nie ma czasu w UTC z milisekundami.",
                    "Popraw wpis wycofania w starym programie.",
                )
                continue
            wynik.append(_Wycofanie(nr, czynnosc, przed, odczyt.tekst(w["entity_id"]), utworzono))
    return wynik


def _czasy_zapisow(z: Zrodlo, c: Cel) -> dict[int, tuple[str, ...]]:
    """Czasy wpisów zapisu według numeru czynności. Zapis jest jeden, więc więcej czasów to niezgodność."""
    wynik: dict[int, list[str]] = {}
    for w in z.wiersze(TABELA_DZIENNIKA):
        with wiersz_starej(c, TABELA_DZIENNIKA, w["id"]):
            if odczyt.tekst(w["operacja"]) != OPERACJA_ZAPISU or not isinstance(w["encja_id"], int):
                continue
            czas = odczyt.tekst(w["ts"])
            if czas is not None and _CZAS.fullmatch(czas):
                wynik.setdefault(w["encja_id"], []).append(czas)
    return {nr: tuple(czasy) for nr, czasy in wynik.items()}


def _odrzuc(c: Cel, zrodla: tuple[Pochodzenie, ...], opis: str) -> None:
    c.odmowa(
        "przeniesienie.zapis_odrzucony",
        zrodla,
        opis,
        "Popraw czynność w starym programie.",
    )
    return None


def _data(wartosc: object) -> str | None:
    if not isinstance(wartosc, str) or not _DATA.fullmatch(wartosc):
        return None
    try:
        return date.fromisoformat(wartosc).isoformat()
    except ValueError:
        return None


def _slownik(wartosc: object) -> Mapping[str, object] | None:
    if not isinstance(wartosc, str | bytes):
        return None
    try:
        dane: object = json.loads(wartosc)
    except json.JSONDecodeError:
        return None
    return dane if isinstance(dane, dict) else None


def _entity_id_podmiotu(z: Zrodlo) -> str | None:
    wiersz = next(iter(z.wiersze("podmiot")), None)
    return None if wiersz is None else odczyt.tekst(wiersz["entity_id"])


def _nr(wartosc: object) -> int:
    if isinstance(wartosc, bool) or not isinstance(wartosc, int):
        raise ValueError(f"Numer {wartosc!r} powinien być liczbą całkowitą.")
    return wartosc


LADOWANIE: tuple[Ladowanie, ...] = (Ladowanie(faza=Faza.DECYZJE_I_OBLICZENIA, funkcja=czynnosci),)
