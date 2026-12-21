"""Ulgi i odliczenia zeznania PIT-36(32) za rok, których program nie zna z księgi:
dzieci do ulgi na dzieci (art. 27f ustawy o PIT), wpłaty na IKZE (art. 26 ust. 1 pkt 2b),
darowizny (art. 26 ust. 1 pkt 9) i wydatki na internet (art. 26 ust. 1 pkt 6a).

Dane wpisuje człowiek (tabele z migracji 0218, polecenie `podatki pit36-ulgi`). Ten
moduł czyta je i liczy wartości pozycji załącznika PIT/O oraz odliczeń PIT-36. Nie
zapisuje zeznania i niczego nie wysyła.

Zasady, których program pilnuje, zamiast po cichu zmniejszać kwoty:
* darowizny: suma powyżej 6 % dochodu (art. 26 ust. 1 pkt 9 i ust. 5) to odmowa;
* wpłaty na IKZE: suma powyżej limitu z rejestru reguł to odmowa (art. 13a ust. 1a
  ustawy o IKE i IKZE);
* ulga na dzieci: liczba miesięcy nie może przekraczać miesięcy, w których dziecko było
  małoletnie (art. 27f ust. 1 i 2), a dochody liczy się po składkach (ust. 2a).

Dochód małżonka do progu to przychód minus koszty z PIT-11 wpisane w `podatki pit36-dane`.
Składek małżonka program nie zna, więc przy progu jego dochód jest tylko tym, co wpisano.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul

ODLICZA_PODATNIK = "podatnik"
ODLICZA_MALZONEK = "malzonek"

#: Rodzaj darowizny (art. 26 ust. 1 pkt 9 lit. a–e i odrębne ustawy) → pozycja PIT/O
#: dla podatnika. Małżonek darowizn nie ma w programie, więc jego pozycji nie wypełnia.
RODZAJE_DAROWIZNY: dict[str, str] = {
    "pozytku": "P_11",
    "kultu": "P_13",
    "krwiodawstwa": "P_15",
    "ksztalcenia": "P_17",
    "odbudowy": "P_19",
    "odrebna": "P_21",
}

_GROSZ = Decimal("0.01")
_ZERO = Decimal("0")


@dataclass(frozen=True)
class Dziecko:
    id: int
    imie: str
    nazwisko: str
    data_urodzenia: date
    pesel: str | None
    miesiace: int
    odlicza: str


@dataclass(frozen=True)
class WplataIkze:
    id: int
    data_wplaty: date
    kwota: Decimal


@dataclass(frozen=True)
class Darowizna:
    id: int
    rodzaj: str
    nazwa_obdarowanego: str
    identyfikator: str
    kraj: str
    kwota: Decimal


@dataclass(frozen=True)
class UlgaInternet:
    wydatki: Decimal
    rok_pierwszego_odliczenia: int


@dataclass(frozen=True)
class UlgiZeznania:
    dzieci: tuple[Dziecko, ...]
    ikze: tuple[WplataIkze, ...]
    darowizny: tuple[Darowizna, ...]
    internet: UlgaInternet | None


@dataclass(frozen=True)
class DzieckoObliczone:
    dziecko: Dziecko
    #: Miejsce w kolejności dzieci od najstarszego (art. 27f ust. 2 pkt 3).
    kolejnosc: int
    kwota_miesieczna: Decimal
    kwota_roczna: Decimal


@dataclass(frozen=True)
class UlgaNaDzieci:
    """Ulga na dzieci za rok: przysługująca kwota każdego z rodziców (art. 27f ust. 1–4)."""

    dzieci: tuple[DzieckoObliczone, ...]
    przysluguje_podatnik: Decimal
    przysluguje_malzonek: Decimal


def _kwota_grosze(kwota: Decimal) -> int:
    return int((kwota / _GROSZ).to_integral_value())


def _kwota_z_groszy(grosze: int) -> Decimal:
    return (Decimal(grosze) / 100).quantize(_GROSZ)


def wczytaj(conn: sqlite3.Connection, rok: int) -> UlgiZeznania:
    """Wpisane ulgi za `rok`. Brak wierszy to brak ulg, nie błąd."""
    dzieci = tuple(
        Dziecko(
            id=w[0],
            imie=w[1],
            nazwisko=w[2],
            data_urodzenia=date.fromisoformat(w[3]),
            pesel=w[4],
            miesiace=w[5],
            odlicza=w[6],
        )
        for w in conn.execute(
            "SELECT id, imie, nazwisko, data_urodzenia, pesel, miesiace, odlicza "
            "FROM zeznanie_pit36_dziecko WHERE rok = ? ORDER BY data_urodzenia, id",
            (rok,),
        )
    )
    ikze = tuple(
        WplataIkze(id=w[0], data_wplaty=date.fromisoformat(w[1]), kwota=_kwota_z_groszy(w[2]))
        for w in conn.execute(
            "SELECT id, data_wplaty, kwota_grosze FROM zeznanie_pit36_ikze_wplata "
            "WHERE rok = ? ORDER BY data_wplaty, id",
            (rok,),
        )
    )
    darowizny = tuple(
        Darowizna(
            id=w[0],
            rodzaj=w[1],
            nazwa_obdarowanego=w[2],
            identyfikator=w[3],
            kraj=w[4],
            kwota=_kwota_z_groszy(w[5]),
        )
        for w in conn.execute(
            "SELECT id, rodzaj, nazwa_obdarowanego, identyfikator, kraj, kwota_grosze "
            "FROM zeznanie_pit36_darowizna WHERE rok = ? ORDER BY id",
            (rok,),
        )
    )
    wiersz = conn.execute(
        "SELECT rok_pierwszego_odliczenia, wydatki_grosze FROM zeznanie_pit36_internet WHERE rok = ?",
        (rok,),
    ).fetchone()
    internet = None
    if wiersz is not None:
        internet = UlgaInternet(
            wydatki=_kwota_z_groszy(wiersz[1]),
            rok_pierwszego_odliczenia=wiersz[0],
        )
    return UlgiZeznania(dzieci=dzieci, ikze=ikze, darowizny=darowizny, internet=internet)


def _sprawdz_tekst(wartosc: str, nazwa: str) -> str:
    wynik = wartosc.strip()
    if not wynik:
        raise PodatkiError(f"Brak pola: {nazwa}.", kod="podatki.pit36_ulgi_dane")
    return wynik


def _sprawdz_kwote(kwota: Decimal, nazwa: str) -> Decimal:
    if kwota <= _ZERO or kwota != kwota.quantize(_GROSZ):
        raise PodatkiError(
            f"{nazwa}: kwota musi być dodatnia i podana z groszami (np. 100,50).",
            kod="podatki.pit36_ulgi_dane",
        )
    return kwota


def _sprawdz_date(tekst: str, nazwa: str) -> date:
    try:
        return date.fromisoformat(tekst)
    except ValueError:
        raise PodatkiError(
            f"{nazwa}: zły format daty, wpisz RRRR-MM-DD.", kod="podatki.pit36_ulgi_dane"
        ) from None


def dodaj_dziecko(
    conn: sqlite3.Connection,
    rok: int,
    *,
    imie: str,
    nazwisko: str,
    data_urodzenia: str,
    pesel: str | None,
    miesiace: int,
    odlicza: str,
) -> None:
    if odlicza not in (ODLICZA_PODATNIK, ODLICZA_MALZONEK):
        raise PodatkiError(
            "Ulgę na dziecko odlicza `podatnik` albo `malzonek`.", kod="podatki.pit36_ulgi_dane"
        )
    if not 1 <= miesiace <= 12:
        raise PodatkiError(
            "Liczba miesięcy ulgi na dziecko: od 1 do 12 (w tym niepełnych).",
            kod="podatki.pit36_ulgi_dane",
        )
    if pesel is not None and (len(pesel) != 11 or not pesel.isdigit()):
        raise PodatkiError("PESEL dziecka: 11 cyfr.", kod="podatki.pit36_ulgi_dane")
    imie_tekst = _sprawdz_tekst(imie, "imię dziecka")
    nazwisko_tekst = _sprawdz_tekst(nazwisko, "nazwisko dziecka")
    data_tekst = _sprawdz_date(data_urodzenia, "data urodzenia dziecka").isoformat()
    # Dwa wpisy tego samego dziecka liczyłyby się jako dwoje (P_48 liczy wiersze), więc drugi odmawia.
    # Baza nie ma indeksu unikalnego (migracja 0275 scala tylko identyczne wpisy), więc regułę pilnuje ten
    # kod, a przy zeznaniu `ulga_na_dzieci` odmawia powtórek, które już w bazie zostały.
    powtorka = conn.execute(
        "SELECT id FROM zeznanie_pit36_dziecko WHERE rok = ? AND "
        "((imie = ? AND nazwisko = ? AND data_urodzenia = ?) OR (? IS NOT NULL AND pesel = ?)) LIMIT 1",
        (rok, imie_tekst, nazwisko_tekst, data_tekst, pesel, pesel),
    ).fetchone()
    if powtorka is not None:
        raise PodatkiError(
            f"Dziecko {imie_tekst} {nazwisko_tekst} ({data_tekst}) jest już w zeznaniu za {rok} jako wpis nr "
            f"{powtorka[0]}. Usuń wpis nr {powtorka[0]} i dodaj dziecko ponownie z poprawną liczbą miesięcy.",
            kod="podatki.pit36_ulgi_dziecko_powtorzone",
        )
    conn.execute(
        "INSERT INTO zeznanie_pit36_dziecko (rok, imie, nazwisko, data_urodzenia, pesel, miesiace, odlicza) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (rok, imie_tekst, nazwisko_tekst, data_tekst, pesel, miesiace, odlicza),
    )


def usun_dziecko(conn: sqlite3.Connection, rok: int, id_wpisu: int) -> None:
    _usun(conn, "zeznanie_pit36_dziecko", rok, id_wpisu, "dziecka")


def dodaj_wplate_ikze(conn: sqlite3.Connection, rok: int, *, data_wplaty: str, kwota: Decimal) -> None:
    _sprawdz_kwote(kwota, "wpłata na IKZE")
    data = _sprawdz_date(data_wplaty, "data wpłaty na IKZE")
    if data.year != rok:
        raise PodatkiError(
            f"Wpłata na IKZE z {data.isoformat()} nie jest w roku {rok}, a ulga liczy wpłaty roku.",
            kod="podatki.pit36_ulgi_dane",
        )
    suma = sum((w.kwota for w in wczytaj(conn, rok).ikze), _ZERO)
    limit = _limit_ikze(rok)
    if suma + kwota > limit:
        raise PodatkiError(
            f"Wpłaty na IKZE za {rok} razem z tą wpłatą ({suma + kwota} zł) przekraczają limit "
            f"{limit} zł (art. 26 ust. 1 pkt 2b ustawy o PIT).",
            kod="podatki.ikze_limit",
        )
    conn.execute(
        "INSERT INTO zeznanie_pit36_ikze_wplata (rok, data_wplaty, kwota_grosze) VALUES (?, ?, ?)",
        (rok, data.isoformat(), _kwota_grosze(kwota)),
    )


def usun_wplate_ikze(conn: sqlite3.Connection, rok: int, id_wpisu: int) -> None:
    _usun(conn, "zeznanie_pit36_ikze_wplata", rok, id_wpisu, "wpłaty na IKZE")


def dodaj_darowizne(
    conn: sqlite3.Connection,
    rok: int,
    *,
    rodzaj: str,
    nazwa_obdarowanego: str,
    identyfikator: str,
    kraj: str,
    kwota: Decimal,
) -> None:
    if rodzaj not in RODZAJE_DAROWIZNY:
        raise PodatkiError(
            f"Rodzaj darowizny: {', '.join(RODZAJE_DAROWIZNY)}.", kod="podatki.pit36_ulgi_dane"
        )
    if len(kraj) != 2 or not kraj.isalpha() or kraj != kraj.upper():
        raise PodatkiError("Kod kraju obdarowanego: dwie wielkie litery, np. PL.", kod="podatki.pit36_ulgi_dane")
    conn.execute(
        "INSERT INTO zeznanie_pit36_darowizna (rok, rodzaj, nazwa_obdarowanego, identyfikator, kraj, kwota_grosze) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            rok,
            rodzaj,
            _sprawdz_tekst(nazwa_obdarowanego, "nazwa obdarowanego"),
            _sprawdz_tekst(identyfikator, "KRS albo NIP obdarowanego"),
            kraj,
            _kwota_grosze(_sprawdz_kwote(kwota, "darowizna")),
        ),
    )


def usun_darowizne(conn: sqlite3.Connection, rok: int, id_wpisu: int) -> None:
    _usun(conn, "zeznanie_pit36_darowizna", rok, id_wpisu, "darowizny")


def ustaw_internet(conn: sqlite3.Connection, rok: int, *, wydatki: Decimal, rok_pierwszego_odliczenia: int) -> None:
    if wydatki < _ZERO or wydatki != wydatki.quantize(_GROSZ):
        raise PodatkiError("Wydatki na internet: kwota z groszami, nie ujemna.", kod="podatki.pit36_ulgi_dane")
    if not 2000 <= rok_pierwszego_odliczenia <= rok:
        raise PodatkiError(
            f"Rok pierwszego odliczenia ulgi internetowej ({rok_pierwszego_odliczenia}) nie może być "
            f"późniejszy niż rok zeznania {rok}.",
            kod="podatki.pit36_ulgi_dane",
        )
    conn.execute(
        "INSERT INTO zeznanie_pit36_internet (rok, rok_pierwszego_odliczenia, wydatki_grosze) VALUES (?, ?, ?) "
        "ON CONFLICT (rok) DO UPDATE SET rok_pierwszego_odliczenia = excluded.rok_pierwszego_odliczenia, "
        "wydatki_grosze = excluded.wydatki_grosze, wpisano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
        (rok, rok_pierwszego_odliczenia, _kwota_grosze(wydatki)),
    )


def usun_internet(conn: sqlite3.Connection, rok: int) -> None:
    conn.execute("DELETE FROM zeznanie_pit36_internet WHERE rok = ?", (rok,))


def _usun(conn: sqlite3.Connection, tabela: str, rok: int, id_wpisu: int, nazwa: str) -> None:
    kursor = conn.execute(f"DELETE FROM {tabela} WHERE rok = ? AND id = ?", (rok, id_wpisu))
    if kursor.rowcount == 0:
        raise PodatkiError(
            f"Brak {nazwa} o numerze {id_wpisu} za {rok}.", kod="podatki.pit36_ulgi_brak"
        )


def _limit_ikze(rok: int) -> Decimal:
    return rejestr_regul.wartosc(rejestr_regul.PIT_IKZE_LIMIT_JDG, date(rok, 12, 1))


def _limit_darowizn(dochod: Decimal, rok: int) -> Decimal:
    return dochod * rejestr_regul.wartosc(rejestr_regul.PIT_DAROWIZNA_PROCENT, date(rok, 12, 1))


def _miesiace_maloletnosci(data_urodzenia: date, rok: int) -> int:
    """Ile miesięcy roku dziecko było małoletnie: miesiąc liczy się, gdy 1. dnia miesiąca
    dziecko nie ma jeszcze 18 lat (art. 27f ust. 1 i 2)."""
    dzien_18 = data_urodzenia.replace(year=data_urodzenia.year + 18)
    return sum(1 for m in range(1, 13) if date(rok, m, 1) < dzien_18)


def _powtorki_dzieci(dzieci: Sequence[Dziecko]) -> tuple[tuple[Dziecko, Dziecko], ...]:
    """Pary wpisów tego samego dziecka: ta sama osoba (imię, nazwisko, data urodzenia) albo ten
    sam PESEL. Tak samo wyznacza powtórkę `dodaj_dziecko`."""
    pary: list[tuple[Dziecko, Dziecko]] = []
    for i, a in enumerate(dzieci):
        for b in dzieci[i + 1 :]:
            ta_sama_osoba = (a.imie, a.nazwisko, a.data_urodzenia) == (b.imie, b.nazwisko, b.data_urodzenia)
            ten_sam_pesel = a.pesel is not None and a.pesel == b.pesel
            if ta_sama_osoba or ten_sam_pesel:
                pary.append((a, b))
    return tuple(pary)


def ulga_na_dzieci(
    dzieci: Sequence[Dziecko],
    *,
    rok: int,
    malzonek_wpisany: bool,
    dochod_podatnika: Decimal,
    dochod_malzonka: Decimal,
) -> UlgaNaDzieci:
    """Ulga na dzieci za `rok` (art. 27f ustawy o PIT).

    Kwota miesięczna zależy od kolejności dziecka w rodzinie (od najstarszego): pierwsze
    i drugie 92,67 zł, trzecie 166,67 zł, czwarte i kolejne 225 zł. Próg dochodu: 112 000 zł
    łącznie dla małżonków, 56 000 zł dla podatnika bez małżonka w zeznaniu; przekroczenie
    progu wyłącza ulgę w całości. Ulgę odlicza ten rodzic, który jest wpisany jako
    `odlicza` (program nie dzieli kwoty między rodziców). Powtórzony wpis tego samego dziecka
    odmawia z numerami wpisów: P_48 liczy wiersze, a program nie wybiera, który wpis jest właściwy.
    """
    powtorki = _powtorki_dzieci(dzieci)
    if powtorki:
        a, b = powtorki[0]
        raise PodatkiError(
            f"Dziecko {a.imie} {a.nazwisko} ({a.data_urodzenia.isoformat()}) jest w zeznaniu za {rok} "
            f"dwa razy (wpisy nr {a.id} i nr {b.id}). Usuń jeden z nich, np. "
            f"`podatki pit36-ulgi usun --rodzaj dziecko --rok {rok} --id {b.id}`, i dodaj dziecko "
            "ponownie z poprawną liczbą miesięcy.",
            kod="podatki.pit36_ulgi_dziecko_powtorzone",
        )
    uprawnione = sorted((d for d in dzieci if d.miesiace > 0), key=lambda d: (d.data_urodzenia, d.id))
    for lp, dziecko in enumerate(uprawnione, start=1):
        max_miesiecy = _miesiace_maloletnosci(dziecko.data_urodzenia, rok)
        if dziecko.miesiace > max_miesiecy:
            raise PodatkiError(
                f"Dziecko nr {lp} w zeznaniu za {rok}: {dziecko.miesiace} miesięcy ulgi, a w roku "
                f"ukończyło 18 lat po {max_miesiecy} miesiącach. Ulga na pełnoletnie dziecko "
                "(art. 27f ust. 6) nie jest w programie; popraw liczbę miesięcy.",
                kod="podatki.ulga_dziecko_miesiace",
            )

    if malzonek_wpisany:
        prog = rejestr_regul.wartosc(
            rejestr_regul.PIT_ULGA_DZIECKO_PROG_MALZENSKI, date(rok, 12, 1)
        )
        dochod_rodzicow = dochod_podatnika + dochod_malzonka
    else:
        prog = rejestr_regul.wartosc(rejestr_regul.PIT_ULGA_DZIECKO_PROG_SAMOTNY, date(rok, 12, 1))
        dochod_rodzicow = dochod_podatnika
    if dochod_rodzicow > prog or not uprawnione:
        return UlgaNaDzieci(dzieci=(), przysluguje_podatnik=_ZERO, przysluguje_malzonek=_ZERO)

    stawka_1_2 = rejestr_regul.wartosc(rejestr_regul.PIT_ULGA_DZIECKO_KWOTA_1_2, date(rok, 12, 1))
    stawka_3 = rejestr_regul.wartosc(rejestr_regul.PIT_ULGA_DZIECKO_KWOTA_3, date(rok, 12, 1))
    stawka_4 = rejestr_regul.wartosc(rejestr_regul.PIT_ULGA_DZIECKO_KWOTA_4, date(rok, 12, 1))

    obliczone: list[DzieckoObliczone] = []
    for kolejnosc, dziecko in enumerate(uprawnione, start=1):
        if kolejnosc <= 2:
            miesieczna = stawka_1_2
        elif kolejnosc == 3:
            miesieczna = stawka_3
        else:
            miesieczna = stawka_4
        obliczone.append(
            DzieckoObliczone(
                dziecko=dziecko,
                kolejnosc=kolejnosc,
                kwota_miesieczna=miesieczna,
                kwota_roczna=(miesieczna * dziecko.miesiace).quantize(_GROSZ),
            )
        )
    podatnik = sum(
        (o.kwota_roczna for o in obliczone if o.dziecko.odlicza == ODLICZA_PODATNIK), _ZERO
    )
    malzonek = sum(
        (o.kwota_roczna for o in obliczone if o.dziecko.odlicza == ODLICZA_MALZONEK), _ZERO
    )
    return UlgaNaDzieci(
        dzieci=tuple(obliczone),
        przysluguje_podatnik=podatnik,
        przysluguje_malzonek=malzonek,
    )


def ulga_internetowa(ulgi: UlgiZeznania, rok: int) -> Decimal:
    """Odliczenie za wydatki na internet w `rok` (art. 26 ust. 1 pkt 6a i ust. 6h): do
    limitu z rejestru, tylko w roku pierwszego odliczenia i w następnym roku."""
    if ulgi.internet is None or ulgi.internet.wydatki == _ZERO:
        return _ZERO
    pierwszy = ulgi.internet.rok_pierwszego_odliczenia
    if rok not in (pierwszy, pierwszy + 1):
        return _ZERO
    limit = rejestr_regul.wartosc(rejestr_regul.PIT_INTERNET_LIMIT, date(rok, 12, 1))
    return min(ulgi.internet.wydatki, limit)


def ikze_do_odliczenia(ulgi: UlgiZeznania, rok: int) -> Decimal:
    """Suma wpłat na IKZE za rok; powyżej limitu odmowa (art. 26 ust. 1 pkt 2b)."""
    suma = sum((w.kwota for w in ulgi.ikze), _ZERO)
    limit = _limit_ikze(rok)
    if suma > limit:
        raise PodatkiError(
            f"Wpłaty na IKZE za {rok} ({suma} zł) przekraczają limit {limit} zł (art. 26 ust. 1 "
            "pkt 2b ustawy o PIT). Usuń nadwyżkę poleceniem `podatki pit36-ulgi ikze usun`.",
            kod="podatki.ikze_limit",
        )
    return suma


def darowizny_do_odliczenia(ulgi: UlgiZeznania, rok: int, dochod: Decimal) -> Decimal:
    """Suma darowizn za rok; powyżej 6 % dochodu odmowa (art. 26 ust. 1 pkt 9 i ust. 5).
    `dochod` to dochód po składkach społecznych (podstawa tego odliczenia w programie)."""
    suma = sum((d.kwota for d in ulgi.darowizny), _ZERO)
    limit = _limit_darowizn(dochod, rok)
    if suma > limit:
        raise PodatkiError(
            f"Darowizny za {rok} ({suma} zł) przekraczają 6 % dochodu ({limit.quantize(_GROSZ)} zł) "
            "(art. 26 ust. 1 pkt 9 i ust. 5 ustawy o PIT). Nadwyżki program nie odlicza, "
            "zeznania nie wygeneruje.",
            kod="podatki.darowizny_limit",
        )
    return suma
