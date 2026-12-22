"""Kartoteka pozycji faktur, szablony cykliczne i plany faktur.

Tabele z migracji `0054_kartoteka_pozycji_i_szablony_cykliczne.sql`.
Moduł trzyma SQL i walidację danych użytkownika; wołają go usługi
(`uslugi.kartoteka`), nigdy klienci wprost (reguła 1 testu architektury).

Zakres modułu celowo nie sięga wystawiania: ani pozycja kartoteki, ani
szablon, ani plan nie rezerwują numeru i nie budują faktury. Plan trzyma
treść w kształcie formularza faktury (`klienci.formularze_faktury`),
a wysyłka biegnie zawsze tą samą ścieżką wystawienia co dla faktury
składanej ręcznie — cykliczność nie dostaje żadnej własnej drogi do KSeF.

Pozycja kartoteki to definicja jednej pozycji (nazwa, jednostka, cena
netto, stawka VAT, załącznik 15); ilość przychodzi dopiero przy użyciu.
Szablon cykliczny trzyma cały nagłówek z pozycjami, rytm (co ile
miesięcy, który dzień) i oznaczenia księgowe rejestru VAT. Dzień
wystawienia jest ograniczony do 1-28, bo dzień 29-31 nie istnieje w
każdym miesiącu, a przeskakiwanie go to zgadywanie, którego program nie
robi. Plan (`plan_faktury`) to przygotowany szkic do zatwierdzenia:
nigdy nie ma numeru i nie ma wiersza w `faktura_sprzedazy` — oba powstają
dopiero przy `wystaw-z-planu`, tą samą ścieżką co `faktury wystaw`.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.faktury.model import (
    ROLA_PODMIOT3_GV,
    ROLA_PODMIOT3_JST,
    STAWKI_ZAGRANICZNE,
    PozycjaFaktury,
    podmioty_znacznika,
    podsumuj_pozycje,
    sprawdz_tryb_stawek,
)

#: Klucze jednego wiersza pozycji w kształcie formularza (`klienci
#: .formularze_faktury.WierszPozycji`); taka lista idzie do JSON-a
#: szablonu i planu.
KLUCZE_POZYCJI = ("nazwa", "ilosc", "jm", "cena_netto", "stawka_vat", "zalacznik_15", "towar_zal15")

#: Rodzaj pozycji z załącznika nr 15 w kartotece, szablonie i planie: napis `towar` albo `usluga`,
#: brak (`None`) to „nie podano”. Program nie zgaduje rodzaju, więc inna wartość to odmowa.
_RODZAJE_ZAL15 = {"towar": True, "usluga": False}

#: Stany planu (`plan_faktury.status`). `wystawiana` bez wyniku BLOKUJE
#: ponowne wystawienie do jawnego rozstrzygnięcia (`porzucona`), wzorem
#: otwartej próby KSeF — nigdy druga taka sama faktura.
#: Reguły okresu szablonu z usługą z art. 19a ust. 5 pkt 4. Użytkownik wybiera jedną; program nie zgaduje.
OKRESY_SZABLONU: tuple[str, ...] = ("miesiac_sprzedazy",)
STANY_PLANU = ("czeka", "wystawiana", "wystawiona", "odrzucona", "porzucona")


@dataclass(frozen=True)
class PozycjaKartoteki:
    """Definicja jednej pozycji faktury sprzedaży — wiersz kartoteki."""

    id: int
    nazwa: str
    jm: str
    cena_netto: Decimal
    stawka_vat: str
    zalacznik_15: bool
    #: `towar`, `usluga` albo `None` (nie podano); tylko dla pozycji z załącznikiem nr 15.
    towar_zal15: str | None
    aktywna: bool
    utworzono_ts: str
    zaktualizowano_ts: str


@dataclass(frozen=True)
class SzablonCykliczny:
    """Szablon faktury powtarzanej co stały rytm miesięczny."""

    id: int
    nazwa: str
    nabywca_nip: str
    nabywca_nazwa: str
    nabywca_adres_l1: str
    nabywca_adres_l2: str
    tryb_vat: str
    miejsce_wystawienia: str
    #: Adres sprzedawcy na fakturze z tego szablonu (linie FA(3) P_1).
    #: NIP i nazwa sprzedawcy nie są tu trzymane: idą z configu podmiotu
    #: w chwili zatwierdzenia planu; bo to one są wtedy prawdziwe.
    sprzedawca_adres_l1: str
    sprzedawca_adres_l2: str
    #: Liczba dni między wystawieniem a terminem płatności; `None` =
    #: faktura bez terminu (element `Platnosc` nie powstaje).
    termin_platnosci_dni: int | None
    #: Wiersze pozycji w kształcie formularza — migawka z chwili zapisu
    #: szablonu, nie żywe wskazanie na kartotekę: zmiana ceny w kartotece
    #: NIE zmienia szablonu, bo faktura idzie do KSeF i nie wolno jej
    #: budować z danych, których właściciel nie widział przy zatwierdzaniu.
    pozycje: tuple[dict[str, Any], ...]
    #: Oznaczenia księgowe dla rejestru VAT — jawne w szablonie, żeby plan
    #: i faktura z niego nie traciły GTU/TP po drodze.
    gtu: str
    tp: bool
    usluga_budowlana: bool
    usluga_art19a_5pkt4: bool
    usluga_okresowa: bool
    #: Usługa albo dostawa z art. 19a ust. 3 i 4 rozliczana okresami; plan i faktura z szablonu nie gubią flagi.
    usluga_art19a_ust3_4: bool
    #: Jawna reguła okresu usługi z art. 19a ust. 5 pkt 4 albo ust. 3 i 4 (`miesiac_sprzedazy`); `None` poza tym.
    okres_regula: str | None
    #: Odpowiedzi na znaczniki JST i GV (FA(3) `Podmiot2`) i ich Podmiot3, tak jak w formularzu faktury.
    #: `None` = brak odpowiedzi: szablon sprzed migracji 0426 albo odpowiedź do uzupełnienia; wystawienie
    #: z takiego szablonu odmawia. NIP i nazwa są tylko przy „tak”, rola Podmiot3 wynika ze znacznika.
    jst: bool | None
    jst_nip: str | None
    jst_nazwa: str | None
    gv: bool | None
    gv_nip: str | None
    gv_nazwa: str | None
    co_ile_miesiecy: int
    dzien_wystawienia: int
    #: Data PIERWSZEGO terminu wystawienia.
    od: date
    aktywny: bool
    utworzono_ts: str
    zaktualizowano_ts: str


@dataclass(frozen=True)
class PlanFaktury:
    """Przygotowany szkic faktury do zatwierdzenia (`wystaw-z-planu`).

    Nigdy nie ma numeru ani wiersza w `faktura_sprzedazy` — oba powstają
    dopiero przy zatwierdzeniu. `szablon_id` + `termin` (dla cyklicznej)
    pilnuje UNIQUE z migracji: jeden plan na jeden termin szablonu."""

    id: int
    zrodlo: str
    szablon_id: int | None
    numer_zrodlowy: str | None
    termin: date | None
    nabywca_nip: str
    #: Nagłówek w kształcie `PolaFaktury` (10 pól formularza).
    pola: dict[str, Any]
    #: Wiersze pozycji w kształcie formularza.
    pozycje: tuple[dict[str, Any], ...]
    termin_platnosci_dni: int | None
    gtu: str
    tp: bool
    usluga_budowlana: bool
    status: str
    faktura_id: int | None
    numer: str | None
    utworzono_ts: str
    zaktualizowano_ts: str


def _rodzaj_zal15(wartosc: object, *, pole: str = "towar/usługa") -> bool | None:
    """`towar` -> `True`, `usluga` -> `False`, `None` albo pusty napis -> `None` (nie podano).
    Inna wartość to odmowa, a nie zgadywanie rodzaju."""
    if wartosc is None or wartosc == "":
        return None
    if isinstance(wartosc, str) and wartosc in _RODZAJE_ZAL15:
        return _RODZAJE_ZAL15[wartosc]
    raise NieprawidloweDaneError(
        f"Pole „{pole}” ma być „towar”, „usluga” albo puste, otrzymano {wartosc!r}.",
        kod="kartoteka.zle_dane",
    )


def _pozycja_probna(
    *,
    nazwa: str,
    ilosc: Decimal,
    jm: str,
    cena_netto: Decimal,
    stawka_vat: str,
    zalacznik_15: bool,
    towar_zal15: bool | None,
) -> PozycjaFaktury:
    """Definicja pozycji przepuszczona przez konstruktor pozycji faktury:
    te same granice schematu FA(3) (dopuszczone stawki, ilość dodatnia,
    nieujemna cena) pilnuje JEDEN kod. `ValueError` konstruktora (odzaistniała
    stawka, ilość zero albo ujemna, cena ujemna) zamienia się na odmowę z kodem
    kartoteki, żeby każdy klient dostał ten sam kształt błędu."""
    try:
        return PozycjaFaktury(
            nazwa=nazwa,
            ilosc=ilosc,
            jm=jm,
            cena_netto=cena_netto,
            stawka_vat=stawka_vat,
            zalacznik_15=zalacznik_15,
            towar_zal15=towar_zal15,
        )
    except ValueError as e:
        raise NieprawidloweDaneError(str(e), kod="kartoteka.zle_dane") from e


def _napis(pole: str, wartosc: object, *, maks: int) -> str:
    if not isinstance(wartosc, str):
        raise NieprawidloweDaneError(
            f"Pole „{pole}” ma być tekstem, otrzymano {type(wartosc).__name__}.",
            kod="kartoteka.zle_dane",
        )
    wynik = wartosc.strip()
    if not wynik:
        raise NieprawidloweDaneError(
            f"Pole „{pole}” jest wymagane i nie może być puste.", kod="kartoteka.zle_dane"
        )
    if len(wynik) > maks:
        raise NieprawidloweDaneError(
            f"Pole „{pole}” ma {len(wynik)} znaków, schemat FA(3) dopuszcza {maks}.",
            kod="kartoteka.zle_dane",
        )
    return wynik


def nip_szablonu(nabywca_nip: object) -> str:
    """NIP nabywcy szablonu jako dziesięć cyfr. Myślniki i spacje się zdejmuje (jak w KPiR); inny zapis
    to odmowa, bo plan z szablonu wystawia fakturę krajową z tym NIP-em, a XSD FA(3) chce dziesięciu cyfr."""
    tekst = _napis("NIP nabywcy", nabywca_nip, maks=32).replace("-", "").replace(" ", "")
    if len(tekst) != 10 or not (tekst.isascii() and tekst.isdigit()):
        raise NieprawidloweDaneError(
            f"Pole „NIP nabywcy” ma mieć 10 cyfr (myślniki i spacje można pominąć), otrzymano „{nabywca_nip}”.",
            kod="kartoteka.zle_dane",
        )
    return tekst


def _kwota(pole: str, wartosc: str) -> Decimal:
    try:
        return parsuj_kwote(wartosc)
    except NieprawidloweDaneError as e:
        raise NieprawidloweDaneError(
            f"Pole „{pole}”: {e}", kod="kartoteka.zle_dane"
        ) from e


# ---------------------------------------------------------------------
# Pozycje kartoteki
# ---------------------------------------------------------------------


def _pozycja_z_wiersza(wiersz: sqlite3.Row) -> PozycjaKartoteki:
    return PozycjaKartoteki(
        id=int(wiersz["id"]),
        nazwa=wiersz["nazwa"],
        jm=wiersz["jm"],
        cena_netto=Decimal(wiersz["cena_netto"]),
        stawka_vat=wiersz["stawka_vat"],
        zalacznik_15=bool(wiersz["zalacznik_15"]),
        towar_zal15=None if wiersz["towar_zal15"] is None else ("towar" if wiersz["towar_zal15"] else "usluga"),
        aktywna=bool(wiersz["aktywna"]),
        utworzono_ts=wiersz["utworzono_ts"],
        zaktualizowano_ts=wiersz["zaktualizowano_ts"],
    )


def dodaj_pozycje(
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    jm: str,
    cena_netto: str,
    stawka_vat: str,
    zalacznik_15: bool,
    towar_zal15: str | None = None,
) -> int:
    """Zapisuje definicję pozycji po sprawdzeniu granic schematu FA(3).
    Zwraca id wiersza. Odzaistniała stawka, pusta nazwa albo cena, która
    nie jest liczbą, to odmowa bez zapisu. `towar_zal15` (`towar`, `usluga`, brak)
    tylko przy załączniku nr 15; rodzaj bez załącznika to odmowa."""
    nazwa_wzor = _napis("nazwa", nazwa, maks=512)
    jm_wzor = _napis("jednostka miary", jm, maks=256)
    cena = _kwota("cena netto", cena_netto)
    rodzaj = _rodzaj_zal15(towar_zal15)
    # Kartoteka pozycji nie ma ilości; 1 to tylko próbka do sprawdzenia ceny i stawki.
    _pozycja_probna(
        nazwa=nazwa_wzor,
        ilosc=Decimal("1"),
        jm=jm_wzor,
        cena_netto=cena,
        stawka_vat=stawka_vat,
        zalacznik_15=zalacznik_15,
        towar_zal15=rodzaj,
    )
    cur = conn.execute(
        """
        INSERT INTO pozycja_kartoteki (nazwa, jm, cena_netto, stawka_vat, zalacznik_15, towar_zal15)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            nazwa_wzor,
            jm_wzor,
            str(cena),
            stawka_vat,
            1 if zalacznik_15 else 0,
            None if rodzaj is None else (1 if rodzaj else 0),
        ),
    )
    return wymagany_lastrowid(cur)


def pozycja_po_id(conn: sqlite3.Connection, pozycja_id: int) -> PozycjaKartoteki | None:
    """Definicja pozycji o podanym id, także nieaktywna — o aktywności
    rozstrzyga wołający (użycie na fakturze wymaga aktywnej, lista ją
    pokazuje z dopiskiem)."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM pozycja_kartoteki WHERE id = ?", (pozycja_id,)
    ).fetchone()
    return _pozycja_z_wiersza(wiersz) if wiersz is not None else None


def pozycje_kartoteki(
    conn: sqlite3.Connection, *, tylko_aktywne: bool = False
) -> tuple[PozycjaKartoteki, ...]:
    """Definicje pozycji, od najnowszych — lista kartoteki."""
    conn.row_factory = sqlite3.Row
    zapytanie = "SELECT * FROM pozycja_kartoteki"
    if tylko_aktywne:
        zapytanie += " WHERE aktywna = 1"
    wiersze = conn.execute(zapytanie + " ORDER BY id DESC").fetchall()
    return tuple(_pozycja_z_wiersza(w) for w in wiersze)


def ustaw_cene_pozycji(conn: sqlite3.Connection, pozycja: PozycjaKartoteki, cena_netto: str) -> None:
    """Zmienia cenę netto definicji. Cenę sprawdza ta sama granica co dodanie pozycji
    (`_pozycja_probna`: liczba, nieujemna), więc ujemna cena nie trafia do kartoteki ani do szablonów.
    Historia cen to dziennik zdarzeń (wołający dopisuje wpis), nie drugi wiersz w tej tabeli."""
    cena = _kwota("cena netto", cena_netto)
    # Ilość 1 to tylko próbka, jak przy `dodaj_pozycje`; nazwa, jednostka i stawka idą z istniejącej definicji.
    _pozycja_probna(
        nazwa=pozycja.nazwa,
        ilosc=Decimal("1"),
        jm=pozycja.jm,
        cena_netto=cena,
        stawka_vat=pozycja.stawka_vat,
        zalacznik_15=pozycja.zalacznik_15,
        towar_zal15=_rodzaj_zal15(pozycja.towar_zal15),
    )
    conn.execute(
        """
        UPDATE pozycja_kartoteki
        SET cena_netto = ?, zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        WHERE id = ?
        """,
        (str(cena), pozycja.id),
    )


def ustaw_stan_pozycji(conn: sqlite3.Connection, pozycja_id: int, *, aktywna: bool) -> None:
    """Wyciąga definicję z użycia (albo wraca nią do użycia). Wiersz
    zostaje: faktury wystawione z tą pozycją nie zmieniają treści."""
    conn.execute(
        """
        UPDATE pozycja_kartoteki
        SET aktywna = ?, zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        WHERE id = ?
        """,
        (1 if aktywna else 0, pozycja_id),
    )


def wiersz_pozycji(pozycja: PozycjaKartoteki, ilosc: str) -> dict[str, Any]:
    """Definicja + ilość wpisana przy użyciu -> wiersz w kształcie
    formularza faktury. Migawka: faktura dostaje wartości z chwili
    użycia, późniejsza zmiana ceny w kartotece jej nie dotyka."""
    return {
        "nazwa": pozycja.nazwa,
        "ilosc": ilosc,
        "jm": pozycja.jm,
        # Przecinek, jak w formularzu: zapis z kropką (6.459) czytany jako tysiące odmawiałby szablonu.
        "cena_netto": str(pozycja.cena_netto).replace(".", ","),
        "stawka_vat": pozycja.stawka_vat,
        "zalacznik_15": pozycja.zalacznik_15,
        "towar_zal15": pozycja.towar_zal15,
    }


def wiersz_pozycji_z_kartoteki(conn: sqlite3.Connection, pozycja_id: int, ilosc: str) -> dict[str, Any]:
    """Użycie pozycji kartoteki na fakturze: aktywna definicja + ilość
    wpisana jawnie. Brak wiersza albo definicja nieaktywna to odmowa —
    ilość nigdy nie jest zgadywana, cena bierze się wprost z kartoteki."""
    pozycja = pozycja_po_id(conn, pozycja_id)
    if pozycja is None:
        raise NieprawidloweDaneError(
            f"Nie ma pozycji nr {pozycja_id} w kartotece.", kod="kartoteka.pozycja_nie_ma"
        )
    if not pozycja.aktywna:
        raise NieprawidloweDaneError(
            f"Pozycja nr {pozycja_id} ({pozycja.nazwa}) jest nieaktywna — "
            "użyj innej albo najpierw ją aktywuj.",
            kod="kartoteka.pozycja_nieaktywna",
        )
    parsuj_kwote(ilosc)
    return wiersz_pozycji(pozycja, ilosc)


def _liczba_zapisana(wartosc: object) -> Decimal:
    """Liczba z planu albo szablonu: zapisał ją program jako `str(Decimal)`, a zepsuty zapis czyta `parsuj_kwote`,
    które odmawia zdaniem dla człowieka."""
    tekst = str(wartosc or "")
    try:
        return Decimal(tekst)
    except InvalidOperation:
        return parsuj_kwote(tekst)


def _pozycja_z_wiersza_formularza(wiersz: dict[str, Any], numer: int) -> PozycjaFaktury:
    """Wiersz formularza -> pozycja faktury, z tą samą konwersją napisów
    co formularz okna (`klienci.formularze_faktury` używa `parsuj_kwote`
    i tego samego konstruktora); liczenie sum planu musi dać dokładnie
    te kwoty, które potem pójdą do XML. `numer` (od 1) trafia do
    komunikatu odmowy, żeby wskazać wiersz."""
    try:
        rodzaj = _rodzaj_zal15(wiersz.get("towar_zal15"))
    except NieprawidloweDaneError as e:
        raise NieprawidloweDaneError(f"Pozycja {numer}: {e}", kod="kartoteka.zle_dane") from e
    try:
        return PozycjaFaktury(
            nazwa=_napis("nazwa", wiersz.get("nazwa"), maks=512),
            ilosc=_liczba_zapisana(wiersz.get("ilosc")),
            jm=_napis("jednostka miary", wiersz.get("jm"), maks=256),
            cena_netto=_liczba_zapisana(wiersz.get("cena_netto")),
            stawka_vat=str(wiersz.get("stawka_vat", "")),
            zalacznik_15=bool(wiersz.get("zalacznik_15", False)),
            towar_zal15=rodzaj,
        )
    except ValueError as e:
        # `parsuj_kwote` daje `NieprawidloweDaneError`, konstruktor
        # `PozycjaFaktury` gołe `ValueError` (odzaistniała stawka,
        # ujemna cena) — obie drogi zamknięte, obie z numerem wiersza.
        raise NieprawidloweDaneError(
            f"Pozycja {numer}: {e}", kod="kartoteka.zle_dane"
        ) from e


def suma_wierszy(
    wiersze: tuple[dict[str, Any], ...], na_dzien: date
) -> tuple[Decimal, Decimal, Decimal]:
    """(netto, VAT, brutto) wierszy formularza — pozycje liczone przez
    `faktury.model.podsumuj_pozycje`, więc to dokładnie te sumy, które
    pójdą do XML przy zatwierdzeniu planu. `na_dzien` to P_6 faktury, od którego
    zależy procent stawki. Zła stawka albo napis, który nie jest liczbą, to
    odmowa z numerem wiersza."""
    pozycje = tuple(
        _pozycja_z_wiersza_formularza(wiersz, numer)
        for numer, wiersz in enumerate(wiersze, start=1)
    )
    # P_18A nie wchodzi do wyniku (tylko netto, VAT i brutto), więc nabywca nie ma tu znaczenia.
    sumy = podsumuj_pozycje(pozycje, na_dzien, nabywca_podatnik=True)
    return (sumy.netto, sumy.vat, sumy.brutto)


# ---------------------------------------------------------------------
# Szablony cykliczne
# ---------------------------------------------------------------------


def _pozycje_szablonu_z_tekstu(tekst: str) -> tuple[dict[str, Any], ...]:
    """Lista wierszy z JSON-a szablonu, z kluczami formularza i bez
    żadnych innych — szablon trzyma dane robocze faktury, nie dowolny
    obiekt."""
    dane = json.loads(tekst)
    if not isinstance(dane, list) or not dane:
        raise NieprawidloweDaneError(
            "Szablon bez pozycji nie jest szablonem faktury.", kod="kartoteka.zle_dane"
        )
    wiersze: list[dict[str, Any]] = []
    for numer, wiersz in enumerate(dane, start=1):
        if not isinstance(wiersz, dict):
            raise NieprawidloweDaneError(
                f"Pozycja {numer} szablonu nie jest obiektem.", kod="kartoteka.zle_dane"
            )
        obce = sorted(set(wiersz) - set(KLUCZE_POZYCJI))
        if obce:
            raise NieprawidloweDaneError(
                f"Pozycja {numer} szablonu ma nieznane pola: {', '.join(obce)}.",
                kod="kartoteka.zle_dane",
            )
        wiersze.append({klucz: wiersz.get(klucz) for klucz in KLUCZE_POZYCJI})
    return tuple(wiersze)


def _pozycje_szablonu_do_tekstu(pozycje: tuple[dict[str, Any], ...] | list[dict[str, Any]]) -> str:
    if not pozycje:
        raise NieprawidloweDaneError(
            "Szablon bez pozycji nie jest szablonem faktury.", kod="kartoteka.zle_dane"
        )
    for numer, wiersz in enumerate(pozycje, start=1):
        obce = sorted(set(wiersz) - set(KLUCZE_POZYCJI))
        if obce:
            raise NieprawidloweDaneError(
                f"Pozycja {numer} szablonu ma nieznane pola: {', '.join(obce)}.",
                kod="kartoteka.zle_dane",
            )
        stawka = str(wiersz.get("stawka_vat", ""))
        # Plan z szablonu zawsze idzie do nabywcy z Polski (NIP). Stawka zagraniczna wymaga nabywcy spoza kraju,
        # którego szablon nie niesie, więc zatwierdzenie takiego planu zawsze by odmówiło. Odmowa przy zapisie.
        if stawka in STAWKI_ZAGRANICZNE:
            raise NieprawidloweDaneError(
                f"Pozycja {numer} szablonu: stawka „{stawka}” jest zagraniczna. Szablon cykliczny jest tylko "
                "krajowy (nabywca z NIP), a taka stawka wymaga nabywcy spoza kraju. Taką fakturę wystaw "
                "zwykłym formularzem (`faktury wystaw`).",
                kod="kartoteka.zle_dane",
            )
        _napis("nazwa pozycji", wiersz.get("nazwa"), maks=512)
        _napis("jednostka miary", wiersz.get("jm"), maks=256)
        cena = _kwota("cena netto", str(wiersz.get("cena_netto", "")))
        ilosc = _kwota("ilość", str(wiersz.get("ilosc", "")))
        try:
            _pozycja_probna(
                nazwa=str(wiersz.get("nazwa", "")).strip(),
                ilosc=ilosc,
                jm=str(wiersz.get("jm", "")).strip(),
                cena_netto=cena,
                stawka_vat=str(wiersz.get("stawka_vat", "")),
                zalacznik_15=bool(wiersz.get("zalacznik_15", False)),
                towar_zal15=_rodzaj_zal15(wiersz.get("towar_zal15")),
            )
        except NieprawidloweDaneError as e:
            # Numer wiersza mówi, którą pozycję szablonu poprawić, gdy szablon ma ich kilka.
            raise NieprawidloweDaneError(
                f"Pozycja {numer} szablonu: {e}", kod="kartoteka.zle_dane"
            ) from e
    return json.dumps(list(pozycje), ensure_ascii=False)


def _odpowiedz_z_wiersza(wartosc: int | None) -> bool | None:
    return None if wartosc is None else bool(wartosc)


def _znacznik_szablonu(
    znacznik: str, tak: bool | None, nip: str | None, nazwa: str | None, rola: int, opis: str
) -> tuple[int, str | None, str | None]:
    """Odpowiedź na JST albo GV szablonu do kolumn: ta sama reguła co formularz faktury (`podmioty_znacznika`).
    Brak odpowiedzi (`None`) to odmowa, bo szablon bez niej nie ma czego wystawić bez zgadywania."""
    try:
        podmioty = podmioty_znacznika(tak, nip or "", nazwa or "", rola, opis)
    except ValueError as e:
        raise NieprawidloweDaneError(f"Znacznik {znacznik}: {e}", kod="kartoteka.zle_dane") from e
    if not podmioty:
        return 0, None, None
    return 1, podmioty[0].nip, podmioty[0].nazwa


def _znaczniki_szablonu(
    *,
    jst: bool | None,
    jst_nip: str | None,
    jst_nazwa: str | None,
    gv: bool | None,
    gv_nip: str | None,
    gv_nazwa: str | None,
    nabywca_nip: str,
) -> tuple[int, str | None, str | None, int, str | None, str | None]:
    """Oba znaczniki szablonu w kolumnach. `None` (brak odpowiedzi) odmawia: przy zakładaniu i edycji
    szablonu odpowiedź jest wymagana, tak jak w formularzu faktury. Członek grupy VAT z NIP nabywcy też odmawia
    (ta sama reguła co `DaneFaktury`), bo żaden plan z takiego szablonu nie dałby się wystawić."""
    jst_kol, jst_nip_kol, jst_nazwa_kol = _znacznik_szablonu(
        "JST", jst, jst_nip, jst_nazwa, ROLA_PODMIOT3_JST, "jednostki podrzędnej JST"
    )
    gv_kol, gv_nip_kol, gv_nazwa_kol = _znacznik_szablonu(
        "GV", gv, gv_nip, gv_nazwa, ROLA_PODMIOT3_GV, "członka grupy VAT"
    )
    if gv_kol and gv_nip_kol == nabywca_nip:
        raise NieprawidloweDaneError(
            "Znacznik GV: przy GV nabywcą jest grupa VAT, a członek idzie do Podmiot3 z rolą 10: "
            "NIP członka nie może być NIP nabywcy.",
            kod="kartoteka.zle_dane",
        )
    return jst_kol, jst_nip_kol, jst_nazwa_kol, gv_kol, gv_nip_kol, gv_nazwa_kol


def _szablon_z_wiersza(wiersz: sqlite3.Row) -> SzablonCykliczny:
    return SzablonCykliczny(
        id=int(wiersz["id"]),
        nazwa=wiersz["nazwa"],
        nabywca_nip=wiersz["nabywca_nip"],
        nabywca_nazwa=wiersz["nabywca_nazwa"],
        nabywca_adres_l1=wiersz["nabywca_adres_l1"],
        nabywca_adres_l2=wiersz["nabywca_adres_l2"],
        tryb_vat=wiersz["tryb_vat"],
        miejsce_wystawienia=wiersz["miejsce_wystawienia"],
        sprzedawca_adres_l1=wiersz["sprzedawca_adres_l1"],
        sprzedawca_adres_l2=wiersz["sprzedawca_adres_l2"],
        termin_platnosci_dni=(
            None if wiersz["termin_platnosci_dni"] is None else int(wiersz["termin_platnosci_dni"])
        ),
        pozycje=_pozycje_szablonu_z_tekstu(wiersz["pozycje"]),
        gtu=wiersz["gtu"],
        tp=bool(wiersz["tp"]),
        usluga_budowlana=bool(wiersz["usluga_budowlana"]),
        usluga_art19a_5pkt4=bool(wiersz["usluga_art19a_5pkt4"]),
        usluga_okresowa=bool(wiersz["usluga_okresowa"]),
        usluga_art19a_ust3_4=bool(wiersz["usluga_art19a_ust3_4"]),
        okres_regula=wiersz["okres_regula"],
        jst=_odpowiedz_z_wiersza(wiersz["jst"]),
        jst_nip=wiersz["jst_nip"],
        jst_nazwa=wiersz["jst_nazwa"],
        gv=_odpowiedz_z_wiersza(wiersz["gv"]),
        gv_nip=wiersz["gv_nip"],
        gv_nazwa=wiersz["gv_nazwa"],
        co_ile_miesiecy=int(wiersz["co_ile_miesiecy"]),
        dzien_wystawienia=int(wiersz["dzien_wystawienia"]),
        od=date.fromisoformat(wiersz["od"]),
        aktywny=bool(wiersz["aktywny"]),
        utworzono_ts=wiersz["utworzono_ts"],
        zaktualizowano_ts=wiersz["zaktualizowano_ts"],
    )


def dodaj_szablon(
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    nabywca_nip: str,
    nabywca_nazwa: str,
    nabywca_adres_l1: str,
    nabywca_adres_l2: str,
    tryb_vat: str,
    miejsce_wystawienia: str,
    sprzedawca_adres_l1: str,
    sprzedawca_adres_l2: str,
    termin_platnosci_dni: int | None,
    pozycje: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    gtu: str,
    tp: bool,
    usluga_budowlana: bool,
    usluga_art19a_5pkt4: bool,
    usluga_okresowa: bool,
    usluga_art19a_ust3_4: bool = False,
    okres_regula: str | None = None,
    co_ile_miesiecy: int,
    dzien_wystawienia: int,
    od: date,
    jst: bool | None,
    jst_nip: str | None,
    jst_nazwa: str | None,
    gv: bool | None,
    gv_nip: str | None,
    gv_nazwa: str | None,
) -> int:
    """Zapisuje szablon po sprawdzeniu danych. `od` jest datą PIERWSZEGO
    terminu, więc jego dzień musi być dniem wystawienia; dzień 29-31 jest
    odmawiany z góry (nie istnieje w każdym miesiącu). Kody GTU sprawdza
    wołający (`rejestr_vat.model.kody_gtu`) i podaje posortowane."""
    nazwa_wzor = _napis("nazwa szablonu", nazwa, maks=256)
    nip_wzor = nip_szablonu(nabywca_nip)
    nazwa_nabywcy = _napis("nazwa nabywcy", nabywca_nazwa, maks=512)
    adres_l1 = _napis("adres nabywcy, linia 1", nabywca_adres_l1, maks=512)
    adres_l2 = _napis("adres nabywcy, linia 2", nabywca_adres_l2, maks=512)
    miejsce = _napis("miejsce wystawienia", miejsce_wystawienia, maks=256)
    sprzedawca_l1 = _napis("adres sprzedawcy, linia 1", sprzedawca_adres_l1, maks=512)
    sprzedawca_l2 = _napis("adres sprzedawcy, linia 2", sprzedawca_adres_l2, maks=512)
    if tryb_vat not in ("vat", "zwolniony_113"):
        raise NieprawidloweDaneError(
            f"Tryb VAT „{tryb_vat}” nie jest jednym z: vat, zwolniony_113.",
            kod="kartoteka.zle_dane",
        )
    if termin_platnosci_dni is not None and (
        not isinstance(termin_platnosci_dni, int) or termin_platnosci_dni < 0
    ):
        raise NieprawidloweDaneError(
            "Termin płatności ma być liczbą dni albo brakiem terminu.",
            kod="kartoteka.zle_dane",
        )
    if not isinstance(co_ile_miesiecy, int) or co_ile_miesiecy < 1:
        raise NieprawidloweDaneError(
            "Cykl ma być liczbą miesięcy co najmniej 1.", kod="kartoteka.zle_dane"
        )
    if not isinstance(dzien_wystawienia, int) or not 1 <= dzien_wystawienia <= 28:
        raise NieprawidloweDaneError(
            "Dzień wystawienia ma być liczbą od 1 do 28 — dzień 29-31 nie "
            "istnieje w każdym miesiącu, a program nie zgaduje, gdzie go "
            "przesunąć.",
            kod="kartoteka.zle_dane",
        )
    if od.day != dzien_wystawienia:
        raise NieprawidloweDaneError(
            f"Data pierwszego terminu ({od.isoformat()}) ma dzień {od.day}, "
            f"a dzień wystawienia szablonu to {dzien_wystawienia} — to muszą "
            "być ten sam dzień, bo `od` jest pierwszym terminem cyklu.",
            kod="kartoteka.zle_dane",
        )
    if usluga_budowlana and usluga_art19a_5pkt4:
        raise NieprawidloweDaneError(
            "Usługa budowlana i usługa z art. 19a ust. 5 pkt 4 to różne rodzaje: wybierz jeden znacznik.",
            kod="kartoteka.zle_dane",
        )
    if usluga_art19a_ust3_4 and usluga_art19a_5pkt4:
        raise NieprawidloweDaneError(
            "Usługa z art. 19a ust. 3 i 4 i usługa z art. 19a ust. 5 pkt 4 to różne podstawy: wybierz jedną flagę.",
            kod="kartoteka.zle_dane",
        )
    if usluga_art19a_5pkt4 and termin_platnosci_dni is None:
        raise NieprawidloweDaneError(
            "Usługa z art. 19a ust. 5 pkt 4 wymaga terminu płatności: od niego zależy obowiązek VAT, "
            "a program nie zgaduje daty. Podaj termin płatności w dniach.",
            kod="kartoteka.zle_dane",
        )
    if okres_regula is not None and okres_regula not in OKRESY_SZABLONU:
        raise NieprawidloweDaneError(
            f"Reguła okresu {okres_regula!r} nie istnieje. Dostępna: {', '.join(OKRESY_SZABLONU)}.",
            kod="kartoteka.zle_dane",
        )
    if usluga_art19a_ust3_4 and okres_regula is None:
        raise NieprawidloweDaneError(
            "Szablon z usługą z art. 19a ust. 3 i 4 wymaga reguły okresu: wybierz `miesiac_sprzedazy` "
            "(okres od 1. dnia miesiąca daty sprzedaży do tej daty). Program nie zgaduje okresu.",
            kod="kartoteka.okres_brak",
        )
    if usluga_art19a_5pkt4 and okres_regula is None:
        raise NieprawidloweDaneError(
            "Szablon z usługą z art. 19a ust. 5 pkt 4 wymaga reguły okresu: wybierz `miesiac_sprzedazy` "
            "(okres od 1. dnia miesiąca daty sprzedaży do tej daty). Program nie zgaduje okresu.",
            kod="kartoteka.okres_brak",
        )
    if okres_regula is not None and not (usluga_art19a_5pkt4 or usluga_art19a_ust3_4):
        raise NieprawidloweDaneError(
            "Reguła okresu dotyczy wyłącznie usługi z art. 19a ust. 3 i 4 albo ust. 5 pkt 4 ustawy o VAT.",
            kod="kartoteka.zle_dane",
        )
    znaczniki = _znaczniki_szablonu(
        jst=jst, jst_nip=jst_nip, jst_nazwa=jst_nazwa, gv=gv, gv_nip=gv_nip, gv_nazwa=gv_nazwa,
        nabywca_nip=nip_wzor,
    )
    pozycje_tekst = _pozycje_szablonu_do_tekstu(pozycje)
    try:
        sprawdz_tryb_stawek(tryb_vat, [str(wiersz.get("stawka_vat", "")) for wiersz in pozycje])
    except ValueError as e:
        raise NieprawidloweDaneError(str(e), kod="kartoteka.zle_dane") from e
    cur = conn.execute(
        """
        INSERT INTO szablon_cykliczny (
            nazwa, nabywca_nip, nabywca_nazwa, nabywca_adres_l1, nabywca_adres_l2,
            tryb_vat, miejsce_wystawienia, sprzedawca_adres_l1, sprzedawca_adres_l2,
            termin_platnosci_dni, pozycje, gtu, tp, usluga_budowlana,
            usluga_art19a_5pkt4, usluga_okresowa, usluga_art19a_ust3_4, okres_regula,
            co_ile_miesiecy, dzien_wystawienia, od,
            jst, jst_nip, jst_nazwa, gv, gv_nip, gv_nazwa
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            nazwa_wzor,
            nip_wzor,
            nazwa_nabywcy,
            adres_l1,
            adres_l2,
            tryb_vat,
            miejsce,
            sprzedawca_l1,
            sprzedawca_l2,
            termin_platnosci_dni,
            pozycje_tekst,
            gtu,
            1 if tp else 0,
            1 if usluga_budowlana else 0,
            1 if usluga_art19a_5pkt4 else 0,
            1 if usluga_okresowa else 0,
            1 if usluga_art19a_ust3_4 else 0,
            okres_regula,
            co_ile_miesiecy,
            dzien_wystawienia,
            od.isoformat(),
            *znaczniki,
        ),
    )
    return wymagany_lastrowid(cur)


def ustaw_znaczniki(
    conn: sqlite3.Connection,
    szablon_id: int,
    *,
    jst: bool | None,
    jst_nip: str | None,
    jst_nazwa: str | None,
    gv: bool | None,
    gv_nip: str | None,
    gv_nazwa: str | None,
) -> None:
    """Zapisuje odpowiedzi JST i GV szablonu (oba znaczniki naraz, jak w formularzu). Sprawdza je ta sama reguła
    co przy zakładaniu szablonu."""
    wiersz = conn.execute("SELECT nabywca_nip FROM szablon_cykliczny WHERE id = ?", (szablon_id,)).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma szablonu cyklicznego nr {szablon_id}.", kod="kartoteka.zle_dane")
    znaczniki = _znaczniki_szablonu(
        jst=jst, jst_nip=jst_nip, jst_nazwa=jst_nazwa, gv=gv, gv_nip=gv_nip, gv_nazwa=gv_nazwa,
        nabywca_nip=wiersz[0],
    )
    conn.execute(
        """
        UPDATE szablon_cykliczny
        SET jst = ?, jst_nip = ?, jst_nazwa = ?, gv = ?, gv_nip = ?, gv_nazwa = ?,
            zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        WHERE id = ?
        """,
        (*znaczniki, szablon_id),
    )


def szablony(
    conn: sqlite3.Connection, *, tylko_aktywne: bool = False
) -> tuple[SzablonCykliczny, ...]:
    """Szablony, od najnowszych — lista kartoteki cyklicznych."""
    conn.row_factory = sqlite3.Row
    zapytanie = "SELECT * FROM szablon_cykliczny"
    if tylko_aktywne:
        zapytanie += " WHERE aktywny = 1"
    wiersze = conn.execute(zapytanie + " ORDER BY id DESC").fetchall()
    return tuple(_szablon_z_wiersza(w) for w in wiersze)


def szablon_po_id(conn: sqlite3.Connection, szablon_id: int) -> SzablonCykliczny | None:
    """Szablon o podanym id, także zatrzymany — zatrzymanie zapisuje wiersz,
    nie kasuje go."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM szablon_cykliczny WHERE id = ?", (szablon_id,)
    ).fetchone()
    return _szablon_z_wiersza(wiersz) if wiersz is not None else None


def zatrzymaj_szablon(conn: sqlite3.Connection, szablon_id: int) -> None:
    """Zatrzymuje szablon: `uruchom` go pomija, wiersz zostaje z datą
    ostatniego przygotowania."""
    conn.execute(
        """
        UPDATE szablon_cykliczny
        SET aktywny = 0, zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        WHERE id = ?
        """,
        (szablon_id,),
    )


def wznow_szablon(conn: sqlite3.Connection, szablon_id: int) -> None:
    """Wraca zatrzymany szablon do użytku."""
    conn.execute(
        """
        UPDATE szablon_cykliczny
        SET aktywny = 1, zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        WHERE id = ?
        """,
        (szablon_id,),
    )


def terminy_szablonu(szablon: SzablonCykliczny, do_dnia: date) -> tuple[date, ...]:
    """WSZYSTKIE terminy wystawienia szablonu do `do_dnia` włącznie: daty
    `od`, `od + n * co_ile_miesiecy`, ten sam dzień miesiąca. Dzień 1-28
    istnieje w każdym miesiącu, więc kroku miesiącem niczego nie trzeba
    przesuwać. O terminach z planem już zapisanym rozstrzyga wołający
    (`UNIQUE (szablon_id, termin)` w `plan_faktury`), nie ta funkcja."""
    terminy: list[date] = []
    kroki = 0
    while True:
        razem = (szablon.od.month - 1) + kroki * szablon.co_ile_miesiecy
        termin = date(szablon.od.year + razem // 12, razem % 12 + 1, szablon.od.day)
        if termin > do_dnia:
            break
        terminy.append(termin)
        kroki += 1
    return tuple(terminy)


# ---------------------------------------------------------------------
# Plany faktur
# ---------------------------------------------------------------------


def _plan_z_wiersza(wiersz: sqlite3.Row) -> PlanFaktury:
    return PlanFaktury(
        id=int(wiersz["id"]),
        zrodlo=wiersz["zrodlo"],
        szablon_id=None if wiersz["szablon_id"] is None else int(wiersz["szablon_id"]),
        numer_zrodlowy=wiersz["numer_zrodlowy"],
        termin=None if wiersz["termin"] is None else date.fromisoformat(wiersz["termin"]),
        nabywca_nip=wiersz["nabywca_nip"],
        pola=json.loads(wiersz["pola"]),
        pozycje=tuple(json.loads(wiersz["pozycje"])),
        termin_platnosci_dni=(
            None if wiersz["termin_platnosci_dni"] is None else int(wiersz["termin_platnosci_dni"])
        ),
        gtu=wiersz["gtu"],
        tp=bool(wiersz["tp"]),
        usluga_budowlana=bool(wiersz["usluga_budowlana"]),
        status=wiersz["status"],
        faktura_id=None if wiersz["faktura_id"] is None else int(wiersz["faktura_id"]),
        numer=wiersz["numer"],
        utworzono_ts=wiersz["utworzono_ts"],
        zaktualizowano_ts=wiersz["zaktualizowano_ts"],
    )


def wstaw_plan(
    conn: sqlite3.Connection,
    *,
    zrodlo: str,
    szablon_id: int | None,
    numer_zrodlowy: str | None,
    termin: date | None,
    nabywca_nip: str,
    pola: dict[str, Any],
    pozycje: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    termin_platnosci_dni: int | None,
    gtu: str,
    tp: bool,
    usluga_budowlana: bool,
) -> int:
    """Wstawia plan w stanie `czeka`. Kolejność wierszy pozycji i treść
    `pola` przechodzą bez zmian; kolizja `UNIQUE (szablon_id, termin)`
    (drugi plan na ten sam termin cyklu) kończy się błędem bazy — wołający
    ma najpierw sprawdzić istniejące plany."""
    if zrodlo == "cykliczna":
        if szablon_id is None or termin is None:
            raise NieprawidloweDaneError(
                "Plan cykliczny ma mieć id szablonu i termin.",
                kod="kartoteka.zle_dane",
            )
    elif zrodlo == "podobna":
        if not numer_zrodlowy:
            raise NieprawidloweDaneError(
                "Plan „podobna” ma mieć numer faktury źródłowej.",
                kod="kartoteka.zle_dane",
            )
    else:
        raise NieprawidloweDaneError(
            f"Źródło planu „{zrodlo}” nie jest ani cykliczną, ani podobną.",
            kod="kartoteka.zle_dane",
        )
    if not pozycje:
        raise NieprawidloweDaneError(
            "Plan bez pozycji nie jest planem faktury.", kod="kartoteka.zle_dane"
        )
    cur = conn.execute(
        """
        INSERT INTO plan_faktury (
            zrodlo, szablon_id, numer_zrodlowy, termin, nabywca_nip,
            pola, pozycje, termin_platnosci_dni, gtu, tp, usluga_budowlana
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            zrodlo,
            szablon_id,
            numer_zrodlowy,
            None if termin is None else termin.isoformat(),
            nabywca_nip,
            json.dumps(pola, ensure_ascii=False),
            json.dumps(list(pozycje), ensure_ascii=False),
            termin_platnosci_dni,
            gtu,
            1 if tp else 0,
            1 if usluga_budowlana else 0,
        ),
    )
    return wymagany_lastrowid(cur)


def plan_po_id(conn: sqlite3.Connection, plan_id: int) -> PlanFaktury | None:
    """Plan o podanym id, w każdym stanie — o tym, co wolno z nim zrobić,
    rozstrzyga wołający (stany `STANY_PLANU`)."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM plan_faktury WHERE id = ?", (plan_id,)).fetchone()
    return _plan_z_wiersza(wiersz) if wiersz is not None else None


def plany(
    conn: sqlite3.Connection, *, tylko_czekajace: bool = True
) -> tuple[PlanFaktury, ...]:
    """Plany do listy, od najnowszych. Domyślnie `czeka` i `wystawiana`:
    plan `wystawiana` to wystawianie przerwane bez wyniku, które właściciel
    musi widzieć i wznowić. Wystawione i odrzucone nie wracają na listę,
    bo są już fakturami (albo odmowami KSeF) i mają własne ekrany."""
    conn.row_factory = sqlite3.Row
    zapytanie = "SELECT * FROM plan_faktury"
    if tylko_czekajace:
        zapytanie += " WHERE status IN ('czeka', 'wystawiana')"
    wiersze = conn.execute(zapytanie + " ORDER BY id DESC").fetchall()
    return tuple(_plan_z_wiersza(w) for w in wiersze)


def terminy_z_planami(conn: sqlite3.Connection, szablon_id: int) -> tuple[date, ...]:
    """Terminy szablonu, na które plan JUŻ istnieje — brzeg następnego
    `uruchom` (zamiast kolumny znacznika: plan i brzeg w jednej tabeli,
    więc przenoszą się razem zrzutem bazy)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT termin FROM plan_faktury WHERE szablon_id = ? AND termin IS NOT NULL",
        (szablon_id,),
    ).fetchall()
    return tuple(date.fromisoformat(w["termin"]) for w in wiersze)


def ustaw_status_planu(
    conn: sqlite3.Connection,
    plan_id: int,
    *,
    status: str,
    faktura_id: int | None = None,
    numer: str | None = None,
) -> None:
    """Zmiana stanu planu bez warunku na stan bieżący — warunki stoją
    w `uslugi.kartoteka` (każde przejście ma własne odmowy i wpis
    dziennika); ta funkcja to zapis i znacznik czasu."""
    if status not in STANY_PLANU:
        raise NieprawidloweDaneError(
            f"Stan planu „{status}” nie jest jednym z: {', '.join(STANY_PLANU)}.",
            kod="kartoteka.zle_dane",
        )
    conn.execute(
        """
        UPDATE plan_faktury
        SET status = ?, faktura_id = ?, numer = ?,
            zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        WHERE id = ?
        """,
        (status, faktura_id, numer, plan_id),
    )


def ustaw_znaczniki_planow_czekajacych(
    conn: sqlite3.Connection,
    szablon_id: int,
    *,
    jst: bool | None,
    jst_nip: str | None,
    jst_nazwa: str | None,
    gv: bool | None,
    gv_nip: str | None,
    gv_nazwa: str | None,
) -> tuple[int, ...]:
    """Wpisuje odpowiedzi JST i GV szablonu do nagłówka (`pola`) każdego planu tego szablonu w stanie `czeka`.
    Wystawienie bierze podmioty Podmiot3 właśnie z `pola`, więc bez tej zmiany stary NIP poszedłby do KSeF.
    Plany `wystawiana`, `wystawiona` i `odrzucona` nie są dotykane: pierwszy ma wynik w toku, reszta to już
    faktury albo odmowy KSeF. Zwraca id zmienionych planów, rosnąco."""
    wiersze = conn.execute(
        "SELECT id, pola FROM plan_faktury WHERE szablon_id = ? AND status = 'czeka' ORDER BY id",
        (szablon_id,),
    ).fetchall()
    for plan_id, pola_tekst in wiersze:
        pola = json.loads(pola_tekst)
        pola.update(
            jst=jst,
            jst_nip=jst_nip,
            jst_nazwa=jst_nazwa,
            gv=gv,
            gv_nip=gv_nip,
            gv_nazwa=gv_nazwa,
        )
        conn.execute(
            """
            UPDATE plan_faktury
            SET pola = ?, zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?
            """,
            (json.dumps(pola, ensure_ascii=False), plan_id),
        )
    return tuple(int(plan_id) for plan_id, _pola in wiersze)
