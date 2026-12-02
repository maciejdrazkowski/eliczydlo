"""Kartoteka osób ubezpieczonych i ich okresów podlegania (ekran 22,
migracja `0026_kartoteki_i_historie.sql`, tabele `ubezpieczony`,
`okres_ubezpieczenia`, `zakres_skladek_okresu`, `ulga_skladkowa`).

## Czym to jest, a czym nie jest

To jest zapis STANU podatnika wobec ZUS — kto jest ubezpieczony, pod
jakim kodem tytułu i od kiedy. Ten moduł nie liczy żadnej składki
(`podatki/obliczenia.py`), nie wysyła niczego do ZUS i nie tworzy plików
KEDU — plik KEDU z DRA tworzy `zus/kedu.py` przez `uslugi/zus.py`
(`zus dra-kedu`), który czyta stąd PESEL płatnika i kod tytułu przez
`obowiazujacy_okres`; import do ePłatnika robi właściciel. `uslugi/podatki.py` ma dziś jeden zaszyty napis
`KOD_TYTULU_UBEZPIECZENIA_DRA`, bez daty i bez historii —
`obowiazujacy_okres` jest funkcją, którą TA warstwa mogłaby zacząć
wołać zamiast tej stałej; to podłączenie nie jest częścią tego zadania.

## Effective dating i blokady — jak w `podatki.profil`

`obowiazuje_do IS NULL` znaczy „podlega nadal", więc NALEŻY do każdego
późniejszego dnia. Nakładanie się okresów tej samej osoby
(`trg_okres_ubezpieczenia_nakladanie_*`) i najwyżej jeden PESEL
(`uq_ubezpieczony_pesel`) pilnuje baza; ten moduł tłumaczy kolizję na
czytelny wyjątek, nie powiela sprawdzenia w Pythonie.

## PESEL

`ubezpieczony.pesel` w tym module jest ZAWSZE pełny — to jest warstwa
domenowa, tak samo jak `podatki.wplaty.Wplata.kwota` niesie pełną kwotę,
a nie napis do wyświetlenia. Maskowanie do `'870101•••••'` robi warstwa
usług (`uslugi/podatki.py`), która jako jedyna rozmawia z GUI —
`maskuj_pesel` niżej jest narzędziem dla NIEJ, nie dla tego modułu.

## Sześć miesięcy „ulgi na start" — przepis, nie stała

Art. 18 ust. 1 ustawy z 6.03.2018 r. — Prawo przedsiębiorców: zwolnienie
z obowiązkowych ubezpieczeń społecznych trwa 6 miesięcy od dnia
podjęcia działalności. Do zadania ta liczba mieszkała tu jako
zaszyta stała `ULGA_NA_START_MIESIECY_LIMIT`, jawnie oznaczona jako złe
miejsce. Od mieszka tam, gdzie mieszka każdy inny przepis w tym
programie — w `podatki.rejestr_regul` pod kluczem
`ULGA_NA_START_LIMIT_MIESIECY` — i `zapisz_ulge` czyta ją stamtąd na
dzień rozpoczęcia ulgi. Brak reguły na ten dzień (np. ulga zgłoszona
przed 30.04.2018) kończy się `BrakRegulyError` z rejestru, nie cichym
podstawieniem szóstki."""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.kody_tytulu import znormalizuj

ROLE: tuple[str, ...] = ("wlasciciel", "osoba_wspolpracujaca", "pracownik")
PODSTAWY_ZDROWOTNEJ: tuple[str, ...] = ("dochod", "przychod", "ryczalt")
SKLADKI: tuple[str, ...] = ("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne")
RODZAJE_ULG: tuple[str, ...] = ("ulga_na_start", "preferencyjne_skladki", "maly_zus_plus")

_PODPIS_NAKLADANIE_OKRES = "nachodzi na istniejący okres tej osoby"
_PODPIS_PESEL = "UNIQUE constraint failed: ubezpieczony.pesel"


class NieprawidlowyUbezpieczonyError(ValueError):
    """Dane osoby ubezpieczonej się nie zgadzają — komunikat pod
    odbiorcę w oknie."""


class ZdublowanyPeselError(RuntimeError):
    """Osoba o tym PESEL-u jest już w kartotece — tłumaczenie
    `uq_ubezpieczony_pesel` z `sqlite3.IntegrityError`."""


class NieprawidlowyOkresUbezpieczeniaError(ValueError):
    """Dane okresu ubezpieczenia się nie zgadzają."""


class NakladanieOkresowUbezpieczeniaError(RuntimeError):
    """Nowy okres nachodzi na istniejący okres tej samej osoby —
    tłumaczenie `trg_okres_ubezpieczenia_nakladanie_*`."""


class BrakOkresuUbezpieczeniaError(RuntimeError):
    """Żaden okres ubezpieczenia tej osoby nie obejmuje żądanego dnia —
    program nie zna kodu tytułu ani podstawy zdrowotnej na ten dzień i
    odmawia zamiast zgadywać (ta sama zasada co `podatki.profil
    .BrakProfiluError` / `podatki.rejestr_regul.BrakRegulyError`)."""


class NieprawidlowaUlgaError(ValueError):
    """Dane ulgi się nie zgadzają."""


class UlgaPrzekraczaLimitError(ValueError):
    """„Ulga na start" zgłoszona na dłużej niż 6 miesięcy (art. 18 ust. 1
    ustawy — Prawo przedsiębiorców) — to nie jest błąd zapisu, to
    przepis, którego program pilnuje zamiast przyjąć twierdzenie bez
    pokrycia."""


@dataclass(frozen=True)
class Ubezpieczony:
    id: int
    imie: str
    nazwisko: str
    #: Zawsze PEŁNY — patrz „PESEL" w docstringu modułu.
    pesel: str
    rola: str
    aktywny: bool


@dataclass(frozen=True)
class OkresUbezpieczenia:
    id: int
    ubezpieczony_id: int
    #: Postać KANONICZNA (sześć cyfr, bez spacji) — `podatki.kody_tytulu
    #: .sformatuj_do_czytania` robi rozbicie na grupy dla czytelnika.
    kod_tytulu: str
    obowiazuje_od: date
    obowiazuje_do: date | None
    podstawa_zdrowotnej: str
    zakres_skladek: tuple[str, ...]

    def obowiazuje(self, dzien: date) -> bool:
        if dzien < self.obowiazuje_od:
            return False
        return self.obowiazuje_do is None or dzien <= self.obowiazuje_do

    @property
    def biezacy(self) -> bool:
        return self.obowiazuje_do is None


@dataclass(frozen=True)
class UlgaSkladkowa:
    id: int
    okres_ubezpieczenia_id: int
    rodzaj: str
    obowiazuje_od: date
    obowiazuje_do: date | None
    podstawa_prawna: str


def maskuj_pesel(pesel: str) -> str:
    """`'87010112345'` -> `'870101•••••'` — sześć pierwszych cyfr
    (data urodzenia zakodowana w PESEL-u) zostaje jawna, reszta jest
    zamaskowana PO JEDNYM znaku na cyfrę, żeby liczba kropek mówiła
    prawdę o liczbie ukrytych cyfr, a nie tylko naśladowała wygląd
    makiety."""
    return pesel[:6] + "•" * max(len(pesel) - 6, 0)


def _dodaj_miesiace(d: date, n: int) -> date:
    """`d` przesunięty o `n` miesięcy, z przycięciem dnia do ostatniego
    dnia miesiąca docelowego, gdy `d.day` w nim nie istnieje (31 stycznia
    + 1 miesiąc -> 28/29 lutego, nie błąd)."""
    total = d.month - 1 + n
    rok = d.year + total // 12
    miesiac = total % 12 + 1
    ostatni_dzien = calendar.monthrange(rok, miesiac)[1]
    return date(rok, miesiac, min(d.day, ostatni_dzien))


def _z_wiersza_ubezpieczonego(r: sqlite3.Row) -> Ubezpieczony:
    return Ubezpieczony(
        id=int(r["id"]),
        imie=r["imie"],
        nazwisko=r["nazwisko"],
        pesel=r["pesel"],
        rola=r["rola"],
        aktywny=bool(r["aktywny"]),
    )


def zapisz_ubezpieczonego(
    conn: sqlite3.Connection, *, imie: str, nazwisko: str, pesel: str, rola: str
) -> int:
    """Zapisuje osobę ubezpieczoną i zwraca jej `id`.

    Kształt PESEL-u (jedenaście cyfr) pilnuje CHECK w schemacie; tu
    sprawdzane jest tylko to, czego CHECK sprawdzić nie umie (czytelny
    komunikat zamiast surowego `CHECK constraint failed`) i to, co
    naprawdę bywa pomyłką wpisania — spacje albo myślniki w numerze."""
    if not imie.strip():
        raise NieprawidlowyUbezpieczonyError("Imię nie może być puste.")
    if not nazwisko.strip():
        raise NieprawidlowyUbezpieczonyError("Nazwisko nie może być puste.")
    if rola not in ROLE:
        raise NieprawidlowyUbezpieczonyError(
            f"Rola „{rola}” jest nieznana. Dopuszczalne: " + ", ".join(ROLE) + "."
        )
    pesel_oczyszczony = pesel.replace(" ", "").replace("-", "")
    if len(pesel_oczyszczony) != 11 or not pesel_oczyszczony.isdigit():
        raise NieprawidlowyUbezpieczonyError(
            f"PESEL „{pesel}” nie ma kształtu jedenastu cyfr."
        )
    with transakcja(conn):
        try:
            kursor = conn.execute(
                "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) "
                "VALUES (?, ?, ?, ?)",
                (imie.strip(), nazwisko.strip(), pesel_oczyszczony, rola),
            )
        except sqlite3.IntegrityError as kolizja:
            if _PODPIS_PESEL not in str(kolizja):
                raise
            raise ZdublowanyPeselError(
                f"Osoba o numerze PESEL {maskuj_pesel(pesel_oczyszczony)} jest już "
                "w kartotece — sprawdź, czy to nie duplikat."
            ) from kolizja
        return wymagany_lastrowid(kursor)


def lista_ubezpieczonych(
    conn: sqlite3.Connection, *, tylko_aktywni: bool = False
) -> tuple[Ubezpieczony, ...]:
    conn.row_factory = sqlite3.Row
    sql = "SELECT * FROM ubezpieczony"
    if tylko_aktywni:
        sql += " WHERE aktywny = 1"
    sql += " ORDER BY nazwisko, imie"
    return tuple(_z_wiersza_ubezpieczonego(w) for w in conn.execute(sql).fetchall())


def _zakres_skladek_okresu(conn: sqlite3.Connection, okres_id: int) -> tuple[str, ...]:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT skladka FROM zakres_skladek_okresu "
        "WHERE okres_ubezpieczenia_id = ? ORDER BY skladka",
        (okres_id,),
    ).fetchall()
    return tuple(w["skladka"] for w in wiersze)


def _z_wiersza_okresu(conn: sqlite3.Connection, r: sqlite3.Row) -> OkresUbezpieczenia:
    return OkresUbezpieczenia(
        id=int(r["id"]),
        ubezpieczony_id=int(r["ubezpieczony_id"]),
        kod_tytulu=r["kod_tytulu"],
        obowiazuje_od=date.fromisoformat(r["obowiazuje_od"]),
        obowiazuje_do=date.fromisoformat(r["obowiazuje_do"]) if r["obowiazuje_do"] else None,
        podstawa_zdrowotnej=r["podstawa_zdrowotnej"],
        zakres_skladek=_zakres_skladek_okresu(conn, int(r["id"])),
    )


def zapisz_okres(
    conn: sqlite3.Connection,
    *,
    ubezpieczony_id: int,
    kod_tytulu: str,
    obowiazuje_od: date,
    obowiazuje_do: date | None,
    podstawa_zdrowotnej: str,
    zakres_skladek: tuple[str, ...],
) -> int:
    """Zapisuje okres podlegania ubezpieczeniu wraz z zakresem składek i
    zwraca `id` okresu. `kod_tytulu` przyjmuje dowolny zapis (ze spacjami
    albo bez) i normalizuje go do postaci kanonicznej PRZED wysłaniem do
    bazy — baza spacji nie przepuści (CHECK GLOB sześciu cyfr)."""
    kod_kanoniczny = znormalizuj(kod_tytulu)
    if podstawa_zdrowotnej not in PODSTAWY_ZDROWOTNEJ:
        raise NieprawidlowyOkresUbezpieczeniaError(
            f"Podstawa składki zdrowotnej „{podstawa_zdrowotnej}” jest nieznana. "
            "Dopuszczalne: " + ", ".join(PODSTAWY_ZDROWOTNEJ) + "."
        )
    if obowiazuje_do is not None and obowiazuje_do < obowiazuje_od:
        raise NieprawidlowyOkresUbezpieczeniaError(
            f"Data końca {obowiazuje_do.isoformat()} jest wcześniejsza niż data "
            f"początku {obowiazuje_od.isoformat()}."
        )
    zakres_bez_duplikatow = tuple(dict.fromkeys(zakres_skladek))
    if not zakres_bez_duplikatow:
        raise NieprawidlowyOkresUbezpieczeniaError(
            "Okres ubezpieczenia musi wskazywać przynajmniej jeden rodzaj składki."
        )
    nieznane = [s for s in zakres_bez_duplikatow if s not in SKLADKI]
    if nieznane:
        raise NieprawidlowyOkresUbezpieczeniaError(
            f"Nieznane rodzaje składek: {', '.join(nieznane)}. Dopuszczalne: "
            + ", ".join(SKLADKI) + "."
        )

    with transakcja(conn):
        try:
            kursor = conn.execute(
                "INSERT INTO okres_ubezpieczenia "
                "(ubezpieczony_id, kod_tytulu, obowiazuje_od, obowiazuje_do, "
                "podstawa_zdrowotnej) VALUES (?, ?, ?, ?, ?)",
                (
                    ubezpieczony_id,
                    kod_kanoniczny,
                    obowiazuje_od.isoformat(),
                    obowiazuje_do.isoformat() if obowiazuje_do else None,
                    podstawa_zdrowotnej,
                ),
            )
        except sqlite3.IntegrityError as kolizja:
            if _PODPIS_NAKLADANIE_OKRES not in str(kolizja):
                raise
            raise NakladanieOkresowUbezpieczeniaError(str(kolizja)) from kolizja
        okres_id = wymagany_lastrowid(kursor)
        for skladka in zakres_bez_duplikatow:
            conn.execute(
                "INSERT INTO zakres_skladek_okresu (okres_ubezpieczenia_id, skladka) "
                "VALUES (?, ?)",
                (okres_id, skladka),
            )
        return okres_id


def okresy_osoby(
    conn: sqlite3.Connection, ubezpieczony_id: int
) -> tuple[OkresUbezpieczenia, ...]:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM okres_ubezpieczenia WHERE ubezpieczony_id = ? "
        "ORDER BY obowiazuje_od DESC",
        (ubezpieczony_id,),
    ).fetchall()
    return tuple(_z_wiersza_okresu(conn, w) for w in wiersze)


def obowiazujacy_okres(
    conn: sqlite3.Connection, *, ubezpieczony_id: int, na_dzien: date
) -> OkresUbezpieczenia:
    """Okres ubezpieczenia tej osoby obowiązujący `na_dzien` —
    odpowiednik `podatki.profil.obowiazujacy`, dla podlegania ubezpieczeniu
    zamiast formy opodatkowania. Podnosi `BrakOkresuUbezpieczeniaError`
    zamiast zwrócić `None` albo podstawić stałą `KOD_TYTULU_UBEZPIECZENIA
    _DRA` — warunku niepotwierdzonego nie wolno policzyć jako
    spełniony."""
    conn.row_factory = sqlite3.Row
    dzien = na_dzien.isoformat()
    wiersz = conn.execute(
        "SELECT * FROM okres_ubezpieczenia "
        "WHERE ubezpieczony_id = ? AND obowiazuje_od <= ? "
        "AND COALESCE(obowiazuje_do, '9999-12-31') >= ? "
        "ORDER BY obowiazuje_od DESC LIMIT 1",
        (ubezpieczony_id, dzien, dzien),
    ).fetchone()
    if wiersz is None:
        raise BrakOkresuUbezpieczeniaError(
            f"Osoba #{ubezpieczony_id} nie ma okresu ubezpieczenia obejmującego "
            f"dzień {na_dzien.isoformat()} — program nie zna kodu tytułu ani "
            "podstawy zdrowotnej na ten dzień."
        )
    return _z_wiersza_okresu(conn, wiersz)


def _z_wiersza_ulgi(r: sqlite3.Row) -> UlgaSkladkowa:
    return UlgaSkladkowa(
        id=int(r["id"]),
        okres_ubezpieczenia_id=int(r["okres_ubezpieczenia_id"]),
        rodzaj=r["rodzaj"],
        obowiazuje_od=date.fromisoformat(r["obowiazuje_od"]),
        obowiazuje_do=date.fromisoformat(r["obowiazuje_do"]) if r["obowiazuje_do"] else None,
        podstawa_prawna=r["podstawa_prawna"],
    )


def zapisz_ulge(
    conn: sqlite3.Connection,
    *,
    okres_ubezpieczenia_id: int,
    rodzaj: str,
    obowiazuje_od: date,
    obowiazuje_do: date | None,
    podstawa_prawna: str,
) -> int:
    """Zapisuje ulgę składkową i zwraca jej `id`.

    Dla `rodzaj='ulga_na_start'` wymaga podanej daty końca i odmawia,
    gdy okres przekracza limit z `rejestr_regul.ULGA_NA_START_LIMIT
    _MIESIECY` (art. 18 ust. 1 ustawy — Prawo przedsiębiorców) — stan
    7(b) kontraktu ekranu 22. Limit jest odczytywany na dzień
    `obowiazuje_od` ulgi; brak reguły na ten dzień (ulga sprzed
    30.04.2018) kończy się `BrakRegulyError`, nie cichym domyślnym
    „6". Schemat tego CELOWO nie sprawdza (migracja 0026: „to jest
    przepis, a przepisy mieszkają w rejestrze reguł, nie w CHECK-u")."""
    if rodzaj not in RODZAJE_ULG:
        raise NieprawidlowaUlgaError(
            f"Rodzaj ulgi „{rodzaj}” jest nieznany. Dopuszczalne: "
            + ", ".join(RODZAJE_ULG) + "."
        )
    if not podstawa_prawna.strip():
        raise NieprawidlowaUlgaError("Podstawa prawna nie może być pusta.")
    if obowiazuje_do is not None and obowiazuje_do < obowiazuje_od:
        raise NieprawidlowaUlgaError(
            f"Data końca {obowiazuje_do.isoformat()} jest wcześniejsza niż data "
            f"początku {obowiazuje_od.isoformat()}."
        )

    if rodzaj == "ulga_na_start":
        # Brak reguły na `obowiazuje_od` (np. ulga zgłoszona przed
        # 30.04.2018, kiedy przepis jeszcze nie obowiązywał) podnosi
        # `rejestr_regul.BrakRegulyError` i to jest zamierzone — program
        # odmawia zamiast policzyć limitem, który wtedy nie istniał.
        limit_miesiecy = int(
            rejestr_regul.wartosc(
                rejestr_regul.ULGA_NA_START_LIMIT_MIESIECY, obowiazuje_od
            )
        )
        if obowiazuje_do is None:
            raise UlgaPrzekraczaLimitError(
                "„Ulga na start” nie może być otwarta bezterminowo — trwa "
                f"najwyżej {limit_miesiecy} miesięcy od dnia podjęcia "
                "działalności (art. 18 ust. 1 ustawy — Prawo przedsiębiorców); "
                "podaj datę końca."
            )
        granica = _dodaj_miesiace(obowiazuje_od, limit_miesiecy) - timedelta(days=1)
        if obowiazuje_do > granica:
            raise UlgaPrzekraczaLimitError(
                f"„Ulga na start” od {obowiazuje_od.isoformat()} do "
                f"{obowiazuje_do.isoformat()} trwa dłużej niż "
                f"{limit_miesiecy} miesięcy (art. 18 ust. 1 ustawy — "
                f"Prawo przedsiębiorców) — najpóźniejsza dopuszczalna data końca to "
                f"{granica.isoformat()}."
            )

    with transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO ulga_skladkowa "
            "(okres_ubezpieczenia_id, rodzaj, obowiazuje_od, obowiazuje_do, "
            "podstawa_prawna) VALUES (?, ?, ?, ?, ?)",
            (
                okres_ubezpieczenia_id,
                rodzaj,
                obowiazuje_od.isoformat(),
                obowiazuje_do.isoformat() if obowiazuje_do else None,
                podstawa_prawna.strip(),
            ),
        )
        return wymagany_lastrowid(kursor)


def ulgi_okresu(
    conn: sqlite3.Connection, okres_ubezpieczenia_id: int
) -> tuple[UlgaSkladkowa, ...]:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM ulga_skladkowa WHERE okres_ubezpieczenia_id = ? "
        "ORDER BY obowiazuje_od DESC",
        (okres_ubezpieczenia_id,),
    ).fetchall()
    return tuple(_z_wiersza_ulgi(w) for w in wiersze)
