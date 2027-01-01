"""Adapter modułu pcc po stronie starego programu.

Stary program zapisuje zakup rzeczy ruchomych, pożyczkę zaciągniętą (JDG i spółka cywilna) i pożyczkę udzieloną przez JDG
w `uslugi.czynnosci_cywilnoprawne`. Umowę spółki z o.o. na S24 liczy skrzynka przez `podatki.pcc.podatek_od_umowy_spolki`;
ten adapter wywołuje tę samą funkcję, bez własnej arytmetyki.
Zdarzenie liczy się w dniu, w którym zaszło, bo program wpisuje czynność tego dnia. Odmowa zapisu nic nie zapisuje i nie
przerywa przebiegu starej strony: zapamiętuje się ją, a odpowiedź pytania o tę czynność zgłasza ją jako `ODMOWA` z kodem
starego programu. Czego stary program nie ma (zmiana umowy, pożyczka ujawniona, umowa notarialna, spółka z o.o. w KPiR)
zgłasza `BRAK_FUNKCJI`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from porownanie.adaptery.bledy import POLA_STAREGO_PROGRAMU, BrakFunkcji
from porownanie.model import Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie

if TYPE_CHECKING:
    from eliczydlo.core.kontekst import Kontekst
    from eliczydlo.uslugi import czynnosci_cywilnoprawne as czynnosci

# Stary pakiet `eliczydlo.core`, `podatki` i `uslugi` ładuje się dopiero, gdy adapter wywołuje stary program.
# Import na górze wciągałby go do każdego procesu, który czyta ten moduł, także do biegu nowego zakresu.

OPERACJA_ZAPISU = "pcc.czynnosc_zapisz"
OPERACJA_WYCOFANIA = "pcc.czynnosc_wycofaj"
PYTANIE = "pcc.czynnosc"
POLE_PODATKU = "podatek"
POLE_TERMINU = "pcc.termin_zaplaty"
# Stary program nie zna terminu po powołaniu, więc to pole zawsze jest brakiem funkcji.
POLE_TERMINU_PO_POWOLANIU = "pcc.termin_po_powolaniu"
# Brak terminu przy zerowym podatku jest jawną wartością, a nie pominiętym polem (patrz rozstrzygniecia.BRAK_POLA_WYNIKU).
BRAK_TERMINU = "nie ma"
# Nazwy rodzajów z planu. Brak wpisu to `BrakFunkcji`, nie zgadywanie. Wartości są w `_rodzaje_stare`.
_RODZAJE_PLANU = frozenset({"ZAKUP_OD_OSOBY_PRYWATNEJ", "POZYCZKA_ZACIAGNIETA", "POZYCZKA_UDZIELONA"})
# Stary program zna trzy osoby pożyczkujące. Podatnika VAT nie zna, więc liczy pożyczkę jak od osoby spoza wspólników.
_POZYCZKODAWCY_PLANU = frozenset({"INNY", "I_GRUPA", "WSPOLNIK", "PODATNIK_VAT"})


def _rodzaje_stare() -> dict[str, str]:
    from eliczydlo.podatki import pcc

    return {
        "ZAKUP_OD_OSOBY_PRYWATNEJ": pcc.ZAKUP_RUCHOMOSCI,
        "POZYCZKA_ZACIAGNIETA": pcc.POZYCZKA_ZACIAGNIETA,
        "POZYCZKA_UDZIELONA": pcc.POZYCZKA_UDZIELONA,
    }


def _pozyczkodawcy_stare() -> dict[str, str]:
    from eliczydlo.podatki import pcc

    return {
        "INNY": "inny",
        "I_GRUPA": "i_grupa",
        "WSPOLNIK": pcc.POZYCZKODAWCA_WSPOLNIK,
        "PODATNIK_VAT": "inny",
    }
# Odmowa starego programu, że spółka z o.o. nie jest w KPiR: stary program nie prowadzi dla niej tej czynności.
ODMOWA_TYLKO_KPIR = "czynnosc.tylko_kpir"
_GROSZE = Decimal("0.01")

# Zapisy, których stary program nie przyjął, w tym samym procesie co odpowiedzi (przebieg starej strony zapisuje
# i odpowiada w jednym procesie). Klucz to dzień, rodzaj, kwota i pożyczkodawca z danych zdarzenia.
# Wartość: ("ODMOWA", kod) albo ("BRAK", "") gdy stary program nie prowadzi tej czynności.
_NIEZAPISANE: dict[tuple[date, str, Decimal, str | None], tuple[str, str]] = {}


def wykonaj(s: Srodowisko, z: Zdarzenie) -> None:
    if z.operacja == OPERACJA_WYCOFANIA:
        _wycofaj(s, z)
        return
    if z.operacja != OPERACJA_ZAPISU:
        raise ValueError(f"pcc: stary program nie zna operacji {z.operacja}")
    dane = _dane(z.dane)
    if dane["rodzaj"] == "UMOWA_SPOLKI":
        # Umowę liczy skrzynka przy odpowiedzi (`_podatek_umowy`), nie zapisuje się jako czynność.
        return
    rodzaj = _rodzaj_stary(dane["rodzaj"])
    pozyczkodawca = _pozyczkodawca_stary(dane.get("pozyczkodawca"))
    try:
        _zapisz_czynnosc(s, z.dzien, rodzaj, dane["wartosc"], pozyczkodawca)
    except (KsiegiError, NieprawidloweDaneError) as blad:
        # Odmowa nic nie zapisuje. Pytanie o tę czynność dostaje wynik z pamięci zapisów (`odpowiedz`).
        wynik = ("BRAK", "") if blad.kod == ODMOWA_TYLKO_KPIR else ("ODMOWA", blad.kod)
        _NIEZAPISANE[_klucz(z.dzien, dane)] = wynik


def odpowiedz(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.co != PYTANIE:
        raise ValueError(f"pcc: stary program nie zna pytania {q.co}")
    if set(q.pola) - {POLE_PODATKU, POLE_TERMINU, POLE_TERMINU_PO_POWOLANIU}:
        raise ValueError(f"pcc: pytanie {PYTANIE} ma pola podatek, pcc.termin_zaplaty i pcc.termin_po_powolaniu, podano {q.pola}")
    dane = _dane(q.dane)
    if dane["rodzaj"] == "UMOWA_SPOLKI":
        try:
            podatek, termin = _podatek_umowy(dane, q.na_dzien)
        except BrakFunkcji:
            return tuple(Obserwacja(pole, Rodzaj.BRAK_FUNKCJI, "") for pole in q.pola)
        return _obserwacje(q.pola, podatek, termin)
    zapisane = _zapisane_z_bazy(s, q.na_dzien, dane)
    if zapisane is not None:
        return _obserwacje(q.pola, Decimal(zapisane.podatek_zl), zapisane.termin)
    wynik = _NIEZAPISANE.get(_klucz(q.na_dzien, dane))
    if wynik is None:
        raise ValueError(f"pcc: stary program nie ma czynności i nie zapamiętał odmowy dla {q.na_dzien}")
    if wynik[0] == "BRAK":
        return tuple(Obserwacja(pole, Rodzaj.BRAK_FUNKCJI, "") for pole in q.pola)
    return (Obserwacja("*", Rodzaj.ODMOWA, wynik[1]),)


def _obserwacje(pola: tuple[str, ...], podatek: Decimal, termin: date | None) -> tuple[Obserwacja, ...]:
    wynik: list[Obserwacja] = []
    for pole in pola:
        if pole == POLE_PODATKU:
            wynik.append(Obserwacja(pole, Rodzaj.KWOTA, str(podatek.quantize(_GROSZE))))
        elif pole == POLE_TERMINU_PO_POWOLANIU:
            wynik.append(Obserwacja(pole, Rodzaj.BRAK_FUNKCJI, ""))
        elif termin is None:
            # Zero podatku to brak terminu w starym programie.
            wynik.append(Obserwacja(pole, Rodzaj.TEKST, BRAK_TERMINU))
        else:
            wynik.append(Obserwacja(pole, Rodzaj.DATA, termin.isoformat()))
    return tuple(wynik)


def _zapisz_czynnosc(s: Srodowisko, dzien: date, rodzaj: str, wartosc: str, pozyczkodawca: str | None) -> None:
    from eliczydlo.core.config import wczytaj as wczytaj_config
    from eliczydlo.core.db import polacz
    from eliczydlo.uslugi import czynnosci_cywilnoprawne as czynnosci

    cfg = wczytaj_config(sciezka_config=s.config)
    conn = polacz(s.baza)
    try:
        czynnosci.zapisz(
            cfg,
            conn,
            rodzaj=rodzaj,
            data=dzien,
            wartosc=wartosc,
            pozyczkodawca=pozyczkodawca,
            # Program wpisuje czynność w dniu, w którym zaszła, więc jego zegar stoi na tym dniu.
            dzisiaj=dzien,
            kontekst=_kontekst("porownanie"),
        )
    finally:
        conn.close()


def _zapisane_z_bazy(s: Srodowisko, dzien: date, dane: dict[str, str]) -> czynnosci.Czynnosc | None:
    """Zapisana czynność tego zdarzenia albo None. Więcej niż jedna pasująca to błąd przebiegu."""
    from eliczydlo.core.db import polacz
    from eliczydlo.uslugi import czynnosci_cywilnoprawne as czynnosci

    conn = polacz(s.baza)
    try:
        pasujace = _dopasowane(czynnosci.czynnosci(conn), dzien, dane)
    finally:
        conn.close()
    if len(pasujace) > 1:
        raise ValueError(f"pcc: stary program ma {len(pasujace)} czynności pasujących do zdarzenia, oczekiwano jednej")
    return pasujace[0] if pasujace else None


def _podatek_umowy_sprawdz(dane: dict[str, str]) -> None:
    """Stary program liczy umowę tylko na S24. Formy notarialnej skrzynka nie wpisuje, więc to brak funkcji."""
    if dane.get("forma_umowy") != "S24":
        raise BrakFunkcji(f"umowa spółki bez formy S24: {dane.get('forma_umowy')}")


def _podatek_umowy(dane: dict[str, str], dzien: date) -> tuple[Decimal, date | None]:
    """Ta sama funkcja, którą skrzynka wywołuje dla S24 (`uslugi.skrzynka`). Brak opłat liczy jak skrzynka: 0."""
    from eliczydlo.podatki import pcc

    _podatek_umowy_sprawdz(dane)
    kapital = Decimal(dane["wartosc"])
    oplaty = Decimal(dane.get("oplaty", "0"))
    if oplaty > kapital:
        # Opis `podstawa_opodatkowania_grosze` każe zdjąć ujemną podstawę odmową przed rachunkiem. Skrzynka tego nie robi
        # i kończy wyjątkiem, więc adapter przenosi odmowę o tym samym kodzie co plan (M1b, `pcc.oplaty_wieksze_niz_kapital`).
        raise NieprawidloweDaneError("Opłaty są większe niż kapitał.", kod="pcc.oplaty_wieksze_niz_kapital")
    podatek = pcc.podatek_od_umowy_spolki(int(kapital * 100), int(oplaty * 100), dzien)
    if podatek <= 0:
        return Decimal(0), None
    return Decimal(podatek), pcc.termin_zaplaty(dzien)


def _wycofaj(s: Srodowisko, z: Zdarzenie) -> None:
    from eliczydlo.core import podmiot
    from eliczydlo.core.config import wczytaj as wczytaj_config
    from eliczydlo.core.db import polacz
    from eliczydlo.uslugi import czynnosci_cywilnoprawne as czynnosci

    dane = _dane(z.dane)
    cfg = wczytaj_config(sciezka_config=s.config)
    conn = polacz(s.baza)
    try:
        # Wycofanie sprawdza, czy baza należy do podmiotu w kontekście, więc kontekst nosi identyfikator z bazy.
        wlasciciel = podmiot.wczytaj(conn)
        if wlasciciel is None:
            raise ValueError("pcc: stara baza nie ma podmiotu")
        pasujace = _dopasowane(czynnosci.czynnosci(conn), z.dzien, dane)
        if len(pasujace) != 1:
            raise ValueError(f"pcc: stary program ma {len(pasujace)} czynności do wycofania, oczekiwano jednej")
        powod = dict(z.dane).get("powod", "")
        czynnosci.wycofaj(cfg, conn, czynnosc_id=pasujace[0].id, kontekst=_kontekst(wlasciciel.entity_id, powod))
    finally:
        conn.close()


def _dopasowane(wiersze: tuple[czynnosci.Czynnosc, ...], dzien: date, dane: dict[str, str]) -> list[czynnosci.Czynnosc]:
    """Czynności zapisane tym zdarzeniem. Stary program nie ma numeru zdarzenia, więc dopasowanie jest po dniu, rodzaju, kwocie i pożyczkodawcy."""
    rodzaj = _rodzaj_stary(dane["rodzaj"])
    kwota = Decimal(dane["wartosc"])
    pozyczkodawca = _pozyczkodawca_stary(dane.get("pozyczkodawca"))
    return [
        c
        for c in wiersze
        if c.data == dzien and c.rodzaj == rodzaj and c.wartosc == kwota and c.pozyczkodawca == pozyczkodawca
    ]


def _klucz(dzien: date, dane: dict[str, str]) -> tuple[date, str, Decimal, str | None]:
    return (dzien, dane["rodzaj"], Decimal(dane["wartosc"]), dane.get("pozyczkodawca"))


def _kontekst(entity_id: str, powod: str = "") -> Kontekst:
    from eliczydlo.core.kontekst import Kontekst

    return Kontekst.nowy(entity_id=entity_id, source="test", reason=powod or "porownanie PCC")


def _rodzaj_stary(rodzaj: str) -> str:
    if rodzaj not in _RODZAJE_PLANU:
        raise BrakFunkcji(rodzaj)
    return _rodzaje_stare()[rodzaj]


def _pozyczkodawca_stary(pozyczkodawca: str | None) -> str | None:
    if pozyczkodawca is None:
        return None
    if pozyczkodawca not in _POZYCZKODAWCY_PLANU:
        raise ValueError(f"pcc: stary program nie zna pożyczkodawcy {pozyczkodawca}")
    return _pozyczkodawcy_stare()[pozyczkodawca]


def _dane(pary: tuple[tuple[str, str], ...]) -> dict[str, str]:
    """Tylko pola, które stary program zna. Pozostałe pola przykładu są poza tym adapterem i wypisuje je przebieg."""
    dane = dict(pary)
    if len(dane) != len(pary):
        raise ValueError("pcc: klucz danych występuje dwa razy")
    return {klucz: wartosc for klucz, wartosc in dane.items() if klucz in POLA_STAREGO_PROGRAMU}
