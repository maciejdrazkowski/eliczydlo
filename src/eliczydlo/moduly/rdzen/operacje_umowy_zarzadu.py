"""Operacje umowy z członkiem zarządu, oświadczenia jedynego wspólnika i zakazu konkurencji: tylko odczyty.

Żadnych reguł i SQL. Operacje tylko wołają usługę.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_umowy_zarzadu as usluga
from eliczydlo.moduly.rdzen.dane_umowy_zarzadu import (
    DaneUmowyZarzadu,
    FormaCzynnosci,
    Reprezentant,
    SprawdzKonkurencje,
    SprawdzOswiadczenie,
)
from eliczydlo.operacje.deklaracja import Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_REPREZENTANTA: Nazwy = (
    (Reprezentant.RADA_NADZORCZA, "Rada nadzorcza"),
    (Reprezentant.PELNOMOCNIK_Z_UCHWALY, "Pełnomocnik z uchwały"),
    (Reprezentant.ZARZAD, "Zarząd"),
)

_NAZWY_FORMY: Nazwy = (
    (FormaCzynnosci.USTNA, "Ustna"),
    (FormaCzynnosci.PISEMNA, "Pisemna"),
    (FormaCzynnosci.AKT_NOTARIALNY, "Akt notarialny"),
    (FormaCzynnosci.WZORZEC_S24, "Wzorzec S24"),
)


def _prawda(obliczenie: Obliczenie, klucz: str) -> bool:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} nie jest prawdą albo fałszem, to błąd programu.")
    return wartosc


def _zdanie_umowy(w: Obliczenie) -> str:
    # Ustalenie o notariuszu jest tylko przy akcie, więc brak go szukamy zamiast czytać wprost.
    if any(ustalenie.klucz == "notariusz_zawiadamia_sad" for ustalenie in w.ustalenia):
        return "Umowę można zawrzeć u notariusza. Notariusz zawiadomi sąd rejestrowy."
    return "Umowę z członkiem zarządu można zawrzeć."


def _zdanie_oswiadczenia(w: Obliczenie) -> str:
    if _prawda(w, "wykonuje_prawa_zgromadzenia"):
        return "Oświadczenie jest ważne. Jedyny wspólnik wykonuje prawa zgromadzenia."
    return "Oświadczenie jest ważne."


def _zdanie_konkurencji(w: Obliczenie) -> str:
    if not _prawda(w, "zakaz"):
        return "Zakazu konkurencji nie ma."
    if _prawda(w, "potrzebna_zgoda"):
        return "Zakaz konkurencji obowiązuje. Bez zgody spółki nie można konkurować."
    return "Zakaz konkurencji obowiązuje, a zgoda spółki jest podana."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaUmowyZarzadu = (
    Operacja[DaneUmowyZarzadu, Obliczenie, Never, Never]
    | Operacja[SprawdzOswiadczenie, Obliczenie, Never, Never]
    | Operacja[SprawdzKonkurencje, Obliczenie, Never, Never]
)

OPERACJE_UMOWY_ZARZADU: tuple[OperacjaUmowyZarzadu, ...] = (
    Operacja(
        klucz="rdzen.umowa_zarzadu_sprawdz",
        nazwa="Umowa z członkiem zarządu",
        opis="Czy umowa z członkiem zarządu jest dozwolona: forma, kto reprezentuje spółkę i wynagrodzenie z uchwały. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneUmowyZarzadu,
        wykonaj=usluga.sprawdz_umowe_z_zarzadem,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień umowy"),
            PoleWejscia(nazwa="osoba_id", etykieta="Numer osoby z kartoteki, z którą zawierana jest umowa"),
            PoleWejscia(nazwa="reprezentant", etykieta="Kto reprezentuje spółkę", nazwy=_NAZWY_REPREZENTANTA),
            PoleWejscia(nazwa="forma", etykieta="Forma umowy", nazwy=_NAZWY_FORMY),
            PoleWejscia(
                nazwa="wynagrodzenie",
                etykieta="Wynagrodzenie w złotych z groszami, puste gdy nie ustalono",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wynagrodzenie_maks",
                etykieta="Maksymalne wynagrodzenie z uchwały, puste gdy uchwała go nie podaje",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_umowy),
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.oswiadczenie_wspolnika_sprawdz",
        nazwa="Oświadczenie wspólnika",
        opis="Czy oświadczenie wspólnika wobec spółki jest ważne w tej formie. Jedyny wspólnik składa je na piśmie. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzOswiadczenie,
        wykonaj=usluga.sprawdz_oswiadczenie,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień oświadczenia"),
            PoleWejscia(nazwa="forma", etykieta="Forma oświadczenia", nazwy=_NAZWY_FORMY),
        ),
        wynik=WynikKarta(zdanie=_zdanie_oswiadczenia),
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.konkurencja_sprawdz",
        nazwa="Zakaz konkurencji",
        opis="Czy członek zarządu może działać konkurencyjnie bez zgody spółki. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzKonkurencje,
        wykonaj=usluga.sprawdz_konkurencje,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień"),
            PoleWejscia(nazwa="spolka_osobowa_lub_organ", etykieta="Członek zarządu jest wspólnikiem spółki osobowej albo członkiem organu spółki"),
            PoleWejscia(
                nazwa="udzial",
                etykieta="Udział w konkurencyjnej spółce kapitałowej jako ułamek, puste gdy brak udziału",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="powoluje_zarzad", etykieta="Członek zarządu ma prawo powołać członka zarządu spółki konkurencyjnej"),
            PoleWejscia(nazwa="zgoda", etykieta="Spółka wyraziła zgodę"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_konkurencji),
        dzien=lambda p: p.dzien,
    ),
)
