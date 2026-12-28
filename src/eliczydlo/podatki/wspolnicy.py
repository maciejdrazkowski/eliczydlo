"""Wspólnicy spółki cywilnej: udziały i zaliczki PIT (art. 8 ust. 1 ustawy o PIT).

Spółka cywilna prowadzi KPiR jak JDG (art. 24a ust. 1), ale podatku nie płaci. Dochód dzieli się
między wspólników według udziałów, a każdy wspólnik rozlicza swoją część w PIT. Zaliczkę liczy się
tu dla wspólnika na liniowym: jego przychody ze spółki nie łączą się z przychodami opodatkowanymi
skalą (art. 8 ust. 1a), więc są odrębną podstawą 19 %. Wspólnik na skali wymaga dochodu z innych
źródeł, którego program nie prowadzi, więc dla niego zaliczki nie ma.

Składki wspólnika (społeczne i zdrowotna zapłacone) wpisuje człowiek za każdy miesiąc, a zaliczka odlicza je od
dochodu (art. 30c ust. 2 ustawy o PIT). Brak wpisu za któryś miesiąc od stycznia to odmowa, nie zero: program nie zgaduje składek.

Udział ma okres obowiązywania. Art. 8 ust. 1 dzieli przychód według prawa do udziału w zysku, ale nie mówi,
który udział obowiązuje, gdy zestaw wspólników zmienia się w roku, ani jak podzielić dochód narastający między
udziały sprzed i po zmianie. Dlatego zaliczki nie liczą się przez taką zmianę (`zestaw_na_okres`).

Moduł nie sprawdza formy prawnej podmiotu: to rozstrzyga `uslugi`. Dane, w tym udziały i daty, wpisuje
człowiek; tu są tylko arytmetyka, odczyt KPiR i zapis wierszy."""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Any

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import remanent_miesieczny as kpir_remanent_miesieczny
from eliczydlo.podatki import obliczenia, rejestr_regul

ENCJA_WSPOLNIK = "wspolnik_spolki"
ENCJA_ZALICZKA = "zaliczka_wspolnika"

FORMY_OPODATKOWANIA: tuple[str, ...] = ("liniowy", "skala")

_GROSZ = Decimal("0.01")
_ZERO = Decimal("0")

ENCJA_SKLADKI = "skladki_wspolnika_spolki"
KOD_SKLADKI_BRAK = "spolka.skladki_brak"
KOD_SKLADKI_ZAMROZONE = "spolka.skladki_zamrozone"
#: Limit odliczenia zdrowotnej jest w rejestrze (`SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY`), bo kwotę ogasza obwieszczenie.


@dataclass(frozen=True)
class Wspolnik:
    id: int
    nazwa: str
    udzial: Fraction
    forma_opodatkowania: str
    obowiazuje_od: date | None
    obowiazuje_do: date | None


@dataclass(frozen=True)
class SkladkiWspolnika:
    """Składki wspólnika za jeden miesiąc, zapłacone i wpisane przez człowieka. `miesiac` w postaci RRRR-MM."""

    wspolnik_id: int
    miesiac: str
    spoleczne: Decimal
    zdrowotna: Decimal


@dataclass(frozen=True)
class ZaliczkaWspolnika:
    wspolnik_id: int
    nazwa: str
    miesiac: str
    udzial: Fraction
    dochod_udzialu: Decimal
    podstawa_narastajaco_zl: Decimal
    zaliczka_narastajaco: Decimal
    zaliczka: Decimal
    stawka: Decimal
    #: Składki odliczone od dochodu narastająco do tego miesiąca (art. 30c ust. 2 pkt 1 i 2).
    odliczona_spoleczne: Decimal
    odliczona_zdrowotna: Decimal

    @property
    def opis_odliczen(self) -> str:
        return opis_odliczen(self.odliczona_spoleczne, self.odliczona_zdrowotna)


def opis_odliczen(spoleczne: Decimal, zdrowotna: Decimal) -> str:
    """Zdanie o składkach odliczonych od dochodu. Zero obu składek to „nie odliczono”, nie zgadywana kwota."""
    if spoleczne == _ZERO and zdrowotna == _ZERO:
        return "Od dochodu nie odliczono składek wspólnika."
    return (
        f"Od dochodu odliczono składki wspólnika: społeczne {formatuj_kwote(spoleczne)} zł, "
        f"zdrowotną {formatuj_kwote(zdrowotna)} zł (art. 30c ust. 2 ustawy o PIT)."
    )


def _data_z_bazy(wartosc: str | None) -> date | None:
    return None if wartosc is None else date.fromisoformat(wartosc)


def wczytaj_wspolnikow(conn: sqlite3.Connection) -> tuple[Wspolnik, ...]:
    wiersze = conn.execute(
        "SELECT id, nazwa, udzial_licznik, udzial_mianownik, forma_opodatkowania, obowiazuje_od, obowiazuje_do "
        "FROM wspolnik_spolki ORDER BY id"
    ).fetchall()
    return tuple(
        Wspolnik(
            id=int(w[0]),
            nazwa=str(w[1]),
            udzial=Fraction(int(w[2]), int(w[3])),
            forma_opodatkowania=str(w[4]),
            obowiazuje_od=_data_z_bazy(w[5]),
            obowiazuje_do=_data_z_bazy(w[6]),
        )
        for w in wiersze
    )


def suma_udzialow(wspolnicy: tuple[Wspolnik, ...]) -> Fraction:
    return sum((w.udzial for w in wspolnicy), Fraction(0))


def _obowiazuje(w: Wspolnik, dzien: date) -> bool:
    return (
        w.obowiazuje_od is not None
        and w.obowiazuje_od <= dzien
        and (w.obowiazuje_do is None or dzien <= w.obowiazuje_do)
    )


def wspolnicy_na_dzien(wspolnicy: tuple[Wspolnik, ...], dzien: date) -> tuple[Wspolnik, ...]:
    """Wspólnicy, których udział obowiązuje w `dzien`. Wiersz bez początku okresu nie obowiązuje nigdy."""
    return tuple(w for w in wspolnicy if _obowiazuje(w, dzien))


def _granice(w: Wspolnik) -> tuple[date, ...]:
    """Dni, od których stan wspólnika się zmienia: początek okresu i dzień po jego końcu."""
    granice = [] if w.obowiazuje_od is None else [w.obowiazuje_od]
    if w.obowiazuje_do is not None:
        granice.append(w.obowiazuje_do + timedelta(days=1))
    return tuple(granice)


def zestaw_na_okres(wspolnicy: tuple[Wspolnik, ...], pierwszy: date, ostatni: date) -> tuple[Wspolnik, ...]:
    """Wspólnicy za okres `pierwszy`..`ostatni` (narastająco od początku roku). Odmawia, gdy któryś wiersz nie ma
    początku okresu albo gdy w okresie obowiązują dwa różne niepuste zestawy (wspólnik, udział): wtedy nie wiadomo,
    jaki udział dotyczy dochodu sprzed zmiany, a przepis tego nie rozstrzyga. Początek pierwszego zestawu w roku
    nie jest zmianą, bo przed nim w spółce nie było wspólników ani dochodu do podziału."""
    for w in wspolnicy:
        if w.obowiazuje_od is None:
            raise NieprawidloweDaneError(
                f"Wspólnik {w.nazwa!r} nie ma wpisanego początku okresu udziału, więc program nie wie, od kiedy "
                "jego udział obowiązuje. Uzupełnij go: `spolka wspolnik popraw --od-dnia`.",
                kod="spolka.wspolnik_bez_okresu",
            )
    punkty = sorted({pierwszy, *(g for w in wspolnicy for g in _granice(w) if pierwszy < g <= ostatni)})
    pierwszy_zestaw: frozenset[tuple[int, Fraction]] | None = None
    for punkt in punkty:
        zestaw = frozenset((w.id, w.udzial) for w in wspolnicy_na_dzien(wspolnicy, punkt))
        if not zestaw:
            continue
        if pierwszy_zestaw is None:
            pierwszy_zestaw = zestaw
        elif zestaw != pierwszy_zestaw:
            raise NieprawidloweDaneError(
                f"Zestaw wspólników zmienia się {punkt.isoformat()}, w okresie od {pierwszy.isoformat()} do "
                f"{ostatni.isoformat()}. Art. 8 ust. 1 ustawy o PIT nie mówi, który udział obowiązuje przed zmianą "
                "ani jak podzielić dochód narastający między udziały, więc zaliczki nie są liczone.",
                kod="spolka.zmiana_wspolnikow_w_okresie",
            )
    return wspolnicy_na_dzien(wspolnicy, ostatni)


def _sprawdz_udzial_i_forme(udzial: Fraction, forma_opodatkowania: str) -> None:
    if not (Fraction(0) < udzial <= Fraction(1)):
        raise NieprawidloweDaneError(
            f"Udział {udzial} jest poza przedziałem (0, 1]. Podaj udział jako ułamek, np. 1/2.",
            kod="spolka.udzial_poza_zakresem",
        )
    if forma_opodatkowania not in FORMY_OPODATKOWANIA:
        raise NieprawidloweDaneError(
            f"Forma opodatkowania {forma_opodatkowania!r} nieznana: dozwolone liniowy albo skala.",
            kod="spolka.forma_wspolnika_nieznana",
        )


def _dane_wspolnika(w: Wspolnik) -> dict[str, Any]:
    return {
        "nazwa": w.nazwa,
        "udzial": f"{w.udzial.numerator}/{w.udzial.denominator}",
        "forma_opodatkowania": w.forma_opodatkowania,
        "obowiazuje_od": None if w.obowiazuje_od is None else w.obowiazuje_od.isoformat(),
        "obowiazuje_do": None if w.obowiazuje_do is None else w.obowiazuje_do.isoformat(),
    }


def dodaj_wspolnika(
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    udzial: Fraction,
    forma_opodatkowania: str,
    obowiazuje_od: date,
    kontekst: Kontekst,
) -> Wspolnik:
    """Zapisuje wspólnika od `obowiazuje_od`. Odmawia, gdy udział spoza (0, 1], gdy forma nieznana albo gdy suma
    udziałów obowiązujących tego dnia przekroczyłaby całość: udziały spółki dzielą jej dochód co do grosza,
    więc nadwyżka oznacza pomyłkę w danych, a nie wspólnika do dopisania."""
    nazwa = nazwa.strip()
    if not nazwa:
        raise NieprawidloweDaneError(
            "Wspólnik musi mieć nazwę (imię i nazwisko albo firmę).",
            kod="spolka.wspolnik_brak_nazwy",
        )
    _sprawdz_udzial_i_forme(udzial, forma_opodatkowania)
    istniejacy = wczytaj_wspolnikow(conn)
    bez_okresu = [w.nazwa for w in istniejacy if w.obowiazuje_od is None]
    if bez_okresu:
        raise NieprawidloweDaneError(
            f"Wspólnicy bez wpisanego początku okresu: {', '.join(map(repr, bez_okresu))}. Suma udziałów bez nich "
            "nie jest pewna, więc nowy wspólnik nie jest dopisywany. Uzupełnij ich: `spolka wspolnik popraw --od-dnia`.",
            kod="spolka.wspolnik_bez_okresu",
        )
    aktywni = wspolnicy_na_dzien(istniejacy, obowiazuje_od)
    if suma_udzialow(aktywni) + udzial > Fraction(1):
        raise NieprawidloweDaneError(
            f"Suma udziałów wspólników obowiązujących od {obowiazuje_od.isoformat()} przekroczyłaby 1 "
            f"(obecnie {suma_udzialow(aktywni)}, dodawany {udzial}). Popraw udział istniejącego wspólnika "
            "(`spolka wspolnik popraw`) albo podaj mniejszy udział.",
            kod="spolka.udzialy_przekraczaja_calosc",
        )
    licznik, mianownik = udzial.numerator, udzial.denominator
    with transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO wspolnik_spolki (nazwa, udzial_licznik, udzial_mianownik, forma_opodatkowania, "
            "obowiazuje_od) VALUES (?, ?, ?, ?, ?)",
            (nazwa, licznik, mianownik, forma_opodatkowania, obowiazuje_od.isoformat()),
        )
        wspolnik_id = int(kursor.lastrowid or 0)
        dziennik.zapisz(
            conn,
            "spolka.wspolnik.dodaj",
            ENCJA_WSPOLNIK,
            dane_po={
                "nazwa": nazwa,
                "udzial": f"{licznik}/{mianownik}",
                "forma_opodatkowania": forma_opodatkowania,
                "obowiazuje_od": obowiazuje_od.isoformat(),
                "kontekst": kontekst.command_id,
            },
            encja_id=wspolnik_id,
        )
    return Wspolnik(
        id=wspolnik_id,
        nazwa=nazwa,
        udzial=udzial,
        forma_opodatkowania=forma_opodatkowania,
        obowiazuje_od=obowiazuje_od,
        obowiazuje_do=None,
    )


def _wspolnik_po_id(conn: sqlite3.Connection, wspolnik_id: int) -> Wspolnik:
    for w in wczytaj_wspolnikow(conn):
        if w.id == wspolnik_id:
            return w
    raise NieprawidloweDaneError(f"Nie ma wspólnika nr {wspolnik_id}.", kod="spolka.wspolnik_nie_ma")


def _stan_w_dniu(w: Wspolnik | None, dzien: date) -> tuple[Fraction, str] | None:
    """Udział i forma wspólnika w `dzien` albo None, gdy wtedy nie obowiązuje. Wiersz bez początku okresu
    powstał przed okresami: zaliczki zapisane za jego lata liczono z nim przez cały rok, więc tu obowiązuje zawsze."""
    if w is None:
        return None
    if w.obowiazuje_od is not None and dzien < w.obowiazuje_od:
        return None
    if w.obowiazuje_do is not None and dzien > w.obowiazuje_do:
        return None
    return (w.udzial, w.forma_opodatkowania)


def _zmienia_w_oknie(stary: Wspolnik | None, nowy: Wspolnik | None, pierwszy: date, ostatni: date) -> bool:
    """Czy zmiana wiersza zmienia udział, formę albo obecność wspólnika w którymkolwiek dniu okna od
    `pierwszy` do `ostatni` (włącznie). Stan wspólnika zmienia się tylko w początku albo po końcu okresu,
    więc wystarczy sprawdzić te dni."""
    punkty = {pierwszy}
    for w in (stary, nowy):
        if w is not None:
            punkty.update(g for g in _granice(w) if pierwszy < g <= ostatni)
    return any(_stan_w_dniu(stary, p) != _stan_w_dniu(nowy, p) for p in punkty)


def _odmow_zmiany_wiersza(conn: sqlite3.Connection, stary: Wspolnik, nowy: Wspolnik | None) -> None:
    """Zmiana wiersza nie cofa zapisanych zaliczek. Odmawia, gdy zmiana dotknie miesięcy już policzonych: okno to
    od 1 stycznia do końca ostatniego policzonego miesiąca roku. Dni późniejsze nie wpływają na zaliczki, więc
    wyjście wspólnika po ostatnim policzonym miesiącu przechodzi. Lata bez zaliczek przechodzą."""
    ostatnie = conn.execute(
        "SELECT substr(miesiac, 1, 4), MAX(miesiac) FROM zaliczka_wspolnika GROUP BY substr(miesiac, 1, 4) ORDER BY 1"
    ).fetchall()
    for rok_tekst, ostatni_miesiac in ostatnie:
        rok, mies = int(rok_tekst), int(ostatni_miesiac[5:7])
        ostatni_dzien = date(rok, mies, calendar.monthrange(rok, mies)[1])
        if _zmienia_w_oknie(stary, nowy, date(rok, 1, 1), ostatni_dzien):
            raise NieprawidloweDaneError(
                f"Zaliczki wspólników za {rok} rok są policzone do {ostatni_miesiac}, a ta zmiana udziału, formy "
                "albo okresu zmieniłaby ich podstawę w tym okresie. Zmiana sama nie cofa zaliczek. Cofnij je od "
                f"ostatniego miesiąca poleceniem `spolka zaliczki cofnij --miesiac RRRR-MM` (od {ostatni_miesiac} "
                "w dół, aż do miesiąca zmiany), potem zapisz zmianę i policz zaliczki ponownie.",
                kod="spolka.zaliczka_juz_policzona",
            )


def popraw_wspolnika(
    conn: sqlite3.Connection,
    *,
    wspolnik_id: int,
    udzial: Fraction,
    forma_opodatkowania: str,
    obowiazuje_od: date,
    kontekst: Kontekst,
) -> Wspolnik:
    """Poprawka wpisu wspólnika: udział, forma i początek okresu. Zapis w dzienniku z wartościami przed i po.
    Odmawia, gdy zmiana zmieniłaby udział, formę albo okres w jakimkolwiek roku z zapisanymi zaliczkami."""
    stary = _wspolnik_po_id(conn, wspolnik_id)
    _sprawdz_udzial_i_forme(udzial, forma_opodatkowania)
    if stary.obowiazuje_do is not None and obowiazuje_od > stary.obowiazuje_do:
        raise NieprawidloweDaneError(
            f"Początek okresu {obowiazuje_od.isoformat()} wypada po końcu {stary.obowiazuje_do.isoformat()}.",
            kod="spolka.okres_zly",
        )
    nowy = Wspolnik(
        id=wspolnik_id,
        nazwa=stary.nazwa,
        udzial=udzial,
        forma_opodatkowania=forma_opodatkowania,
        obowiazuje_od=obowiazuje_od,
        obowiazuje_do=stary.obowiazuje_do,
    )
    _odmow_zmiany_wiersza(conn, stary, nowy)
    licznik, mianownik = udzial.numerator, udzial.denominator
    with transakcja(conn):
        conn.execute(
            "UPDATE wspolnik_spolki SET udzial_licznik = ?, udzial_mianownik = ?, forma_opodatkowania = ?, "
            "obowiazuje_od = ? WHERE id = ?",
            (licznik, mianownik, forma_opodatkowania, obowiazuje_od.isoformat(), wspolnik_id),
        )
        dziennik.zapisz(
            conn,
            "spolka.wspolnik.popraw",
            ENCJA_WSPOLNIK,
            dane_przed=_dane_wspolnika(stary),
            dane_po={**_dane_wspolnika(nowy), "kontekst": kontekst.command_id},
            encja_id=wspolnik_id,
        )
    return nowy


def zakoncz_wspolnika(
    conn: sqlite3.Connection,
    *,
    wspolnik_id: int,
    obowiazuje_do: date | None,
    kontekst: Kontekst,
) -> Wspolnik:
    """Ostatni dzień udziału wspólnika (wyjście ze spółki albo koniec udziału). `None` zdejmuje koniec i zostawia
    udział bez końca, np. po omyłkowym wpisie daty. Odmawia, gdy wiersz nie ma początku okresu, gdy koniec wypada
    przed początkiem albo gdy zmieniłby dzień w roku z zapisanymi zaliczkami."""
    stary = _wspolnik_po_id(conn, wspolnik_id)
    if stary.obowiazuje_od is None:
        raise NieprawidloweDaneError(
            f"Wspólnik {stary.nazwa!r} nie ma początku okresu, więc nie ma czego zakończyć. Najpierw uzupełnij "
            "go: `spolka wspolnik popraw --od-dnia`.",
            kod="spolka.wspolnik_bez_okresu",
        )
    if obowiazuje_do is None and stary.obowiazuje_do is None:
        raise NieprawidloweDaneError(
            f"Udział wspólnika {stary.nazwa!r} nie ma końca, więc nie ma czego usuwać.",
            kod="spolka.okres_zly",
        )
    if obowiazuje_do is not None and obowiazuje_do < stary.obowiazuje_od:
        raise NieprawidloweDaneError(
            f"Koniec okresu {obowiazuje_do.isoformat()} wypada przed początkiem {stary.obowiazuje_od.isoformat()}.",
            kod="spolka.okres_zly",
        )
    nowy = Wspolnik(
        id=wspolnik_id,
        nazwa=stary.nazwa,
        udzial=stary.udzial,
        forma_opodatkowania=stary.forma_opodatkowania,
        obowiazuje_od=stary.obowiazuje_od,
        obowiazuje_do=obowiazuje_do,
    )
    _odmow_zmiany_wiersza(conn, stary, nowy)
    with transakcja(conn):
        conn.execute(
            "UPDATE wspolnik_spolki SET obowiazuje_do = ? WHERE id = ?",
            (None if obowiazuje_do is None else obowiazuje_do.isoformat(), wspolnik_id),
        )
        dziennik.zapisz(
            conn,
            "spolka.wspolnik.zakoncz",
            ENCJA_WSPOLNIK,
            dane_przed=_dane_wspolnika(stary),
            dane_po={**_dane_wspolnika(nowy), "kontekst": kontekst.command_id},
            encja_id=wspolnik_id,
        )
    return nowy


def usun_wspolnika(conn: sqlite3.Connection, *, wspolnik_id: int, kontekst: Kontekst) -> Wspolnik:
    """Usuwa wpis wspólnika dopisany przez pomyłkę (zła osoba, udział, który nie powinien istnieć). Wiersz zapisuje się
    w dzienniku przed usunięciem, więc ślad zostaje. Odmawia, gdy usunięcie zmieniłoby udział, formę albo okres
    w roku z zapisanymi zaliczkami: zaliczka zapisana raz pomniejsza każdą następną, a program jej nie cofa."""
    stary = _wspolnik_po_id(conn, wspolnik_id)
    _odmow_zmiany_wiersza(conn, stary, None)
    skladki = [
        {"miesiac": m, "spoleczne": str(s), "zdrowotna": str(z)}
        for m, s, z in conn.execute(
            "SELECT miesiac, spoleczne_grosze, zdrowotna_grosze FROM skladki_wspolnika_spolki "
            "WHERE wspolnik_id = ? ORDER BY miesiac",
            (wspolnik_id,),
        ).fetchall()
    ]
    with transakcja(conn):
        # Składki wpisane do wspólnika idą razem z nim (klucz obcy), ale ślad zostaje w dzienniku przy wierszu wspólnika.
        conn.execute("DELETE FROM skladki_wspolnika_spolki WHERE wspolnik_id = ?", (wspolnik_id,))
        conn.execute("DELETE FROM wspolnik_spolki WHERE id = ?", (wspolnik_id,))
        dziennik.zapisz(
            conn,
            "spolka.wspolnik.usun",
            ENCJA_WSPOLNIK,
            dane_przed={**_dane_wspolnika(stary), "skladki": skladki},
            dane_po={"kontekst": kontekst.command_id},
            encja_id=wspolnik_id,
        )
    return stary


def dochod_spolki_narastajaco(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    """Dochód spółki od stycznia do `miesiac` włącznie z KPiR: przychód (kol. 11) minus
    koszty (kol. 12, 13 i 16) tak jak w `podatki.obliczenia.dochod`, plus różnica remanentowa z
    `kpir.remanent_miesieczny.roznica_narastajaco` (art. 44 ust. 2 ustawy o PIT). Składek społecznych
    spółka nie ma, bo płacą je wspólnicy ze swojej części. Wynagrodzenie w naturze (tabela
    `wynagrodzenie_natura`) jest już w kol. 12, 13 albo 16, więc odejmuje się je z kosztów tak jak
    w `kpir.kolumny.koszty_do_dochodu` (objaśnienie 22 pkt 2 lit. b)."""
    rok = miesiac[:4]
    wiersze = conn.execute(
        "SELECT k.kol11_razem_przychod, k.kol12_zakup_towarow, k.kol13_koszty_uboczne_zakupu, "
        "k.kol16_razem_wydatki, COALESCE(n.kwota, '0') "
        "FROM kpir_wpis AS k LEFT JOIN wynagrodzenie_natura AS n ON n.kpir_wpis_id = k.id "
        "WHERE k.miesiac >= ? AND k.miesiac <= ?",
        (f"{rok}-01", miesiac),
    ).fetchall()
    dochod = _ZERO
    for przychod, k12, k13, k16, natura in wiersze:
        dochod += obliczenia.dochod(
            Decimal(przychod), Decimal(k12), Decimal(k13), Decimal(k16) - Decimal(natura)
        )
    # Zmiany kosztu z korekt błędu rachunkowego do zamkniętych miesięcy roku (migracja 0473) zmniejszają dochód
    # narastająco, tak jak koszty wpisów.
    dochod -= kpir_model.suma_poprawy_kosztu(conn, f"{rok}-01", miesiac)
    # Ta sama funkcja co w zaliczce JDG: narastająco, za miesiąc ze spisem albo od miesiąca remanentu końcowego roku.
    # Dochod spolki idzie do wspólników przez udziały raz, a zeznanie i składka czytają ten sam wynik.
    return dochod + kpir_remanent_miesieczny.roznica_narastajaco(conn, miesiac)


def _zaliczki_wspolnika_w_roku_przed(
    conn: sqlite3.Connection, wspolnik_id: int, miesiac: str
) -> Decimal:
    """Suma zaliczek zapisanych dla wspólnika w tym samym roku przed `miesiac`."""
    rok = miesiac[:4]
    wartosc = conn.execute(
        "SELECT COALESCE(SUM(zaliczka_grosze), 0) FROM zaliczka_wspolnika "
        "WHERE wspolnik_id = ? AND miesiac >= ? AND miesiac < ?",
        (wspolnik_id, f"{rok}-01", miesiac),
    ).fetchone()[0]
    return Decimal(int(wartosc)) / Decimal(100)


def _miesiace_od_stycznia(miesiac: str) -> tuple[str, ...]:
    """Miesiące roku od stycznia do `miesiac` w postaci RRRR-MM (w tym ten ostatni)."""
    rok, ostatni = miesiac[:4], int(miesiac[5:7])
    return tuple(f"{rok}-{m:02d}" for m in range(1, ostatni + 1))


def wczytaj_skladki_roku(conn: sqlite3.Connection, wspolnik_id: int, rok: str) -> tuple[SkladkiWspolnika, ...]:
    """Wpisane składki wspólnika za rok, miesiąc po miesiącu."""
    wiersze = conn.execute(
        "SELECT wspolnik_id, miesiac, spoleczne_grosze, zdrowotna_grosze FROM skladki_wspolnika_spolki "
        "WHERE wspolnik_id = ? AND miesiac >= ? AND miesiac <= ? ORDER BY miesiac",
        (wspolnik_id, f"{rok}-01", f"{rok}-12"),
    ).fetchall()
    return tuple(
        SkladkiWspolnika(
            wspolnik_id=int(w[0]),
            miesiac=str(w[1]),
            spoleczne=Decimal(int(w[2])) / Decimal(100),
            zdrowotna=Decimal(int(w[3])) / Decimal(100),
        )
        for w in wiersze
    )


def _skladki_narastajaco(conn: sqlite3.Connection, wspolnik_id: int, miesiac: str) -> tuple[Decimal, Decimal, list[str]]:
    """Suma składek wspólnika od stycznia do `miesiac` i lista miesięcy bez wpisu (kolejność roku)."""
    wpisane = {s.miesiac: s for s in wczytaj_skladki_roku(conn, wspolnik_id, miesiac[:4]) if s.miesiac <= miesiac}
    brak = [m for m in _miesiace_od_stycznia(miesiac) if m not in wpisane]
    spoleczne = sum((s.spoleczne for s in wpisane.values()), _ZERO)
    zdrowotna = sum((s.zdrowotna for s in wpisane.values()), _ZERO)
    return spoleczne, zdrowotna, brak


def _ponad_grosze(kwota: Decimal) -> bool:
    """Czy liczba ma więcej miejsc po przecinku niż dwa. Wykładnik liczby skończonej to liczba całkowita;
    dla NaN i Infinity Decimal podaje napis, więc napis także odmawia (bez porównania napisu z liczbą)."""
    wykladnik = kwota.as_tuple().exponent
    return not isinstance(wykladnik, int) or wykladnik < -2


def zapisz_skladki(
    conn: sqlite3.Connection,
    *,
    wspolnik_id: int,
    miesiac: str,
    spoleczne: Decimal,
    zdrowotna: Decimal,
    kontekst: Kontekst,
) -> SkladkiWspolnika:
    """Zapisuje składki wspólnika za `miesiac`: wpis dopisuje albo poprawia, każdy zapis zostaje w dzienniku.
    Odmawia, gdy zaliczka wspólnika za ten miesiąc albo późniejszy już została policzona: zaliczka zapisana raz
    odlicza te składki od dochodu narastająco, więc ich zmiana zmieniłaby zapisane liczenie."""
    wspolnik = _wspolnik_po_id(conn, wspolnik_id)
    if not spoleczne.is_finite() or not zdrowotna.is_finite():
        raise NieprawidloweDaneError(
            "Składka musi być liczbą skończoną. Podaj kwotę w złotych i groszach, np. 1234,56.",
            kod="spolka.skladki_nieskonczone",
        )
    if spoleczne < 0 or zdrowotna < 0:
        raise NieprawidloweDaneError(
            "Składki nie mogą być ujemne. Pusta albo ujemna kwota to odmowa; zero wpisz jako 0.",
            kod="spolka.skladki_ujemne",
        )
    if _ponad_grosze(spoleczne) or _ponad_grosze(zdrowotna):
        raise NieprawidloweDaneError(
            "Składka podana z większą liczbą groszy niż dwie. Podaj kwotę w złotych i groszach, np. 1234,56.",
            kod="spolka.skladki_grosze",
        )
    pozniejsza = conn.execute(
        "SELECT MIN(miesiac) FROM zaliczka_wspolnika WHERE wspolnik_id = ? AND miesiac >= ? AND miesiac <= ?",
        (wspolnik_id, miesiac, f"{miesiac[:4]}-12"),
    ).fetchone()[0]
    if pozniejsza is not None:
        raise NieprawidloweDaneError(
            f"Zaliczka wspólnika {wspolnik.nazwa!r} za {pozniejsza} jest już policzona i odlicza składki za {miesiac}. "
            "Najpierw cofnij zaliczki od ostatniego miesiąca (`spolka zaliczki cofnij`), potem wpisz składki.",
            kod=KOD_SKLADKI_ZAMROZONE,
        )
    licznik_spoleczne = int(spoleczne * 100)
    licznik_zdrowotna = int(zdrowotna * 100)
    stary = conn.execute(
        "SELECT spoleczne_grosze, zdrowotna_grosze FROM skladki_wspolnika_spolki WHERE wspolnik_id = ? AND miesiac = ?",
        (wspolnik_id, miesiac),
    ).fetchone()
    with transakcja(conn):
        if stary is None:
            conn.execute(
                "INSERT INTO skladki_wspolnika_spolki (wspolnik_id, miesiac, spoleczne_grosze, zdrowotna_grosze) "
                "VALUES (?, ?, ?, ?)",
                (wspolnik_id, miesiac, licznik_spoleczne, licznik_zdrowotna),
            )
        else:
            conn.execute(
                "UPDATE skladki_wspolnika_spolki SET spoleczne_grosze = ?, zdrowotna_grosze = ? "
                "WHERE wspolnik_id = ? AND miesiac = ?",
                (licznik_spoleczne, licznik_zdrowotna, wspolnik_id, miesiac),
            )
        dziennik.zapisz(
            conn,
            "spolka.skladki.zapisz",
            ENCJA_SKLADKI,
            dane_przed=None if stary is None else {
                "miesiac": miesiac,
                "spoleczne": str(Decimal(stary[0]) / 100),
                "zdrowotna": str(Decimal(stary[1]) / 100),
            },
            dane_po={
                "miesiac": miesiac,
                "spoleczne": str(spoleczne),
                "zdrowotna": str(zdrowotna),
                "kontekst": kontekst.command_id,
            },
            encja_id=wspolnik_id,
        )
    return SkladkiWspolnika(wspolnik_id=wspolnik_id, miesiac=miesiac, spoleczne=spoleczne, zdrowotna=zdrowotna)


def miesiac_juz_policzony(conn: sqlite3.Connection, miesiac: str) -> bool:
    wiersz = conn.execute(
        "SELECT 1 FROM zaliczka_wspolnika WHERE miesiac = ? LIMIT 1", (miesiac,)
    ).fetchone()
    return wiersz is not None


def _luki_zaliczek(conn: sqlite3.Connection, miesiac: str, wspolnicy: tuple[Wspolnik, ...]) -> list[str]:
    """Miesiące od stycznia do poprzedniego, w których dochód narastający spółki jest dodatni, a któryś wspólnik
    obowiązujący w tym miesiącu nie ma zapisanej zaliczki."""
    wynik: list[str] = []
    for poprzedni in _miesiace_od_stycznia(miesiac)[:-1]:
        if dochod_spolki_narastajaco(conn, poprzedni) <= 0:
            continue
        # Wspólnik, który wchodzi w połowie miesiąca, ma dochód za ten miesiąc, więc obowiązywanie sprawdza się
        # na ostatni dzień miesiąca, a nie na pierwszy.
        ostatni = ostatni_dzien_miesiaca(poprzedni)
        for w in wspolnicy:
            if not _obowiazuje(w, ostatni):
                continue
            ma_zaliczke = conn.execute(
                "SELECT 1 FROM zaliczka_wspolnika WHERE wspolnik_id = ? AND miesiac = ? LIMIT 1",
                (w.id, poprzedni),
            ).fetchone()
            if ma_zaliczke is None:
                wynik.append(poprzedni)
                break
    return wynik


def policz_zaliczki(
    conn: sqlite3.Connection,
    *,
    miesiac: str,
    wspolnicy: tuple[Wspolnik, ...],
    dochod_spolki: Decimal,
    kontekst: Kontekst,
) -> tuple[ZaliczkaWspolnika, ...]:
    """Liczy i zapisuje zaliczkę każdego wspólnika za `miesiac`.

    Dochód narastający spółki dzieli się według udziałów, zaokrągla do pełnych złotych
    (art. 63 § 1 Ordynacji podatkowej), liczy 19 % narastająco i odejmuje zaliczki zapisane
    wcześniej w roku. Wynik nie jest ujemny, bo nadpłatę rozlicza się w rocznym PIT-36L."""
    pozniejszy = conn.execute(
        "SELECT MIN(miesiac) FROM zaliczka_wspolnika WHERE miesiac > ? AND miesiac <= ?",
        (miesiac, f"{miesiac[:4]}-12"),
    ).fetchone()[0]
    if pozniejszy is not None:
        # Zaliczka za późniejszy miesiąc jest narastająca i zawiera już ten miesiąc.
        raise NieprawidloweDaneError(
            f"Zaliczki za {pozniejszy} są już policzone, a obejmują dochód od stycznia, więc także za {miesiac}. "
            "Osobna zaliczka za wcześniejszy miesiąc policzyłaby ten dochód drugi raz.",
            kod="spolka.zaliczka_wczesniejszy_miesiac",
        )
    # Zaliczka odejmuje tylko zapisane zaliczki z tego roku. Miesiąc z dochodem narastającym bez zaliczki wspólnika
    # zostawiłby zaliczkę za ten miesiąc bez odjęcia, więc odmowa idzie przed zapisem i wymienia takie miesiące.
    luki = _luki_zaliczek(conn, miesiac, wspolnicy)
    if luki:
        wymienione = " i ".join(luki)
        raise NieprawidloweDaneError(
            f"Zaliczki za {wymienione} nie są policzone, a dochód spółki od stycznia już tam jest. "
            f"Zaliczka za {miesiac} odjęłaby tylko zapisane zaliczki, więc nie obejmie całego roku. "
            "CO ZROBIĆ: policz zaliczki za te miesiące po kolei, od najwcześniejszego.",
            kod="spolka.zaliczki_luka",
        )
    stawka = rejestr_regul.wartosc(
        rejestr_regul.PIT_LINIOWY_STAWKA, date(int(miesiac[:4]), int(miesiac[5:7]), 1)
    )
    # Składki wpisane przez człowieka za każdy miesiąc od stycznia: brak któregokolwiek to odmowa przed zapisem.
    skladki: dict[int, tuple[Decimal, Decimal]] = {}
    braki: list[str] = []
    for w in wspolnicy:
        spoleczne, zdrowotna, brak = _skladki_narastajaco(conn, w.id, miesiac)
        skladki[w.id] = (spoleczne, zdrowotna)
        if brak:
            braki.append(f"{w.nazwa!r}: {', '.join(brak)}")
    if braki:
        raise NieprawidloweDaneError(
            "Brak wpisanych składek wspólnika za miesiące od stycznia: " + "; ".join(braki) + ". Wpisz je poleceniem "
            "`spolka skladki zapisz` (zero, jeśli wspólnik nie płacił), bo program nie zgaduje składek.",
            kod=KOD_SKLADKI_BRAK,
        )
    # Zdrowotna odliczana jest do limitu roku (art. 30c ust. 2 pkt 2), limit z rejestru reguł (obwieszczenie na rok).
    limit_zdrowotnej = rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, date(int(miesiac[:4]), 1, 1)
    )
    wyniki: list[ZaliczkaWspolnika] = []
    with transakcja(conn):
        for w in wspolnicy:
            spoleczne, zdrowotna = skladki[w.id]
            odliczona_zdrowotna = min(zdrowotna, limit_zdrowotnej)
            dochod_udzialu = (dochod_spolki * Decimal(w.udzial.numerator) / Decimal(w.udzial.denominator)).quantize(
                _GROSZ, rounding=ROUND_HALF_UP
            )
            # Podstawa to dochód udziału bez składek, w pełnych złotych. Strata daje podstawę zero, nie ujemną: baza nie
            # przyjmuje ujemnej podstawy (CHECK w 0134), a nadpłatę rozlicza PIT-36L (jak w docstringu funkcji).
            podstawa_zl = max(
                (dochod_udzialu - spoleczne - odliczona_zdrowotna).quantize(Decimal("1"), rounding=ROUND_HALF_UP),
                _ZERO,
            )
            zaliczka_narast = obliczenia.podatek_liniowy(podstawa_zl, stawka_pit=stawka)
            wczesniej = _zaliczki_wspolnika_w_roku_przed(conn, w.id, miesiac)
            zaliczka = max(zaliczka_narast - wczesniej, _ZERO)
            conn.execute(
                "INSERT INTO zaliczka_wspolnika (wspolnik_id, miesiac, dochod_udzialu_grosze, "
                "podstawa_narastajaco_zl, zaliczka_narastajaco_grosze, zaliczka_grosze, stawka, "
                "odliczona_spoleczne_grosze, odliczona_zdrowotna_grosze) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    w.id,
                    miesiac,
                    int(dochod_udzialu * 100),
                    int(podstawa_zl),
                    int(zaliczka_narast * 100),
                    int(zaliczka * 100),
                    str(stawka),
                    int(spoleczne * 100),
                    int(odliczona_zdrowotna * 100),
                ),
            )
            dziennik.zapisz(
                conn,
                "spolka.zaliczka.policz",
                ENCJA_ZALICZKA,
                dane_po={
                    "miesiac": miesiac,
                    "wspolnik_id": w.id,
                    "zaliczka_zl": str(zaliczka),
                    "odliczona_spoleczne_zl": str(spoleczne),
                    "odliczona_zdrowotna_zl": str(odliczona_zdrowotna),
                    "kontekst": kontekst.command_id,
                },
                encja_id=w.id,
            )
            wyniki.append(
                ZaliczkaWspolnika(
                    wspolnik_id=w.id,
                    nazwa=w.nazwa,
                    miesiac=miesiac,
                    udzial=w.udzial,
                    dochod_udzialu=dochod_udzialu,
                    podstawa_narastajaco_zl=podstawa_zl,
                    zaliczka_narastajaco=zaliczka_narast,
                    zaliczka=zaliczka,
                    stawka=stawka,
                    odliczona_spoleczne=spoleczne,
                    odliczona_zdrowotna=odliczona_zdrowotna,
                )
            )
    return tuple(wyniki)


def cofnij_zaliczki(conn: sqlite3.Connection, *, miesiac: str, kontekst: Kontekst) -> int:
    """Usuwa zaliczki za `miesiac`. Późniejsze zaliczki tego roku odjęły już tę kwotę, więc cofa się od ostatniej."""
    with transakcja(conn):
        if not miesiac_juz_policzony(conn, miesiac):
            raise NieprawidloweDaneError(
                f"Za {miesiac} nie ma zapisanych zaliczek wspólników.", kod="spolka.zaliczka_brak"
            )
        ostatni = conn.execute(
            "SELECT MAX(miesiac) FROM zaliczka_wspolnika WHERE substr(miesiac, 1, 4) = ?", (miesiac[:4],)
        ).fetchone()[0]
        if ostatni != miesiac:
            raise NieprawidloweDaneError(
                f"Zaliczki za {ostatni} odjęły już zaliczkę za {miesiac}. Najpierw cofnij {ostatni}.",
                kod="spolka.zaliczka_pozniejsza",
            )
        usuniete = conn.execute(
            "SELECT wspolnik_id, zaliczka_grosze FROM zaliczka_wspolnika WHERE miesiac = ? ORDER BY wspolnik_id",
            (miesiac,),
        ).fetchall()
        conn.execute("DELETE FROM zaliczka_wspolnika WHERE miesiac = ?", (miesiac,))
        for wspolnik_id, grosze in usuniete:
            dziennik.zapisz(
                conn,
                "spolka.zaliczka.cofnij",
                ENCJA_ZALICZKA,
                dane_przed={
                    "miesiac": miesiac,
                    "wspolnik_id": wspolnik_id,
                    "zaliczka_zl": str(Decimal(grosze) / 100),
                    "kontekst": kontekst.command_id,
                },
                encja_id=wspolnik_id,
            )
    return len(usuniete)


def zaliczki_za_miesiac(conn: sqlite3.Connection, miesiac: str) -> tuple[ZaliczkaWspolnika, ...]:
    """Zapisane zaliczki za miesiąc, w kolejności wspólników."""
    wiersze = conn.execute(
        "SELECT z.wspolnik_id, w.nazwa, z.miesiac, w.udzial_licznik, w.udzial_mianownik, "
        "z.dochod_udzialu_grosze, z.podstawa_narastajaco_zl, z.zaliczka_narastajaco_grosze, "
        "z.zaliczka_grosze, z.stawka, z.odliczona_spoleczne_grosze, z.odliczona_zdrowotna_grosze "
        "FROM zaliczka_wspolnika z "
        "JOIN wspolnik_spolki w ON w.id = z.wspolnik_id "
        "WHERE z.miesiac = ? ORDER BY z.wspolnik_id",
        (miesiac,),
    ).fetchall()
    return tuple(
        ZaliczkaWspolnika(
            wspolnik_id=int(w[0]),
            nazwa=str(w[1]),
            miesiac=str(w[2]),
            udzial=Fraction(int(w[3]), int(w[4])),
            dochod_udzialu=Decimal(int(w[5])) / Decimal(100),
            podstawa_narastajaco_zl=Decimal(int(w[6])),
            zaliczka_narastajaco=Decimal(int(w[7])) / Decimal(100),
            zaliczka=Decimal(int(w[8])) / Decimal(100),
            stawka=Decimal(str(w[9])),
            odliczona_spoleczne=Decimal(int(w[10])) / Decimal(100),
            odliczona_zdrowotna=Decimal(int(w[11])) / Decimal(100),
        )
        for w in wiersze
    )


def ostatni_dzien_miesiaca(miesiac: str) -> date:
    """Ostatni dzień miesiąca `RRRR-MM`, potrzebny do zakresu narastającego dochodu."""
    rok, mies = int(miesiac[:4]), int(miesiac[5:7])
    return date(rok, mies, calendar.monthrange(rok, mies)[1])
