"""Dokument wewnętrzny w rejestrze VAT sprzedaży: nieodpłatne przekazanie towaru,
użycie towaru albo nieodpłatne świadczenie usługi, które ustawa o VAT traktuje
jak odpłatną dostawę albo usługę.

Dokument nie ma faktury, więc nie ma wiersza `rejestr_vat_sprzedaz`. Zapisuje
się go w `rejestr_vat_wewnetrzny` (migracja 0169), a `jpk` czyta go jako dowód
WEW bez numeru KSeF.

Rodzaje i podstawa opodatkowania:

- `przekazanie`: art. 7 ust. 2 pkt 1, towar z przedsiębiorstwa przekazany
  nieodpłatnie na cele osobiste wspólnika, pracownika i innych osób z ustawy.
  Podstawa to cena nabycia albo koszt wytworzenia (art. 29a ust. 2).
- `prezent`: art. 7 ust. 3 i 4, prezent o małej wartości przekazany na cele
  działalności. Nie podlega art. 7 ust. 2, gdy mieści się w jednym z progów.
  Podstawa jak przy `przekazanie`, gdy VAT powstaje.
- `uzycie`: art. 8 ust. 2 pkt 1, użycie towaru z przedsiębiorstwa na cele inne
  niż działalność. Podstawa to koszt świadczenia (art. 29a ust. 5).
- `usluga`: art. 8 ust. 2 pkt 2, nieodpłatne świadczenie usług na cele osobiste
  albo inne niż działalność. Podstawa to koszt świadczenia (art. 29a ust. 5).
  Nie wymaga prawa do odliczenia.

Art. 7 ust. 2 i art. 8 ust. 2 pkt 1 wymagają, żeby podatnikowi przysługiwało
w całości albo w części prawo do odliczenia VAT z nabycia. Bez tego prawa nie ma
VAT należnego. Częściowe prawo traktuje się jak pełne: podstawa to cała cena nabycia
albo koszt (art. 29a ust. 2 i 5), bez proporcji. Brak pewności co do prawa to
odmowa, nie wartość domyślna.

Progi prezentów (art. 7 ust. 4) czytane są z `podatki.rejestr_regul`. Brak
wartości w rejestrze to odmowa `PodatkiError`, nie domyślny próg.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.momenty import okres_miesieczny

RODZAJE: tuple[str, ...] = ("przekazanie", "prezent", "uzycie", "usluga")
STAWKI: tuple[str, ...] = ("23", "8", "5")
PRAWA_DO_ODLICZENIA: tuple[str, ...] = ("pelne", "brak")

_GROSZ = Decimal("0.01")

#: Para kolumn (podstawa, podatek) rejestru sprzedaży dla stawki, wg
#: `SprzedazWiersz` w `JPK_V7M(3)_schemat.xsd`.
_KOLUMNY_STAWKI: dict[str, tuple[str, str]] = {
    "23": ("k_19", "k_20"),
    "8": ("k_17", "k_18"),
    "5": ("k_15", "k_16"),
}

_POWOD_BRAK_ODLICZENIA = (
    "Nie przysługiwało prawo do odliczenia VAT z nabycia, więc przekazanie nie rodzi "
    "VAT należnego (art. 7 ust. 2 i art. 8 ust. 2 pkt 1 ustawy o VAT)."
)


@dataclass(frozen=True)
class DokumentWewnetrzny:
    """Zwalidowany dokument gotowy do zapisu. `kwoty` to pusta mapa, gdy VAT
    nie powstaje; wtedy `powod_braku_vat` mówi dlaczego."""

    rodzaj: str
    data_zdarzenia: date
    nazwa_odbiorcy: str
    wartosc: Decimal
    ilosc: int | None
    stawka: str
    prawo_do_odliczenia: str | None
    ewidencja: bool | None
    #: Podatek należny z pary K_xx (0, gdy VAT nie powstaje).
    podatek: Decimal = Decimal("0")
    kwoty: dict[str, Decimal] = field(default_factory=dict)
    powod_braku_vat: str | None = None
    #: Zdanie o wpisach z zamkniętych miesięcy, które limit zostawił bez VAT: program ich nie koryguje.
    uwaga_zamknietych: str | None = None

    @property
    def okres(self) -> str:
        return okres_miesieczny(self.data_zdarzenia)


def _zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _odmowa(tekst: str) -> NieprawidloweDaneError:
    return NieprawidloweDaneError(tekst, kod="rejestr_vat.dokument_wewnetrzny")


def _klucz_nazwy(nazwa: str) -> str:
    """Ta sama osoba przy innym zapisie nazwy: wielkość liter i odstępy nie dzielą limitu."""
    return " ".join(nazwa.split()).casefold()


def _dokumenty_limitu_roku(
    conn: sqlite3.Connection, odbiorca: str, rok: int
) -> list[tuple[str, str, Decimal, bool]]:
    """Dokumenty tej osoby w roku, które liczą się do limitu z art. 7 ust. 4 pkt 1: nieanulowane prezenty
    w ewidencji i przekazania, oba z prawem do odliczenia. Zwraca (numer WEW, data zdarzenia, wartość, czy zapisano bez VAT
    z powodu limitu). Nazwy porównuje Python przez `_klucz_nazwy`, bo SQL porównuje napisy dokładnie.
    Kwoty są w TEXT, więc sumuje je Python."""
    wiersze = conn.execute(
        "SELECT dowod_sprzedazy, data_zdarzenia, nazwa_odbiorcy, wartosc, powod_braku_vat FROM rejestr_vat_wewnetrzny "
        "WHERE ((rodzaj = 'prezent' AND ewidencja = 1) OR rodzaj = 'przekazanie') "
        "AND prawo_do_odliczenia = 'pelne' AND okres LIKE ? AND anulowany_powod IS NULL "
        "ORDER BY dowod_sprzedazy",
        (f"{rok:04d}-%",),
    ).fetchall()
    klucz = _klucz_nazwy(odbiorca)
    return [
        (dowod, data, Decimal(wartosc), powod is not None)
        for dowod, data, nazwa, wartosc, powod in wiersze
        if _klucz_nazwy(nazwa) == klucz
    ]


def _odmowa_przekroczenia(
    wczesniej: list[tuple[str, str, Decimal, bool]],
    razem: Decimal,
    limit: Decimal,
    *,
    dalej: str,
    zamkniete_okresy: frozenset[str],
) -> NieprawidloweDaneError | None:
    """Odmowa, gdy suma osoby w roku przekracza limit, a zwolnione wpisy są z miesięcy otwartych: tylko je da się
    anulować i wpisać ponownie. Zwolnione z zamkniętego miesiąca zostają (`_uwaga_zamknietych`). Dokumenty z VAT nie
    wymagają korekty. `dalej` dopisuje wskazówkę dla bieżącego dokumentu."""
    zwolnione = [
        (dowod, data, w) for dowod, data, w, bez_vat in wczesniej if bez_vat and data[:7] not in zamkniete_okresy
    ]
    if not zwolnione:
        return None
    wypisane = ", ".join(f"{dowod} z {data} ({w} zł)" for dowod, data, w in zwolnione)
    return _odmowa(
        f"Wpisy dla tej osoby w roku razem dadzą {razem} zł, ponad {limit} zł bez podatku. "
        "Wtedy art. 7 ust. 4 pkt 1 ustawy o VAT nie wyłącza z opodatkowania żadnego z nich, a wcześniejsze "
        f"zostały zapisane bez VAT z powodu tego limitu: {wypisane}. Program ich nie koryguje w zamkniętych "
        "okresach. Anuluj je (`rejestr-vat dokument-wewnetrzny-anuluj`), wpisz ponownie jako przekazanie "
        f"z prawem do odliczenia z tą samą datą zdarzenia co anulowany dokument (art. 19a ust. 1 ustawy o VAT){dalej}. "
        "Jeśli JPK za ten okres jest już złożony, złóż jego korektę."
    )


def _uwaga_zamknietych(
    wczesniej: list[tuple[str, str, Decimal, bool]], zamkniete_okresy: frozenset[str]
) -> str | None:
    """Zdanie o wpisach z zamkniętych miesięcy, które limit zostawił bez VAT. Program ich nie koryguje, więc trzeba
    wskazać numery do korekty JPK poza programem."""
    zwolnione = [
        (dowod, data, w) for dowod, data, w, bez_vat in wczesniej if bez_vat and data[:7] in zamkniete_okresy
    ]
    if not zwolnione:
        return None
    wypisane = ", ".join(f"{dowod} z {data} ({w} zł)" for dowod, data, w in zwolnione)
    return (
        f"Wpisy z zamkniętego miesiąca zapisane bez VAT z powodu tego limitu: {wypisane}. "
        "Program ich nie koryguje: korektę JPK za ich okres trzeba złożyć poza programem."
    )


def _sprawdz_limit_przekazania(
    conn: sqlite3.Connection,
    odbiorca: str,
    dzien: date,
    wartosc: Decimal,
    zamkniete_okresy: frozenset[str],
) -> str | None:
    """Przekazanie z pełnym odliczeniem nie jest zwolnieniem, ale wchodzi do sumy limitu osoby w roku. Gdy suma
    przekracza próg, a wcześniejsze prezenty z otwartych miesięcy są zwolnione, przepis ich już nie wyłącza: odmowa
    jak przy prezencie. Zwolnione z zamkniętych miesięcy zostają, a przekazanie dostaje VAT; zwraca wtedy zdanie
    o tych wpisach. Poza tym przypadkiem przekazanie dostaje VAT i nic nie odmawia."""
    limit = rejestr_regul.wartosc(rejestr_regul.VAT_PREZENT_LIMIT_ROCZNY_EWIDENCJA, dzien)
    wczesniej = _dokumenty_limitu_roku(conn, odbiorca, dzien.year)
    razem = sum((w for _, _, w, _ in wczesniej), Decimal("0")) + wartosc
    if razem <= limit:
        return None
    odmowa = _odmowa_przekroczenia(wczesniej, razem, limit, dalej="", zamkniete_okresy=zamkniete_okresy)
    if odmowa is not None:
        raise odmowa
    return _uwaga_zamknietych(wczesniej, zamkniete_okresy)


def _powod_prezentu(
    conn: sqlite3.Connection,
    odbiorca: str,
    dzien: date,
    wartosc: Decimal,
    ilosc: int,
    ewidencja: bool,
    zamkniete_okresy: frozenset[str],
) -> tuple[str | None, str | None]:
    """Powód wyłączenia prezentu z art. 7 ust. 2 albo `None`, gdy prezent podlega VAT, i zdanie o zwolnionych
    wpisach z zamkniętych miesięcy, które zostały bez VAT z powodu limitu."""
    if ewidencja:
        limit = rejestr_regul.wartosc(rejestr_regul.VAT_PREZENT_LIMIT_ROCZNY_EWIDENCJA, dzien)
        wczesniej = _dokumenty_limitu_roku(conn, odbiorca, dzien.year)
        razem = sum((w for _, _, w, _ in wczesniej), Decimal("0")) + wartosc
        if razem <= limit:
            return (
                f"Prezent w ewidencji, łącznie {razem} zł w roku, nie więcej niż {limit} zł "
                "bez podatku (art. 7 ust. 4 pkt 1 ustawy o VAT): nie podlega art. 7 ust. 2.",
                None,
            )
        # Przekroczenie wyłącza z art. 7 ust. 4 pkt 1 zwolnienie z limitu także dla wcześniejszych prezentów
        # zapisanych bez VAT z tego powodu. Dokumenty już opodatkowane (z VAT) nie są zwolnione, więc nie są
        # w odmowie. Zwolnione z otwartych miesięcy odmawiają i są wskazane; z zamkniętych zostają, a prezent
        # dostaje VAT ze wskazaniem ich numerów do korekty JPK poza programem.
        odmowa = _odmowa_przekroczenia(
            wczesniej,
            razem,
            limit,
            dalej=", a ten prezent też jako przekazanie z tą samą wartością i prawem do odliczenia",
            zamkniete_okresy=zamkniete_okresy,
        )
        if odmowa is not None:
            raise odmowa
        return None, _uwaga_zamknietych(wczesniej, zamkniete_okresy)
    limit = rejestr_regul.wartosc(rejestr_regul.VAT_PREZENT_LIMIT_JEDNOSTKOWY, dzien)
    if wartosc <= limit * ilosc:
        return (
            f"Prezent poza ewidencją, cena jednostkowa nie przekracza {limit} zł bez podatku "
            "(art. 7 ust. 4 pkt 2 ustawy o VAT): nie podlega art. 7 ust. 2.",
            None,
        )
    return None, None


def przygotuj(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    data_zdarzenia: date,
    nazwa_odbiorcy: str,
    wartosc: Decimal,
    stawka: str,
    ilosc: int | None = None,
    prawo_do_odliczenia: str | None = None,
    ewidencja: bool | None = None,
    zamkniete_okresy: frozenset[str],
) -> DokumentWewnetrzny:
    """Waliduje dokument i liczy kwoty K_xx. Nic nie zgaduje: brak prawa do
    odliczenia, ewidencji albo ilości przy prezencie to odmowa, a nie wartość
    domyślna. Dla `usluga` prawo do odliczenia i ewidencja są niedozwolone, bo
    nie mają wpływu na wynik. `zamkniete_okresy` (`RRRR-MM`) mówi, które wcześniejsze wpisy
    z limitu są nie do skorygowania: zwolnione z zamkniętego miesiąca nie blokują kolejnego wpisu."""
    if rodzaj not in RODZAJE:
        raise _odmowa(f"Nieznany rodzaj {rodzaj!r}. Dopuszczone: {', '.join(RODZAJE)}.")
    odbiorca = (nazwa_odbiorcy or "").strip()
    if not odbiorca:
        raise _odmowa("Podaj, komu przekazano albo kto skorzystał nieodpłatnie.")
    if wartosc <= 0:
        raise _odmowa("Wartość (cena nabycia albo koszt świadczenia) musi być większa od zera.")
    if wartosc != _zaokr(wartosc):
        # Podstawa wchodzi do K_xx tak jak podana, więc kwota z trzecim miejscem po przecinku
        # odrzuciłaby cały JPK_V7M (TKwotowy: dwa miejsca). Zaokrąglenie po cichu to zgadywanie.
        raise _odmowa(f"Wartość {wartosc} zł ma więcej niż dwa miejsca po przecinku. Wpisz kwotę co do grosza.")
    if stawka not in STAWKI:
        raise _odmowa(f"Stawka VAT {stawka!r} nie jest obsługiwana. Dopuszczone: 23, 8, 5.")

    if rodzaj == "prezent":
        if ilosc is None or ilosc < 1:
            raise _odmowa("Prezent wymaga liczby sztuk (co najmniej 1), żeby sprawdzić próg jednostkowy.")
        if ewidencja is None:
            raise _odmowa(
                "Podaj, czy prowadzisz ewidencję pozwalającą ustalić, komu dano prezent "
                "(art. 7 ust. 4 pkt 1 ustawy o VAT)."
            )
    else:
        if ilosc is not None:
            raise _odmowa("Liczba sztuk dotyczy tylko prezentu.")
        if ewidencja is not None:
            raise _odmowa("Ewidencja prezentów dotyczy tylko prezentu.")

    if rodzaj == "usluga":
        if prawo_do_odliczenia is not None:
            raise _odmowa("Prawo do odliczenia nie dotyczy nieodpłatnej usługi (art. 8 ust. 2 pkt 2).")
    elif prawo_do_odliczenia is None:
        raise _odmowa(
            "Podaj, czy przysługiwało prawo do odliczenia VAT z nabycia. Od tego zależy, "
            "czy przekazanie rodzi VAT należny (art. 7 ust. 2 i art. 8 ust. 2 pkt 1 ustawy o VAT)."
        )
    elif prawo_do_odliczenia == "czesciowe":
        # Art. 7 ust. 2: prawo "w całości lub w części" daje VAT od całej ceny nabycia. Migracja 0169 nie zna
        # wartości częściowej (CHECK: pelne, brak), więc zapisujemy ją jak pełne.
        prawo_do_odliczenia = "pelne"
    elif prawo_do_odliczenia not in PRAWA_DO_ODLICZENIA:
        raise _odmowa(f"Prawo do odliczenia {prawo_do_odliczenia!r} nie jest obsługiwane.")

    uwaga_zamknietych: str | None = None
    if rodzaj == "przekazanie" and prawo_do_odliczenia == "pelne":
        uwaga_zamknietych = _sprawdz_limit_przekazania(conn, odbiorca, data_zdarzenia, wartosc, zamkniete_okresy)

    powod: str | None = None
    if rodzaj != "usluga" and prawo_do_odliczenia == "brak":
        powod = _POWOD_BRAK_ODLICZENIA
    elif rodzaj == "prezent" and ilosc is not None and ewidencja is not None:
        powod, uwaga_zamknietych = _powod_prezentu(
            conn, odbiorca, data_zdarzenia, wartosc, ilosc, ewidencja, zamkniete_okresy
        )

    if powod is not None:
        return DokumentWewnetrzny(
            rodzaj=rodzaj,
            data_zdarzenia=data_zdarzenia,
            nazwa_odbiorcy=odbiorca,
            wartosc=wartosc,
            ilosc=ilosc,
            stawka=stawka,
            prawo_do_odliczenia=prawo_do_odliczenia,
            ewidencja=ewidencja,
            powod_braku_vat=powod,
            uwaga_zamknietych=uwaga_zamknietych,
        )

    kolumna_podstawy, kolumna_podatku = _KOLUMNY_STAWKI[stawka]
    podatek = _zaokr(wartosc * Decimal(stawka) / Decimal("100"))
    return DokumentWewnetrzny(
        rodzaj=rodzaj,
        data_zdarzenia=data_zdarzenia,
        nazwa_odbiorcy=odbiorca,
        wartosc=wartosc,
        ilosc=ilosc,
        stawka=stawka,
        prawo_do_odliczenia=prawo_do_odliczenia,
        ewidencja=ewidencja,
        podatek=podatek,
        kwoty={kolumna_podstawy: wartosc, kolumna_podatku: podatek},
        uwaga_zamknietych=uwaga_zamknietych,
    )


def nastepny_dowod_wew(conn: sqlite3.Connection, rok: int) -> str:
    """Następny numer `WEW/RRRR/NNNN` w roku: wspólny dla dokumentu wewnętrznego i przemieszczenia
    (obie tabele mają osobne UNIQUE, więc tylko ta funkcja pilnuje, żeby numer się nie powtórzył).
    Liczy od najwyższego numeru, nie od liczby wierszy: wycofany wpis nie zostawia dziury,
    która przy liczeniu wierszy dałaby numer już zajęty."""
    wzor = f"WEW/{rok:04d}/%"
    najwyzszy = 0
    for tabela in ("rejestr_vat_wewnetrzny", "rejestr_vat_przemieszczenie"):
        wynik = conn.execute(
            f"SELECT MAX(CAST(substr(dowod_sprzedazy, 10) AS INTEGER)) FROM {tabela} WHERE dowod_sprzedazy LIKE ?",
            (wzor,),
        ).fetchone()[0]
        najwyzszy = max(najwyzszy, wynik or 0)
    return f"WEW/{rok:04d}/{najwyzszy + 1:04d}"


def zapisz(conn: sqlite3.Connection, dokument: DokumentWewnetrzny) -> tuple[int, str]:
    """Zapisuje dokument i nadaje mu numer `WEW/RRRR/NNNN` w roku zdarzenia.
    Zwraca (id wiersza, numer dokumentu)."""
    rok = dokument.data_zdarzenia.year
    with transakcja(conn):
        dowod = nastepny_dowod_wew(conn, rok)
        kolumny_k = {k: str(v) for k, v in dokument.kwoty.items()}
        cur = conn.execute(
            """
            INSERT INTO rejestr_vat_wewnetrzny (
                okres, dowod_sprzedazy, data_zdarzenia, rodzaj, nazwa_odbiorcy, wartosc,
                ilosc, stawka, prawo_do_odliczenia, ewidencja,
                k_15, k_16, k_17, k_18, k_19, k_20, powod_braku_vat
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                dokument.okres,
                dowod,
                dokument.data_zdarzenia.isoformat(),
                dokument.rodzaj,
                dokument.nazwa_odbiorcy,
                str(dokument.wartosc),
                dokument.ilosc,
                dokument.stawka,
                dokument.prawo_do_odliczenia,
                None if dokument.ewidencja is None else int(dokument.ewidencja),
                kolumny_k.get("k_15"),
                kolumny_k.get("k_16"),
                kolumny_k.get("k_17"),
                kolumny_k.get("k_18"),
                kolumny_k.get("k_19"),
                kolumny_k.get("k_20"),
                dokument.powod_braku_vat,
            ),
        )
        rejestr_id = wymagany_lastrowid(cur)
        # Dokument nie jest poprawiany, tylko anulowany: ślad zapisu w dzienniku pozwala ustalić,
        # kto i kiedy wpisał dokument do JPK. Wpis idzie w tej samej transakcji co INSERT.
        dziennik.zapisz(
            conn,
            "rejestr_vat.dokument_wewnetrzny.zapis",
            "rejestr_vat_wewnetrzny",
            dane_po={
                "dowod_sprzedazy": dowod,
                "okres": dokument.okres,
                "data_zdarzenia": dokument.data_zdarzenia.isoformat(),
                "rodzaj": dokument.rodzaj,
                "nazwa_odbiorcy": dokument.nazwa_odbiorcy,
                "wartosc": str(dokument.wartosc),
                "stawka": dokument.stawka,
                "powod_braku_vat": dokument.powod_braku_vat,
                **kolumny_k,
            },
            encja_id=rejestr_id,
        )
        return rejestr_id, dowod


#: Kolumny dokumentu WEW zapisywane w dzienniku przy anulowaniu (kwoty K zostają w śladzie).
_KOLUMNY_ANULOWANIA: tuple[str, ...] = (
    "id", "dowod_sprzedazy", "okres", "data_zdarzenia", "rodzaj", "nazwa_odbiorcy", "wartosc",
    "ilosc", "stawka", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20", "anulowany_powod",
)


def anuluj(conn: sqlite3.Connection, dowod: str, powod: str) -> str:
    """Anuluje dokument WEW o numerze `dowod` (`WEW/RRRR/NNNN`, unikalny w tabeli): wiersz zostaje
    z numerem (numer się nie zwalnia), ale JPK i suma prezentów go pomijają. Poprawny dokument
    wystawia się od nowa. Wpis w dzienniku idzie w tej samej transakcji co zmiana: wołający
    otwiera `operacja` i `transakcja`. Zwraca numer anulowanego dokumentu."""
    numer = dowod.strip()
    powod_tekst = powod.strip()
    if not powod_tekst:
        raise _odmowa("Anulowanie dokumentu wewnętrznego wymaga powodu.")
    wiersz = conn.execute(
        f"SELECT {', '.join(_KOLUMNY_ANULOWANIA)} FROM rejestr_vat_wewnetrzny WHERE dowod_sprzedazy = ?",
        (numer,),
    ).fetchone()
    if wiersz is None:
        raise _odmowa(f"Brak dokumentu wewnętrznego {numer}. Numer ma postać WEW/RRRR/NNNN, jak przy zapisie.")
    dane_przed = dict(zip(_KOLUMNY_ANULOWANIA, wiersz, strict=True))
    if dane_przed["anulowany_powod"] is not None:
        raise _odmowa(f"Dokument {numer} jest już anulowany.")
    rejestr_id = dane_przed["id"]
    conn.execute(
        "UPDATE rejestr_vat_wewnetrzny SET anulowany_powod = ? WHERE id = ?",
        (powod_tekst, rejestr_id),
    )
    dziennik.zapisz(
        conn,
        "rejestr_vat.dokument_wewnetrzny.anulowanie",
        "rejestr_vat_wewnetrzny",
        dane_przed=dane_przed,
        dane_po={"dowod_sprzedazy": numer, "anulowany_powod": powod_tekst},
        encja_id=rejestr_id,
    )
    return numer
