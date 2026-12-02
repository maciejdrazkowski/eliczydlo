"""Model pozycji wyciągu bankowego (`wyciag_pozycja`, migracja 0007) i
import do bazy z deduplikacją.

Parsery (`bank.mt940`, `bank.csv_import`) zwracają WYŁĄCZNIE
`PozycjaWyciagu` — żadnego SQLite w parserach. `importuj` jest
jedynym miejscem w module, gdzie te dataclassy stykają się z bazą.

## Klucz idempotencji

Zadanie wprost ostrzega: numer referencyjny nadawany przez bank (pole
61 MT940, kolumna referencji w CSV) bywa unikalny WYŁĄCZNIE w obrębie
jednego wyciągu — niektóre banki zerują liczniki referencji na początku
każdego miesiąca albo w ogóle nie gwarantują unikalności między
wyciągami. Sam numer referencyjny NIE wystarcza jako klucz idempotencji.

Wybrany klucz: `sha256(rachunek_wlasny | data_waluty | data_ksiegowania
| kwota | saldo_po | opis_znormalizowany | kontrahent_rachunek_znorm |
referencja_znorm)`.

`saldo_po` (saldo rachunku PO danej pozycji) jest tu kluczowym składnikiem:
MT940 nie podaje salda per-transakcja wprost, ale da się je policzyć
przez akumulację od salda otwarcia (`:60F:`/`:60M:`) przez kolejne
pozycje `:61:` w kolejności występowania w pliku — `bank.mt940` robi
dokładnie to. Saldo bieżące silnie różnicuje dwie pozycje, które
wyglądają identycznie (ta sama data, kwota, opis) ale są NAPRAWDĘ różnymi
transakcjami — bo saldo po drugiej z nich różni się od salda po
pierwszej dokładnie o kwotę którejś z nich (o ile obie mają niezerową
kwotę, co w praktyce zawsze zachodzi dla realnego przelewu).

### Jaką klasę duplikatów ten klucz wykrywa

- Ponowny import DOKŁADNIE tego samego pliku (ten sam wyciąg wgrany
  drugi raz) — każda pozycja ma identyczny hash, więc `UNIQUE
  (hash_pozycji)` (plus jawne sprawdzenie w `importuj`) odrzuca
  wszystkie jako duplikaty. To jest kryterium akceptacji 
  "syntetyczny MT940 z 20 pozycjami → 100% deduplikacji przy podwójnym
  imporcie".
- Ponowne pobranie wyciągu obejmującego zakresowo te same dni (np. bank
  pozwala pobrać "wyciąg za bieżący miesiąc" wielokrotnie, z tą samą
  treścią) — identyczna logika jak wyżej.
- Dwie NAPRAWDĘ różne transakcje o tej samej dacie, kwocie i opisie
  (np. dwa identyczne przelewy po 500,00 zł tego samego dnia od tego
  samego kontrahenta) — bo różnią się saldem bieżącym (druga ma saldo
  powiększone/pomniejszone o kwotę pierwszej), więc mają różny hash i
  OBIE zostają zaimportowane. To jest zamierzone — to NIE są duplikaty.

### Jakiej klasy duplikatów NIE wykrywa

- Bank przesyła "poprawiony" wyciąg z tą samą treścią merytoryczną, ale
  inaczej sformatowanym polem `:86:` (inna kolejność podpól, dodatkowa
  spacja niedająca się znormalizować prostym `\\s+` → ` `, przestawiona
  interpunkcja) — znormalizowany opis wtedy różni się, hash różni się,
  pozycja zostaje zaimportowana PONOWNIE jako rzekomo nowa. Mitygacja:
  `_normalizuj` składa białe znaki i przycina brzegi, ale nie robi nic
  poza tym — świadomy kompromis, nie próbujemy "rozumieć" treści opisu.
- Ten sam przelew pojawia się w dwóch NAKŁADAJĄCYCH SIĘ wyciągach (np.
  wyciąg miesięczny i wyciąg "od początku roku"), a bank policzył dla
  niego RÓŻNE saldo bieżące w każdym z nich (bo w jednym wyciągu saldo
  otwarcia jest inne niż w drugim, mimo że sama transakcja jest tym
  samym zdarzeniem) — hash różni się, powstaje duplikat merytoryczny.
  Program tego nie wykrywa automatycznie; ujawnia się to jako dwie
  pozycje o tej samej dacie/kwocie/opisie w raporcie rozrachunków —
  wymaga przejrzenia ręcznego, tak jak każde niepewne dopasowanie.
- Zerowa kwota (np. sama zmiana salda bez ruchu środków, storno do
  zera) — wtedy saldo_po nie różni się od poprzedniej pozycji o nic, a
  hash bez zmiany kwoty/opisu/daty faktycznie kolapsuje do tego samego
  klucza co realna duplikacja. W praktyce nieistotne — pozycje o kwocie
  0 nie są przedmiotem dopasowania płatności (`bank.dopasowanie`
  pomija je jawnie).
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja


@dataclass(frozen=True)
class PozycjaWyciagu:
    """Jedna pozycja wyciągu bankowego, niezależnie od formatu źródłowego
    (MT940/CSV) — wspólny model, na którym pracują `bank.dopasowanie` i
    `bank.eksport`."""

    rachunek_wlasny: str
    data_waluty: str  # 'YYYY-MM-DD'
    kwota: Decimal  # dodatnia = wpływ, ujemna = wypływ
    opis: str
    zrodlo_pliku: str
    typ_zrodla: str  # 'mt940' | 'csv'
    data_ksiegowania: str | None = None  # 'YYYY-MM-DD'
    saldo_po: Decimal | None = None
    kontrahent_nazwa: str | None = None
    kontrahent_rachunek: str | None = None
    nr_referencyjny_banku: str | None = None

    def __post_init__(self) -> None:
        if self.typ_zrodla not in ("mt940", "csv"):
            raise ValueError(f"typ_zrodla musi być 'mt940' albo 'csv', nie {self.typ_zrodla!r}")


@dataclass(frozen=True)
class RaportImportu:
    zaimportowane: tuple[int, ...]  # id nowo wstawionych wierszy wyciag_pozycja
    pominiete_duplikaty: int
    liczba_pozycji: int


def _normalizuj(tekst: str | None) -> str:
    if tekst is None:
        return ""
    return re.sub(r"\s+", " ", tekst).strip()


def klucz_idempotencji(pozycja: PozycjaWyciagu) -> str:
    """Patrz docstring modułu, sekcja "Klucz idempotencji"."""
    skladniki = "|".join(
        [
            pozycja.rachunek_wlasny,
            pozycja.data_waluty,
            pozycja.data_ksiegowania or "",
            str(pozycja.kwota),
            str(pozycja.saldo_po) if pozycja.saldo_po is not None else "",
            _normalizuj(pozycja.opis),
            _normalizuj(pozycja.kontrahent_rachunek),
            _normalizuj(pozycja.nr_referencyjny_banku),
        ]
    )
    return hashlib.sha256(skladniki.encode("utf-8")).hexdigest()


def importuj(conn: sqlite3.Connection, pozycje: list[PozycjaWyciagu]) -> RaportImportu:
    """Zapisuje `pozycje` do `wyciag_pozycja`, pomijając te, których
    `klucz_idempotencji` już istnieje w bazie (ponowny import tego
    samego wyciągu jest no-op). Kolejność wejściowa jest zachowana.

    Cały import jednego pliku jest JEDNĄ transakcją: sprawdzenie
    duplikatu, wstawienie wiersza i wpis do dziennika. Do 
    commit szedł po każdej pozycji z osobna, a wpis do dziennika po nim
    — przerwanie w połowie zostawiało pół wyciągu w bazie, a awaria
    między commitem a dziennikiem pozycję bez śladu audytowego.
    Sprawdzenie duplikatu wewnątrz `BEGIN IMMEDIATE` chroni dodatkowo
    przed drugim procesem importującym ten sam plik równolegle."""
    conn.row_factory = sqlite3.Row
    nowe_id: list[int] = []
    pominiete = 0
    with transakcja(conn):
        for pozycja in pozycje:
            hash_pozycji = klucz_idempotencji(pozycja)
            istniejaca = conn.execute(
                "SELECT id FROM wyciag_pozycja WHERE hash_pozycji = ?", (hash_pozycji,)
            ).fetchone()
            if istniejaca is not None:
                pominiete += 1
                continue

            cur = conn.execute(
                """
                INSERT INTO wyciag_pozycja (
                    rachunek_wlasny, data_waluty, data_ksiegowania, kwota, saldo_po,
                    opis, kontrahent_nazwa, kontrahent_rachunek, nr_referencyjny_banku,
                    zrodlo_pliku, typ_zrodla, hash_pozycji
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pozycja.rachunek_wlasny,
                    pozycja.data_waluty,
                    pozycja.data_ksiegowania,
                    str(pozycja.kwota),
                    str(pozycja.saldo_po) if pozycja.saldo_po is not None else None,
                    _normalizuj(pozycja.opis),
                    pozycja.kontrahent_nazwa,
                    pozycja.kontrahent_rachunek,
                    pozycja.nr_referencyjny_banku,
                    pozycja.zrodlo_pliku,
                    pozycja.typ_zrodla,
                    hash_pozycji,
                ),
            )
            nowy_id = wymagany_lastrowid(cur)
            dziennik.zapisz(
                conn,
                operacja="import_pozycji_wyciagu",
                encja="wyciag_pozycja",
                dane_po={
                    "id": nowy_id,
                    "data_waluty": pozycja.data_waluty,
                    "kwota": str(pozycja.kwota),
                    "zrodlo_pliku": pozycja.zrodlo_pliku,
                },
            )
            nowe_id.append(nowy_id)

    return RaportImportu(
        zaimportowane=tuple(nowe_id),
        pominiete_duplikaty=pominiete,
        liczba_pozycji=len(pozycje),
    )
