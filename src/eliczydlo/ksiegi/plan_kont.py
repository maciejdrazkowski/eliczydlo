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

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import db, dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi.model import RodzajKonta, TypSalda, okres_dla_daty

#: Wzorcowy plan kont dostarczany z programem. Ścieżka liczona tak samo
#: jak `core.config.SCHEMATY_XSD_DOMYSLNE` — od katalogu pakietu, więc
#: wskazuje na katalog ZAINSTALOWANY, nie na drzewo źródeł.
SEED_DOMYSLNY = Path(__file__).parent / "plan_kont_wzorcowy.csv"

_RODZAJE: frozenset[str] = frozenset({"bilansowe", "wynikowe", "pozabilansowe"})
_TYPY_SALDA: frozenset[str] = frozenset({"Wn", "Ma", "dwustronne"})


@dataclass(frozen=True)
class Konto:
    numer: str
    nazwa: str
    zespol: int
    rodzaj: RodzajKonta
    typ_salda: TypSalda
    numer_nadrzedny: str | None
    znacznik_jpk_kr: str | None
    #: Konto wzorcowe, z którym to konto idzie do tych samych pozycji bilansu i RZiS. Konto własne wskazane
    #: jako wzorcowe o swoim numerze ma tu swój numer (znacznik `sprawozdanie_wzorcowe`, migracja 0355).
    sprawozdanie_jak: str | None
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
        raise NieprawidloweDaneError(
            f"„{numer}” nie jest numerem konta — numer zaczyna się cyfrą "
            "zespołu (0–8), np. „100” albo „200.1122003017”.", kod="niepoprawny_numer_konta"
        )
    zespol = int(numer[0])
    if zespol > 8:
        raise NieprawidloweDaneError(
            f"Konto „{numer}” należałoby do zespołu {zespol}, a plan kont ma "
            "zespoły 0–8.", kod="niepoprawny_numer_konta"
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
        raise NieprawidloweDaneError(
            f"„{numer}” ma kropkę bez którejś ze stron. Numer analityczny to "
            "konto syntetyczne, kropka i klucz analityki, np. "
            "„200.1122003017”.", kod="niepoprawny_numer_konta"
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
        sprawozdanie_jak=(
            str(wiersz["numer"]) if wiersz["sprawozdanie_wzorcowe"]
            else None if wiersz["sprawozdanie_jak"] is None else str(wiersz["sprawozdanie_jak"])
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
        raise KsiegiError(
            f"W planie kont nie ma konta „{numer}”. Dopisz je do planu, "
            "zanim na nim zaksięgujesz — konto zakładane w locie przy "
            "dekretacji nie ma ani rodzaju, ani typu salda, więc nie da się "
            "z niego zbudować żadnego zestawienia.", kod="ksiegi.konto_nieznane"
        )
    if znalezione.obowiazuje_od > dzien:
        raise KsiegiError(
            f"Konto „{numer}” obowiązuje dopiero od "
            f"{znalezione.obowiazuje_od.isoformat()}, a księgowanie ma datę "
            f"{dzien.isoformat()}.", kod="ksiegi.konto_zamkniete"
        )
    if znalezione.obowiazuje_do is not None and znalezione.obowiazuje_do < dzien:
        raise KsiegiError(
            f"Konto „{numer}” zostało zamknięte "
            f"{znalezione.obowiazuje_do.isoformat()} i nie przyjmuje zapisów z "
            f"{dzien.isoformat()}. Zapisy sprzed tej daty zostają — konto z "
            "zapisami nigdy nie znika z planu.", kod="ksiegi.konto_zamkniete"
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
        raise NieprawidloweDaneError(
            f"Rodzaj konta „{rodzaj}” nie jest jednym z: "
            + ", ".join(sorted(_RODZAJE))
            + ".",
            kod="ksiegi.rodzaj_konta",
        )
    if typ_salda not in _TYPY_SALDA:
        raise NieprawidloweDaneError(
            f"Typ salda „{typ_salda}” nie jest jednym z: "
            + ", ".join(sorted(_TYPY_SALDA))
            + ".",
            kod="ksiegi.typ_salda",
        )
    if not nazwa.strip():
        raise NieprawidloweDaneError(
            f"Konto „{pelny}” musi mieć nazwę — pusta nie opisuje niczego.",
            kod="ksiegi.nazwa_konta",
        )

    with transakcja(conn):
        rodzic = konto(conn, nadrzedny) if nadrzedny is not None else None
        if nadrzedny is not None and rodzic is None:
            raise KsiegiError(
                f"Konto analityczne „{pelny}” wskazuje na konto syntetyczne "
                f"„{nadrzedny}”, którego nie ma w planie. Załóż najpierw "
                "konto syntetyczne — analityka bez niego nie doliczy się do "
                "żadnego zestawienia.", kod="ksiegi.konto_nieznane"
            )
        if rodzic is not None and rodzic.rodzaj != rodzaj:
            raise KsiegiError(
                f"Konto analityczne „{pelny}” ma rodzaj „{rodzaj}”, a konto nadrzędne „{nadrzedny}” "
                f"ma rodzaj „{rodzic.rodzaj}”. Analityka ma ten sam rodzaj co konto, na którym stoi: inaczej "
                "zamknięcie roku przeniosłoby jej saldo poza właściwe miejsce. Załóż konto z rodzajem "
                f"„{rodzic.rodzaj}”.", kod="ksiegi.rodzaj_analityki",
            )
        if konto(conn, pelny) is not None:
            raise KsiegiError(
                f"Konto „{pelny}” jest już w planie kont. Drugie konto o tym samym "
                "numerze nie może powstać.",
                kod="ksiegi.konto_istnieje",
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
            raise KsiegiError(f"W planie kont nie ma konta „{numer}”.", kod="ksiegi.konto_nieznane")
        if obowiazuje_do < istniejace.obowiazuje_od:
            raise NieprawidloweDaneError(
                f"Konto „{numer}” miałoby zostać zamknięte "
                f"({obowiazuje_do.isoformat()}) przed dniem, od którego "
                f"obowiązuje ({istniejace.obowiazuje_od.isoformat()}).",
                kod="ksiegi.daty_konta",
            )
        zapis_po = conn.execute(
            "SELECT 1 FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id "
            "WHERE z.konto_numer = ? AND d.data_operacji > ? LIMIT 1",
            (numer, obowiazuje_do.isoformat()),
        ).fetchone()
        if zapis_po is not None:
            raise KsiegiError(
                f"Konto „{numer}” ma zapisy po {obowiazuje_do.isoformat()} (także robocze). Zamknięcie "
                "datą sprzed nich zostawiłoby zapis na koncie, którego już nie ma w użyciu. Usuń dekrety robocze, "
                "a przy zatwierdzonych przesuń datę zamknięcia na późniejszą.",
                kod="ksiegi.konto_ma_zapisy_po_dacie",
            )
        # Import tu, a nie na górze: `ksiega_glowna` sama importuje ten moduł, więc na górze powstałby cykl.
        from eliczydlo.ksiegi.ksiega_glowna import saldo_konta

        saldo = saldo_konta(conn, konto_numer=numer, na_dzien=obowiazuje_do)
        okres = okres_dla_daty(conn, obowiazuje_do)
        # Konto wynikowe zamknięte na ostatni dzień okresu wyzeruje przeksięgowanie roku, więc saldo nie blokuje.
        wyzeruje_rok = istniejace.rodzaj == "wynikowe" and okres is not None and okres.data_do == obowiazuje_do
        if saldo != 0 and not wyzeruje_rok:
            raise KsiegiError(
                f"Konto „{numer}” ma saldo {abs(saldo):.2f} zł na dzień {obowiazuje_do.isoformat()}. "
                "Zamknięcie z saldem zostawiłoby je w zestawieniach bez pokrycia. Wyjście: zdejmij saldo dekretem "
                "przed zamknięciem, a konto wynikowe zamknij na ostatni dzień okresu, bo przeksięgowanie roku je wyzeruje.",
                kod="ksiegi.konto_ma_saldo",
            )
        roboczy = conn.execute(
            "SELECT 1 FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id "
            "WHERE z.konto_numer = ? AND d.status = 'roboczy' LIMIT 1",
            (numer,),
        ).fetchone()
        # Dekret roboczy nie wchodzi do salda, więc po zatwierdzeniu zamknięte konto dostaje saldo. Wyjątek: konto
        # wynikowe zamykane na ostatni dzień okresu, które przeksięgowanie roku wyzeruje.
        if roboczy is not None and not wyzeruje_rok:
            raise KsiegiError(
                f"Konto „{numer}” ma dekrety robocze. Po ich zatwierdzeniu zamknięte konto dostałoby saldo, którego "
                "nie pokazuje. Usuń dekrety robocze, a przy zatwierdzonych przesuń datę zamknięcia na późniejszą.",
                kod="ksiegi.konto_ma_zapisy_robocze",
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
    if znacznik is not None and not znacznik.strip():
        raise NieprawidloweDaneError(
            f"Znacznik JPK_KR konta „{numer}” nie może być pusty. Pusty napis "
            "nie zdejmuje przypisanego znacznika, więc dotychczasowy zostaje.",
            kod="ksiegi.znacznik_pusty",
        )
    with transakcja(conn):
        istniejace = konto(conn, numer)
        if istniejace is None:
            raise KsiegiError(f"W planie kont nie ma konta „{numer}”.", kod="ksiegi.konto_nieznane")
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
    `ksiegi.plan_kont_juz_zasiany`. Konta syntetyczne idą przed analitycznymi
    (sortowanie po liczbie kropek), żeby analityka miała na co wskazać
    niezależnie od kolejności wierszy w pliku.
    """
    wiersze = wczytaj_seed(sciezka_seed)
    with transakcja(conn):
        _ustaw_row_factory(conn)
        ile_juz = conn.execute("SELECT COUNT(*) AS ile FROM konto").fetchone()["ile"]
        if ile_juz:
            raise KsiegiError(
                f"W planie kont jest już {ile_juz} kont — seed nie dosiewa. "
                "Pojedyncze konto dodaj osobno; cały plan zasiewa się raz, na "
                "pustej księdze.", kod="ksiegi.plan_kont_juz_zasiany"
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
