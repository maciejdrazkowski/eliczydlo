"""Adapter modułu ryczalt po stronie nowego silnika: wpisy i zmniejszenia zapisuje usługa `eliczydlo.moduly.ryczalt.usluga`,
stawkę liczy reguła `ryczalt.stawka_przychodu`, a sumę ewidencji czyta `Ewidencja.suma`.

Kontekst bierze z `porownanie.nowe`, a połączenie zamyka po każdej funkcji, bo porównanie nie ma bloku `with`.
Odmowę usługi (`Odmowa`) przy zapisie porównanie traktuje jak odmowę starego programu: nic nie zapisuje.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from eliczydlo.moduly.ryczalt import usluga
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, PozycjaPrzychodu, RodzajWpisu, RodzajZapisu
from eliczydlo.moduly.ryczalt.dane_odczyt import PokazEwidencje
from eliczydlo.moduly.ryczalt.dane_podatnik import PytaniePrzychodu
from eliczydlo.moduly.ryczalt.dane_poprawki import PozycjaZmniejszenia, ZmniejszPrzychod
from eliczydlo.moduly.ryczalt.dane_stawki import DaneStawki
from eliczydlo.moduly.ryczalt.reguly_stawki import STAWKA_PRZYCHODU
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from porownanie.model import Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie
from porownanie.nowe import kontekst

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst

OPERACJA_DODAJ = "ryczalt.przychod_dodaj"
OPERACJA_ZMNIEJSZ = "ryczalt.przychod_zmniejsz"
PYTANIE_STAWKI = "ryczalt.stawka_przychodu"
PYTANIE_EWIDENCJI = "ryczalt.ewidencja"
PYTANIE_PODATNIKA = "ryczalt.przychody_podatnika"
# Pola przychodów podatnika: suma części po udziale i podatek z części (przychód razy stawka), jak w testach usługi.
POLA_PODATNIKA = frozenset({"przychod", "podatek"})
# Pola stawki, które stary program zna. Tu są wszystkie klucze wyniku reguły `ryczalt.stawka_przychodu`.
POLA_STAWKI = frozenset({"stawka", "stawka_nadwyzki", "przychod_podstawowy", "przychod_nadwyzka"})
_GROSZE = Decimal("0.01")


def wykonaj(s: Srodowisko, z: Zdarzenie) -> None:
    if z.operacja == OPERACJA_DODAJ:
        _dodaj(s, z)
    elif z.operacja == OPERACJA_ZMNIEJSZ:
        _zmniejsz(s, z)
    else:
        raise ValueError(f"ryczalt: nowy silnik nie zna operacji {z.operacja}")


def odpowiedz(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.co == PYTANIE_STAWKI:
        return _stawka(s, q)
    if q.co == PYTANIE_EWIDENCJI:
        return _ewidencja(s, q)
    if q.co == PYTANIE_PODATNIKA:
        return _przychody_podatnika(s, q)
    # Pytanie, którego nowy silnik nie ma w tym porównaniu, to stan `BRAK_FUNKCJI`, a nie błąd.
    return tuple(Obserwacja(pole, Rodzaj.BRAK_FUNKCJI, "") for pole in q.pola)


def _dodaj(s: Srodowisko, z: Zdarzenie) -> None:
    d = _slownik(
        z.dane,
        wymagane=frozenset({"data_uzyskania", "numer_dowodu", "punkt", "kwota"}),
        opcjonalne=frozenset({"podmiot_powiazany"}),
    )
    p = DodajPrzychod(
        data_uzyskania=date.fromisoformat(d["data_uzyskania"]),
        numer_dowodu=d["numer_dowodu"],
        zrodlo=ZrodloPrzychodu.DZIALALNOSC,
        bez_kontrahenta=None,
        nr_ksef=None,
        kontrahent_kraj=None,
        kontrahent_numer=None,
        data_otrzymania=None,
        uwagi=None,
        pozycje=(
            PozycjaPrzychodu(
                punkt=Punkt(d["punkt"]),
                kwota=Decimal(d["kwota"]),
                # Kwota starego programu nie zawiera VAT, więc firmy zwolnione nie mają pola VAT.
                vat_nalezny=None,
                powiazany=_bool(d.get("podmiot_powiazany", "false")),
            ),
        ),
    )
    k = kontekst(Srodowisko(katalog=s.katalog, baza=s.baza, config=s.config, dzien=z.dzien))
    try:
        usluga.dodaj_przychod(k, p)
    except Odmowa:
        # Odmowa nic nie zapisuje, tak jak w starym programie. Różnicę pokazuje suma ewidencji.
        return
    finally:
        k.conn.close()


def _zmniejsz(s: Srodowisko, z: Zdarzenie) -> None:
    d = _slownik(
        z.dane,
        wymagane=frozenset(
            {"wpis_data_uzyskania", "wpis_numer_dowodu", "wpis_punkt", "kwota", "numer_dowodu", "data_uzyskania"}
        ),
        opcjonalne=frozenset(),
    )
    k = kontekst(Srodowisko(katalog=s.katalog, baza=s.baza, config=s.config, dzien=z.dzien))
    try:
        wpis_id = _id_wpisu(k, d)
        usluga.zmniejsz_przychod(
            k,
            ZmniejszPrzychod(
                numer_dokumentu=d["numer_dowodu"],
                # Dzień dokumentu to data uzyskania korekty, tak jak `data_uzyskania` w starym programie.
                dzien_dokumentu=date.fromisoformat(d["data_uzyskania"]),
                pozycje=(
                    PozycjaZmniejszenia(
                        wpis_id=wpis_id,
                        kwota=Decimal(d["kwota"]),
                        vat_nalezny=None,
                        punkt_reszty=None,
                    ),
                ),
            ),
        )
    except Odmowa:
        return
    finally:
        k.conn.close()


def _id_wpisu(k: Kontekst, d: dict[str, str]) -> int:
    """Numer wpisu pierwotnego, który koryguje zdarzenie, po dacie uzyskania, dowodzie i punkcie. Brak albo więcej
    niż jeden wpis to błąd danych, nie zgadywanie. Ta sama reguła wyboru co w `ryczalt_stary._id_wpisu`."""
    wpis_od = date.fromisoformat(d["wpis_data_uzyskania"])
    ewidencja = usluga.ewidencja(k, PokazEwidencje(Okres.rok(wpis_od.year)))
    pasujace = [
        w
        for w in ewidencja.wiersze
        if w.rodzaj_wpisu is RodzajWpisu.PRZYCHOD
        and w.rodzaj_zapisu is RodzajZapisu.PIERWOTNY
        and w.data_uzyskania == wpis_od
        and w.numer_dowodu == d["wpis_numer_dowodu"]
        and w.punkt.value == d["wpis_punkt"]
    ]
    if len(pasujace) != 1:
        raise ValueError(
            f"ryczalt: nowy silnik ma {len(pasujace)} wpisów dowodu {d['wpis_numer_dowodu']}, oczekiwano jednego"
        )
    return pasujace[0].id


def _stawka(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    _sprawdz_pola_stawki(q.pola)
    k = kontekst(Srodowisko(katalog=s.katalog, baza=s.baza, config=s.config, dzien=q.na_dzien))
    try:
        cechy = k.firma.na_dzien(q.na_dzien)
        return policz_stawke(q, cechy=cechy, przepisy=k.przepisy)
    finally:
        k.conn.close()


def policz_stawke(q: Pytanie, *, cechy: Cechy, przepisy: Przepisy) -> tuple[Obserwacja, ...]:
    """Stawka wpisu według reguły `ryczalt.stawka_przychodu`. Czysta funkcja: cechy i przepisy podaje wołający,
    więc da się ją sprawdzić bez bazy firmy."""
    _sprawdz_pola_stawki(q.pola)
    d = _slownik(
        q.dane,
        wymagane=frozenset({"punkt", "kwota", "podmiot_powiazany"}),
        opcjonalne=frozenset({"przychod_pkt_4_przed", "zrodlo", "limit_malzonkow"}),
    )
    punkt = Punkt(d["punkt"])
    # Tylko punkt 4 zależy od sumy wcześniejszej w roku. Brak tego pola przy punkcie 4 oznacza zero, jak w starym programie.
    wczesniej = Decimal(d.get("przychod_pkt_4_przed", "0")) if punkt is Punkt.P4 else None
    dane = DaneStawki(
        punkt=punkt,
        zrodlo=ZrodloPrzychodu(d.get("zrodlo", ZrodloPrzychodu.DZIALALNOSC.value)),
        przychod=Decimal(d["kwota"]),
        wczesniej_punkt4=wczesniej,
        powiazany=_bool(d["podmiot_powiazany"]),
        limit_malzonkow=_bool(d.get("limit_malzonkow", "false")),
    )
    try:
        wynik = policz(STAWKA_PRZYCHODU, dane, cechy=cechy, na_dzien=q.na_dzien, przepisy=przepisy)
    except Odmowa as blad:
        return (Obserwacja("*", Rodzaj.ODMOWA, blad.kod),)
    return tuple(_obserwacja_stawki(wynik, pole) for pole in q.pola)


def _obserwacja_stawki(wynik: Obliczenie, pole: str) -> Obserwacja:
    try:
        kwota = wynik.kwota(pole)
    except KeyError:
        # Reguła nie wypisuje części, której nie ma (na przykład nadwyżki poniżej progu), więc pole jest puste.
        return Obserwacja(pole, Rodzaj.BRAK_POLA, "")
    rodzaj = Rodzaj.KWOTA if pole.startswith("przychod") else Rodzaj.LICZBA
    return Obserwacja(pole, rodzaj, str(kwota.wartosc))


def _sprawdz_pola_stawki(pola: tuple[str, ...]) -> None:
    for pole in pola:
        if pole not in POLA_STAWKI:
            raise ValueError(f"ryczalt: {PYTANIE_STAWKI} nie ma pola {pole}")


def _przychody_podatnika(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if set(q.pola) - POLA_PODATNIKA:
        raise ValueError(f"ryczalt: {PYTANIE_PODATNIKA} ma pola przychod i podatek, podano {q.pola}")
    d = _slownik(q.dane, wymagane=frozenset({"okres"}), opcjonalne=frozenset({"wspolnik_id"}))
    miesiac = date.fromisoformat(f"{d['okres']}-01")
    k = kontekst(Srodowisko(katalog=s.katalog, baza=s.baza, config=s.config, dzien=q.na_dzien))
    try:
        wynik = usluga.przychody_podatnika(
            k,
            PytaniePrzychodu(okres=Okres.miesiac(miesiac.year, miesiac.month), wspolnik_id=d.get("wspolnik_id")),
        )
    except Odmowa as blad:
        return (Obserwacja("*", Rodzaj.ODMOWA, blad.kod),)
    finally:
        k.conn.close()
    przychod = sum((c.przychod for c in wynik.czesci), Decimal("0"))
    podatek = sum((c.przychod * c.stawka for c in wynik.czesci), Decimal("0"))
    wartosci = {
        "przychod": przychod.quantize(_GROSZE, rounding=ROUND_HALF_UP),
        "podatek": podatek.quantize(_GROSZE, rounding=ROUND_HALF_UP),
    }
    return tuple(Obserwacja(pole, Rodzaj.KWOTA, str(wartosci[pole])) for pole in q.pola)


def _ewidencja(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.pola != ("suma",):
        raise ValueError(f"ryczalt: {PYTANIE_EWIDENCJI} ma pole suma, podano {q.pola}")
    d = _slownik(q.dane, wymagane=frozenset({"rok"}), opcjonalne=frozenset())
    k = kontekst(Srodowisko(katalog=s.katalog, baza=s.baza, config=s.config, dzien=q.na_dzien))
    try:
        suma = usluga.ewidencja(k, PokazEwidencje(Okres.rok(int(d["rok"])))).suma
    finally:
        k.conn.close()
    return (Obserwacja("suma", Rodzaj.KWOTA, str(suma.quantize(_GROSZE, rounding=ROUND_HALF_UP))),)


def _slownik(
    pary: tuple[tuple[str, str], ...], *, wymagane: frozenset[str], opcjonalne: frozenset[str]
) -> dict[str, str]:
    dane = dict(pary)
    if len(dane) != len(pary):
        raise ValueError("ryczalt: klucz danych występuje dwa razy")
    brak = wymagane - dane.keys()
    if brak:
        raise ValueError(f"ryczalt: brak pól {', '.join(sorted(brak))}")
    nieznane = dane.keys() - wymagane - opcjonalne
    if nieznane:
        raise ValueError(f"ryczalt: nieznane pola {', '.join(sorted(nieznane))}")
    return dane


def _bool(tekst: str) -> bool:
    if tekst not in ("true", "false"):
        raise ValueError(f"ryczalt: wartość logiczna {tekst!r} spoza true i false")
    return tekst == "true"
