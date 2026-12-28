"""Ulgi i odliczenia zeznania PIT-36(32) za rok, których program nie zna z księgi:
dzieci do ulgi na dzieci (art. 27f ustawy o PIT), wpłaty na IKZE (art. 26 ust. 1 pkt 2b),
darowizny (art. 26 ust. 1 pkt 9) i wydatki na internet (art. 26 ust. 1 pkt 6a).

Dane wpisuje człowiek (tabele z migracji 0218, polecenie `podatki pit36-ulgi`). Ten
moduł czyta je i liczy wartości pozycji załącznika PIT/O oraz odliczeń PIT-36. Nie
zapisuje zeznania i niczego nie wysyła.

Zasady, których program pilnuje, zamiast po cichu zmniejszać kwoty:
* darowizny z art. 26 ust. 1 pkt 9 lit. a–e: suma powyżej 6 % dochodu przed składkami (ust. 5) to odmowa;
  darowizny z odrębnych ustaw limitu nie mają;
* wpłaty na IKZE: suma powyżej limitu z rejestru reguł to odmowa (art. 13a ust. 1a
  ustawy o IKE i IKZE);
* ulga na dzieci: liczba miesięcy nie może przekraczać miesięcy, w których dziecko było
  małoletnie (art. 27f ust. 1 i 2), a dochody liczy się po składkach (ust. 2a). Próg dochodu
  dotyczy tylko jednego dziecka (ust. 2 pkt 1); przy dwojgu i więcej progu nie ma (pkt 2 i 3).
  Samotne wychowywanie i orzeczenie przy dziecku są potrzebne tylko wtedy, gdy od nich zależy
  próg; ich brak przy takim dochodzie to odmowa, a nie wartość domyślna.
* jedno dziecko może mieć najwyżej dwa wpisy, po jednym na rodzica (np. miesiące podzielone między
  podatnika i małżonka). Liczy się je jako jedno dziecko: próg, kolejność i liczbę dzieci ustala
  dziecko, a suma miesięcy jego wpisów nie może przekroczyć miesięcy małoletniości. Drugi wpis tego
  samego dziecka u tego samego rodzica odmawia: ulga za każdy miesiąc liczy się raz (art. 27f ust. 2).

Dochód małżonka do progu to przychód minus koszty z PIT-11 minus składki na ubezpieczenia społeczne,
wpisane w `podatki pit36-dane` (art. 27f ust. 2a). Wchodzi do progu tylko przy stanie `malzenstwo_caly_rok`;
przy `slub_w_trakcie_roku` próg liczy się od dochodu podatnika (lit. b).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, replace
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

#: Rodzaje z art. 26 ust. 1 pkt 9 lit. a–e: tylko one wchodzą do limitu 6 % dochodu (ust. 5).
RODZAJE_Z_LIMITEM_6_PROCENT: frozenset[str] = frozenset({"pozytku", "kultu", "krwiodawstwa", "ksztalcenia", "odbudowy"})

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
    #: Podatnik samotnie wychowuje dziecko (art. 6 ust. 4c i 4g); `None` = nie wpisano.
    samotnie_wychowuje: bool | None = None
    #: Dziecko ma orzeczenie z art. 26 ust. 7d (art. 27f ust. 2e); `None` = nie wpisano.
    ma_orzeczenie: bool | None = None
    #: Pełnoletnie uczące się dziecko (art. 6 ust. 4c pkt 2 albo 3, ulga z art. 27f ust. 6): 0 nie, 2 pkt 2, 3 pkt 3;
    #: `None` = nie wpisano, program tego nie zgaduje.
    pelnoletnie_ust6: int | None = None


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
    #: Pytanie do człowieka, które wyjaśnia wynik (np. próg zerujący ulgę); pusty, gdy nie ma czego wyjaśniać.
    uwaga: str = ""


def _kwota_grosze(kwota: Decimal) -> int:
    return int((kwota / _GROSZ).to_integral_value())


def _kwota_z_groszy(grosze: int) -> Decimal:
    return (Decimal(grosze) / 100).quantize(_GROSZ)


def _wczytaj_dzieci(conn: sqlite3.Connection, rok: int) -> tuple[Dziecko, ...]:
    """Wpisy dzieci za `rok`, od daty urodzenia i id."""
    return tuple(
        Dziecko(
            id=w[0],
            imie=w[1],
            nazwisko=w[2],
            data_urodzenia=date.fromisoformat(w[3]),
            pesel=w[4],
            miesiace=w[5],
            odlicza=w[6],
            samotnie_wychowuje=None if w[7] is None else bool(w[7]),
            ma_orzeczenie=None if w[8] is None else bool(w[8]),
            pelnoletnie_ust6=w[9],
        )
        for w in conn.execute(
            "SELECT id, imie, nazwisko, data_urodzenia, pesel, miesiace, odlicza, "
            "samotnie_wychowuje, ma_orzeczenie, pelnoletnie_ust6 "
            "FROM zeznanie_pit36_dziecko WHERE rok = ? ORDER BY data_urodzenia, id",
            (rok,),
        )
    )


def wczytaj(conn: sqlite3.Connection, rok: int) -> UlgiZeznania:
    """Wpisane ulgi za `rok`. Brak wierszy to brak ulg, nie błąd."""
    dzieci = _wczytaj_dzieci(conn, rok)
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


def flaga_z_tekstu(tekst: str | None, nazwa: str) -> bool | None:
    """`tak` albo `nie` z formularza lub wiersza poleceń. Pusty tekst to brak danej (`None`),
    a nie „nie”: program nie zgaduje, czy dziecko ma orzeczenie albo czy wychowuje je samotnie."""
    if tekst is None or tekst.strip() == "":
        return None
    wartosc = tekst.strip().lower()
    if wartosc == "tak":
        return True
    if wartosc == "nie":
        return False
    raise PodatkiError(f"{nazwa}: wpisz tak albo nie.", kod="podatki.pit36_ulgi_dane")


def pelnoletnie_z_tekstu(tekst: str | None) -> int | None:
    """Odpowiedź o pełnoletnie uczące się dziecko z formularza lub wiersza poleceń: `nie`, `pkt2` albo `pkt3`
    (art. 6 ust. 4c pkt 2 albo 3 ustawy o PIT). Pusty tekst to brak odpowiedzi (`None`), a nie „nie”."""
    if tekst is None or tekst.strip() == "":
        return None
    kody = {"nie": 0, "pkt2": 2, "pkt3": 3}
    wartosc = tekst.strip().lower()
    if wartosc not in kody:
        raise PodatkiError(
            "Pełnoletnie dziecko: wpisz nie, pkt2 albo pkt3.", kod="podatki.pit36_ulgi_dane"
        )
    return kody[wartosc]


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
    samotnie_wychowuje: bool | None = None,
    ma_orzeczenie: bool | None = None,
    pelnoletnie_ust6: int | None = None,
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
    if pelnoletnie_ust6 not in (None, 0, 2, 3):
        raise PodatkiError(
            "Pełnoletnie dziecko: odpowiedź to nie, pkt2 albo pkt3.", kod="podatki.pit36_ulgi_dane"
        )
    imie_tekst = _sprawdz_tekst(imie, "imię dziecka")
    nazwisko_tekst = _sprawdz_tekst(nazwisko, "nazwisko dziecka")
    data_tekst = _sprawdz_date(data_urodzenia, "data urodzenia dziecka")
    # Nowy wpis sprawdza się razem z wpisami tego dziecka, zanim trafi do bazy. Id 0 to wpis jeszcze nie zapisany.
    nowy = Dziecko(
        id=0,
        imie=imie_tekst,
        nazwisko=nazwisko_tekst,
        data_urodzenia=data_tekst,
        pesel=pesel,
        miesiace=miesiace,
        odlicza=odlicza,
        samotnie_wychowuje=samotnie_wychowuje,
        ma_orzeczenie=ma_orzeczenie,
        pelnoletnie_ust6=pelnoletnie_ust6,
    )
    _grupy_dzieci([*_wczytaj_dzieci(conn, rok), nowy], rok)
    conn.execute(
        "INSERT INTO zeznanie_pit36_dziecko (rok, imie, nazwisko, data_urodzenia, pesel, miesiace, odlicza, "
        "samotnie_wychowuje, ma_orzeczenie, pelnoletnie_ust6) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            rok,
            imie_tekst,
            nazwisko_tekst,
            data_tekst.isoformat(),
            pesel,
            miesiace,
            odlicza,
            None if samotnie_wychowuje is None else int(samotnie_wychowuje),
            None if ma_orzeczenie is None else int(ma_orzeczenie),
            pelnoletnie_ust6,
        ),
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
    if rok not in (rok_pierwszego_odliczenia, rok_pierwszego_odliczenia + 1):
        raise PodatkiError(
            f"Ulgę internetową odlicza się w roku pierwszego odliczenia ({rok_pierwszego_odliczenia}) "
            f"i w roku następnym. Zeznanie za {rok} r. nie mieści się w tych latach (art. 26 ust. 6h "
            "ustawy o PIT), więc nic nie zostało zapisane.",
            kod="podatki.pit36_ulgi_dane",
        )
    if not _internet_dozwolony(rok_pierwszego_odliczenia, rok):
        raise PodatkiError(
            f"Ulgi internetowej nie ma w zeznaniu za {rok} r.: uchylono ją od 1.01.2027 (art. 4 ust. 1 ustawy "
            "z 22.10.2026, Dz.U. 2026 poz. 1541). Zostaje tylko w zeznaniu za 2027 r. dla podatnika, który po "
            "raz pierwszy skorzystał w zeznaniu za 2026 r. (art. 5 ust. 1).",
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


def _miesiace_do_wieku(data_urodzenia: date, rok: int, lata: int) -> int:
    """Ile miesięcy roku dziecko jest poniżej `lata` od urodzenia: miesiąc liczy się, gdy 1. dnia miesiąca
    jest nie wcześniej niż miesiąc urodzenia i dziecko nie ma jeszcze `lata` lat."""
    try:
        dzien_graniczny = data_urodzenia.replace(year=data_urodzenia.year + lata)
    except ValueError:
        # 29 lutego w roku bez 29 lutego: urodziny wypadają 1 marca.
        dzien_graniczny = date(data_urodzenia.year + lata, 3, 1)
    poczatek = data_urodzenia.replace(day=1)
    return sum(1 for m in range(1, 13) if poczatek <= date(rok, m, 1) < dzien_graniczny)


def _miesiace_maloletnosci(data_urodzenia: date, rok: int) -> int:
    """Miesiące małoletniości dziecka w roku (art. 27f ust. 1 i 2): do 18 lat."""
    return _miesiace_do_wieku(data_urodzenia, rok, 18)


def _limit_miesiecy_ulgi(dziecko: Dziecko, rok: int) -> int:
    """Najwyższa liczba miesięcy ulgi dziecka za `rok` (art. 27f ust. 1, 2 i 6). Bez odpowiedzi albo z „nie” liczy się
    małoletność jak dotychczas. Z odpowiedzią „pkt 2” albo „pkt 3” to 12 miesięcy, a przy „pkt 3” (do 25. roku życia)
    odpadają miesiące, w których 1. dnia miesiąca dziecko ma już 25 lat (tak samo jak liczy się wiek 18 lat)."""
    if dziecko.pelnoletnie_ust6 in (None, 0):
        return _miesiace_maloletnosci(dziecko.data_urodzenia, rok)
    if dziecko.pelnoletnie_ust6 == 2:
        return 12
    return _miesiace_do_wieku(dziecko.data_urodzenia, rok, 25)


def _ten_sam_czlowiek(a: Dziecko, b: Dziecko) -> bool:
    """Czy dwa wpisy to to samo dziecko: ten sam PESEL, a gdy któregoś brakuje, to samo imię,
    nazwisko i data urodzenia."""
    if a.pesel and b.pesel:
        return a.pesel == b.pesel
    return (a.imie.casefold(), a.nazwisko.casefold(), a.data_urodzenia) == (
        b.imie.casefold(),
        b.nazwisko.casefold(),
        b.data_urodzenia,
    )


def _grupy_dzieci(dzieci: Sequence[Dziecko], rok: int) -> list[list[Dziecko]]:
    """Wpisy pogrupowane po dziecku, od najstarszego. Wpisy jednego dziecka mogą się dzielić
    miesiącami między rodziców, ale liczą się jako jedno dziecko (próg, kolejność, liczba dzieci).
    Dwa wpisy u tego samego rodzica odrzuca `_sprawdz_grupe`. Sprzeczne wpisy to odmowa, a nie wybór:
    program nie zgaduje, który jest prawdziwy."""
    grupy: list[list[Dziecko]] = []
    for dziecko in sorted(dzieci, key=lambda d: (d.data_urodzenia, d.id)):
        pasujace = [grupa for grupa in grupy if any(_ten_sam_czlowiek(c, dziecko) for c in grupa)]
        if len(pasujace) > 1:
            ids = ", ".join(str(c.id) for grupa in pasujace for c in grupa if c.id)
            raise PodatkiError(
                f"Wpis dziecka (id {dziecko.id or 'nowy'}) pasuje do kilku dzieci (id {ids}), a bez PESEL-u "
                "program nie wie, którego dotyczy. Program nie zgaduje: wpisz PESEL w tych wpisach "
                "i popraw je poleceniem `podatki pit36-ulgi usun` oraz `dodaj`.",
                kod="podatki.ulga_dziecko_wpisy_sprzeczne",
            )
        if pasujace:
            pasujace[0].append(dziecko)
        else:
            grupy.append([dziecko])
    for grupa in grupy:
        _sprawdz_grupe(grupa, rok)
    return grupy


def _sprawdz_grupe(grupa: list[Dziecko], rok: int) -> None:
    ids = ", ".join(str(d.id) for d in grupa if d.id)
    if len({d.data_urodzenia for d in grupa}) > 1:
        raise PodatkiError(
            f"Wpisy tego samego dziecka (id {ids}) mają różne daty urodzenia. Program nie zgaduje, "
            "która jest prawdziwa: usuń jeden z wpisów (`podatki pit36-ulgi usun --rok "
            f"{rok} --rodzaj dziecko --id N`, N z listy) i dodaj go ponownie.",
            kod="podatki.ulga_dziecko_wpisy_sprzeczne",
        )
    if len({d.pesel for d in grupa if d.pesel}) > 1:
        raise PodatkiError(
            f"Wpisy tego samego dziecka (id {ids}) mają różne PESEL-e. Program nie zgaduje, który jest "
            "prawdziwy: usuń jeden z wpisów (`podatki pit36-ulgi usun --rok "
            f"{rok} --rodzaj dziecko --id N`, N z listy) i dodaj go ponownie.",
            kod="podatki.ulga_dziecko_wpisy_sprzeczne",
        )
    for odlicza in (ODLICZA_PODATNIK, ODLICZA_MALZONEK):
        u_rodzica = [d for d in grupa if d.odlicza == odlicza]
        if len(u_rodzica) > 1:
            raise PodatkiError(
                f"Dwa wpisy tego samego dziecka (id {ids}) są u tego samego rodzica (odlicza: {odlicza}). "
                "Ulga liczy się za każdy miesiąc raz (art. 27f ust. 2 ustawy o PIT), więc program nie sumuje "
                "takich wpisów. Usuń zdublowany wpis (`podatki pit36-ulgi usun --rok "
                f"{rok} --rodzaj dziecko --id N`, N z listy) i dodaj go ponownie, jeśli miesiące się różnią. "
                "Podział miesięcy jest możliwy tylko między podatnika i małżonka.",
                kod="podatki.ulga_dziecko_dubel",
            )
    if len({d.pelnoletnie_ust6 for d in grupa} - {None}) > 1:
        raise PodatkiError(
            f"Wpisy tego samego dziecka (id {ids}) mają sprzeczne odpowiedzi, czy dziecko jest pełnoletnie uczące się "
            "(art. 6 ust. 4c pkt 2 albo 3). Program nie zgaduje, która jest prawdziwa: usuń jeden z wpisów "
            f"(`podatki pit36-ulgi usun --rok {rok} --rodzaj dziecko --id N`, N z listy) i dodaj go ponownie.",
            kod="podatki.ulga_dziecko_wpisy_sprzeczne",
        )
    miesiace_razem = sum(d.miesiace for d in grupa)
    maks = _limit_miesiecy_ulgi(replace(grupa[0], pelnoletnie_ust6=_pelnoletnie_grupy(grupa)), rok)
    # Pojedynczy wpis sprawdza ulga_na_dzieci z osobnym komunikatem o pełnoletności, więc tu tylko sumy wpisów.
    if len(grupa) > 1 and miesiace_razem > maks:
        raise PodatkiError(
            f"Wpisy tego samego dziecka (id {ids}) dają razem {miesiace_razem} miesięcy ulgi w {rok}, "
            f"a dziecko było małoletnie {maks} miesięcy. Ulga liczy się od dziecka, nie od wpisu "
            "(art. 27f ust. 1 i 2): popraw miesiące, usuwając jeden z wpisów poleceniem "
            f"`podatki pit36-ulgi usun --rok {rok} --rodzaj dziecko --id N` (N z listy) i dodając go ponownie.",
            kod="podatki.ulga_dziecko_miesiace",
        )
    if len({d.samotnie_wychowuje for d in grupa} - {None}) > 1 or len({d.ma_orzeczenie for d in grupa} - {None}) > 1:
        raise PodatkiError(
            f"Wpisy tego samego dziecka (id {ids}) mają sprzeczne odpowiedzi o samotne wychowywanie "
            "albo o orzeczenie. Program nie zgaduje, która jest prawdziwa: usuń jeden z wpisów "
            f"(`podatki pit36-ulgi usun --rok {rok} --rodzaj dziecko --id N`, N z listy) i dodaj go "
            "ponownie z właściwą odpowiedzią.",
            kod="podatki.ulga_dziecko_wpisy_sprzeczne",
        )


def _pelnoletnie_grupy(grupa: Sequence[Dziecko]) -> int | None:
    """Odpowiedź o pełnoletnie uczące się dziecko dla całego dziecka; sprzeczności odrzuca `_sprawdz_grupe`."""
    odpowiedzi = {d.pelnoletnie_ust6 for d in grupa} - {None}
    return odpowiedzi.pop() if odpowiedzi else None


def _polacz_flagi(grupa: Sequence[Dziecko]) -> tuple[bool | None, bool | None]:
    """Odpowiedzi o samotne wychowywanie i orzeczenie dla całego dziecka; sprzeczności odrzuca `_sprawdz_grupe`."""
    samotnie = {d.samotnie_wychowuje for d in grupa} - {None}
    orzeczenie = {d.ma_orzeczenie for d in grupa} - {None}
    return (samotnie.pop() if samotnie else None, orzeczenie.pop() if orzeczenie else None)


def _prog_dochodu_jednego_dziecka(
    dziecko: Dziecko, *, rok: int, malzonek_wpisany: bool, dochod_rodzicow: Decimal
) -> Decimal | None:
    """Próg dochodu ulgi na jedno dziecko (art. 27f ust. 2 pkt 1), `None` gdy progu nie ma.

    Lit. a: 112 000 zł łącznie dla małżonków pozostających w związku przez cały rok. Lit. b: 56 000 zł
    dla podatnika niepozostającego w związku przez cały rok (także gdy ślub był w trakcie roku), a 112 000 zł
    dla samotnie wychowującego (art. 6 ust. 4c i 4g).
    Ust. 2e: przy dziecku z orzeczeniem z art. 26 ust. 7d progu nie ma. Program nie zgaduje: samotne
    wychowywanie wpływa na próg tylko przy dochodzie powyżej 56 000 zł, a orzeczenie tylko
    przy dochodzie powyżej progu, więc brak tych danych w takim przypadku to odmowa.
    """
    prog_malzenski = rejestr_regul.wartosc(rejestr_regul.PIT_ULGA_DZIECKO_PROG_MALZENSKI, date(rok, 12, 1))
    # Klucz PIT_ULGA_DZIECKO_PROG_SAMOTNY to próg z lit. b (bez małżonka), nie dla samotnie wychowującego.
    prog_bez_malzonka = rejestr_regul.wartosc(rejestr_regul.PIT_ULGA_DZIECKO_PROG_SAMOTNY, date(rok, 12, 1))
    if dziecko.ma_orzeczenie is True:
        return None
    if malzonek_wpisany:
        prog = prog_malzenski
    elif dochod_rodzicow <= prog_bez_malzonka:
        prog = prog_bez_malzonka
    elif dochod_rodzicow > prog_malzenski:
        # Powyżej 112 000 zł próg jest przekroczony także dla samotnie wychowującego, więc jego odpowiedź
        # nie zmienia wyniku i program o nią nie pyta. Pytanie zostaje tylko o orzeczenie.
        prog = prog_malzenski
    elif dziecko.samotnie_wychowuje is None:
        raise PodatkiError(
            f"Dochód podatnika bez małżonka przekracza {prog_bez_malzonka} zł. Ulga na dziecko zależy od "
            "tego, czy podatnik samotnie wychowuje dziecko (art. 27f ust. 2 pkt 1 lit. b w związku z art. 6 "
            "ust. 4c ustawy o PIT). Program nie zgaduje: usuń wpis dziecka "
            f"(`podatki pit36-ulgi usun --rok {rok} --rodzaj dziecko --id {dziecko.id}`) i dodaj go ponownie "
            "z `--samotnie-wychowuje tak` albo `nie`.",
            kod="podatki.ulga_dziecko_brak_samotnosci",
        )
    else:
        prog = prog_malzenski if dziecko.samotnie_wychowuje else prog_bez_malzonka
    if dochod_rodzicow > prog and dziecko.ma_orzeczenie is None:
        raise PodatkiError(
            f"Dochód {dochod_rodzicow} zł przekracza próg {prog} zł. Ulga na dziecko z orzeczeniem "
            "(art. 27f ust. 2e w związku z art. 26 ust. 7d ustawy o PIT) nie ma progu. Program nie zgaduje: "
            f"usuń wpis dziecka (`podatki pit36-ulgi usun --rok {rok} --rodzaj dziecko --id {dziecko.id}`) "
            "i dodaj go ponownie z `--ma-orzeczenie tak` albo `nie`.",
            kod="podatki.ulga_dziecko_brak_orzeczenia",
        )
    return prog


_UWAGA_PROG_PELNOLETNIE = (
    "Próg dochodu zeruje ulgę na jedno dziecko. Pełnoletnie uczące się dziecko też się liczy do liczby "
    "dzieci (art. 27f ust. 6): jeśli je utrzymujesz, dopisz je. Przy dwójgu dzieci progu dochodu nie ma (ust. 2 pkt 2)."
)


def _komunikat_miesiecy(lp: int, rok: int, miesiace: int, max_miesiecy: int, odpowiedz: int | None) -> str:
    opis = f"Dziecko nr {lp} w zeznaniu za {rok}: {miesiace} miesięcy ulgi, a w roku dziecko może mieć ulgę w "
    if odpowiedz is None:
        return (
            f"{opis}{max_miesiecy} miesiącach (dziecko było małoletnie, od miesiąca urodzenia do 18 lat). "
            "Ulga na pełnoletnie dziecko (art. 27f ust. 6) wymaga odpowiedzi, czy dziecko spełnia art. 6 ust. 4c pkt 2 "
            f"albo 3 ustawy o PIT. Aby to poprawić, usuń wpis (`podatki pit36-ulgi usun --rok {rok} --rodzaj dziecko "
            "--id N`, N z `pokaz`) i dodaj go ponownie z `--pelnoletnie-ust6 nie|pkt2|pkt3`; dla dziecka małoletniego "
            "popraw liczbę miesięcy."
        )
    if odpowiedz == 0:
        return f"{opis}{max_miesiecy} miesiącach (od miesiąca urodzenia do 18 lat). Popraw liczbę miesięcy."
    return (
        f"{opis}{max_miesiecy} miesiącach (art. 27f ust. 6 w związku z art. 6 ust. 4c pkt {odpowiedz} ustawy o PIT; "
        "dla pkt 3 do ukończenia 25. roku życia). Popraw liczbę miesięcy."
    )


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
    i drugie 92,67 zł, trzecie 166,67 zł, czwarte i kolejne 225 zł. Próg dochodu dotyczy tylko
    jednego dziecka (ust. 2 pkt 1): przekroczenie progu wyłącza ulgę w całości. Przy dwóch i więcej
    dzieciach ulga jest bez progu (ust. 2 pkt 2 i 3). Ulgę odlicza ten rodzic, który jest wpisany jako
    `odlicza`. Miesiące jednego dziecka można podzielić tylko między podatnika i małżonka (wpis na każdego
    z nich, bez dwóch wpisów u tego samego rodzica). Wpisy tego samego dziecka liczy się jako jedno dziecko:
    próg, kolejność i liczbę dzieci ustala dziecko.
    """
    uprawnione = sorted((d for d in dzieci if d.miesiace > 0), key=lambda d: (d.data_urodzenia, d.id))
    if malzonek_wpisany:
        dochod_rodzicow = dochod_podatnika + dochod_malzonka
    else:
        dochod_rodzicow = dochod_podatnika
    grupy = _grupy_dzieci(uprawnione, rok)
    if not grupy:
        return UlgaNaDzieci(dzieci=(), przysluguje_podatnik=_ZERO, przysluguje_malzonek=_ZERO)
    # Kolejność `lp` to miejsce dziecka w grupie, a nie wpisu: wpisy jednego dziecka liczy się razem.
    for lp, grupa in enumerate(grupy, start=1):
        odpowiedz = _pelnoletnie_grupy(grupa)
        for dziecko in grupa:
            max_miesiecy = _limit_miesiecy_ulgi(replace(dziecko, pelnoletnie_ust6=odpowiedz), rok)
            if dziecko.miesiace > max_miesiecy:
                raise PodatkiError(
                    _komunikat_miesiecy(lp, rok, dziecko.miesiace, max_miesiecy, odpowiedz),
                    kod="podatki.ulga_dziecko_miesiace",
                )
    if len(grupy) == 1:
        samotnie, orzeczenie = _polacz_flagi(grupy[0])
        prog = _prog_dochodu_jednego_dziecka(
            replace(grupy[0][0], samotnie_wychowuje=samotnie, ma_orzeczenie=orzeczenie),
            rok=rok,
            malzonek_wpisany=malzonek_wpisany,
            dochod_rodzicow=dochod_rodzicow,
        )
        if prog is not None and dochod_rodzicow > prog:
            return UlgaNaDzieci(
                dzieci=(), przysluguje_podatnik=_ZERO, przysluguje_malzonek=_ZERO, uwaga=_UWAGA_PROG_PELNOLETNIE
            )

    stawka_1_2 = rejestr_regul.wartosc(rejestr_regul.PIT_ULGA_DZIECKO_KWOTA_1_2, date(rok, 12, 1))
    stawka_3 = rejestr_regul.wartosc(rejestr_regul.PIT_ULGA_DZIECKO_KWOTA_3, date(rok, 12, 1))
    stawka_4 = rejestr_regul.wartosc(rejestr_regul.PIT_ULGA_DZIECKO_KWOTA_4, date(rok, 12, 1))

    obliczone: list[DzieckoObliczone] = []
    for kolejnosc, grupa in enumerate(grupy, start=1):
        if kolejnosc <= 2:
            miesieczna = stawka_1_2
        elif kolejnosc == 3:
            miesieczna = stawka_3
        else:
            miesieczna = stawka_4
        for dziecko in grupa:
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


def _internet_dozwolony(rok_pierwszego_odliczenia: int, rok: int) -> bool:
    """Ulga internetowa jest uchylona od 1.01.2027 (art. 4 ust. 1 ustawy z 22.10.2026, Dz.U. 2026
    poz. 1541). Zeznanie za 2027 r. zachowuje ją tylko temu, kto po raz pierwszy skorzystał w zeznaniu
    za 2026 r. (art. 5 ust. 1); za 2028 r. nie ma jej wcale."""
    if rok <= 2026:
        return True
    return rok == 2027 and rok_pierwszego_odliczenia == 2026


def ulga_internetowa(ulgi: UlgiZeznania, rok: int) -> Decimal:
    """Odliczenie za wydatki na internet w `rok` (art. 26 ust. 1 pkt 6a i ust. 6h): do
    limitu z rejestru, tylko w roku pierwszego odliczenia i w następnym roku, a od 2027 r.
    tylko w zakresie `_internet_dozwolony`."""
    if ulgi.internet is None or ulgi.internet.wydatki == _ZERO:
        return _ZERO
    pierwszy = ulgi.internet.rok_pierwszego_odliczenia
    if rok not in (pierwszy, pierwszy + 1) or not _internet_dozwolony(pierwszy, rok):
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
            f"pkt 2b ustawy o PIT). Usuń nadwyżkę poleceniem `podatki pit36-ulgi usun --rok {rok} --rodzaj ikze --id N` "
            "(N z `pokaz`).",
            kod="podatki.ikze_limit",
        )
    return suma


def darowizny_do_odliczenia(ulgi: UlgiZeznania, rok: int, dochod_przed_skladkami: Decimal) -> Decimal:
    """Suma wszystkich darowizn za rok. Powyżej 6 % dochodu odmowa, ale tylko dla darowizn z art. 26 ust. 1
    pkt 9 lit. a–e (ust. 5). Darowizny z odrębnych ustaw limitu nie mają; ich łączną sumę z odliczeniami
    od dochodu pilnuje wywołujący. `dochod_przed_skladkami` to dochód z art. 9 ust. 2, przed odliczeniem
    składek społecznych (art. 26 ust. 1 pkt 2 lit. a), bo od niego liczy się 6 %."""
    suma = sum((d.kwota for d in ulgi.darowizny), _ZERO)
    z_limitem = sum((d.kwota for d in ulgi.darowizny if d.rodzaj in RODZAJE_Z_LIMITEM_6_PROCENT), _ZERO)
    limit = _limit_darowizn(dochod_przed_skladkami, rok)
    if z_limitem > limit:
        raise PodatkiError(
            f"Darowizny za {rok} z art. 26 ust. 1 pkt 9 ({z_limitem} zł) przekraczają 6 % dochodu "
            f"({limit.quantize(_GROSZ)} zł) (art. 26 ust. 1 pkt 9 i ust. 5 ustawy o PIT). Nadwyżki program nie "
            "odlicza, zeznania nie wygeneruje.",
            kod="podatki.darowizny_limit",
        )
    return suma
