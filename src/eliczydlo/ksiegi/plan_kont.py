"""Plan kont: konta syntetyczne i analityczne, seed startowy, walidacja.

## Dlaczego plan jest własny i minimalny

Nie kopiujemy komercyjnego wzorca. Takie plany liczą setki kont
zaprojektowanych pod jednostkę produkcyjną z magazynem i działami, a
mała spółka usługowa bez zapasów potrzebuje z tego może jednej piątej —
reszta jest pustymi kontami, które wyglądają jak kompletność, a w
praktyce zaśmiecają wybór przy dekretacji i podnoszą koszt każdego
późniejszego mapowania na pozycje sprawozdania i na znaczniki JPK_KR.

Zespół 5 (koszty według typów działalności) jest pominięty ŚWIADOMIE:
jego jedyną funkcją jest rozdzielenie kosztów na obiekty kalkulacyjne, a
spółka, która nie kalkuluje kosztu wytworzenia, prowadziłaby go jako
drugą ewidencję tych samych kwot bez odbiorcy. Schemat go NIE zabrania —
kto go potrzebuje, dopisuje konta zespołu 5 tak samo jak każde inne.

## Dlaczego seed jest plikiem, a nie stałą w kodzie

`plan_kont_wzorcowy.csv` leży obok tego modułu i jest zwykłym plikiem
CSV: właściciel (albo jego księgowa) ma go poprawić przed zasianiem, a
nie prosić o nową wersję programu. Ten sam wzorzec, co
`core/schematy_xsd/` — plik wchodzi do koła przez
`[tool.setuptools.package-data]`, więc jest tam, gdzie zainstalowany
program go szuka. `zasiej_plan_kont(sciezka_seed=...)` przyjmuje też
własny plik, jeżeli ktoś woli trzymać swój wzorzec poza pakietem.

## Analityka

Konto analityczne to numer syntetyczny, kropka i klucz analityki
(`200.1122003017`). Klucz rozrachunków to NIP — ten sam, którym
kluczowany jest `kontrahenci_cache` — więc osobna tabela poziomów
byłaby drugą ewidencją tego samego klucza.
"""

from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from eliczydlo.core import db, dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi.model import RodzajKonta, TypSalda

#: Wzorcowy plan kont dostarczany z programem. Ścieżka liczona tak samo
#: jak `core.config.SCHEMATY_XSD_DOMYSLNE` — od katalogu pakietu, więc
#: wskazuje na katalog ZAINSTALOWANY, nie na drzewo źródeł.
SEED_DOMYSLNY = Path(__file__).parent / "plan_kont_wzorcowy.csv"

_RODZAJE: frozenset[str] = frozenset({"bilansowe", "wynikowe", "pozabilansowe"})
_TYPY_SALDA: frozenset[str] = frozenset({"Wn", "Ma", "dwustronne"})


class NiepoprawnyNumerKontaError(ValueError):
    """Numer konta nie jest numerem konta — pusty, z niecyfrowym
    początkiem albo z analityką bez konta syntetycznego przed kropką."""


class KontoNieznaneError(RuntimeError):
    """W planie kont nie ma konta o tym numerze."""


class KontoZamknieteError(RuntimeError):
    """Konto ma datę zamknięcia wcześniejszą niż data księgowania.

    Konto z zapisami nigdy nie znika (broni tego wyzwalacz
    `trg_konto_z_zapisami_nie_znika`, migracja 0033) — wychodzi z użycia
    przez `obowiazuje_do`. Ten wyjątek jest odmową DALSZEGO księgowania
    na nim, nie stwierdzeniem, że konta nie ma."""


class PlanKontJuzZasianyError(RuntimeError):
    """W bazie są już konta — seed nie dosiewa.

    Dosiewanie brzmi niewinnie, ale odpowiedź na pytanie „skąd wzięło
    się to konto" przestałaby istnieć: część planu pochodziłaby z
    wzorca sprzed roku, część z dzisiejszego, i nic by tego nie
    rozróżniało. Pojedyncze konto dodaje się `dodaj_konto`."""


@dataclass(frozen=True)
class Konto:
    numer: str
    nazwa: str
    zespol: int
    rodzaj: RodzajKonta
    typ_salda: TypSalda
    numer_nadrzedny: str | None
    znacznik_jpk_kr: str | None
    obowiazuje_od: date
    obowiazuje_do: date | None

    @property
    def analityczne(self) -> bool:
        return "." in self.numer


def _ustaw_row_factory(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row


def _zespol(numer: str) -> int:
    """Zespół to pierwsza cyfra numeru. Ta sama reguła stoi jako `CHECK`
    w migracji 0033 — kolumna i numer nie mają prawa się rozjechać."""
    if not numer or not numer[0].isdigit():
        raise NiepoprawnyNumerKontaError(
            f"„{numer}” nie jest numerem konta — numer zaczyna się cyfrą "
            "zespołu (0–8), np. „100” albo „200.1122003017”."
        )
    zespol = int(numer[0])
    if zespol > 8:
        raise NiepoprawnyNumerKontaError(
            f"Konto „{numer}” należałoby do zespołu {zespol}, a plan kont ma "
            "zespoły 0–8."
        )
    return zespol


def _rozbierz_numer(numer: str) -> tuple[str, str | None]:
    """Zwraca (numer, numer_nadrzedny). Dla konta syntetycznego drugi
    element to `None`; dla analitycznego — wszystko przed OSTATNIĄ
    kropką, czyli analityka może być wielopoziomowa."""
    oczyszczony = numer.strip()
    _zespol(oczyszczony)
    if "." not in oczyszczony:
        return oczyszczony, None
    nadrzedny, _, ogon = oczyszczony.rpartition(".")
    if not nadrzedny or not ogon:
        raise NiepoprawnyNumerKontaError(
            f"„{numer}” ma kropkę bez którejś ze stron. Numer analityczny to "
            "konto syntetyczne, kropka i klucz analityki, np. "
            "„200.1122003017”."
        )
    return oczyszczony, nadrzedny


def _z_wiersza(wiersz: sqlite3.Row) -> Konto:
    rodzaj: RodzajKonta = str(wiersz["rodzaj"])  # type: ignore[assignment]
    typ_salda: TypSalda = str(wiersz["typ_salda"])  # type: ignore[assignment]
    obowiazuje_do = wiersz["obowiazuje_do"]
    return Konto(
        numer=str(wiersz["numer"]),
        nazwa=str(wiersz["nazwa"]),
        zespol=int(wiersz["zespol"]),
        rodzaj=rodzaj,
        typ_salda=typ_salda,
        numer_nadrzedny=(
            None if wiersz["numer_nadrzedny"] is None else str(wiersz["numer_nadrzedny"])
        ),
        znacznik_jpk_kr=(
            None if wiersz["znacznik_jpk_kr"] is None else str(wiersz["znacznik_jpk_kr"])
        ),
        obowiazuje_od=date.fromisoformat(str(wiersz["obowiazuje_od"])),
        obowiazuje_do=(
            None if obowiazuje_do is None else date.fromisoformat(str(obowiazuje_do))
        ),
    )


def konta(conn: sqlite3.Connection, *, na_dzien: date | None = None) -> list[Konto]:
    """Cały plan kont, albo — z `na_dzien` — konta czynne tego dnia.

    `obowiazuje_do IS NULL` znaczy OBOWIĄZUJE NADAL, więc należy do
    każdego późniejszego dnia (zasada 3 migracji 0026). Pominięcie tego
    `COALESCE` jest dokładnie tym rozjazdem, na którym w tym programie
    wywróciły się już dwie funkcje."""
    _ustaw_row_factory(conn)
    if na_dzien is None:
        wiersze = conn.execute("SELECT * FROM konto ORDER BY numer").fetchall()
    else:
        wiersze = conn.execute(
            """
            SELECT * FROM konto
             WHERE obowiazuje_od <= ?
               AND COALESCE(obowiazuje_do, '9999-12-31') >= ?
             ORDER BY numer
            """,
            (na_dzien.isoformat(), na_dzien.isoformat()),
        ).fetchall()
    return [_z_wiersza(w) for w in wiersze]


def konto(conn: sqlite3.Connection, numer: str) -> Konto | None:
    _ustaw_row_factory(conn)
    wiersz = conn.execute("SELECT * FROM konto WHERE numer = ?", (numer,)).fetchone()
    return None if wiersz is None else _z_wiersza(wiersz)


def wymagaj_konto_czynne(conn: sqlite3.Connection, numer: str, dzien: date) -> Konto:
    """Konto istniejące i czynne w danym dniu — albo odmowa."""
    znalezione = konto(conn, numer)
    if znalezione is None:
        raise KontoNieznaneError(
            f"W planie kont nie ma konta „{numer}”. Dopisz je do planu, "
            "zanim na nim zaksięgujesz — konto zakładane w locie przy "
            "dekretacji nie ma ani rodzaju, ani typu salda, więc nie da się "
            "z niego zbudować żadnego zestawienia."
        )
    if znalezione.obowiazuje_od > dzien:
        raise KontoZamknieteError(
            f"Konto „{numer}” obowiązuje dopiero od "
            f"{znalezione.obowiazuje_od.isoformat()}, a księgowanie ma datę "
            f"{dzien.isoformat()}."
        )
    if znalezione.obowiazuje_do is not None and znalezione.obowiazuje_do < dzien:
        raise KontoZamknieteError(
            f"Konto „{numer}” zostało zamknięte "
            f"{znalezione.obowiazuje_do.isoformat()} i nie przyjmuje zapisów z "
            f"{dzien.isoformat()}. Zapisy sprzed tej daty zostają — konto z "
            "zapisami nigdy nie znika z planu."
        )
    return znalezione


def dodaj_konto(
    conn: sqlite3.Connection,
    *,
    numer: str,
    nazwa: str,
    rodzaj: RodzajKonta,
    typ_salda: TypSalda,
    obowiazuje_od: date,
    znacznik_jpk_kr: str | None = None,
) -> int:
    """Dopisuje jedno konto. Konto nadrzędne analityki wynika z NUMERU,
    nie z osobnego argumentu — dwa źródła tej samej informacji dałyby się
    rozjechać.

    `znacznik_jpk_kr=None` jest stanem dopuszczalnym:
    znacznik przypisuje się leniwie, a odmowa ma paść dopiero przy próbie
    wygenerowania JPK_KR_PD, nie tutaj — inaczej blokowałaby pracę na
    rzecz obowiązku, który jeszcze nie nadszedł.
    """
    pelny, nadrzedny = _rozbierz_numer(numer)
    if rodzaj not in _RODZAJE:
        raise ValueError(
            f"Rodzaj konta „{rodzaj}” nie jest jednym z: "
            + ", ".join(sorted(_RODZAJE))
            + "."
        )
    if typ_salda not in _TYPY_SALDA:
        raise ValueError(
            f"Typ salda „{typ_salda}” nie jest jednym z: "
            + ", ".join(sorted(_TYPY_SALDA))
            + "."
        )
    if not nazwa.strip():
        raise ValueError(f"Konto „{pelny}” musi mieć nazwę — pusta nie opisuje niczego.")

    with transakcja(conn):
        if nadrzedny is not None and konto(conn, nadrzedny) is None:
            raise KontoNieznaneError(
                f"Konto analityczne „{pelny}” wskazuje na konto syntetyczne "
                f"„{nadrzedny}”, którego nie ma w planie. Załóż najpierw "
                "konto syntetyczne — analityka bez niego nie doliczy się do "
                "żadnego zestawienia."
            )
        cur = conn.execute(
            """
            INSERT INTO konto (
                numer, nazwa, zespol, rodzaj, typ_salda,
                numer_nadrzedny, znacznik_jpk_kr, obowiazuje_od
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pelny,
                nazwa.strip(),
                _zespol(pelny),
                rodzaj,
                typ_salda,
                nadrzedny,
                znacznik_jpk_kr,
                obowiazuje_od.isoformat(),
            ),
        )
        konto_id = db.wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="dodanie_konta",
            encja="konto",
            encja_id=konto_id,
            dane_po={"numer": pelny, "nazwa": nazwa.strip(), "rodzaj": rodzaj},
        )
    return konto_id


def zamknij_konto(
    conn: sqlite3.Connection, *, numer: str, obowiazuje_do: date
) -> None:
    """Wycofuje konto z użycia datą. Nie kasuje — kasowania broni
    wyzwalacz, a księga ma zostać czytelna także po latach."""
    with transakcja(conn):
        istniejace = konto(conn, numer)
        if istniejace is None:
            raise KontoNieznaneError(f"W planie kont nie ma konta „{numer}”.")
        if obowiazuje_do < istniejace.obowiazuje_od:
            raise ValueError(
                f"Konto „{numer}” miałoby zostać zamknięte "
                f"({obowiazuje_do.isoformat()}) przed dniem, od którego "
                f"obowiązuje ({istniejace.obowiazuje_od.isoformat()})."
            )
        conn.execute(
            "UPDATE konto SET obowiazuje_do = ? WHERE numer = ?",
            (obowiazuje_do.isoformat(), numer),
        )
        core_dziennik.zapisz(
            conn,
            operacja="zamkniecie_konta",
            encja="konto",
            dane_przed={
                "numer": numer,
                "obowiazuje_do": (
                    None
                    if istniejace.obowiazuje_do is None
                    else istniejace.obowiazuje_do.isoformat()
                ),
            },
            dane_po={"numer": numer, "obowiazuje_do": obowiazuje_do.isoformat()},
        )


def ustaw_znacznik_jpk_kr(
    conn: sqlite3.Connection, *, numer: str, znacznik: str | None
) -> None:
    """Przypisuje kontu znacznik ze słownika JPK_KR_PD.

    Słownika NIE ma w programie i celowo go tu nie sprawdzamy: to jest
    przepis, a przepisy w tym programie mieszkają w rejestrze reguł z
    datą obowiązywania, nie w `CHECK`-u, który trzeba by zmieniać
    migracją przy każdej nowelizacji. Data wejścia obowiązku i objęte nim
    grupy podatników wymagają sprawdzenia u źródła przed pierwszym rokiem
    obrotowym spółki."""
    with transakcja(conn):
        istniejace = konto(conn, numer)
        if istniejace is None:
            raise KontoNieznaneError(f"W planie kont nie ma konta „{numer}”.")
        conn.execute(
            "UPDATE konto SET znacznik_jpk_kr = ? WHERE numer = ?",
            (znacznik, numer),
        )
        core_dziennik.zapisz(
            conn,
            operacja="znacznik_jpk_kr",
            encja="konto",
            dane_przed={"numer": numer, "znacznik_jpk_kr": istniejace.znacznik_jpk_kr},
            dane_po={"numer": numer, "znacznik_jpk_kr": znacznik},
        )


def wczytaj_seed(sciezka: Path | None = None) -> list[dict[str, str]]:
    """Czyta plik seeda i oddaje wiersze. Nie dotyka bazy — dzięki temu
    da się sprawdzić własny plik, zanim cokolwiek trafi do księgi."""
    plik = SEED_DOMYSLNY if sciezka is None else sciezka
    if not plik.is_file():
        raise FileNotFoundError(
            f"Nie ma pliku wzorcowego planu kont: {plik}. Wskaż własny plik "
            "albo przywróć dostarczony z programem."
        )
    with plik.open("r", encoding="utf-8", newline="") as f:
        wiersze = list(csv.DictReader(f))
    if not wiersze:
        raise ValueError(f"Plik wzorcowego planu kont {plik} nie ma ani jednego konta.")
    return wiersze


def zasiej_plan_kont(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    sciezka_seed: Path | None = None,
) -> int:
    """Zasiewa plan kont z pliku. Zwraca liczbę założonych kont.

    Odmawia, gdy w bazie jest już choć jedno konto — patrz
    `PlanKontJuzZasianyError`. Konta syntetyczne idą przed analitycznymi
    (sortowanie po liczbie kropek), żeby analityka miała na co wskazać
    niezależnie od kolejności wierszy w pliku.
    """
    wiersze = wczytaj_seed(sciezka_seed)
    with transakcja(conn):
        _ustaw_row_factory(conn)
        ile_juz = conn.execute("SELECT COUNT(*) AS ile FROM konto").fetchone()["ile"]
        if ile_juz:
            raise PlanKontJuzZasianyError(
                f"W planie kont jest już {ile_juz} kont — seed nie dosiewa. "
                "Pojedyncze konto dodaj osobno; cały plan zasiewa się raz, na "
                "pustej księdze."
            )
        for wiersz in sorted(wiersze, key=lambda w: w["numer"].count(".")):
            znacznik = (wiersz.get("znacznik_jpk_kr") or "").strip()
            rodzaj: RodzajKonta = wiersz["rodzaj"].strip()  # type: ignore[assignment]
            typ_salda: TypSalda = wiersz["typ_salda"].strip()  # type: ignore[assignment]
            dodaj_konto(
                conn,
                numer=wiersz["numer"],
                nazwa=wiersz["nazwa"],
                rodzaj=rodzaj,
                typ_salda=typ_salda,
                obowiazuje_od=obowiazuje_od,
                znacznik_jpk_kr=znacznik or None,
            )
        core_dziennik.zapisz(
            conn,
            operacja="zasianie_planu_kont",
            encja="konto",
            dane_po={
                "ile_kont": len(wiersze),
                "plik": str(SEED_DOMYSLNY if sciezka_seed is None else sciezka_seed),
                "obowiazuje_od": obowiazuje_od.isoformat(),
            },
        )
    return len(wiersze)
