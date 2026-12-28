"""Reguły księgowania zakupu według NIP sprzedawcy (migracja 0061).

Jedna reguła na sprzedawcę: kolumna KPiR, prawo do odliczenia VAT
(pełne, częściowe z proporcją dla pojazdów mieszanych, brak) i flaga
środka trwałego. Program proponuje zapisanie reguły po N jednakowych
decyzjach księgowania dla tego samego NIP — N przychodzi z configu
(`[kpir] prog_reguly_zakupu`) i dopóki go nie ma, propozycji nie
powstaje nigdy, bo licznik bez progu zgadywałby, kiedy użytkownik
skończył decydować. Reguła tylko PODPOWIEDZA przy księgowaniu: wpis
powstaje wyłącznie z decyzji użytkownika w `kpir.model
.zaksieguj_fakture_zakupu` i `rejestr_vat.model.zasilanie_zakup`.

Podział pracy jest ten sam co w `bank.reguly`: ten moduł liczy na
czystych odczytach nad bazą, decyzje użytkownika (zapisanie reguły,
odrzucenie propozycji) okleja `uslugi.kpir` kopertą `operacja`/
`transakcja`/`dziennik`. Bez uczenia maszynowego: licznik identycznych
decyzji, jak u Fatture in Cloud i Pennylane.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from typing import cast, get_args

from eliczydlo.bledy import KpirError
from eliczydlo.core import db
from eliczydlo.core.kwoty import forma_liczebnika, formatuj_kwote, formatuj_procent
from eliczydlo.kpir.kolumny import KOLUMNY_KOSZTU
from eliczydlo.kpir.model import PROG_SRODKA_TRWALEGO, RODZAJE_KOREKTY_ZAKUPU
from eliczydlo.rejestr_vat.model import (
    OPISY_PODSTAW_CZESCIOWEGO,
    PODSTAWY_CZESCIOWEGO,
    PodstawaCzesciowego,
    PrawoDoOdliczenia,
)

#: Kolumny kosztu KPiR pochodzą z `kolumny.KOLUMNY_KOSZTU` — te same
#: cztery wartości, które przyjmuje `kolumna_kosztu` w `kpir.model
#: .zaksieguj_fakture_zakupu` i które trafiają do kolumny `regula_zakupu
#: .kolumna_kosztu`; importem zamiast osobnej listy jedno źródło prawdy.

#: Prawo do odliczenia VAT — to samo `Literal` z `rejestr_vat.model`,
#: które leci wprost do `zasilanie_zakup(prawo_do_odliczenia=...)`;
#: osobna lista w tym module utworzyłaby drugie źródło prawdy.
ODLICZENIA: tuple[PrawoDoOdliczenia, ...] = get_args(PrawoDoOdliczenia)

#: Etykiety prawa do odliczenia w opisie decyzji. Jedno miejsce dla okna,
#: strony i CLI, żeby nie rozjechały się w słowach.
ETYKIETY_ODLICZENIA: dict[PrawoDoOdliczenia, str] = {
    "pelne": "pełne",
    "czesciowe": "częściowe",
    "brak": "brak prawa do odliczenia",
}


def opis_decyzji(
    kolumna_kosztu: str,
    prawo_do_odliczenia: PrawoDoOdliczenia,
    proporcja: Decimal | None,
    srodek_trwaly: bool,
    podstawa_czesciowego: PodstawaCzesciowego | None,
) -> str:
    """Jedna decyzja księgowania zakupu jednym zdaniem. Ten sam tekst
    widzi reguła zapisana, podpowiedź przy księgowaniu i propozycja reguły,
    więc buduje go tu, a klienci tylko go pokazują. Przy częściowym odliczeniu bez
    źródła (reguła sprzed migracji 0413) tekst mówi, że źródła trzeba wybrać."""
    czesci = [
        f"kolumna {kolumna_kosztu}",
        f"odliczenie VAT: {ETYKIETY_ODLICZENIA[prawo_do_odliczenia]}",
    ]
    if proporcja is not None:
        czesci.append(f"proporcja {formatuj_procent(proporcja)}")
    if prawo_do_odliczenia == "czesciowe":
        czesci.append(
            f"źródło proporcji: {OPISY_PODSTAW_CZESCIOWEGO[podstawa_czesciowego]}"
            if podstawa_czesciowego is not None
            else "źródło proporcji: nie podano w regule, wybierz je przy księgowaniu"
        )
    if srodek_trwaly and prawo_do_odliczenia != "pelne":
        # Tekst nie zależy od kwoty, więc nie może obiecywać jednego miejsca dla VAT:
        # do progu idzie do kosztu, powyżej progu do wartości początkowej.
        czesci.append(
            "środek trwały: tak; VAT nieodliczony idzie do kosztu KPiR, a gdy wartość "
            f"początkowa przekracza {PROG_SRODKA_TRWALEGO:.0f} zł, do wartości "
            "początkowej środka (art. 22d ust. 1, art. 22g ust. 3 ustawy o PIT)"
        )
    else:
        czesci.append("środek trwały: tak" if srodek_trwaly else "środek trwały: nie")
    return ", ".join(czesci)


def informacja_vat_w_wartosci_poczatkowej(vat_nieodliczony: Decimal) -> str:
    """Zdanie po księgowaniu środka trwałego powyżej progu z VAT nieodliczonym:
    ten VAT nie idzie do kosztu KPiR, tylko do wartości początkowej (art. 22g ust. 3
    ustawy o PIT). Zdanie o kosztach środka jest w `opis_kosztu`, tu tylko VAT."""
    return (
        f"Nieodliczony VAT {formatuj_kwote(vat_nieodliczony)} zł nie wchodzi do kosztu "
        "KPiR, tylko do wartości początkowej środka trwałego (art. 22g ust. 3 ustawy o PIT)."
    )


#: Odmiana „jednakowych decyzji” dla liczby 1 / 2–4 / 5 i więcej. Okno, strona i CLI biorą ją stąd,
#: żeby nie było trzech kopii tej samej tabelki form.
_FORMY_JEDNAKOWEJ_DECYZJI = ("jednakowa decyzja", "jednakowe decyzje", "jednakowych decyzji")


#: Powód wyłączenia propozycji, gdy config nie ma `[kpir] prog_reguly_zakupu`.
POWOD_BRAK_PROGU = "config.toml nie ma klucza [kpir] prog_reguly_zakupu"


def zdanie_wylaczenia_propozycji(powod: str) -> str:
    """Jedno zdanie o wyłączonych propozycjach reguł: brak progu albo treść odmowy z configu.
    Nagłówek okna, strona, CLI i potwierdzenie księgowania biorą je stąd, więc mówią to samo."""
    return f"Propozycje reguł są wyłączone, bo {powod.rstrip('.')}."


def jednakowe_decyzje(n: int) -> str:
    """Liczba razem z rzeczownikiem: „1 jednakowa decyzja”, „3 jednakowe decyzje”, „5 jednakowych decyzji”."""
    return f"{n} {forma_liczebnika(n, _FORMY_JEDNAKOWEJ_DECYZJI)}"


def zdanie_propozycji(propozycja: PropozycjaReguly) -> str:
    """Propozycja reguły z gotowym poleceniem zapisu. Jeden tekst dla CLI,
    okna i strony. Decyzję podejmuje użytkownik; program niczego nie zapisuje sam."""
    polecenie = (
        f"kpir reguly-zakupu zapisz --nip {propozycja.sprzedawca_nip} "
        f"--kolumna {propozycja.kolumna_kosztu} "
        f"--odliczenie {propozycja.prawo_do_odliczenia}"
    )
    if propozycja.proporcja is not None:
        polecenie += f" --proporcja {propozycja.proporcja}"
    if propozycja.podstawa_czesciowego is not None:
        polecenie += f" --podstawa-czesciowego {propozycja.podstawa_czesciowego}"
    if propozycja.srodek_trwaly:
        polecenie += " --srodek-trwaly"
    opis = opis_decyzji(
        propozycja.kolumna_kosztu,
        propozycja.prawo_do_odliczenia,
        propozycja.proporcja,
        propozycja.srodek_trwaly,
        propozycja.podstawa_czesciowego,
    )
    return (
        f"PROPOZYCJA: {jednakowe_decyzje(propozycja.liczba_decyzji)} dla NIP "
        f"{propozycja.sprzedawca_nip} ({opis}). Zapisać regułę (podpowie przy "
        f"kolejnych fakturach tego sprzedawcy): {polecenie}"
    )


@dataclass(frozen=True)
class RegulaZakupu:
    """Jedna reguła księgowania (`regula_zakupu`): decyzja podpowiadana
    przy księgowaniu faktur tego sprzedawcy."""

    regula_id: int
    sprzedawca_nip: str
    kolumna_kosztu: str
    prawo_do_odliczenia: PrawoDoOdliczenia
    proporcja: Decimal | None
    podstawa_czesciowego: PodstawaCzesciowego | None
    srodek_trwaly: bool


@dataclass(frozen=True)
class PropozycjaReguly:
    """Propozycja zapisania reguły dla sprzedawcy, którego decyzje
    księgowania osiągnęły próg identycznych decyzji. Do zatwierdzenia
    przez właściciela — nic nie zapisuje się samo."""

    sprzedawca_nip: str
    sprzedawca_nazwa: str | None
    kolumna_kosztu: str
    prawo_do_odliczenia: PrawoDoOdliczenia
    proporcja: Decimal | None
    podstawa_czesciowego: PodstawaCzesciowego | None
    srodek_trwaly: bool
    liczba_decyzji: int


#: Jedna decyzja księgowania zakupu: kolumna KPiR odczytana z wiersza
#: księgi (kwota stoi w dokładnie jednej z kolumn 12-15) plus prawo do
#: odliczenia, proporcja, źródło proporcji i środek trwały z rejestru VAT zakupu.
#: Źródło jest częśćcią decyzji: ta sama proporcja z art. 90 i z pojazdu to dwie różne decyzje.
Decyzja = tuple[str, str, str | None, bool, PodstawaCzesciowego | None]


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


def _kanon_proporcji(wartosc: Decimal) -> str:
    """Postać napisowa proporcji porównywalna po `==`: `0.50` i `0.5`
    to ta sama proporcja, a `normalize()` potrafi dać postać z
    wykładnikiem (`1E+2`), więc format jest wymuszony na zwykły."""
    return format(wartosc.normalize(), "f")


def znormalizuj_nip(nip: str | None) -> str:
    """Cyfry NIP bez spacji i myślników. Odmowa, gdy nie ma dziesięciu
    cyfr: reguła kluczem jest NIP sprzedawcy z faktury, a klucz, którego
    nie da się odczytać jednoznacznie, zapisałby podpowiedzi dla
    niewiadomo kogo."""
    cyfry = "".join((nip or "").split()).replace("-", "")
    if len(cyfry) != 10 or not cyfry.isdigit():
        raise KpirError(
            f"NIP sprzedawcy ma być dziesięcioma cyframi, a jest: {nip!r}. "
            "Reguła księgowania kluczem jest NIP z faktury zakupu.",
            kod="kpir.regula_zly_nip",
        )
    return cyfry


def _wiersz_reguly(r: sqlite3.Row) -> RegulaZakupu:
    proporcja = r["proporcja_odliczenia"]
    return RegulaZakupu(
        regula_id=int(r["id"]),
        sprzedawca_nip=str(r["sprzedawca_nip"]),
        kolumna_kosztu=str(r["kolumna_kosztu"]),
        prawo_do_odliczenia=r["prawo_do_odliczenia"],
        proporcja=_dec(proporcja) if proporcja is not None else None,
        podstawa_czesciowego=cast(PodstawaCzesciowego | None, r["podstawa_czesciowego"]),
        srodek_trwaly=bool(r["srodek_trwaly"]),
    )


# --- reguły użytkownika ---------------------------------------------------


def reguly(conn: sqlite3.Connection) -> tuple[RegulaZakupu, ...]:
    """Wszystkie reguły księgowania zakupu, w kolejności zapisu. Czysty
    odczyt — źródło ekranu reguł i podpowiedzi przy księgowaniu."""
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT id, sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia,
               proporcja_odliczenia, srodek_trwaly, podstawa_czesciowego
        FROM regula_zakupu
        ORDER BY id
        """
    ).fetchall()
    return tuple(_wiersz_reguly(r) for r in rows)


def regula_dla(conn: sqlite3.Connection, sprzedawca_nip: str | None) -> RegulaZakupu | None:
    """Reguła zapisana dla tego NIP sprzedawcy albo `None`. Czysty odczyt
    — to jest CAŁA podpowiedź przy księgowaniu: reguła nigdy nie
    księguje sama, a nieznany NIP nie jest błędem, tylko brakiem
    podpowiedzi."""
    cyfry = znormalizuj_nip(sprzedawca_nip)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        """
        SELECT id, sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia,
               proporcja_odliczenia, srodek_trwaly, podstawa_czesciowego
        FROM regula_zakupu
        WHERE sprzedawca_nip = ?
        """,
        (cyfry,),
    ).fetchone()
    return _wiersz_reguly(row) if row is not None else None


def wstaw_regule(
    conn: sqlite3.Connection,
    *,
    sprzedawca_nip: str,
    kolumna_kosztu: str,
    prawo_do_odliczenia: str,
    proporcja: Decimal | None = None,
    podstawa_czesciowego: str | None = None,
    srodek_trwaly: bool = False,
) -> int:
    """Zapisuje regułę księgowania zakupu. Wszystkie odmowy padają PRZED
    zapisem: NIP dziesięcioma cyframi, kolumna z czterech wydatków KPiR,
    prawo do odliczenia z trzech znanych, proporcja TYLKO przy
    częściowym i tylko jako ułamek 0 < p < 1 (proporcja to współczynnik,
    nie procent — w oknie i na stronie zamienia go na ułamek wyłącznie
    `core.kwoty.parsuj_procent`). Źródło proporcji (`podstawa_czesciowego`) jest wymagane przy
    częściowym i zabronione przy innym prawie: bez źródła podpowiedź byłaby zgadywaniem.
    Druga reguła dla tego samego NIP jest
    odmawiana: zmiana decyzji to usunięcie starej reguły i zapis nowej,
    a nie cicha podmiana podpowiedzi."""
    cyfry = znormalizuj_nip(sprzedawca_nip)
    if kolumna_kosztu not in KOLUMNY_KOSZTU:
        raise KpirError(
            f"Kolumna kosztu ma być jedną z {', '.join(KOLUMNY_KOSZTU)}, "
            f"a jest: {kolumna_kosztu!r}.",
            kod="kpir.regula_kolumna",
        )
    if prawo_do_odliczenia not in ODLICZENIA:
        raise KpirError(
            f"Prawo do odliczenia ma być jednym z {', '.join(ODLICZENIA)}, "
            f"a jest: {prawo_do_odliczenia!r}.",
            kod="kpir.regula_odliczenie",
        )
    if prawo_do_odliczenia == "czesciowe":
        if proporcja is None:
            raise KpirError(
                "Odliczenie częściowe wymaga proporcji (ułamek 0-1, np. 0.5 "
                "dla pojazdu mieszanego wg art. 86a ustawy o VAT) — bez niej "
                "podpowiedź byłaby zgadywaniem.",
                kod="kpir.regula_brak_proporcji",
            )
        if not (Decimal("0") < proporcja < Decimal("1")):
            raise KpirError(
                f"Proporcja odliczenia ma być ułamkiem między 0 a 1, a jest: {proporcja}.",
                kod="kpir.regula_proporcja",
            )
    elif proporcja is not None:
        raise KpirError(
            "Proporcja odliczenia należy wyłącznie do odliczenia częściowego — "
            "przy pełnym albo braku prawa do odliczenia wskazywałaby kwotę, "
            "której nie ma.",
            kod="kpir.regula_proporcja_zbedna",
        )
    if prawo_do_odliczenia == "czesciowe":
        if podstawa_czesciowego is None:
            raise KpirError(
                "Odliczenie częściowe wymaga źródła proporcji: art90 (art. 90 ust. 4), szacunek_ust8 "
                "(art. 90 ust. 8), pojazd_86a (połowa VAT z pojazdu, art. 86a) albo prewspolczynnik_86_2a "
                "(art. 86 ust. 2a). Program nie zgaduje, skąd wzięła się proporcja.",
                kod="kpir.regula_brak_podstawy",
            )
        if podstawa_czesciowego not in PODSTAWY_CZESCIOWEGO:
            raise KpirError(
                f"Nieznane źródło proporcji {podstawa_czesciowego!r}. Dozwolone: "
                f"{', '.join(PODSTAWY_CZESCIOWEGO)}.",
                kod="kpir.regula_podstawa",
            )
    elif podstawa_czesciowego is not None:
        raise KpirError(
            "Źródło proporcji należy wyłącznie do odliczenia częściowego, a podano je przy "
            f"prawie {prawo_do_odliczenia!r}.",
            kod="kpir.regula_podstawa_zbedna",
        )

    try:
        cur = conn.execute(
            """
            INSERT INTO regula_zakupu (
                sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia,
                proporcja_odliczenia, podstawa_czesciowego, srodek_trwaly
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                cyfry,
                kolumna_kosztu,
                prawo_do_odliczenia,
                _kanon_proporcji(proporcja) if proporcja is not None else None,
                podstawa_czesciowego,
                1 if srodek_trwaly else 0,
            ),
        )
    except sqlite3.IntegrityError as blad:
        raise KpirError(
            f"Reguła księgowania dla NIP {cyfry} już istnieje — żeby zmienić "
            "decyzję, usuń starą regułę i zapisz nową.",
            kod="kpir.regula_istnieje",
        ) from blad
    # Zapisana reguła rozstrzyga propozycję TEJ decyzji: odrzucenia innych
    # decyzji (inna kolumna, inne odliczenie w przeszłości) zostają —
    # były świadomym "nie" właściciela i ich propozycje nie wracają.
    conn.execute(
        """
        DELETE FROM odrzucona_propozycja_reguly
        WHERE sprzedawca_nip = ?
          AND kolumna_kosztu = ?
          AND prawo_do_odliczenia = ?
          AND proporcja_odliczenia = ?
          AND podstawa_czesciowego = ?
          AND srodek_trwaly = ?
        """,
        (
            cyfry,
            kolumna_kosztu,
            prawo_do_odliczenia,
            _kanon_proporcji(proporcja) if proporcja is not None else "",
            podstawa_czesciowego or "",
            1 if srodek_trwaly else 0,
        ),
    )
    return db.wymagany_lastrowid(cur)


def usun_regule(conn: sqlite3.Connection, regula_id: int) -> None:
    """Usuwa regułę księgowania. Odmowa, gdy reguły o tym id nie ma —
    nieznane id to odmowa, nie ciche nicnierobienie (decyzja użytkownika
    musi mieć potwierdzenie skutku, nie milczenie)."""
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT id FROM regula_zakupu WHERE id = ?", (regula_id,)
    ).fetchone()
    if row is None:
        raise KpirError(
            f"Brak reguły księgowania zakupu id={regula_id}.",
            kod="kpir.regula_nieznana",
        )
    conn.execute("DELETE FROM regula_zakupu WHERE id = ?", (regula_id,))


# --- licznik jednakowych decyzji -------------------------------------------


def _wiersze_decyzji(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Księgowania zakupu razem z decyzją: NIP i nazwa sprzedawcy z
    faktury, kolumna KPiR z wiersza księgi (kwota stoi w dokładnie
    jednej z kolumn 12-15, reszta ma zero), prawo do odliczenia,
    proporcja i środek trwały z rejestru VAT zakupu. Czysty odczyt.
    Wiersze bez rejestru VAT (księgowanie, które nie zasilło rejestru)
    nie liczą się do żadnej decyzji: reguła składa się też z odliczenia,
    więc decyzja bez tego pola byłaby połową prawdy."""
    conn.row_factory = sqlite3.Row
    return list(
        conn.execute(
            """
            SELECT f.sprzedawca_nip AS nip,
                   f.sprzedawca_nazwa AS nazwa,
                   k.kol12_zakup_towarow AS kol12,
                   k.kol13_koszty_uboczne_zakupu AS kol13,
                   k.kol14_wynagrodzenia AS kol14,
                   k.kol15_pozostale_wydatki AS kol15,
                   rv.prawo_do_odliczenia AS odliczenie,
                   rv.proporcja_odliczenia AS proporcja,
                   rv.srodek_trwaly AS srodek,
                   rv.podstawa_czesciowego AS podstawa,
                   k.id AS wpis_id,
                   CASE WHEN f.waluta = 'PLN' THEN f.netto ELSE f.netto_pln END AS netto_zl,
                   f.id AS faktura_id,
                   f.rodzaj_faktury AS rodzaj
            FROM kpir_wpis k
            JOIN faktura_zakupu f ON f.id = k.zrodlo_id
            JOIN rejestr_vat_zakup rv ON rv.faktura_zakupu_id = k.zrodlo_id
            WHERE k.zrodlo_typ = 'faktura_zakupu'
              AND trim(f.sprzedawca_nip) <> ''
              AND rv.anulowany_powod IS NULL
              AND f.anulowany_powod IS NULL
            """
        )
    )


_KOLUMNY_W_WIERSZU: tuple[tuple[str, str], ...] = (
    ("kol12", "12"),
    ("kol13", "13"),
    ("kol14", "14"),
    ("kol15", "15"),
)


def _decyzja_z_wiersza(wiersz: sqlite3.Row) -> Decyzja | None:
    """Kolumna kosztu z kwot != 0 (dokładnie jedna, pilnuje tego
    `kpir.model.zaksieguj_fakture_zakupu`) plus reszta decyzji z
    rejestru VAT. Kwoty porównuje się jako `Decimal`, nigdy napisami —
    `0` i `0.00` to to samo zero."""
    kolumna: str | None = None
    for pole, numer in _KOLUMNY_W_WIERSZU:
        if _dec(wiersz[pole]) != Decimal("0"):
            kolumna = numer
    if kolumna is None:
        return None
    odliczenie = str(wiersz["odliczenie"])
    proporcja = wiersz["proporcja"]
    podstawa = wiersz["podstawa"]
    if odliczenie == "czesciowe" and podstawa is None:
        # Wiersz sprzed migracji 0407 nie zapisał źródła proporcji. Bez niego nie wiadomo, czym decyzja była,
        # więc nie liczy się do propozycji: propozycja, której nie da się zapisać, byłaby błędem.
        return None
    return (
        kolumna,
        odliczenie,
        _kanon_proporcji(_dec(proporcja)) if proporcja is not None else None,
        bool(wiersz["srodek"]),
        cast(PodstawaCzesciowego | None, podstawa) if odliczenie == "czesciowe" else None,
    )


@dataclass(frozen=True)
class HistoriaSprzedawcy:
    """Decyzje księgowania jednego sprzedawcy: które kombinacje wystąpiły, ostatnia i największa kwota netto w złotych."""

    decyzje: frozenset[Decyzja]
    #: Decyzja z najwyższym `wpis_id`, czyli ostatnia zaksięgowana.
    ostatnia: Decyzja
    #: Największe |netto w złotych| spośród wpisów, które kwotę mają; `None`, gdy żaden jej nie ma.
    najwyzsza_kwota: Decimal | None
    liczba: int


def historia_sprzedawcow(conn: sqlite3.Connection) -> dict[str, HistoriaSprzedawcy]:
    """Historia decyzji według NIP sprzedawcy (klucz po `znormalizuj_nip`). Czysty odczyt. Wiersze z NIP, którego
    nie da się znormalizować, i wiersze bez decyzji pomija; wiersz bez kwoty liczy się do decyzji, ale nie do kwoty.
    Korekty (`RODZAJE_KOREKTY_ZAKUPU`) pomija w całości, jak `ksiegi.reguly_konta`: korekta nie jest osobną decyzją.
    Faktura z kilkoma wierszami KPiR liczy się w `liczba` raz."""
    zebrane: dict[str, list[tuple[int, int, Decyzja, Decimal | None]]] = {}
    for wiersz in _wiersze_decyzji(conn):
        if wiersz["rodzaj"] in RODZAJE_KOREKTY_ZAKUPU:
            continue
        try:
            nip = znormalizuj_nip(str(wiersz["nip"]))
        except KpirError:
            continue
        decyzja = _decyzja_z_wiersza(wiersz)
        if decyzja is None:
            continue
        netto = wiersz["netto_zl"]
        kwota = None if netto is None else abs(Decimal(str(netto)))
        zebrane.setdefault(nip, []).append((int(wiersz["wpis_id"]), int(wiersz["faktura_id"]), decyzja, kwota))
    wynik: dict[str, HistoriaSprzedawcy] = {}
    for nip, wpisy in zebrane.items():
        wpisy.sort(key=lambda wpis: wpis[0])
        kwoty = [kwota for _, _, _, kwota in wpisy if kwota is not None]
        wynik[nip] = HistoriaSprzedawcy(
            decyzje=frozenset(decyzja for _, _, decyzja, _ in wpisy),
            ostatnia=wpisy[-1][2],
            najwyzsza_kwota=max(kwoty) if kwoty else None,
            liczba=len({faktura for _, faktura, _, _ in wpisy}),
        )
    return wynik


def _odrzucone(conn: sqlite3.Connection) -> set[tuple[str, Decyzja]]:
    """Odrzucone propozycje jako pary (NIP, decyzja). Czysty odczyt."""
    conn.row_factory = sqlite3.Row
    wynik: set[tuple[str, Decyzja]] = set()
    for r in conn.execute(
        """
        SELECT sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia,
               proporcja_odliczenia, srodek_trwaly, podstawa_czesciowego
        FROM odrzucona_propozycja_reguly
        """
    ):
        proporcja = r["proporcja_odliczenia"]
        wynik.add(
            (
                str(r["sprzedawca_nip"]),
                (
                    str(r["kolumna_kosztu"]),
                    str(r["prawo_do_odliczenia"]),
                    _kanon_proporcji(_dec(proporcja)) if proporcja else None,
                    bool(r["srodek_trwaly"]),
                    cast(PodstawaCzesciowego | None, r["podstawa_czesciowego"] or None),
                ),
            )
        )
    return wynik


def propozycje(conn: sqlite3.Connection, prog: int | None) -> tuple[PropozycjaReguly, ...]:
    """Sprzedawcy, których decyzje księgowania osiągnęły `prog`
    identycznych decyzji bez zapisanej reguły, posortowani malejąco po
    liczbie decyzji, najwyżej jeden na NIP (patrz komentarz przy wyniku). `prog is None` (config bez `[kpir] prog_reguly_
    zakupu`) daje BRAK propozycji — licznik bez progu nigdy niczego nie
    proponuje. Odrzucona propozycja nie wraca, dopóki decyzje wyglądają
    tak samo; zmiana układu decyzji (inna kolumna, inne odliczenie) jest
    nową sytuacją i może propozycję przywrócić."""
    if prog is None:
        return ()
    if prog < 1:
        raise KpirError(
            f"Próg propozycji reguły ma być liczbą dodatnią, a jest: {prog}.",
            kod="kpir.regula_prog",
        )
    licznik: dict[tuple[str, Decyzja], int] = {}
    nazwy: dict[str, str | None] = {}
    for wiersz in _wiersze_decyzji(conn):
        decyzja = _decyzja_z_wiersza(wiersz)
        if decyzja is None:
            continue
        nip = str(wiersz["nip"])
        klucz = (nip, decyzja)
        licznik[klucz] = licznik.get(klucz, 0) + 1
        nazwy.setdefault(nip, wiersz["nazwa"])
    z_regula = {r.sprzedawca_nip for r in reguly(conn)}
    odrzucone = _odrzucone(conn)
    wynik: list[PropozycjaReguly] = []
    for (nip, decyzja), ile in licznik.items():
        if ile < prog or nip in z_regula or (nip, decyzja) in odrzucone:
            continue
        wynik.append(
            PropozycjaReguly(
                sprzedawca_nip=nip,
                sprzedawca_nazwa=nazwy.get(nip),
                kolumna_kosztu=decyzja[0],
                prawo_do_odliczenia=decyzja[1],  # type: ignore[arg-type]
                proporcja=_dec(decyzja[2]) if decyzja[2] is not None else None,
                podstawa_czesciowego=decyzja[4],
                srodek_trwaly=decyzja[3],
                liczba_decyzji=ile,
            )
        )
    # Jedna propozycja na NIP. Odrzucenie (CLI, okno, strona) wskazuje tylko NIP, więc dwie propozycje
    # dla jednego sprzedawcy odrzuciłyby zawsze tę pierwszą, a nie tę, którą właściciel widział.
    # Wygrywa najczęstsza decyzja; remis program zostawia bez propozycji, bo wybór byłby zgadywaniem.
    # Po odrzuceniu zwycięzcy druga decyzja staje się propozycją (odrzucone pary są już wykluczone).
    kandydaci: dict[str, list[PropozycjaReguly]] = {}
    for p in wynik:
        kandydaci.setdefault(p.sprzedawca_nip, []).append(p)
    wynik = []
    for grupa in kandydaci.values():
        najwiecej = max(p.liczba_decyzji for p in grupa)
        zwyciezcy = [p for p in grupa if p.liczba_decyzji == najwiecej]
        if len(zwyciezcy) == 1:
            wynik.append(zwyciezcy[0])
    wynik.sort(key=lambda p: (-p.liczba_decyzji, p.sprzedawca_nip))
    return tuple(wynik)


def propozycja_dla(
    conn: sqlite3.Connection, sprzedawca_nip: str, prog: int | None
) -> PropozycjaReguly | None:
    """Propozycja dla JEDNEGO sprzedawcy albo `None` — po księgowaniu
    wynik polecenia pokazuje propozycję dokładnie wtedy, gdy lista
    propozycji by ją pokazała, bo obie drogi czytają tę samą funkcję
    `propozycje` (jeden licznik, jedna prawda)."""
    nip = znormalizuj_nip(sprzedawca_nip)
    for p in propozycje(conn, prog):
        if p.sprzedawca_nip == nip:
            return p
    return None


def odrzuc(
    conn: sqlite3.Connection, sprzedawca_nip: str, *, prog: int | None
) -> PropozycjaReguly:
    """Zapisuje odrzucenie propozycji (`odrzucona_propozycja_reguly`) z
    treścią BIEŻĄCEJ propozycji i zwraca ją — wołający (`uslugi.kpir`)
    wpisuje decyzję do dziennika. Odmowa, gdy propozycji dla tego NIP
    nie ma: odrzucenie, którego nie ma o czym, zmyślałoby decyzję."""
    nip = znormalizuj_nip(sprzedawca_nip)
    propozycja = propozycja_dla(conn, nip, prog)
    if propozycja is None:
        raise KpirError(
            f"Brak propozycji reguły dla NIP {nip} — próg identycznych "
            "decyzji nie jest osiągnięty, reguła już istnieje albo propozycję "
            "odrzucono wcześniej.",
            kod="kpir.propozycja_brak",
        )
    conn.execute(
        """
        INSERT INTO odrzucona_propozycja_reguly (
            sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia,
            proporcja_odliczenia, podstawa_czesciowego, srodek_trwaly
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia,
                    proporcja_odliczenia, podstawa_czesciowego, srodek_trwaly) DO UPDATE SET
            odrzucono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        """,
        (
            nip,
            propozycja.kolumna_kosztu,
            propozycja.prawo_do_odliczenia,
            _kanon_proporcji(propozycja.proporcja)
            if propozycja.proporcja is not None
            else "",
            propozycja.podstawa_czesciowego or "",
            1 if propozycja.srodek_trwaly else 0,
        ),
    )
    return propozycja
