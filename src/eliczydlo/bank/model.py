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

`rachunek_wlasny` wchodzi po `bank.rachunki.znormalizuj_rachunek_wlasny` (bez spacji, z PL przed 26 cyframi).
Wiersz zapisany przed tą normalizacją ma hash z numerem w postaci z pliku. `importuj` rozpoznaje go po treści
(`_ile_pod_starym_kluczem`), zamiast przeliczać hashe w bazie.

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
- Dwie identyczne operacje w jednym pliku z tym samym saldem po (saldo po
  zwrocie wraca do wartości sprzed) — numer wystąpienia w pliku je rozróżnia:
  pierwsza dostaje hash bazowy, kolejna hash z numerem. Ponowny import pliku
  nie dopisuje nic.
- Ta sama operacja z CSV i z MT940 (inny opis, inna referencja, np. `NONREF`
  w MT940 i brak referencji w CSV): gdy wiersz z innego `typ_zrodla` o tym
  samym rachunku, dacie waluty, kwocie i saldzie już jest w bazie, pozycja z
  pliku jest duplikatem. Pary liczy się w kolejności pliku. Pozycja bez salda
  NIE jest pomijana: jest importowana i liczona w `mozliwe_duplikaty`.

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

from eliczydlo.bank.rachunki import rachunek_z_pola_25, znormalizuj_rachunek_wlasny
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
class WyciagBankowy:
    """Cały wyciąg bankowy z saldami otwarcia i zamknięcia (migracja 0059,
    tabela `bank_wyciag`) — powstaje wyłącznie w parserze MT940, bo tylko
    MT940 podaje salda; import CSV nie tworzy wyciągów, tylko pozycje.
    Zgodność saldo otwarcia + suma pozycji = saldo zamknięcia sprawdza
    parser MT940 i odrzuca cały plik (`bank.mt940_saldo`), zanim cokolwiek
    zapisze. Ciąg sald między wyciągami liczy `bank.salda.rozjazdy` nad
    bazą."""

    rachunek_wlasny: str
    numer: str | None  # referencja wyciągu z pola :20:
    saldo_otwarcia: Decimal  # z pola :60F:/:60M:
    saldo_zamkniecia: Decimal | None  # z pola :62F:/:62M:; None, gdy plik kończy się bez zamknięcia
    data_otwarcia: str | None  # 'YYYY-MM-DD'
    data_zamkniecia: str | None  # 'YYYY-MM-DD'
    pozycje: tuple[PozycjaWyciagu, ...]
    zrodlo_pliku: str  # nazwa pliku, z którego wyciąg przyszedł (audyt pochodzenia)
    waluta: str | None = None  # waluta salda z :60F:/:62F: (kod ISO); None, gdy wyciąg nie ma salda otwarcia


@dataclass(frozen=True)
class RaportImportu:
    zaimportowane: tuple[int, ...]  # id nowo wstawionych wierszy wyciag_pozycja
    pominiete_duplikaty: int
    liczba_pozycji: int
    # Pozycje bez salda zaimportowane mimo zgodnego wiersza z innego źródła (CSV i MT940): decyzja należy do człowieka.
    mozliwe_duplikaty: int = 0


def _normalizuj(tekst: str | None) -> str:
    if tekst is None:
        return ""
    return re.sub(r"\s+", " ", tekst).strip()


def _klucz_ze_skladnikow(
    rachunek_wlasny: str,
    data_waluty: str,
    data_ksiegowania: str | None,
    kwota: str,
    saldo_po: str | None,
    opis: str | None,
    kontrahent_rachunek: str | None,
    nr_referencyjny_banku: str | None,
) -> str:
    """Hash składników klucza idempotencji. Rachunek idzie dokładnie tak, jak podano: normalizację robi
    wołający. Wiersz zapisany przed normalizacją ma hash policzony z numerem w postaci z pliku, więc tylko
    ta funkcja z surowym numerem go odtwarza (`_ile_pod_starym_kluczem`)."""
    skladniki = "|".join(
        [
            rachunek_wlasny,
            data_waluty,
            data_ksiegowania or "",
            kwota,
            saldo_po or "",
            _normalizuj(opis),
            _normalizuj(kontrahent_rachunek),
            _normalizuj(nr_referencyjny_banku),
        ]
    )
    return hashlib.sha256(skladniki.encode("utf-8")).hexdigest()


def klucz_idempotencji(pozycja: PozycjaWyciagu) -> str:
    """Patrz docstring modułu, sekcja "Klucz idempotencji"."""
    return _klucz_ze_skladnikow(
        pozycja.rachunek_wlasny,
        pozycja.data_waluty,
        pozycja.data_ksiegowania,
        str(pozycja.kwota),
        str(pozycja.saldo_po) if pozycja.saldo_po is not None else None,
        pozycja.opis,
        pozycja.kontrahent_rachunek,
        pozycja.nr_referencyjny_banku,
    )


def _bez_bialych_znakow(tekst: str | None) -> str:
    return re.sub(r"\s+", "", tekst or "")


def _rachunek_z_zapisu(surowy: str) -> str:
    """Postać rachunku, jaką dałby dziś parser (`:25:` albo CSV), dla rachunku zapisanego surowo.
    Wiersze zapisane przed zmianą parsera mają ukośnik, sufiks waluty albo spacje w numerze."""
    return rachunek_z_pola_25(surowy) or znormalizuj_rachunek_wlasny(surowy)


def _ile_pod_starym_kluczem(conn: sqlite3.Connection, pozycja: PozycjaWyciagu) -> int:
    """Ile wierszy `wyciag_pozycja` ma tę samą treść co `pozycja`, także zapisanych starym parserem.

    Stary parser zapisywał rachunek surowo (z ukośnikiem, walutą albo spacjami), opis z łamaniem linii `:86:`
    z jedną spacją w miejscu złamania, a kontrahenta nie wyciągał z gołego numeru w opisie. Ten sam wiersz ma
    więc inny hash, a dopasowanie idzie po treści:
    - rachunek po normalizacji tak jak parser,
    - data waluty, kwota, saldo po operacji i referencja są równe,
    - opis jest równy po usunięciu wszystkich białych znaków,
    - kontrahent może się różnić tylko wtedy, gdy zapisany wiersz ma to pole puste.

    Zwraca liczbę zgodnych wierszy, a nie tylko to, czy są. Wołający porównuje ją z numerem wystąpienia tej
    operacji w pliku, więc dwie prawdziwe, identyczne operacje dają dwie pozycje, a nie jedną.
    Wymaga `row_factory = sqlite3.Row` na połączeniu (ustawia go `importuj`)."""
    saldo_po = str(pozycja.saldo_po) if pozycja.saldo_po is not None else None
    kontrahent = _normalizuj(pozycja.kontrahent_rachunek)
    zgodne = 0
    for wiersz in conn.execute(
        "SELECT rachunek_wlasny, saldo_po, opis, kontrahent_rachunek, nr_referencyjny_banku "
        "FROM wyciag_pozycja WHERE data_waluty = ? AND kwota = ?",
        (pozycja.data_waluty, str(pozycja.kwota)),
    ).fetchall():
        kontrahent_zapisany = _normalizuj(wiersz["kontrahent_rachunek"])
        if (
            _rachunek_z_zapisu(wiersz["rachunek_wlasny"]) == pozycja.rachunek_wlasny
            and wiersz["saldo_po"] == saldo_po
            and _normalizuj(wiersz["nr_referencyjny_banku"]) == _normalizuj(pozycja.nr_referencyjny_banku)
            and _bez_bialych_znakow(wiersz["opis"]) == _bez_bialych_znakow(pozycja.opis)
            and (kontrahent_zapisany == "" or kontrahent_zapisany == kontrahent)
        ):
            zgodne += 1
    return zgodne


def _salda_innego_zrodla(conn: sqlite3.Connection, pozycja: PozycjaWyciagu) -> list[Decimal | None]:
    """Salda po operacjach wierszy innego `typ_zrodla` o tym samym rachunku, dacie waluty i kwocie, jeden wpis na wiersz.

    Opis i referencja nie wchodzą w porównanie, bo CSV i MT940 zapisują je inaczej. Kwotę i saldo porównuje wołający
    jako `Decimal`: baza trzyma je jako tekst, a `1500.00` i `1500` to ta sama wartość.
    Wymaga `row_factory = sqlite3.Row` na połączeniu (ustawia go `importuj`)."""
    salda: list[Decimal | None] = []
    for wiersz in conn.execute(
        "SELECT rachunek_wlasny, kwota, saldo_po FROM wyciag_pozycja WHERE data_waluty = ? AND typ_zrodla <> ?",
        (pozycja.data_waluty, pozycja.typ_zrodla),
    ).fetchall():
        if (
            _rachunek_z_zapisu(wiersz["rachunek_wlasny"]) == pozycja.rachunek_wlasny
            and Decimal(wiersz["kwota"]) == pozycja.kwota
        ):
            salda.append(Decimal(wiersz["saldo_po"]) if wiersz["saldo_po"] is not None else None)
    return salda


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
    mozliwe = 0
    # Dwie takie same pozycje w jednym pliku (data, kwota, saldo, opis i referencja) to dwie operacje: druga dostaje
    # numer kolejny. Ponowny import tego pliku daje te same numery i nic nie dopisuje. Pierwsze wystąpienie ma hash
    # bazowy, więc wiersze zapisane wcześniej nie zmieniają klucza.
    wystapienia: dict[str, int] = {}
    # Zgodność z innym źródłem liczy się po samej treści bez opisu i referencji: para z parą, w kolejności pliku.
    wystapienia_krzyzowe: dict[tuple[str, str, Decimal, Decimal], int] = {}
    with transakcja(conn):
        for pozycja in pozycje:
            bazowy = klucz_idempotencji(pozycja)
            numer = wystapienia[bazowy] = wystapienia.get(bazowy, 0) + 1
            hash_pozycji = bazowy
            if numer > 1:
                hash_pozycji = hashlib.sha256(f"{bazowy}|{numer}".encode()).hexdigest()
            istniejaca = conn.execute(
                "SELECT id FROM wyciag_pozycja WHERE hash_pozycji = ?", (hash_pozycji,)
            ).fetchone()
            # Wystąpienie `numer` jest już w bazie, gdy jest tyle zgodnych wierszy (także starym kluczem), ile
            # wystąpień tej operacji w pliku dotąd: para z parą, a nie samo istnienie jednego wiersza.
            if istniejaca is not None or _ile_pod_starym_kluczem(conn, pozycja) >= numer:
                pominiete += 1
                continue
            salda_innego = _salda_innego_zrodla(conn, pozycja)
            if pozycja.saldo_po is not None:
                klucz_krzyzowy = (pozycja.rachunek_wlasny, pozycja.data_waluty, pozycja.kwota, pozycja.saldo_po)
                numer_krzyzowy = wystapienia_krzyzowe[klucz_krzyzowy] = wystapienia_krzyzowe.get(klucz_krzyzowy, 0) + 1
                # Ta sama operacja z drugiego źródła (CSV, MT940) zapisana już w bazie: wpis tej pary pomijamy.
                if numer_krzyzowy <= sum(1 for saldo in salda_innego if saldo == pozycja.saldo_po):
                    pominiete += 1
                    continue
                # Niesparowana, a inne źródło ma tę operację bez salda albo z innym saldem: możliwy duplikat.
                if any(saldo is None or saldo != pozycja.saldo_po for saldo in salda_innego):
                    mozliwe += 1
            elif salda_innego:
                mozliwe += 1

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
        mozliwe_duplikaty=mozliwe,
    )

def hash_wyciagu(wyciag: WyciagBankowy) -> str:
    """Klucz idempotencji wyciągu: ponowny import tego samego pliku
    nie może zdublować wiersza `bank_wyciag` (analogia do
    `klucz_idempotencji` pozycji). Składniki: rachunek, referencja
    :20:, saldo otwarcia i zamknięcia oraz data zamknięcia — razem
    opisują WYŁĄCZNIE ten jeden wyciąg; dwie różne wersje tego samego
    wyciągu (bank poprawił saldo) różnią się hashem i dostają osobny
    wiersz, a rozjazd między nimi zostaje widoczny w `bank.salda`."""
    return _klucz_wyciagu(
        wyciag.rachunek_wlasny,
        wyciag.numer,
        str(wyciag.saldo_otwarcia),
        str(wyciag.saldo_zamkniecia) if wyciag.saldo_zamkniecia is not None else None,
        wyciag.data_zamkniecia,
    )


def _klucz_wyciagu(
    rachunek_wlasny: str,
    numer: str | None,
    saldo_otwarcia: str,
    saldo_zamkniecia: str | None,
    data_zamkniecia: str | None,
) -> str:
    """Hash składników klucza wyciągu. Rachunek idzie tak, jak zapisany: wiersz zapisany przed normalizacją
    pola `:25:` ma hash z surowym rachunkiem, więc tylko ta funkcja z tymi samymi składnikami go odtwarza
    (`_id_wyciagu_pod_starym_kluczem`)."""
    skladniki = "|".join(
        [
            rachunek_wlasny,
            _normalizuj(numer),
            saldo_otwarcia,
            saldo_zamkniecia or "",
            data_zamkniecia or "",
        ]
    )
    return hashlib.sha256(skladniki.encode("utf-8")).hexdigest()


def _id_wyciagu_pod_starym_kluczem(conn: sqlite3.Connection, wyciag: WyciagBankowy, hash_nowy: str) -> int | None:
    """Id wiersza `bank_wyciag` zapisanego pod kluczem sprzed normalizacji `:25:`, albo None.

    Wcześniej rachunek własny szedł do klucza tak, jak stał w polu `:25:` (z ukośnikiem, walutą albo
    spacjami), więc ponowny import tego samego wyciągu po normalizacji dostawał inny hash i dopisywał drugi
    wiersz `bank_wyciag`. Łańcuch sald grupuje wiersze po rachunku, więc taki wiersz tworzył osobny łańcuch.
    Wiersz ze starym kluczem ma hash policzony z surowego rachunku, więc szukamy go po treści: rachunek po rozpoznaniu
    `:25:` ma być rachunkiem tego wyciągu, a hash wiersza ma się zgadzać z kluczem policzonym z jego własnych
    zapisanych składników. Wymaga `row_factory = sqlite3.Row` (ustawia go `zapisz_wyciagi`)."""
    kandydaci = conn.execute(
        "SELECT id, rachunek_wlasny, numer, saldo_otwarcia, saldo_zamkniecia, data_zamkniecia, hash_wyciagu "
        "FROM bank_wyciag WHERE saldo_otwarcia = ? AND rachunek_wlasny <> ?",
        (str(wyciag.saldo_otwarcia), wyciag.rachunek_wlasny),
    ).fetchall()
    for wiersz in kandydaci:
        if rachunek_z_pola_25(wiersz["rachunek_wlasny"]) != wyciag.rachunek_wlasny:
            continue
        stary = _klucz_wyciagu(
            wiersz["rachunek_wlasny"],
            wiersz["numer"],
            wiersz["saldo_otwarcia"],
            wiersz["saldo_zamkniecia"],
            wiersz["data_zamkniecia"],
        )
        # Ten sam wyciąg, a nie inna wersja: po normalizacji rachunku klucz wiersza ma być kluczem tego wyciągu.
        nowy = _klucz_wyciagu(
            wyciag.rachunek_wlasny,
            wiersz["numer"],
            wiersz["saldo_otwarcia"],
            wiersz["saldo_zamkniecia"],
            wiersz["data_zamkniecia"],
        )
        if stary == wiersz["hash_wyciagu"] and nowy == hash_nowy:
            return int(wiersz["id"])
    return None


def _uzupelnij_walute(conn: sqlite3.Connection, wyciag_id: int, waluta: str | None) -> None:
    """Wyciąg zapisany przed migracją 0354 nie ma waluty, a ponowny import tego samego pliku ją zna.
    Uzupełnia pustą walutę i zostawia wpis w dzienniku; wiersz z już zapisaną walutą się nie zmienia."""
    if waluta is None:
        return
    biezaca = conn.execute("SELECT waluta FROM bank_wyciag WHERE id = ?", (wyciag_id,)).fetchone()
    if biezaca["waluta"] is not None:
        return
    conn.execute("UPDATE bank_wyciag SET waluta = ? WHERE id = ?", (waluta, wyciag_id))
    dziennik.zapisz(
        conn,
        operacja="uzupelnienie_waluty_wyciagu",
        encja="bank_wyciag",
        encja_id=wyciag_id,
        dane_po={"waluta": waluta},
    )


def zapisz_wyciagi(conn: sqlite3.Connection, wyciagi: list[WyciagBankowy]) -> tuple[int, ...]:
    """Zapisuje `wyciagi` do `bank_wyciag` (migracja 0059). Wyciąg o tym
    samym `hash_wyciagu` jest pomijany bez drugiego wiersza. Pozycje wyciągu
    nie są z nim wiązane: zgodność sald liczy `bank.salda` nad samą tabelą
    wyciągów, więc kolejność względem importu pozycji nie ma znaczenia."""
    conn.row_factory = sqlite3.Row
    ids: list[int] = []
    with transakcja(conn):
        for wyciag in wyciagi:
            hash_w = hash_wyciagu(wyciag)
            istniejacy = conn.execute(
                "SELECT id FROM bank_wyciag WHERE hash_wyciagu = ?", (hash_w,)
            ).fetchone()
            wyciag_id = (
                int(istniejacy["id"])
                if istniejacy is not None
                else _id_wyciagu_pod_starym_kluczem(conn, wyciag, hash_w)
            )
            if wyciag_id is None:
                cur = conn.execute(
                    """
                    INSERT INTO bank_wyciag (
                        rachunek_wlasny, numer, saldo_otwarcia, saldo_zamkniecia,
                        data_otwarcia, data_zamkniecia, zrodlo_pliku, hash_wyciagu, waluta
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        wyciag.rachunek_wlasny,
                        _normalizuj(wyciag.numer) or None,
                        str(wyciag.saldo_otwarcia),
                        (
                            str(wyciag.saldo_zamkniecia)
                            if wyciag.saldo_zamkniecia is not None
                            else None
                        ),
                        wyciag.data_otwarcia,
                        wyciag.data_zamkniecia,
                        wyciag.zrodlo_pliku,
                        hash_w,
                        wyciag.waluta,
                    ),
                )
                wyciag_id = wymagany_lastrowid(cur)
                dziennik.zapisz(
                    conn,
                    operacja="import_wyciagu",
                    encja="bank_wyciag",
                    encja_id=wyciag_id,
                    dane_po={
                        "rachunek_wlasny": wyciag.rachunek_wlasny,
                        "numer": wyciag.numer,
                        "saldo_otwarcia": str(wyciag.saldo_otwarcia),
                        "saldo_zamkniecia": (
                            str(wyciag.saldo_zamkniecia)
                            if wyciag.saldo_zamkniecia is not None
                            else None
                        ),
                        "waluta": wyciag.waluta,
                        "liczba_pozycji": len(wyciag.pozycje),
                    },
                )
            else:
                _uzupelnij_walute(conn, wyciag_id, wyciag.waluta)
            ids.append(wyciag_id)

    return tuple(ids)
