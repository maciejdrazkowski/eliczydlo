"""Spółka cywilna: wspólnicy i ich zaliczki PIT. Jedyne miejsce, które mówi, że te funkcje należą
do spółki cywilnej: CLI, okno i strona wołają je wszystkie, a arytmetykę i zapis trzyma
`podatki.wspolnicy`.

Odmowa podmiotu o innej formie pada tu, przed odczytem danych spółki. Podmiot JDG nie ma wspólników
i nie płaci zaliczek wspólnika, a sp. z o.o. płaci CIT, nie PIT wspólników."""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from fractions import Fraction

from eliczydlo.bledy import KonfiguracjaError, KpirError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote_z_odstepem, parsuj_kwote
from eliczydlo.podatki import wspolnicy as podatki_wspolnicy
# Typy wspólnika są częścią interfejsu tej usługi: okno, strona i CLI odwołują się do nich przez `uslugi_spolka`.
from eliczydlo.podatki.wspolnicy import SkladkiWspolnika as SkladkiWspolnika
from eliczydlo.podatki.wspolnicy import Wspolnik as Wspolnik, ZaliczkaWspolnika as ZaliczkaWspolnika

FORMA_SPOLKI_CYWILNEJ = "sp_cywilna"
#: Formy opodatkowania wspólnika, z których wybiera się przy dopisywaniu (okno, strona, CLI).
FORMY_OPODATKOWANIA = podatki_wspolnicy.FORMY_OPODATKOWANIA


def jest_spolka_cywilna(cfg: Konfiguracja) -> bool:
    """Czy podmiot jest spółką cywilną: okno i strona pokazują jej ekrany wspólników, a nie
    ekrany spółki z o.o. ani PIT-u osoby fizycznej."""
    return cfg.forma_prawna == FORMA_SPOLKI_CYWILNEJ


def wymagaj_spolki_cywilnej(cfg: Konfiguracja) -> None:
    if cfg.forma_prawna == FORMA_SPOLKI_CYWILNEJ:
        return
    raise KonfiguracjaError(
        f"Ta funkcja dotyczy spółki cywilnej, a podmiot ma forma_prawna = {cfg.forma_prawna!r}. "
        "Wspólnicy i ich zaliczki istnieją tylko w bazie spółki cywilnej.\n"
        "CO ZROBIĆ: spółka cywilna zakładana jest `podmiot zaloz --forma sp_cywilna`. "
        "JDG nie ma wspólników, a PIT właściciela liczą `podatki zaliczka` i `podatki pit36l`.",
        kod="spolka.nie_spolka_cywilna",
    )


def ulamek_z_napisu(tekst: str) -> Fraction:
    """Udział jako ułamek `L/M`, np. `1/2`. Procent i liczba dziesiętna odpadają: suma
    udziałów musi wyjść dokładnie 1, a `33,33 %` do niej nie dochodzi."""
    try:
        licznik, mianownik = tekst.strip().split("/")
        return Fraction(int(licznik), int(mianownik))
    except (ValueError, ZeroDivisionError) as blad:
        raise NieprawidloweDaneError(
            f"Udział {tekst!r} nie jest ułamkiem L/M, np. 1/2 albo 1/3.",
            kod="spolka.udzial_nie_ulamek",
        ) from blad


def _data_okresu(tekst: str, pole: str) -> date:
    """Data okresu udziału RRRR-MM-DD. Pusta albo zła data to odmowa, bez domyślnego dnia."""
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"{pole}: {tekst!r} nie jest datą w formacie RRRR-MM-DD.",
            kod="spolka.data_zla",
        ) from blad


def wspolnicy(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[Wspolnik, ...]:
    wymagaj_spolki_cywilnej(cfg)
    return podatki_wspolnicy.wczytaj_wspolnikow(conn)


def dodaj_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa: str,
    udzial: Fraction,
    forma_opodatkowania: str,
    obowiazuje_od: date,
) -> Wspolnik:
    wymagaj_spolki_cywilnej(cfg)
    return podatki_wspolnicy.dodaj_wspolnika(
        conn,
        nazwa=nazwa,
        udzial=udzial,
        forma_opodatkowania=forma_opodatkowania,
        obowiazuje_od=obowiazuje_od,
        kontekst=kontekst,
    )


def dodaj_wspolnika_z_napisu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa: str,
    udzial: str,
    forma_opodatkowania: str,
    obowiazuje_od: str,
) -> Wspolnik:
    """Wariant dla okna, strony i CLI: udział i data przychodzą jako napisy z formularza."""
    return dodaj_wspolnika(
        cfg,
        conn,
        kontekst=kontekst,
        nazwa=nazwa,
        udzial=ulamek_z_napisu(udzial),
        forma_opodatkowania=forma_opodatkowania,
        obowiazuje_od=_data_okresu(obowiazuje_od, "Obowiązuje od"),
    )


def popraw_wspolnika_z_napisu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wspolnik_id: int,
    udzial: str,
    forma_opodatkowania: str,
    obowiazuje_od: str,
) -> Wspolnik:
    """Poprawka wpisu wspólnika (CLI, okno i strona): ta sama usługa, napisy z formularza."""
    wymagaj_spolki_cywilnej(cfg)
    return podatki_wspolnicy.popraw_wspolnika(
        conn,
        wspolnik_id=wspolnik_id,
        udzial=ulamek_z_napisu(udzial),
        forma_opodatkowania=forma_opodatkowania,
        obowiazuje_od=_data_okresu(obowiazuje_od, "Obowiązuje od"),
        kontekst=kontekst,
    )


def zakoncz_wspolnika_z_napisu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wspolnik_id: int,
    obowiazuje_do: str,
    bez_konca: bool = False,
) -> Wspolnik:
    """Zakończenie udziału wspólnika (CLI, okno i strona): ostatni dzień, który wpisuje człowiek. Bez daty
    tylko z `bez_konca=True` (usunięcie omyłkowego końca); pusty tekst bez tego wyboru dalej odmawia."""
    wymagaj_spolki_cywilnej(cfg)
    if bez_konca:
        if obowiazuje_do.strip():
            raise NieprawidloweDaneError(
                "Wybrano udział bez końca, a jednocześnie podano datę końca. Zostaw jedno z dwojga.",
                kod="spolka.okres_zly",
            )
        koniec = None
    else:
        koniec = _data_okresu(obowiazuje_do, "Obowiązuje do")
    return podatki_wspolnicy.zakoncz_wspolnika(
        conn,
        wspolnik_id=wspolnik_id,
        obowiazuje_do=koniec,
        kontekst=kontekst,
    )


def usun_wspolnika(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wspolnik_id: int) -> Wspolnik:
    """Usunięcie wpisu wspólnika dopisanego przez pomyłkę (CLI, okno i strona): ślad w dzienniku, odmowa przy
    zaliczkach, które ten wpis pomniejsza."""
    wymagaj_spolki_cywilnej(cfg)
    return podatki_wspolnicy.usun_wspolnika(conn, wspolnik_id=wspolnik_id, kontekst=kontekst)


#: Miesiąc `RRRR-MM` z miesiącem 01-12. Cyfry tylko ASCII, bo wzór ma odrzucić każdy zapis, którego kalendarz nie zrozumie.
_MIESIAC = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


def _sprawdz_miesiac(miesiac: str) -> None:
    if _MIESIAC.fullmatch(miesiac) is None:
        raise NieprawidloweDaneError(
            f"Miesiąc {miesiac!r} w formacie RRRR-MM, np. 2027-01.",
            kod="spolka.miesiac_zly_format",
        )


def zapisz_skladki_z_napisu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wspolnik_id: int,
    miesiac: str,
    spoleczne: str,
    zdrowotna: str,
) -> SkladkiWspolnika:
    """Składki wspólnika za miesiąc (CLI, okno i strona): kwoty przychodzą jako napisy z formularza. Pusta albo
    zła kwota to odmowa, bez zera w zastępstwie."""
    wymagaj_spolki_cywilnej(cfg)
    _sprawdz_miesiac(miesiac)
    return podatki_wspolnicy.zapisz_skladki(
        conn,
        wspolnik_id=wspolnik_id,
        miesiac=miesiac,
        spoleczne=parsuj_kwote(spoleczne),
        zdrowotna=parsuj_kwote(zdrowotna),
        kontekst=kontekst,
    )


def skladki_wspolnika(cfg: Konfiguracja, conn: sqlite3.Connection, *, wspolnik_id: int, rok: str) -> tuple[SkladkiWspolnika, ...]:
    """Wpisane składki wspólnika za rok, miesiąc po miesiącu (okno, strona, CLI)."""
    wymagaj_spolki_cywilnej(cfg)
    if len(rok) != 4 or not rok.isdigit():
        raise NieprawidloweDaneError(f"Rok {rok!r} w formacie RRRR, np. 2027.", kod="spolka.rok_zly_format")
    return podatki_wspolnicy.wczytaj_skladki_roku(conn, wspolnik_id, rok)


def _dzis() -> date:
    """Dzień biegu. Osobna funkcja, żeby test mógł podać datę przed końcem miesiąca i po nim."""
    return date.today()


def policz_zaliczki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    miesiac: str,
) -> tuple[ZaliczkaWspolnika, ...]:
    """Zaliczki wspólników za `miesiac` (RRRR-MM), liczone od dochodu spółki z KPiR od stycznia.

    Odmawia, zanim cokolwiek zapisze, gdy: któryś wiersz nie ma początku okresu, zestaw wspólników zmienia się
    w roku przed końcem miesiąca (przepis nie mówi, jak to podzielić), udziały wspólników obowiązujących w tym
    okresie nie dają 1, któryś wspólnik płaci na skali (jego zaliczka wymaga dochodu z innych źródeł, którego
    program nie zna), albo zaliczki za ten miesiąc już są. Odmowa idzie przed zapisem, bo zaliczka zapisana
    raz pomniejsza każdą następną."""
    wymagaj_spolki_cywilnej(cfg)
    _sprawdz_miesiac(miesiac)
    if podatki_wspolnicy.ostatni_dzien_miesiaca(miesiac) >= _dzis():
        raise NieprawidloweDaneError(
            f"Miesiąc {miesiac} jeszcze się nie skończył. Zaliczka liczy się od dochodu narastającego do końca "
            "miesiąca: przed jego końcem dochód z KPiR nie jest pełny, a zaliczka zapisana raz zostaje.",
            kod="spolka.miesiac_trwa",
        )
    if podatki_wspolnicy.miesiac_juz_policzony(conn, miesiac):
        raise NieprawidloweDaneError(
            f"Zaliczki wspólników za {miesiac} są już policzone i zapisane. Drugi zapis "
            "pomniejszyłby każdą następną zaliczkę. Żeby policzyć je od nowa, najpierw je cofnij.",
            kod="spolka.zaliczka_juz_policzona",
        )
    pierwszy = date(int(miesiac[:4]), 1, 1)
    ostatni = podatki_wspolnicy.ostatni_dzien_miesiaca(miesiac)
    lista = podatki_wspolnicy.zestaw_na_okres(podatki_wspolnicy.wczytaj_wspolnikow(conn), pierwszy, ostatni)
    if not lista:
        raise NieprawidloweDaneError(
            "Spółka nie ma wspólników obowiązujących w tym okresie. Dodaj ich `spolka wspolnik dodaj` "
            "przed liczeniem zaliczek.",
            kod="spolka.brak_wspolnikow",
        )
    suma = podatki_wspolnicy.suma_udzialow(lista)
    if suma != 1:
        raise NieprawidloweDaneError(
            f"Udziały wspólników sumują się do {suma}, a muszą do 1. Dochód spółki nie da się "
            "podzielić bez reszty, więc zaliczki nie są liczone.",
            kod="spolka.udzialy_nie_sumuja_sie",
        )
    for w in lista:
        if w.forma_opodatkowania == "skala":
            raise NieprawidloweDaneError(
                f"Wspólnik {w.nazwa!r} płaci na skali. Jego zaliczka łączy dochód ze spółki "
                "z innymi dochodami (art. 27 ustawy o PIT), a program ich nie zna. Zaliczki "
                "takiego wspólnika policz poza programem.",
                kod="spolka.wspolnik_na_skali",
            )
    dochod = podatki_wspolnicy.dochod_spolki_narastajaco(conn, miesiac)
    return podatki_wspolnicy.policz_zaliczki(
        conn,
        miesiac=miesiac,
        wspolnicy=lista,
        dochod_spolki=dochod,
        kontekst=kontekst,
    )


def cofnij_zaliczki(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, miesiac: str) -> int:
    """Usuwa zaliczki wspólników za ostatni policzony miesiąc roku, żeby policzyć je jeszcze raz po zmianie
    w KPiR albo po policzeniu miesiąca, który się nie skończył. Zwraca liczbę usuniętych zaliczek."""
    wymagaj_spolki_cywilnej(cfg)
    return podatki_wspolnicy.cofnij_zaliczki(conn, miesiac=miesiac, kontekst=kontekst)


def zaliczki(cfg: Konfiguracja, conn: sqlite3.Connection, miesiac: str) -> tuple[ZaliczkaWspolnika, ...]:
    wymagaj_spolki_cywilnej(cfg)
    # Zły zapis miesiąca to odmowa, a nie pusta lista: „brak zaliczek” znaczy co innego niż zły parametr.
    _sprawdz_miesiac(miesiac)
    return podatki_wspolnicy.zaliczki_za_miesiac(conn, miesiac)


def uwaga_zmiany_kpir(conn: sqlite3.Connection, miesiac: str) -> str | None:
    """Uwaga, gdy KPiR zmieniła się po policzeniu zaliczek wspólników za `miesiac`: zapisany dochód udziału
    różni się od dochodu udziału z bieżącej KPiR. Bez zaliczek i bez różnicy uwagi nie ma. Błąd liczenia dochodu
    (`KpirError`) idzie jako powód, bo bez dochodu nie wiadomo, czy zaliczka jest aktualna."""
    _sprawdz_miesiac(miesiac)
    zaliczki_miesiaca = podatki_wspolnicy.zaliczki_za_miesiac(conn, miesiac)
    if not zaliczki_miesiaca:
        return None
    try:
        dochod = podatki_wspolnicy.dochod_spolki_narastajaco(conn, miesiac)
    except KpirError as blad:
        return f"Nie da się sprawdzić, czy KPiR zmieniła się po policzeniu: {blad}"
    if any(z.dochod_udzialu != podatki_wspolnicy.dochod_udzialu(dochod, z.udzial) for z in zaliczki_miesiaca):
        return "KPiR zmieniła się po policzeniu, cofnij i policz ponownie."
    return None


def zdania_zaliczek_wspolnikow(conn: sqlite3.Connection, miesiac: str) -> tuple[str, ...]:
    """Zaliczki PIT wspólników za `miesiac` jako zdania informacyjne ekranu Płatności.

    Zaliczkę płaci wspólnik sam, na własny mikrorachunek podatkowy, więc spółka nie ma dla niej
    kodu QR ani pozycji w sumie: to informacja, nie zobowiązanie spółki. Brak policzonych zaliczek
    jest powodem, a nie zerem: kwota nieznana nie może wyglądać na zapłaconą."""
    zaliczki_miesiaca = podatki_wspolnicy.zaliczki_za_miesiac(conn, miesiac)
    if not zaliczki_miesiaca:
        return (
            f"Zaliczki PIT wspólników za {miesiac} nie są policzone: `spolka zaliczki policz` "
            "liczy je od dochodu spółki z KPiR.",
        )
    zdania = tuple(
        f"Zaliczka PIT wspólnika {z.nazwa} ({z.udzial.numerator}/{z.udzial.denominator}) za {miesiac}: "
        f"{formatuj_kwote_z_odstepem(z.zaliczka)} zł. Wpłaca ją wspólnik na swój mikrorachunek podatkowy, "
        f"kwota nie wchodzi do zobowiązań spółki. {z.opis_odliczen}"
        for z in zaliczki_miesiaca
    )
    uwaga = uwaga_zmiany_kpir(conn, miesiac)
    if uwaga is None:
        return zdania
    return tuple(f"{zdanie} {uwaga}" for zdanie in zdania)
