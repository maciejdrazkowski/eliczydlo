"""Rozrachunki: analityka po NIP-ie, rozliczanie częściowe, wiekowanie
i powiązanie z pozycją wyciągu bankowego.

Zakres brzmi: „konta
rozrachunkowe z analityką po NIP-ie kontrahenta, rozliczanie częściowe,
wiekowanie, powiązanie pozycji wyciągu z rozrachunkiem".

## Trzy rzeczy, które ten moduł trzyma osobno

1. **Kwota, strona, konto i data rozrachunku NIE SĄ tu przechowywane.**
   Czyta się je z `zapis` i `dekret`. Rozrachunek jest w tym modelu
   NAZWANIEM istniejącego zapisu, a nie jego kopią — z tego samego
   powodu, dla którego księga główna jest widokiem nad dziennikiem
   druga kopia kwoty rozjeżdża się przy pierwszym stornie.
   Tabela `rozrachunek` niesie jeden fakt, którego dziennik nie zna:
   TERMIN PŁATNOŚCI.

2. **Kierunek zdejmowania długu liczy się wkładem, nie stroną.**
   `wkład = Wn na plus, Ma na minus` — dokładnie to samo wyrażenie, na
   którym stoi równość Wn = Ma. Porównanie samych stron byłoby błędem,
   bo storno czerwone zdejmuje należność kwotą UJEMNĄ po TEJ SAMEJ
   stronie i jest rozliczeniem w pełni prawidłowym.

3. **Kotwica arytmetyczna: suma otwartych rozrachunków = saldo konta.**
   `zgodnosc_z_ksiega` liczy jedno i drugie niezależnie i porównuje.
   To jest dla rozrachunków to, czym zestawienie obrotów i sald jest dla
   całej księgi: kontrola, której dane syntetyczne nie oszukują. Różnica
   NIE jest tu awarią programu — jest nazwaniem kwoty zaksięgowanej na
   koncie rozrachunkowym, do której żaden rozrachunek się nie przyznaje
   (najczęściej: nadpłata jeszcze nierozdysponowana albo dekret, przy
   którym zapomniano otworzyć rozrachunku).

## To NIE jest `bank.rozrachunki`

Moduł o tej samej nazwie istnieje w torze KPiR (`bank/rozrachunki.py`) i
odpowiada na inne pytanie: które FAKTURY nie mają wpłaty, licząc termin
jako „data wystawienia + N dni". Tam rozrachunek jest pochodną faktury i
domyślnego terminu; tu jest pozycją KSIĘGI z terminem umówionym. Oba
zostają — zakaz `if spółka` znaczy właśnie tyle, że tor KPiR nie dowiaduje
się o istnieniu tego pliku.

## Czego tu nie ma i dlaczego

Automatycznego domknięcia rozrachunku po dopasowaniu bankowym. Moduł
`bank.dopasowanie` wiąże pozycję wyciągu z FAKTURĄ; żeby zamienić to na
rozrachunek, trzeba mostu „faktura -> dekret", który należy do modułu
dekretacji dokumentów. Do tego czasu `pozycje_wyciagu_bez_rozliczenia`
pokazuje robotę do wykonania, a `rozlicz` przyjmuje pozycję wyciągu
jako dowód — czyli powiązanie istnieje, tylko wskazuje je człowiek.
Zgadywanie, który dekret opisuje którą fakturę, byłoby tu wartością
zastępczą wstawioną za brakujący most.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db, dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import plan_kont
from eliczydlo.ksiegi.ksiega_glowna import saldo_konta
from eliczydlo.ksiegi.model import STATUSY_W_KSIEGACH, na_grosze, nr_w_dzienniku_join, z_groszy

# Konta rozrachunkowe seeda wzorcowego. Stałe są tu po to,
#: żeby wołający nie wklejał numeru w każdym miejscu osobno — a NIE po
#: to, żeby je narzucić: seed planu kont jest plikiem edytowalnym, więc
#: każda funkcja tego modułu przyjmuje numer konta syntetycznego
#: argumentem i te stałe są tylko jego domyślną wartością tam, gdzie
#: domyślna wartość ma sens.
KONTO_ODBIORCY = "200"
KONTO_DOSTAWCY = "210"

#: Zespół, w którym mieszkają rozrachunki. Ta sama liczba stoi w
#: wyzwalaczu `trg_rozrachunek_tylko_konto_rozrachunkowe` (migracja
#: 0034); rozjazd między nimi znaczyłby, że kod przepuszcza konto, które
#: schemat odrzuci — czyli odmowę bez czytelnego komunikatu.
ZESPOL_ROZRACHUNKOW = 2

RodzajRozrachunku = Literal["naleznosc", "zobowiazanie"]

_STATUSY_SQL = ", ".join("?" for _ in STATUSY_W_KSIEGACH)

#: Granice przedziałów wiekowania w dniach po terminie. Ostatni przedział
#: jest otwarty. Wartości są zwyczajowe, nie ustawowe — wiekowanie jest
#: narzędziem windykacji, a nie obowiązkiem sprawozdawczym, więc próg da
#: się zmienić argumentem bez konsekwencji dla ksiąg.
PROGI_WIEKOWANIA: tuple[int, ...] = (30, 60, 90)


def _ustaw_row_factory(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row


def _wklad(strona: str, kwota_grosze: int) -> int:
    """Wkład zapisu do salda konta: `Wn` na plus, `Ma` na minus.

    To samo wyrażenie, którym liczona jest równość Wn = Ma i saldo konta
    w księdze głównej. Jedna definicja, bo kierunek rozliczenia i
    kierunek salda MUSZĄ znaczyć to samo — inaczej rozrachunek zdjęty w
    tym module nie zszedłby z salda w księdze."""
    return kwota_grosze if strona == "Wn" else -kwota_grosze


# ---------------------------------------------------------------------
# Konta rozrachunkowe z analityką po NIP-ie
# ---------------------------------------------------------------------


_ZNAKI_POZA_KLUCZEM = re.compile(r"[^0-9A-Z]")


def _klucz_kontrahenta(nip: str) -> str:
    """Identyfikator kontrahenta w tej samej postaci, co `uslugi.dokumenty._nip_w_zapisie`:
    wielkie litery i cyfry, bez przedrostka PL. Każdy inny znak (spacja, kreska, kropka)
    wypada, bo kropka w numerze konta byłaby poziomem analityki.

    Litery kraju zostają. `CZ12345678` i `12345678` to dwa różne podmioty;
    wycięcie liter zrobiłoby z nich jedno konto.
    """
    czysty = _ZNAKI_POZA_KLUCZEM.sub("", nip.upper())
    if czysty.startswith("PL"):
        czysty = czysty[2:]
    return czysty


def _klucz_stary(nip: str) -> str:
    """Klucz z zapisów sprzed rozróżnienia liter: same cyfry. Konta założone wtedy mają
    ten klucz, więc `200.12345678` może należeć do `12345678`, `CZ12345678` albo `U12345678`.
    Nie przenumerowujemy ich: program rozstrzyga takie konto po fakturze (`_klucz_podmiotu_zapisu`).
    """
    return "".join(znak for znak in _klucz_kontrahenta(nip) if znak.isdigit())


def numer_analityczny(konto_syntetyczne: str, nip: str) -> str:
    """Numer konta analitycznego kontrahenta: `200.1122003017`.

    Klucz idzie przez `_klucz_kontrahenta`, bo dokładnie tym kluczem jest
    kluczowany `kontrahenci_cache` (migracja 0010). Gdyby ten moduł
    normalizował NIP inaczej niż kartoteka kontrahentów, analityka
    rozrachunków przestałaby się z nią schodzić i ten sam kontrahent miałby
    dwa konta.
    """
    klucz = _klucz_kontrahenta(nip)
    if not any(znak.isdigit() for znak in klucz):
        raise KsiegiError(
            f"„{nip}” nie zawiera ani jednej cyfry, więc nie jest identyfikatorem "
            "kontrahenta. Analityka rozrachunków jest kluczowana NIP-em kontrahenta — "
            "bez niego konto nie wskazuje, kto jest dłużnikiem.",
            kod="ksiegi.nip_bez_cyfr",
        )
    return f"{konto_syntetyczne.strip()}.{klucz}"


def _nadrzedne_rozrachunkowe(conn: sqlite3.Connection, konto_syntetyczne: str) -> plan_kont.Konto:
    """Konto syntetyczne, pod którym wisi analityka rozrachunku — albo odmowa.

    Jedno miejsce odmów dla zakładania konta kontrahenta: `zapewnij_konto_rozrachunkowe` i
    `sprawdz_konto_rozrachunkowe` (pre-walidacja przed numerem faktury) wołają tę samą funkcję.
    """
    _ustaw_row_factory(conn)
    nadrzedne = plan_kont.konto(conn, konto_syntetyczne.strip())
    if nadrzedne is None:
        raise KsiegiError(
            f"W planie kont nie ma konta syntetycznego „{konto_syntetyczne}”. "
            "Analityka rozrachunków wisi pod kontem syntetycznym — załóż je "
            "albo zasiej wzorcowy plan kont.", kod="ksiegi.konto_nieznane"
        )
    if nadrzedne.zespol != ZESPOL_ROZRACHUNKOW:
        raise KsiegiError(
            f"Konto „{nadrzedne.numer}” należy do zespołu {nadrzedne.zespol}, "
            f"a rozrachunki mieszkają w zespole {ZESPOL_ROZRACHUNKOW}. "
            "Analityka po NIP-ie pod kontem kosztowym albo bankowym nie jest "
            "rozrachunkiem.", kod="ksiegi.zapis_nie_rozrachunkowy"
        )
    return nadrzedne


def sprawdz_konto_rozrachunkowe(
    conn: sqlite3.Connection,
    *,
    nip: str,
    konto_syntetyczne: str = KONTO_ODBIORCY,
) -> str:
    """Odmowy zakładania konta analitycznego kontrahenta, BEZ zapisu. Zwraca numer, który
    `zapewnij_konto_rozrachunkowe` założy. Wołane przed numerem faktury, żeby odmowa
    nie zapadła po rezerwacji numeru i wysyłce do KSeF."""
    nadrzedne = _nadrzedne_rozrachunkowe(conn, konto_syntetyczne)
    return numer_analityczny(nadrzedne.numer, nip)


def zapewnij_konto_rozrachunkowe(
    conn: sqlite3.Connection,
    *,
    nip: str,
    obowiazuje_od: date,
    konto_syntetyczne: str = KONTO_ODBIORCY,
    nazwa: str | None = None,
) -> str:
    """Zwraca numer konta analitycznego kontrahenta, zakładając je, gdy
    go jeszcze nie ma. Idempotentna.

    Nazwę bierze z argumentu, a gdy go nie ma — z kartoteki kontrahentów
    (`kontrahenci_cache`). Gdy i tam pusto, nazwą zostaje sam NIP: konto
    bez nazwy jest w tym schemacie niedopuszczalne, a nazwa zmyślona
    („Kontrahent nr 7") byłaby wartością zastępczą wstawioną za dane,
    których program nie ma.

    Rodzaj i typ salda konta analitycznego dziedziczy po syntetycznym —
    analityka pod kontem rozrachunkowym jest tym samym rodzajem konta co
    ono, a wybór inny niż dziedziczenie byłby wyborem bez przesłanki.
    """
    nadrzedne = _nadrzedne_rozrachunkowe(conn, konto_syntetyczne)
    numer = numer_analityczny(nadrzedne.numer, nip)
    istniejace = plan_kont.konto(conn, numer)
    if istniejace is not None:
        if istniejace.obowiazuje_od > obowiazuje_od:
            _cofnij_poczatek_konta(conn, numer, nadrzedne.obowiazuje_od)
        return numer

    if nazwa is None:
        wiersz = conn.execute(
            "SELECT nazwa FROM kontrahenci_cache WHERE nip = ?",
            (numer.rpartition(".")[2],),
        ).fetchone()
        if wiersz is not None and wiersz["nazwa"]:
            nazwa = str(wiersz["nazwa"])
    etykieta = (nazwa or "").strip() or numer.rpartition(".")[2]

    plan_kont.dodaj_konto(
        conn,
        numer=numer,
        nazwa=etykieta,
        rodzaj=nadrzedne.rodzaj,
        typ_salda=nadrzedne.typ_salda,
        obowiazuje_od=nadrzedne.obowiazuje_od,
    )
    return numer


def _cofnij_poczatek_konta(conn: sqlite3.Connection, numer: str, od: date) -> None:
    """Konto analityczne obowiązuje od początku konta nadrzędnego, a nie od pierwszej faktury kontrahenta.
    Konto założone później odmawiałoby wcześniejszemu dekretowi, więc jego początek wraca do `od`. Zmiana idzie
    do dziennika zdarzeń z datą przed i po."""
    with transakcja(conn):
        przed = plan_kont.konto(conn, numer)
        if przed is None:
            raise KsiegiError(f"W planie kont nie ma konta „{numer}”.", kod="ksiegi.konto_nieznane")
        cur = conn.execute("SELECT id FROM konto WHERE numer = ?", (numer,))
        konto_id = int(cur.fetchone()[0])
        conn.execute("UPDATE konto SET obowiazuje_od = ? WHERE numer = ?", (od.isoformat(), numer))
        core_dziennik.zapisz(
            conn,
            operacja="zmiana_poczatku_konta",
            encja="konto",
            encja_id=konto_id,
            dane_przed={"numer": numer, "obowiazuje_od": przed.obowiazuje_od.isoformat()},
            dane_po={"numer": numer, "obowiazuje_od": od.isoformat()},
        )


# ---------------------------------------------------------------------
# Rozrachunek: otwarcie i odczyt
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class Rozrachunek:
    """Jedna pozycja rozrachunkowa — jeden zapis, który ją otworzył.

    `kwota` i `rozliczono` są WIELKOŚCIAMI (bez znaku); kierunek niesie
    `rodzaj`. Znak byłby tu trzecią, zbędną reprezentacją tej samej
    informacji — a przy stornie czerwonym rozjechałby się z rodzajem."""

    id: int
    zapis_id: int
    dekret_id: int
    #: Ciągły numer w dzienniku okresu; `None` dla bilansu otwarcia.
    numer_dekretu: int | None
    konto_numer: str
    kontrahent_nip: str
    rodzaj: RodzajRozrachunku
    data_operacji: date
    termin: date
    kwota: Decimal
    rozliczono: Decimal
    opis: str

    @property
    def pozostalo(self) -> Decimal:
        return self.kwota - self.rozliczono

    @property
    def rozliczony(self) -> bool:
        return self.pozostalo == 0

    def dni_po_terminie(self, na_dzien: date) -> int:
        """Dni po terminie na wskazany dzień. Zero dla rozrachunku
        nieprzeterminowanego — liczba UJEMNA byłaby „dniami do terminu",
        czyli inną wielkością pod tą samą nazwą."""
        return max((na_dzien - self.termin).days, 0)


def _zapis(conn: sqlite3.Connection, zapis_id: int) -> sqlite3.Row:
    _ustaw_row_factory(conn)
    wiersz = conn.execute(
        """
        SELECT z.*, d.status AS status_dekretu, d.data_operacji AS data_operacji
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
         WHERE z.id = ?
        """,
        (zapis_id,),
    ).fetchone()
    if wiersz is None:
        raise KsiegiError(f"Nie ma zapisu o identyfikatorze {zapis_id}.", kod="ksiegi.zapis_nieznany")
    return wiersz


def _wymagaj_zapis_rozrachunkowy(conn: sqlite3.Connection, zapis_id: int) -> sqlite3.Row:
    """Zapis zdatny do rozrachunku: konto analityczne zespołu 2, dekret w
    księgach. Oba warunki mają OSOBNE komunikaty, bo naprawia się je
    zupełnie inaczej."""
    wiersz = _zapis(conn, zapis_id)
    numer = str(wiersz["konto_numer"])
    konto = plan_kont.konto(conn, numer)
    if konto is None or konto.zespol != ZESPOL_ROZRACHUNKOW or "." not in numer:
        raise KsiegiError(
            f"Zapis {zapis_id} stoi na koncie „{numer}”, a rozrachunek otwiera "
            f"się wyłącznie na koncie analitycznym zespołu "
            f"{ZESPOL_ROZRACHUNKOW} (np. „200.1122003017”). Konto syntetyczne "
            "bez analityki nie wskazuje kontrahenta, a konto spoza zespołu 2 "
            "nie jest kontem rozrachunkowym.", kod="ksiegi.zapis_nie_rozrachunkowy"
        )
    if str(wiersz["status_dekretu"]) not in STATUSY_W_KSIEGACH:
        raise KsiegiError(
            f"Zapis {zapis_id} należy do dekretu o statusie "
            f"„{wiersz['status_dekretu']}”. Dekret roboczy wolno poprawić i "
            "skasować, więc rozrachunek na nim byłby należnością, której "
            "księgi jeszcze nie widzą — zatwierdź dekret najpierw.", kod="ksiegi.zapis_poza_ksiegami"
        )
    return wiersz


def otworz_rozrachunek(
    conn: sqlite3.Connection, *, zapis_id: int, termin: date
) -> int:
    """Nazywa zapis rozrachunkiem i dopisuje mu termin płatności.

    Nie tworzy ŻADNEGO zapisu w księgach i nie zmienia ani jednej kwoty —
    kwota, konto, strona i data operacji rozrachunku są kwotą, kontem,
    stroną i datą tego zapisu. Jedyny nowy fakt to termin.
    """
    with transakcja(conn):
        wiersz = _wymagaj_zapis_rozrachunkowy(conn, zapis_id)
        data_operacji = date.fromisoformat(str(wiersz["data_operacji"]))
        if termin < data_operacji:
            raise ValueError(
                f"Termin płatności ({termin.isoformat()}) jest wcześniejszy niż "
                f"data operacji ({data_operacji.isoformat()}) — dług byłby "
                "wymagalny, zanim powstał. Przy zapłacie z góry termin równa "
                "się dacie operacji."
            )
        istniejacy = conn.execute(
            "SELECT id FROM rozrachunek WHERE zapis_id = ?", (zapis_id,)
        ).fetchone()
        if istniejacy is not None:
            raise KsiegiError(
                f"Na zapisie {zapis_id} jest już rozrachunek "
                f"(id={istniejacy['id']}). Dwa rozrachunki na jednym zapisie "
                "znaczyłyby, że ta sama kwota jest winna dwa razy.", kod="ksiegi.rozrachunek_juz_otwarty"
            )
        if _wykorzystano_z_zapisu(conn, zapis_id) > 0:
            raise KsiegiError(
                f"Zapis {zapis_id} jest już częściowo rozliczony, więc nie może być nowym długiem. Otwarcie "
                "rozrachunku na nim policzyłoby tę samą wpłatę drugi raz. Zrób tak: stornuj dekret wpłaty, "
                "zaksięguj go dwoma zapisami na koncie rozrachunkowym (kwota faktury i nadwyżka), a potem otwórz "
                "rozrachunek na nadwyżce.",
                kod="ksiegi.rozrachunek_zapis_zuzyty",
            )
        cur = conn.execute(
            "INSERT INTO rozrachunek (zapis_id, termin) VALUES (?, ?)",
            (zapis_id, termin.isoformat()),
        )
        rozrachunek_id = db.wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="otwarcie_rozrachunku",
            encja="rozrachunek",
            encja_id=rozrachunek_id,
            dane_po={
                "zapis_id": zapis_id,
                "konto_numer": str(wiersz["konto_numer"]),
                "termin": termin.isoformat(),
                "kwota": str(z_groszy(abs(int(wiersz["kwota_grosze"])))),
            },
        )
    return rozrachunek_id


#: Granica rozliczeń, gdy pytanie nie dotyczy konkretnego dnia: każde rozliczenie się liczy.
_BEZ_GRANICY_ROZLICZEN = "9999-12-31"


def _granica_rozliczen(na_dzien: date | None) -> str:
    """Rozliczenie dekretem datowanym PO `na_dzien` nie zdejmuje rozrachunku widzianego na
    ten dzień. Bez tego zapłata z lutego zamykałaby fakturę ze stycznia także w zestawieniu
    na 31.01, a saldo konta na 31.01 jej nie zna."""
    return _BEZ_GRANICY_ROZLICZEN if na_dzien is None else na_dzien.isoformat()


def _select_rozrachunkow(numer_dekretu: str, join_numeru: str) -> str:
    """SELECT rozrachunku. `numer_dekretu` to wyrażenie na numer z dziennika, a `join_numeru` to złączenie, które
    go niesie (pusty string, gdy wołający go nie czyta, np. suma salda, i wtedy numer to `NULL`)."""
    return f"""
    SELECT
        r.id                AS id,
        r.zapis_id          AS zapis_id,
        r.termin            AS termin,
        z.konto_numer       AS konto_numer,
        z.strona            AS strona,
        z.kwota_grosze      AS kwota_grosze,
        z.opis              AS opis_zapisu,
        d.id                AS dekret_id,
        {numer_dekretu} AS numer_dekretu,
        d.data_operacji     AS data_operacji,
        d.opis              AS opis_dekretu,
        COALESCE((
            SELECT SUM(rr.kwota_grosze)
              FROM rozliczenie_rozrachunku AS rr
              JOIN zapis AS zr  ON zr.id = rr.zapis_id
              JOIN dekret AS dr ON dr.id = zr.dekret_id
             WHERE rr.rozrachunek_id = r.id
               AND dr.data_operacji <= ?
        ), 0)               AS rozliczono_g
      FROM rozrachunek AS r
      JOIN zapis AS z  ON z.id = r.zapis_id
      JOIN dekret AS d ON d.id = z.dekret_id
      {join_numeru}
     WHERE d.status IN ({_STATUSY_SQL})
"""


_SQL_ROZRACHUNKI = _select_rozrachunkow("nr_d.nr", nr_w_dzienniku_join("d"))
#: Ten sam SELECT bez numeru z dziennika: suma otwartych rozrachunków go nie czyta, więc bez złączenia.
_SQL_ROZRACHUNKI_BEZ_NUMERU = _select_rozrachunkow("NULL", "")


def _rozrachunek_z_wiersza(wiersz: sqlite3.Row) -> Rozrachunek:
    kwota_grosze = int(wiersz["kwota_grosze"])
    wklad = _wklad(str(wiersz["strona"]), kwota_grosze)
    rodzaj: RodzajRozrachunku = "naleznosc" if wklad > 0 else "zobowiazanie"
    opis = wiersz["opis_zapisu"] or wiersz["opis_dekretu"]
    return Rozrachunek(
        id=int(wiersz["id"]),
        zapis_id=int(wiersz["zapis_id"]),
        dekret_id=int(wiersz["dekret_id"]),
        numer_dekretu=None if wiersz["numer_dekretu"] is None else int(wiersz["numer_dekretu"]),
        konto_numer=str(wiersz["konto_numer"]),
        kontrahent_nip=str(wiersz["konto_numer"]).rpartition(".")[2],
        rodzaj=rodzaj,
        data_operacji=date.fromisoformat(str(wiersz["data_operacji"])),
        termin=date.fromisoformat(str(wiersz["termin"])),
        kwota=z_groszy(abs(kwota_grosze)),
        rozliczono=z_groszy(int(wiersz["rozliczono_g"])),
        opis=str(opis),
    )


_TABELE_PODMIOTU_FAKTURY: dict[str, tuple[str, str]] = {
    "faktura_sprzedazy": ("faktura_sprzedazy", "nabywca_nip"),
    "faktura_zakupu": ("faktura_zakupu", "sprzedawca_nip"),
}


def _faktura_zapisu(conn: sqlite3.Connection, zapis_id: int) -> tuple[str, int] | None:
    """(rodzaj, id) faktury, której dekret stoi za tym zapisem, albo `None`, gdy dekret faktury nie ma."""
    wiersz = conn.execute(
        """
        SELECT dok.encja_typ, dok.encja_id
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
          JOIN dokument AS dok ON dok.id = d.dokument_id
         WHERE z.id = ?
        """,
        (zapis_id,),
    ).fetchone()
    if wiersz is None or str(wiersz[0]) not in _TABELE_PODMIOTU_FAKTURY:
        return None
    return str(wiersz[0]), int(wiersz[1])


def _klucz_podmiotu_zapisu(conn: sqlite3.Connection, zapis_id: int) -> str | None:
    """Klucz kontrahenta z faktury, której dekret stoi za tym zapisem, albo `None`, gdy takiej
    faktury nie ma (bilans otwarcia, dekret ręczny). Tylko faktura mówi, czyje jest konto w starej postaci."""
    faktura = _faktura_zapisu(conn, zapis_id)
    if faktura is None:
        return None
    tabela, kolumna = _TABELE_PODMIOTU_FAKTURY[faktura[0]]
    nip = conn.execute(
        f"SELECT {kolumna} FROM {tabela} WHERE id = ?",  # noqa: S608 — nazwy ze stałych
        (faktura[1],),
    ).fetchone()
    if nip is None or not nip[0]:
        return None
    return _klucz_kontrahenta(str(nip[0])) or None


def _pasuje_do_nip(conn: sqlite3.Connection, rozrachunek: Rozrachunek, nip: str) -> bool:
    """Czy konto rozrachunku należy do kontrahenta `nip`.

    Konto w nowej postaci (z literą) jest jednoznaczne. Konto z samymi cyframi może należeć do
    innego podmiotu o tych samych cyfrach (`12345678`, `CZ12345678`, `U12345678` dawały jedno konto),
    więc gdy faktura mówi, czyj jest dekret, decyduje ona. Bez faktury konto z cyframi zostaje przy
    kontrahencie o takim samym kluczu, a konto w starej postaci dla nipu z literą nie przechodzi."""
    klucz = _klucz_kontrahenta(nip)
    konto_klucz = rozrachunek.kontrahent_nip
    if konto_klucz not in (klucz, _klucz_stary(nip)):
        return False
    podmiot = _klucz_podmiotu_zapisu(conn, rozrachunek.zapis_id)
    if konto_klucz == klucz:
        if not konto_klucz.isdigit():
            return True
        return podmiot is None or podmiot == klucz
    return podmiot == klucz


def rozrachunki(
    conn: sqlite3.Connection,
    *,
    na_dzien: date | None = None,
    nip: str | None = None,
    rodzaj: RodzajRozrachunku | None = None,
    konto_syntetyczne: str | None = None,
    tylko_otwarte: bool = False,
) -> list[Rozrachunek]:
    """Rozrachunki spełniające filtry, w porządku terminów.

    `na_dzien` obcina po DACIE OPERACJI, nie po terminie: pytanie „jakie
    rozrachunki mam na dzień X" dotyczy tego, co do dnia X zaksięgowano,
    a nie tego, co do dnia X było wymagalne. Rozrachunek z terminem w
    przyszłości jest na ten dzień otwarty i musi być widoczny, bo inaczej
    suma otwartych rozrachunków przestałaby się zgadzać z saldem konta.

    `tylko_otwarte` filtruje po ROZLICZENIU, a nie po terminie —
    rozrachunek zapłacony w terminie jest zamknięty, a niezapłacony po
    terminie wciąż otwarty.

    Z `na_dzien` rozliczenia liczą się tylko te, których zapis rozliczający
    ma datę operacji nie późniejszą niż ten dzień. Zapłata po dniu bilansowym
    nie zdejmuje zobowiązania ze stanu na ten dzień, więc rozliczony w pełni
    później rozrachunek jest na ten dzień otwarty i musi tak wyjść z filtra.
    """
    _ustaw_row_factory(conn)
    sql = _SQL_ROZRACHUNKI
    # Parametr granicy wiąże się pierwszy: podzapytanie o rozliczenia stoi w SELECT, przed WHERE.
    parametry: list[object] = [_granica_rozliczen(na_dzien), *STATUSY_W_KSIEGACH]
    if na_dzien is not None:
        sql += " AND d.data_operacji <= ?"
        parametry.append(na_dzien.isoformat())
    if nip is not None:
        # Konto w starej postaci (same cyfry) wpada do zbioru kandydatów; `_pasuje_do_nip` je rozstrzyga.
        sql += " AND (z.konto_numer LIKE ? OR z.konto_numer LIKE ?)"
        parametry.append(f"%.{_klucz_kontrahenta(nip)}")
        parametry.append(f"%.{_klucz_stary(nip)}")
    if konto_syntetyczne is not None:
        sql += " AND (z.konto_numer = ? OR z.konto_numer LIKE ?)"
        parametry.append(konto_syntetyczne)
        parametry.append(f"{konto_syntetyczne}.%")
    sql += " ORDER BY r.termin, r.id"

    wynik = [
        _rozrachunek_z_wiersza(w) for w in conn.execute(sql, tuple(parametry)).fetchall()
    ]
    if nip is not None:
        wynik = [r for r in wynik if _pasuje_do_nip(conn, r, nip)]
    if rodzaj is not None:
        wynik = [r for r in wynik if r.rodzaj == rodzaj]
    if tylko_otwarte:
        wynik = [r for r in wynik if not r.rozliczony]
    return wynik


def rozrachunek(conn: sqlite3.Connection, rozrachunek_id: int) -> Rozrachunek:
    """Rozrachunek wskazany identyfikatorem — albo odmowa.

    Odmowa, a nie `None`, z tego samego powodu, co w `model.okres_po_id`:
    każdy wołający i tak musiałby odmówić, a `None` odracza tę odmowę do
    miejsca, w którym gorzej widać, o który rozrachunek chodziło."""
    _ustaw_row_factory(conn)
    wiersz = conn.execute(
        _SQL_ROZRACHUNKI + " AND r.id = ?",
        (_BEZ_GRANICY_ROZLICZEN, *STATUSY_W_KSIEGACH, rozrachunek_id),
    ).fetchone()
    if wiersz is None:
        raise KsiegiError(
            f"Nie ma rozrachunku o identyfikatorze {rozrachunek_id}.", kod="ksiegi.rozrachunek_nieznany"
        )
    return _rozrachunek_z_wiersza(wiersz)


# ---------------------------------------------------------------------
# Rozliczanie częściowe
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class Rozliczenie:
    """Ile którego rozrachunku zdjął który zapis — i czym to udowodniono.

    `wyciag_pozycja_id` jest DOWODEM zapłaty, nie jej warunkiem: `None`
    znaczy kompensatę, wpłatę gotówkową albo storno, czyli stan
    prawdziwy, a nie brak danych."""

    id: int
    rozrachunek_id: int
    zapis_id: int
    kwota: Decimal
    wyciag_pozycja_id: int | None


def waluta_dekretu(conn: sqlite3.Connection, dekret_id: int) -> str | None:
    """Waluta obca, w jakiej powstała faktura tego dekretu, albo `None` dla złotówek.

    Dekret zakupu w walucie zapisuje kwoty w złotych po kursie NBP (`dekret_kurs_waluty`,
    migracja 0178). Zobowiązanie z takiego dekretu jest w księgach w złotych, ale wartość
    w walucie zmienia się z kursem, więc różnica kursowa przy zapłacie i wycena na koniec
    roku (UoR art. 30 ust. 1) wymagają znajomości waluty.
    """
    wiersz = conn.execute(
        "SELECT waluta FROM dekret_kurs_waluty WHERE dekret_id = ?", (dekret_id,)
    ).fetchone()
    return None if wiersz is None else str(wiersz[0])


def _rozliczono_groszy(conn: sqlite3.Connection, rozrachunek_id: int) -> int:
    wiersz = conn.execute(
        """
        SELECT COALESCE(SUM(kwota_grosze), 0) AS suma
          FROM rozliczenie_rozrachunku
         WHERE rozrachunek_id = ?
        """,
        (rozrachunek_id,),
    ).fetchone()
    return int(wiersz[0])


def _wykorzystano_z_zapisu(conn: sqlite3.Connection, zapis_id: int) -> int:
    wiersz = conn.execute(
        """
        SELECT COALESCE(SUM(kwota_grosze), 0) AS suma
          FROM rozliczenie_rozrachunku
         WHERE zapis_id = ?
        """,
        (zapis_id,),
    ).fetchone()
    return int(wiersz[0])


def _roznica_kursowa_pozycji(conn: sqlite3.Connection, *, pozycja_id: int, zapis_id: int) -> int:
    """Grosze pozycji wyciągu, które poszły na różnice kursowe zaksięgowane osobnymi dekretami.

    Różnicę wskazuje dekret zapłaty (`dekret_roznicy_zaplaty`): tej, którą rozlicza teraz `zapis_id`, i każdej, która
    już zdjęła dług z tej pozycji. Zapłaty sprzed migracji 0437 mają ją tylko przy powiązaniu pozycji
    (`wyciag_pozycja_dekret_wplaty`). Dekret stornowany się nie liczy. Dekret różnicy ma dwa zapisy o tej samej
    kwocie (755 Wn i 130 Ma), więc wystarczy największy z nich."""
    wiersz = conn.execute(
        """
        SELECT COALESCE(SUM((SELECT MAX(z.kwota_grosze) FROM zapis AS z WHERE z.dekret_id = d.id)), 0)
          FROM dekret AS d
         WHERE d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL
           AND d.id IN (
                SELECT r.dekret_roznicy_id
                  FROM dekret_roznicy_zaplaty AS r
                  JOIN zapis AS zz ON zz.dekret_id = r.dekret_zaplaty_id
                 WHERE zz.id = ?
                    OR zz.id IN (SELECT zapis_id FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ?)
                UNION
                SELECT dekret_roznicy_id FROM wyciag_pozycja_dekret_wplaty
                 WHERE pozycja_id = ? AND dekret_roznicy_id IS NOT NULL
           )
        """,
        (zapis_id, pozycja_id, pozycja_id),
    ).fetchone()
    return int(wiersz[0])


def _limit_pozycji_wyciagu(
    conn: sqlite3.Connection,
    *,
    rozrachunek: Rozrachunek,
    pozycja_id: int,
    waluta_pozycji: str | None,
    roznica_g: int,
) -> tuple[int, int] | None:
    """Grosze, które pozycja wyciągu może zdjąć z tego rozrachunku: `(limit, już użyte)`, albo `None` dla
    pozycji w walucie obcej.

    Odmawia przed zapisem, gdy pozycji nie ma, jej kierunek nie zgadza się z rozrachunkiem (wpłata to kwota
    dodatnia, zapłata ujemna), pozycja jest przypisana do innej faktury albo przydział nie jest tą fakturą.

    Limit w złotych to kwota pozycji minus `roznica_g`: część wpłaty, która poszła na różnicę kursową (osobny
    dekret), nie zdejmuje długu, więc nie może go zdjąć drugi raz z tej samej pozycji. Pozycja bez przypisania nie ma
    faktury do porównania, więc liczy się tylko jej łączne użycie. Przydział i pozycja przypisana wprost
    limitują się do tej jednej faktury.

    Pozycja w walucie innej niż PLN ma kwotę w swojej walucie, a rozrachunek w złotych, więc kwot się nie
    porównuje. Pilnuje się wtedy tylko, żeby pozycja nie zdjęła długu dwóch rozrachunków.
    """
    wiersz = conn.execute(
        "SELECT kwota, faktura_sprzedazy_id, faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?",
        (pozycja_id,),
    ).fetchone()
    if wiersz is None:
        raise KsiegiError(
            f"Nie ma pozycji wyciągu o identyfikatorze {pozycja_id}, więc nie ma czym rozliczyć "
            f"rozrachunku {rozrachunek.id}.",
            kod="ksiegi.pozycja_nieznana",
        )
    kwota = Decimal(str(wiersz[0]))
    naleznosc = rozrachunek.rodzaj == "naleznosc"
    if kwota == 0 or (kwota > 0) != naleznosc:
        raise KsiegiError(
            f"Pozycja wyciągu {pozycja_id} ma kwotę {kwota} zł, a rozrachunek {rozrachunek.id} to "
            f"{'należność' if naleznosc else 'zobowiązanie'}. Wpłata to kwota dodatnia, zapłata ujemna, "
            "więc ta pozycja nie zdejmuje długu tego kierunku.",
            kod="ksiegi.pozycja_zly_kierunek",
        )

    faktura = _faktura_zapisu(conn, rozrachunek.zapis_id)
    przydzialy = conn.execute(
        "SELECT faktura_sprzedazy_id, kwota_grosze FROM wyciag_pozycja_przypisanie WHERE pozycja_id = ?",
        (pozycja_id,),
    ).fetchall()
    przydzialy_zakupu = conn.execute(
        "SELECT faktura_zakupu_id, kwota_grosze FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ?",
        (pozycja_id,),
    ).fetchall()
    przydzialy_faktur: dict[tuple[str, int], int] = {("faktura_sprzedazy", int(p[0])): int(p[1]) for p in przydzialy}
    przydzialy_faktur.update({("faktura_zakupu", int(p[0])): int(p[1]) for p in przydzialy_zakupu})
    przypisane: set[tuple[str, int]] = set(przydzialy_faktur)
    if wiersz[1] is not None:
        przypisane.add(("faktura_sprzedazy", int(wiersz[1])))
    if wiersz[2] is not None:
        przypisane.add(("faktura_zakupu", int(wiersz[2])))
    if przypisane and faktura not in przypisane:
        wskazane = ", ".join(f"{rodzaj} {id_}" for rodzaj, id_ in sorted(przypisane))
        cel = "dekretu bez faktury" if faktura is None else f"{faktura[0]} {faktura[1]}"
        raise KsiegiError(
            f"Pozycja wyciągu {pozycja_id} jest przypisana do: {wskazane}, a rozrachunek "
            f"{rozrachunek.id} należy do: {cel}. Rozliczenie zdjęłoby dług, którego ta wpłata nie dotyczy.",
            kod="ksiegi.pozycja_inna_faktura",
        )

    if waluta_pozycji != "PLN":
        # Kwota pozycji jest w walucie rachunku, a rozrachunek w złotych: porównanie byłoby porównaniem różnych
        # jednostek. Pilnuje się tylko, żeby ta sama pozycja nie zdjąła długu dwóch rozrachunków.
        inny = conn.execute(
            "SELECT 1 FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ? AND rozrachunek_id <> ? LIMIT 1",
            (pozycja_id, rozrachunek.id),
        ).fetchone()
        if inny is not None:
            raise KsiegiError(
                f"Pozycja wyciągu {pozycja_id} w walucie {waluta_pozycji or 'nieznanej'} już zdjęła dług z innego rozrachunku. "
                "Jej kwoty nie da się porównać z rozrachunkiem w złotych, więc program nie zgaduje, która część "
                "pozycji zdjęłaby dług drugi raz.",
                kod="ksiegi.pozycja_uzyta_gdzie_indziej",
            )
        return None
    przydzial = None if faktura is None else przydzialy_faktur.get(faktura)
    if przydzial is not None and faktura is not None:
        uzyte = rozliczone_z_pozycji(
            conn, pozycja_id=pozycja_id, encja_typ=faktura[0], faktura_id=faktura[1]
        )
        return przydzial - roznica_g, uzyte
    uzyte = int(
        conn.execute(
            "SELECT COALESCE(SUM(kwota_grosze), 0) FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ?",
            (pozycja_id,),
        ).fetchone()[0]
    )
    return na_grosze(abs(kwota)) - roznica_g, uzyte


def zapis_z_dekretu_storna(conn: sqlite3.Connection, zapis_id: int) -> bool:
    """Czy zapis należy do dekretu storna. Ręczne rozliczenie go nie przyjmuje: domknięcie rozrachunku zapisem storna
    robi `stornuj_dekret` razem z dekretem, a drugie zdjęcie tego samego długu zaniżyłoby saldo."""
    return (
        conn.execute(
            "SELECT 1 FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id "
            "WHERE z.id = ? AND d.storno_do_dekretu_id IS NOT NULL",
            (zapis_id,),
        ).fetchone()
        is not None
    )


def rozlicz(
    conn: sqlite3.Connection,
    *,
    rozrachunek_id: int,
    zapis_id: int,
    kwota: Decimal | None = None,
    wyciag_pozycja_id: int | None = None,
    waluta_pozycji: str | None = None,
) -> int:
    """Zdejmuje z rozrachunku część albo całość jego kwoty.

    `kwota=None` znaczy „ile się da": mniejszą z dwóch wielkości —
    tego, co z rozrachunku pozostało, i tego, co z zapisu rozliczającego
    jeszcze niewykorzystane. To jest domyślnik BEZPIECZNY, bo nie zgaduje
    intencji, tylko liczy jedyną kwotę, która nie łamie żadnej z dwóch
    nierówności; przy wpłacie równej fakturze daje rozliczenie pełne,
    przy wpłacie częściowej — częściowe.

    `wyciag_pozycja_id` wiąże rozliczenie z pozycją wyciągu, która je dowodzi. Różnice kursowe
    zaksięgowane osobnymi dekretami z zapłat tej pozycji zmniejszają jej limit; czyta się je z ksiąg, więc każde
    kolejne rozliczenie tą samą pozycją widzi ten sam limit.
    `waluta_pozycji` to waluta rachunku pozycji. Tylko `"PLN"` pozwala porównać kwotę pozycji z rozrachunkiem w złotych;
    każda inna waluta, także nieznana (`None`), pilnuje tylko tego, żeby pozycja nie zdjęła długu dwóch rozrachunków.

    Odmowa pada TUTAJ, przed jakimkolwiek `INSERT`-em, z komunikatem
    mówiącym ILE brakuje. Te same dwie nierówności pilnują wyzwalacze
    migracji 0034 — i to nie jest duplikat, tylko drugi poziom: wyzwalacz
    widzi ręczny SQL, ale mówi jednym zdaniem.
    """
    with transakcja(conn):
        docelowy = rozrachunek(conn, rozrachunek_id)
        roznica_g = (
            0
            if wyciag_pozycja_id is None
            else _roznica_kursowa_pozycji(conn, pozycja_id=wyciag_pozycja_id, zapis_id=zapis_id)
        )
        limit_pozycji = (
            None
            if wyciag_pozycja_id is None
            else _limit_pozycji_wyciagu(
                conn,
                rozrachunek=docelowy,
                pozycja_id=wyciag_pozycja_id,
                waluta_pozycji=waluta_pozycji,
                roznica_g=roznica_g,
            )
        )
        wiersz_zapisu = _zapis(conn, zapis_id)
        if str(wiersz_zapisu["status_dekretu"]) == "stornowany":
            # Storno wycofało wpłatę: jej dekret został stornowany, a zapis nie zdejmuje już długu.
            raise KsiegiError(
                f"Zapis {zapis_id} należy do dekretu stornowanego: wpłata została wycofana stornem "
                f"i nie zdejmuje już długu z rozrachunku {rozrachunek_id}. Wybierz zapis z dekretu "
                "zatwierdzonego z listy zapisów do rozliczenia.", kod="ksiegi.zapis_stornowany"
            )
        if str(wiersz_zapisu["status_dekretu"]) not in STATUSY_W_KSIEGACH:
            raise KsiegiError(
                f"Zapis {zapis_id} należy do dekretu o statusie "
                f"„{wiersz_zapisu['status_dekretu']}”. Wpłata zaksięgowana "
                "dekretem roboczym jeszcze nie weszła do ksiąg, więc nie może "
                "niczego z nich zdjąć.", kod="ksiegi.zapis_poza_ksiegami"
            )

        if conn.execute(
            "SELECT 1 FROM zapis AS z WHERE z.id = ? AND EXISTS ("
            "SELECT 1 FROM wycena_zobowiazania AS w WHERE z.dekret_id IN (w.dekret_wyceny_id, w.dekret_odwrocenia_id))",
            (zapis_id,),
        ).fetchone() is not None:
            raise KsiegiError(
                f"Zapis {zapis_id} to ruch wyceny zobowiązania w walucie: różnica kursowa na dzień bilansowy albo "
                "jej odwrócenie. Wycena przelicza dług, a nie spłaca go, więc tego zapisu nie da się rozliczyć "
                "z rozrachunku.", kod="ksiegi.zapis_wyceny"
            )
        wiersz_otwarcia = _zapis(conn, docelowy.zapis_id)
        wklad_otwarcia = _wklad(
            str(wiersz_otwarcia["strona"]), int(wiersz_otwarcia["kwota_grosze"])
        )
        wklad_zapisu = _wklad(
            str(wiersz_zapisu["strona"]), int(wiersz_zapisu["kwota_grosze"])
        )
        if str(wiersz_zapisu["konto_numer"]) != docelowy.konto_numer:
            raise KsiegiError(
                f"Zapis {zapis_id} stoi na koncie "
                f"„{wiersz_zapisu['konto_numer']}”, a rozrachunek "
                f"{rozrachunek_id} na „{docelowy.konto_numer}”. Zapis z innego "
                "konta nie zdejmuje tego długu — zdejmuje inny.", kod="ksiegi.rozliczenie_niespojne"
            )
        if wklad_otwarcia * wklad_zapisu >= 0:
            raise KsiegiError(
                f"Zapis {zapis_id} działa w tę samą stronę co zapis "
                f"otwierający rozrachunek {rozrachunek_id} — nie zdejmuje "
                "długu, tylko go podwaja. Rozliczeniem jest wpłata po "
                "przeciwnej stronie albo storno czerwone (kwota ujemna po tej "
                "samej stronie).", kod="ksiegi.rozliczenie_niespojne"
            )

        pozostalo_g = abs(wklad_otwarcia) - _rozliczono_groszy(conn, rozrachunek_id)
        wolne_z_zapisu_g = abs(wklad_zapisu) - _wykorzystano_z_zapisu(conn, zapis_id)
        kwota_g = (
            min(pozostalo_g, wolne_z_zapisu_g) if kwota is None else na_grosze(kwota)
        )

        if kwota_g <= 0:
            raise KsiegiError(
                f"Nie ma czego rozliczyć: z rozrachunku {rozrachunek_id} "
                f"pozostało {z_groszy(pozostalo_g)}, a z zapisu {zapis_id} "
                f"niewykorzystane {z_groszy(wolne_z_zapisu_g)}. Kwota "
                "rozliczenia musi być dodatnia — kierunek zdejmowania długu "
                "wynika ze stron obu zapisów, nie ze znaku tej liczby.", kod="ksiegi.rozliczenie_nadmiarowe"
            )
        if kwota_g > pozostalo_g:
            raise KsiegiError(
                f"Rozliczenie {z_groszy(kwota_g)} przekracza to, co z "
                f"rozrachunku {rozrachunek_id} pozostało "
                f"({z_groszy(pozostalo_g)}) o "
                f"{z_groszy(kwota_g - pozostalo_g)}. Rozrachunek rozliczony "
                "ponad swoją kwotę pokazałby ujemne „pozostało”. Nadwyżkę wpłaty trzeba zaksięgować osobno: "
                "stornuj dekret wpłaty, zaksięguj go dwoma zapisami na koncie rozrachunkowym (kwota faktury i nadwyżka), "
                "a potem otwórz rozrachunek na nadwyżce.", kod="ksiegi.rozliczenie_nadmiarowe"
            )
        if kwota_g > wolne_z_zapisu_g:
            raise KsiegiError(
                f"Rozliczenie {z_groszy(kwota_g)} przekracza to, co z zapisu "
                f"{zapis_id} zostało niewykorzystane "
                f"({z_groszy(wolne_z_zapisu_g)}) o "
                f"{z_groszy(kwota_g - wolne_z_zapisu_g)}. Jedna wpłata nie "
                "domyka kilku faktur po tyle samo każda — suma otwartych "
                "rozrachunków przestałaby się zgadzać z saldem konta.", kod="ksiegi.rozliczenie_nadmiarowe"
            )

        if limit_pozycji is not None:
            limit_g, uzyte_g = limit_pozycji
            if kwota_g > limit_g - uzyte_g:
                raise KsiegiError(
                    f"Pozycja wyciągu {wyciag_pozycja_id} może zdjąć z długu najwyżej {z_groszy(limit_g)} zł "
                    f"(po odjęciu różnicy kursowej {z_groszy(roznica_g)} zł), z czego {z_groszy(uzyte_g)} zł już "
                    f"rozliczono. Rozliczenie {z_groszy(kwota_g)} zł przekroczyłoby tę pozycję.",
                    kod="ksiegi.pozycja_wyciagu_wyczerpana",
                )

        cur = conn.execute(
            """
            INSERT INTO rozliczenie_rozrachunku
                (rozrachunek_id, zapis_id, kwota_grosze, wyciag_pozycja_id)
            VALUES (?, ?, ?, ?)
            """,
            (rozrachunek_id, zapis_id, kwota_g, wyciag_pozycja_id),
        )
        rozliczenie_id = db.wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="rozliczenie_rozrachunku",
            encja="rozliczenie_rozrachunku",
            encja_id=rozliczenie_id,
            dane_po={
                "rozrachunek_id": rozrachunek_id,
                "zapis_id": zapis_id,
                "kwota": str(z_groszy(kwota_g)),
                "wyciag_pozycja_id": wyciag_pozycja_id,
                "pozostalo_po": str(z_groszy(pozostalo_g - kwota_g)),
            },
        )
    return rozliczenie_id


def _blokada_ulgi_przy_cofnieciu(conn: sqlite3.Connection, rozrachunek_id: int, rozliczenie_id: int) -> str | None:
    """Powód odmowy cofnięcia wpłaty, gdy wpłata weszła do ulgi z art. 18f, inaczej None.

    Wpłata przed wpisem 90. dnia należy do podstawy wpisu (saldo w chwili wpisu), więc jej cofnięcie zmieniłoby
    korektę: wpis 90. dnia blokuje wpłaty o id nie większym od granicy. Wpłata po wpisie nie wchodzi do wpisu,
    ma tylko własne odwrócenie (etap 'rozliczenie'). Odwrócenia liczą się narastająco po wpłatach, więc cofnięcie
    wpłaty blokuje odwrócenie tej wpłaty i każdej późniejszej. Wpłata po wpisie bez odwrócenia nie jest w żadnym
    wierszu ulgi i wolno ją cofnąć, także gdy wpis leży w zamkniętym roku. Wiersze odwrócenia sprzed migracji 0310
    nie mają `rozliczenie_id` i nie dotyczą wpłat nowszych niż granica (ich wpłaty są na granicy lub przed nią).
    """
    wpisy = conn.execute(
        """
        SELECT z.etap, z.roznica_id, z.granica_rozliczenia_id, z.rozliczenie_id, o.nazwa,
               o.status = 'zamkniety'
          FROM zly_dlug_cit AS z
          JOIN roznica_podatkowa AS rp ON rp.id = z.roznica_id
          JOIN okres_obrotowy AS o ON o.id = rp.okres_id
         WHERE z.rozrachunek_id = ?
         ORDER BY z.id
        """,
        (rozrachunek_id,),
    ).fetchall()
    # Każdy trafiony wpis: (roznica_id, nazwa okresu, czy okres zamknięty, czy to wpis 90. dnia).
    trafione: list[tuple[int, str, bool, bool]] = []
    for etap, roznica_id, granica, odwrocenie_id, nazwa, zamkniety in wpisy:
        if etap == "dzien_90" and rozliczenie_id <= int(granica):
            trafione.append((int(roznica_id), str(nazwa), bool(zamkniety), True))
        elif etap == "rozliczenie" and odwrocenie_id is not None and int(odwrocenie_id) >= rozliczenie_id:
            trafione.append((int(roznica_id), str(nazwa), bool(zamkniety), False))
    if not trafione:
        return None
    zamkniete = [nazwa for _id, nazwa, zamkniety, _90 in trafione if zamkniety]
    if zamkniete:
        return _komunikat_zamknietej_ulgi(rozrachunek_id, list(dict.fromkeys(zamkniete)))
    if any(dzien_90 for _id, _nazwa, _zamkniety, dzien_90 in trafione):
        return (
            f"Rozrachunek {rozrachunek_id} ma wpis ulgi na złe długi (art. 18f CIT), a cofana wpłata jest w jego "
            "podstawie. Najpierw usuń odwrócenia tej ulgi i korektę 90. dnia (`cit roznica usun`), a potem cofaj wpłatę."
        )
    numer = trafione[0][0]
    return (
        f"Rozrachunek {rozrachunek_id} ma ujęte odwrócenie ulgi na złe długi (art. 18f CIT) wpłaty {rozliczenie_id} "
        "albo późniejszej wpłaty, a odwrócenia liczą się narastająco po wpłatach. Najpierw usuń ten wpis "
        f"(`cit roznica usun`, numer {numer}), a potem cofaj wpłatę."
    )


def _komunikat_zamknietej_ulgi(rozrachunek_id: int, okresy: list[str]) -> str:
    """Odmowa, gdy wpis ulgi leży w zamkniętym okresie. Program nie kasuje różnicy z zamkniętego roku, więc
    jedyną drogą jest korekta zeznania za ten rok; program jej nie wystawia."""
    lata = ", ".join(f"„{nazwa}”" for nazwa in okresy)
    return (
        f"Rozrachunek {rozrachunek_id} ma wpis ulgi na złe długi (art. 18f CIT) w zamkniętym okresie {lata}. "
        "Program nie usuwa różnicy z zamkniętego roku, więc cofnięcie tej wpłaty wymaga korekty zeznania za ten rok, "
        "której program nie wystawia."
    )


def cofnij_rozliczenie(conn: sqlite3.Connection, *, rozliczenie_id: int) -> None:
    """Usuwa POWIĄZANIE rozliczenia. Nie rusza ani jednego zapisu.

    Wolno to zrobić — i to jest różnica wobec zapisu w księgach, którego
    usunąć nie wolno. Rozliczenie nie zmienia ani obrotów, ani sald, ani
    bilansu; zmienia wyłącznie odpowiedź na pytanie, która faktura jest
    jeszcze otwarta. Błędne powiązanie bez tej funkcji byłoby nie do
    naprawienia inaczej niż ręcznym SQL-em."""
    with transakcja(conn):
        _ustaw_row_factory(conn)
        wiersz = conn.execute(
            "SELECT * FROM rozliczenie_rozrachunku WHERE id = ?", (rozliczenie_id,)
        ).fetchone()
        if wiersz is None:
            raise KsiegiError(
                f"Nie ma rozliczenia o identyfikatorze {rozliczenie_id}.", kod="ksiegi.rozliczenie_nieznane"
            )
        if zapis_z_dekretu_storna(conn, int(wiersz["zapis_id"])):
            raise KsiegiError(
                "To rozliczenie domyka storno dekretu, a nie wpłatę. Cofa je tylko ponowne zaksięgowanie dokumentu: "
                "samo usunięcie powiązania zostawiłoby dług bez pokrycia w księgach.",
                kod="ksiegi.rozliczenie_storna",
            )
        blokada = _blokada_ulgi_przy_cofnieciu(conn, int(wiersz["rozrachunek_id"]), rozliczenie_id)
        if blokada is not None:
            raise KsiegiError(blokada, kod="ksiegi.rozliczenie_objete_ulga")
        conn.execute(
            "DELETE FROM rozliczenie_rozrachunku WHERE id = ?", (rozliczenie_id,)
        )
        core_dziennik.zapisz(
            conn,
            operacja="cofniecie_rozliczenia",
            encja="rozliczenie_rozrachunku",
            encja_id=rozliczenie_id,
            dane_przed={
                "rozrachunek_id": int(wiersz["rozrachunek_id"]),
                "zapis_id": int(wiersz["zapis_id"]),
                "kwota": str(z_groszy(int(wiersz["kwota_grosze"]))),
            },
        )


def rozliczenia(conn: sqlite3.Connection, rozrachunek_id: int) -> list[Rozliczenie]:
    """Rozliczenia jednego rozrachunku, w kolejności powstania."""
    _ustaw_row_factory(conn)
    return [
        Rozliczenie(
            id=int(w["id"]),
            rozrachunek_id=int(w["rozrachunek_id"]),
            zapis_id=int(w["zapis_id"]),
            kwota=z_groszy(int(w["kwota_grosze"])),
            wyciag_pozycja_id=(
                None if w["wyciag_pozycja_id"] is None else int(w["wyciag_pozycja_id"])
            ),
        )
        for w in conn.execute(
            "SELECT * FROM rozliczenie_rozrachunku WHERE rozrachunek_id = ? ORDER BY id",
            (rozrachunek_id,),
        ).fetchall()
    ]


# ---------------------------------------------------------------------
# Wiekowanie
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class ZapisDoRozliczenia:
    """Zapis na koncie rozrachunkowym, którym można zdjąć rozrachunek: wpłata, kompensata
    albo gotówka. `wolne` to kwota, której jeszcze żadne rozliczenie nie zdjęło."""

    id: int
    konto_numer: str
    strona: str
    kwota: Decimal
    wolne: Decimal
    data_operacji: date
    opis: str


def zapisy_do_rozliczenia(conn: sqlite3.Connection) -> list[ZapisDoRozliczenia]:
    """Zapisy zatwierdzonych dekretów na kontach analitycznych zespołu 2, których nie otwierają
    rozrachunku i z których coś jeszcze zostało. To jest wybór wpłaty dla `rozlicz`: program
    nie zgaduje, który zapis zapłacił fakturę, tylko pokazuje kandydatów. Dekret stornowany
    (wpłata wycofana stornem) nie wchodzi na listę: jego zapis już niczego nie zdejmuje. Dekret
    storna też nie wchodzi: jego zapis zdejmuje dług tylko w domknięciu rozrachunku, które robi
    `stornuj_dekret` razem z dekretem, a ręczne rozliczenie zapisem storna zdjęłoby dług drugi raz."""
    _ustaw_row_factory(conn)
    kandydaci = conn.execute(
        """
        SELECT z.id, z.konto_numer, z.strona, z.kwota_grosze, z.opis, d.opis AS opis_dekretu, d.data_operacji,
               ABS(z.kwota_grosze) - COALESCE(u.suma, 0) AS wolne_g
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
          JOIN konto AS k ON k.numer = z.konto_numer AND k.zespol = ?
          LEFT JOIN (
                SELECT zapis_id, SUM(kwota_grosze) AS suma
                  FROM rozliczenie_rozrachunku
                 GROUP BY zapis_id
          ) AS u ON u.zapis_id = z.id
         WHERE instr(z.konto_numer, '.') > 0
           AND d.status = 'zatwierdzony'
           AND d.storno_do_dekretu_id IS NULL
           AND NOT EXISTS (
                SELECT 1 FROM rozrachunek AS r WHERE r.zapis_id = z.id
           )
           AND NOT EXISTS (
                SELECT 1 FROM wycena_zobowiazania AS w WHERE d.id IN (w.dekret_wyceny_id, w.dekret_odwrocenia_id)
           )
           AND ABS(z.kwota_grosze) > COALESCE(u.suma, 0)
         ORDER BY d.data_operacji, z.id
        """,
        (ZESPOL_ROZRACHUNKOW,),
    ).fetchall()
    wynik: list[ZapisDoRozliczenia] = []
    for wiersz in kandydaci:
        numer = str(wiersz["konto_numer"])
        kwota_g = abs(int(wiersz["kwota_grosze"]))
        wolne_g = int(wiersz["wolne_g"])
        wynik.append(
            ZapisDoRozliczenia(
                id=int(wiersz["id"]),
                konto_numer=numer,
                strona=str(wiersz["strona"]),
                kwota=z_groszy(kwota_g),
                wolne=z_groszy(wolne_g),
                data_operacji=date.fromisoformat(str(wiersz["data_operacji"])),
                opis=str(wiersz["opis"] or wiersz["opis_dekretu"]),
            )
        )
    return wynik


@dataclass(frozen=True)
class PrzedzialWiekowania:
    """Jeden przedział wiekowania. `do_dni=None` znaczy przedział
    otwarty — „powyżej", a nie „nieznany"."""

    etykieta: str
    od_dni: int
    do_dni: int | None
    kwota: Decimal
    pozycji: int


@dataclass(frozen=True)
class Wiekowanie:
    rodzaj: RodzajRozrachunku
    na_dzien: date
    przedzialy: tuple[PrzedzialWiekowania, ...]

    @property
    def razem(self) -> Decimal:
        return sum((p.kwota for p in self.przedzialy), start=Decimal("0"))

    @property
    def po_terminie(self) -> Decimal:
        """Kwota przeterminowana — wszystko poza pierwszym przedziałem.

        Pierwszy przedział („w terminie") jest tym jedynym, który NIE
        jest długiem spóźnionym, i dlatego stoi osobno: suma bez tego
        rozróżnienia nazywałaby windykacją całość należności."""
        return sum((p.kwota for p in self.przedzialy[1:]), start=Decimal("0"))


def wiekowanie(
    conn: sqlite3.Connection,
    *,
    na_dzien: date,
    rodzaj: RodzajRozrachunku,
    progi: tuple[int, ...] = PROGI_WIEKOWANIA,
    konto_syntetyczne: str | None = None,
) -> Wiekowanie:
    """Otwarte rozrachunki rozłożone na przedziały dni po terminie.

    Do przedziałów wchodzi WYŁĄCZNIE to, co pozostało — rozrachunek
    zapłacony w połowie wisi w wiekowaniu połową, a nie całością. Suma
    przedziałów jest więc tą samą liczbą, którą pokazuje
    `zgodnosc_z_ksiega`, i to jest zamierzone: dwa różne odczyty
    rozrachunków, które nie dają tej samej sumy, nie mierzą tego samego.
    """
    if any(a >= b for a, b in zip(progi, progi[1:])):
        raise ValueError(
            f"Progi wiekowania {progi} nie rosną. Przedziały budowane z progów "
            "nierosnących nachodziłyby na siebie, a wtedy ta sama kwota "
            "wpadłaby do dwóch przedziałów naraz."
        )

    granice: list[tuple[str, int, int | None]] = [("w terminie", 0, 0)]
    poprzedni = 0
    for prog in progi:
        granice.append((f"{poprzedni + 1}–{prog} dni", poprzedni + 1, prog))
        poprzedni = prog
    granice.append((f"powyżej {poprzedni} dni", poprzedni + 1, None))

    otwarte = rozrachunki(
        conn,
        na_dzien=na_dzien,
        rodzaj=rodzaj,
        konto_syntetyczne=konto_syntetyczne,
        tylko_otwarte=True,
    )

    przedzialy: list[PrzedzialWiekowania] = []
    for etykieta, od_dni, do_dni in granice:
        pasujace = [
            r
            for r in otwarte
            if r.dni_po_terminie(na_dzien) >= od_dni
            and (do_dni is None or r.dni_po_terminie(na_dzien) <= do_dni)
        ]
        przedzialy.append(
            PrzedzialWiekowania(
                etykieta=etykieta,
                od_dni=od_dni,
                do_dni=do_dni,
                kwota=sum((r.pozostalo for r in pasujace), start=Decimal("0")),
                pozycji=len(pasujace),
            )
        )
    return Wiekowanie(
        rodzaj=rodzaj, na_dzien=na_dzien, przedzialy=tuple(przedzialy)
    )


# ---------------------------------------------------------------------
# Kotwica: suma otwartych rozrachunków = saldo konta rozrachunkowego
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class ZgodnoscZKsiega:
    """Wynik porównania rozrachunków z saldem konta rozrachunkowego.

    Obie liczby są ZE ZNAKIEM w konwencji salda: dodatnia = Wn
    (należność), ujemna = Ma (zobowiązanie). Rozrachunki przeliczane są
    na tę samą konwencję właśnie po to, żeby porównanie było odejmowaniem,
    a nie tłumaczeniem jednej reprezentacji na drugą."""

    konto_numer: str
    na_dzien: date
    saldo_ksiegi: Decimal
    suma_rozrachunkow: Decimal
    #: Zapisana wycena zobowiązań w walucie (zapisy na koncie, które nie są rozrachunkiem). Ma ten
    #: sam znak co saldo: Ma minus. Zero, gdy nie ma wyceny na ten dzień.
    wycena: Decimal = Decimal("0")

    @property
    def roznica(self) -> Decimal:
        return self.saldo_ksiegi - (self.suma_rozrachunkow + self.wycena)

    @property
    def zgodne(self) -> bool:
        return self.roznica == 0

    def sprawdz(self) -> None:
        """Odmawia, gdy niezgodne. Wołanie jest DECYZJĄ wołającego, tak
        jak przy zestawieniu obrotów i sald: różnica bywa tym, co chce
        się zobaczyć, a nie tym, co ma przerwać pracę."""
        if self.zgodne:
            return
        raise KsiegiError(
            f"Rozrachunki nie schodzą się z księgą na koncie "
            f"„{self.konto_numer}” dnia {self.na_dzien.isoformat()}: saldo "
            f"konta {self.saldo_ksiegi}, suma otwartych rozrachunków "
            f"{self.suma_rozrachunkow}, różnica {self.roznica}. Ta różnica "
            "jest kwotą zaksięgowaną na koncie rozrachunkowym, do której "
            "żaden rozrachunek się nie przyznaje — najczęściej nadpłatą "
            "jeszcze nierozdysponowaną albo dekretem, przy którym zapomniano "
            "otworzyć rozrachunku.", kod="ksiegi.rozrachunki_niezgodne_z_ksiega"
        )


def wycena_na_koncie(
    conn: sqlite3.Connection, *, konto_syntetyczne: str, na_dzien: date
) -> Decimal:
    """Zapisana wycena zobowiązań w walucie na kontach analitycznych `konto_syntetyczne`, ze znakiem salda.

    Wycena to zapisy na koncie rozrachunkowym, które nie są rozrachunkiem (`ksiegi.wycena_zobowiazan`).
    Wchodzą do salda konta i wypadają z sumy rozrachunków, więc kotwica musi je dodać. Dekret
    odwracający ma datę pierwszego dnia kolejnego okresu, więc do `na_dzien` włącznie jest tylko
    wycena, a od dnia odwrócenia obie pozycje się znoszą. Liczy się z zapisów, nie z kwoty w wierszu,
    więc każdy zapis na koncie ma swój znak."""
    statusy_sql = ", ".join("?" for _ in STATUSY_W_KSIEGACH)
    wiersze = conn.execute(
        f"""
        SELECT z.strona AS strona, z.kwota_grosze AS kwota_grosze
          FROM wycena_zobowiazania AS w
          JOIN rozrachunek AS r ON r.id = w.rozrachunek_id
          JOIN zapis AS zo ON zo.id = r.zapis_id
          JOIN dekret AS d ON d.id IN (w.dekret_wyceny_id, w.dekret_odwrocenia_id)
          JOIN zapis AS z ON z.dekret_id = d.id AND z.konto_numer = zo.konto_numer
         WHERE d.status IN ({statusy_sql})
           AND d.data_operacji <= ?
           AND (zo.konto_numer = ? OR zo.konto_numer LIKE ?)
        """,
        (*STATUSY_W_KSIEGACH, na_dzien.isoformat(), konto_syntetyczne, f"{konto_syntetyczne}.%"),
    ).fetchall()
    suma = Decimal("0")
    for strona, kwota_grosze in wiersze:
        grosze = int(kwota_grosze)
        suma += z_groszy(grosze if strona == "Wn" else -grosze)
    return suma


def _otwarte_do_sumy(
    conn: sqlite3.Connection, *, na_dzien: date, konto_syntetyczne: str
) -> list[Rozrachunek]:
    """Otwarte rozrachunki konta na `na_dzien` do sumy kotwicy: te same filtry co `rozrachunki(...,
    tylko_otwarte=True)`, bez numeru z dziennika, bo suma salda go nie używa."""
    _ustaw_row_factory(conn)
    wiersze = conn.execute(
        _SQL_ROZRACHUNKI_BEZ_NUMERU
        + " AND d.data_operacji <= ? AND (z.konto_numer = ? OR z.konto_numer LIKE ?) ORDER BY r.termin, r.id",
        (
            _granica_rozliczen(na_dzien),
            *STATUSY_W_KSIEGACH,
            na_dzien.isoformat(),
            konto_syntetyczne,
            f"{konto_syntetyczne}.%",
        ),
    ).fetchall()
    return [r for r in map(_rozrachunek_z_wiersza, wiersze) if not r.rozliczony]


def zgodnosc_z_ksiega(
    conn: sqlite3.Connection,
    *,
    na_dzien: date,
    konto_syntetyczne: str,
) -> ZgodnoscZKsiega:
    """Liczy obie strony kotwicy NIEZALEŻNIE i porównuje.

    Saldo idzie przez `ksiega_glowna.saldo_konta` — czyli przez ten sam
    odczyt, którym liczy je zestawienie obrotów i sald. Suma rozrachunków
    idzie przez `rozrachunki`. Gdyby ta funkcja liczyła obie strony tym
    samym zapytaniem, zgadzałyby się zawsze i nie dowodziłyby niczego.

    Zapisana wycena zobowiązań w walucie (`wycena_na_koncie`) jest trzecią składową: to zapisy
    na tym samym koncie, które nie są rozrachunkiem. Bez niej zgodność pokazywałaby rozjazd
    między dniem bilansowym a odwróceniem wyceny.
    """
    saldo = saldo_konta(
        conn, konto_numer=konto_syntetyczne, na_dzien=na_dzien, z_analityka=True
    )
    otwarte = _otwarte_do_sumy(conn, na_dzien=na_dzien, konto_syntetyczne=konto_syntetyczne)
    suma = sum(
        (
            r.pozostalo if r.rodzaj == "naleznosc" else -r.pozostalo
            for r in otwarte
        ),
        start=Decimal("0"),
    )
    return ZgodnoscZKsiega(
        konto_numer=konto_syntetyczne,
        na_dzien=na_dzien,
        saldo_ksiegi=saldo,
        suma_rozrachunkow=suma,
        wycena=wycena_na_koncie(conn, konto_syntetyczne=konto_syntetyczne, na_dzien=na_dzien),
    )


# ---------------------------------------------------------------------
# Powiązanie z bankiem — CZYTELNIK `bank.dopasowanie`, bez zmian w banku
# ---------------------------------------------------------------------


def rozliczone_z_pozycji(
    conn: sqlite3.Connection,
    *,
    pozycja_id: int,
    encja_typ: str,
    faktura_id: int,
    pomin_zapis_id: int | None = None,
) -> int:
    """Grosze, które rozliczenia rozrachunków tej faktury zdjęły z pozycji wyciągu: ręcznie z `wyciag_pozycja_id`
    albo wcześniejszym domknięciem. Domknięcie księguje tylko resztę przydziału, więc tę kwotę od przydziału odejmuje.
    `pomin_zapis_id` wyłącza rozliczenia własnego zapisu wpłaty, która jest już przypisana do tej faktury węzłem domknięcia."""
    wiersz = conn.execute(
        """
        SELECT COALESCE(SUM(rr.kwota_grosze), 0)
          FROM rozliczenie_rozrachunku AS rr
          JOIN rozrachunek AS r ON r.id = rr.rozrachunek_id
          JOIN zapis AS z ON z.id = r.zapis_id
          JOIN dekret AS d ON d.id = z.dekret_id
          JOIN dokument AS dok ON dok.id = d.dokument_id
         WHERE rr.wyciag_pozycja_id = ?
           AND dok.encja_typ = ? AND dok.encja_id = ?
           AND (? IS NULL OR rr.zapis_id <> ?)
        """,
        (pozycja_id, encja_typ, faktura_id, pomin_zapis_id, pomin_zapis_id),
    ).fetchone()
    return int(wiersz[0])


@dataclass(frozen=True)
class PozycjaWyciaguDoRozliczenia:
    """Robota do zrobienia: pozycja wyciągu (albo przydział rozdzielonej wpłaty na jedną fakturę),
    której bank już przypisał fakturę, a której żaden rozrachunek jeszcze nie użył.

    Dla przydziału `kwota` to kwota tego przydziału, a nie całej pozycji, i zawsze dodatnia (sprzedaż).
    Rozdzielona zapłata zakupu daje jeden wiersz z tymi przydziałami zakupu, których rozliczenia jeszcze nie zdjęły."""

    pozycja_id: int
    data_waluty: date
    kwota: Decimal
    opis: str
    faktura_sprzedazy_id: int | None
    faktura_zakupu_id: int | None
    pewnosc_dopasowania: str
    #: Przydziały rozdzielonej zapłaty zakupu (C001#9): faktura zakupu i kwota w złotych. Pozycja z przydziałami nie
    #: ma FK na fakturę, więc domknięcie rozlicza każdy przydział osobno.
    przydzialy_zakupu: tuple[tuple[int, Decimal], ...] = ()


#: Przydział zakupu (`p` to wiersz `wyciag_pozycja_przypisanie_zakup`), którego rozliczenia tej faktury z tej pozycji
#: jeszcze nie zdjęły. Liczy się osobno na fakturę, jak przydział sprzedaży: rozliczenie jednej faktury nie ukrywa drugiej.
_PRZYDZIAL_ZAKUP_NIEZDJETY = """p.kwota_grosze > COALESCE((
    SELECT SUM(rr.kwota_grosze)
      FROM rozliczenie_rozrachunku AS rr
      JOIN rozrachunek AS r ON r.id = rr.rozrachunek_id
      JOIN zapis AS z ON z.id = r.zapis_id
      JOIN dekret AS d ON d.id = z.dekret_id
      JOIN dokument AS dok ON dok.id = d.dokument_id
     WHERE rr.wyciag_pozycja_id = p.pozycja_id
       AND dok.encja_typ = 'faktura_zakupu' AND dok.encja_id = p.faktura_zakupu_id
), 0)"""


def _przydzialy_zakupu(conn: sqlite3.Connection, pozycja_id: int) -> tuple[tuple[int, Decimal], ...]:
    """Przydziały rozdzielonej zapłaty zakupu (`bank.dopasowanie.rozdziel_zaplate_zakupu`) tej pozycji, które jeszcze
    nie są zdjęte. Pełna kwota przydziału: domknięcie odejmuje to, co rozliczenia tej faktury już zdjęły."""
    return tuple(
        (int(w[0]), Decimal(int(w[1])).scaleb(-2))
        for w in conn.execute(
            # noqa: S608 — fragment stały, wartości idą przez parametr
            f"SELECT p.faktura_zakupu_id, p.kwota_grosze FROM wyciag_pozycja_przypisanie_zakup AS p "
            f"WHERE p.pozycja_id = ? AND {_PRZYDZIAL_ZAKUP_NIEZDJETY} ORDER BY p.faktura_zakupu_id",
            (pozycja_id,),
        ).fetchall()
    )


def pozycje_wyciagu_bez_rozliczenia(
    conn: sqlite3.Connection, *, od: date | None = None, do: date | None = None
) -> list[PozycjaWyciaguDoRozliczenia]:
    """Robota do wykonania: bank dopasował, księgi jeszcze nie zdjęły.

    Ta funkcja jest CZYTELNIKIEM `bank.dopasowanie` i niczym więcej —
    czyta `wyciag_pozycja` zapytaniem, nie importem, i nie pisze do niej
    ani jednej kolumny. Macierz nazywa rozrachunki „rozszerzeniem
    odbiorcy istniejącego mechanizmu, nie nowym mechanizmem dopasowania";
    reguła 6 architektury pilnuje tej granicy od strony banku, a ten
    komentarz od strony ksiąg.
    """
    _ustaw_row_factory(conn)
    # Trzy drogi pozycji. Bez przydziału FK stoi na pozycji i wiersz dotyczy całej pozycji, dopóki żadne rozliczenie jej
    # nie użyło. Rozdzielona wpłata zakupu ma FK = NULL: jej wiersz zależy od przydziałów, które jeszcze nie są zdjęte, a
    # każdy przydział ma własny rozrachunek. Przydział sprzedaży też jest osobną robotą na fakturę. Przydział jest zrobiony,
    # gdy rozliczenia rozrachunku tej faktury zdjęły całą jego kwotę: domknięciem albo ręcznie z `wyciag_pozycja_id`
    # (`rozliczone_z_pozycji`). Kwota przydziału idzie tekstem w złotych, jak kwota pozycji.
    # noqa: S608 — stały fragment SQL, wartości idą przez parametry
    sql = f"""
        SELECT * FROM (
        SELECT w.id AS id, w.data_waluty AS data_waluty, w.kwota AS kwota, w.opis AS opis,
               w.faktura_sprzedazy_id AS faktura_sprzedazy_id,
               w.faktura_zakupu_id AS faktura_zakupu_id,
               w.pewnosc_dopasowania AS pewnosc_dopasowania
          FROM wyciag_pozycja AS w
         WHERE (w.faktura_sprzedazy_id IS NOT NULL
                OR w.faktura_zakupu_id IS NOT NULL)
           AND NOT EXISTS (
                SELECT 1 FROM rozliczenie_rozrachunku AS r
                 WHERE r.wyciag_pozycja_id = w.id
           )
           AND NOT EXISTS (
                SELECT 1 FROM zaliczka_ruch_wyciagu AS z
                  JOIN dekret AS dz ON dz.id = z.dekret_id
                 WHERE z.pozycja_id = w.id
                   AND dz.status = 'zatwierdzony' AND dz.storno_do_dekretu_id IS NULL
           )
        UNION ALL
        SELECT w.id, w.data_waluty, w.kwota, w.opis, NULL, NULL, w.pewnosc_dopasowania
          FROM wyciag_pozycja AS w
         WHERE w.faktura_sprzedazy_id IS NULL
           AND w.faktura_zakupu_id IS NULL
           AND EXISTS (
                SELECT 1 FROM wyciag_pozycja_przypisanie_zakup AS p
                 WHERE p.pozycja_id = w.id AND {_PRZYDZIAL_ZAKUP_NIEZDJETY}
           )
           AND NOT EXISTS (
                SELECT 1 FROM zaliczka_ruch_wyciagu AS z
                  JOIN dekret AS dz ON dz.id = z.dekret_id
                 WHERE z.pozycja_id = w.id
                   AND dz.status = 'zatwierdzony' AND dz.storno_do_dekretu_id IS NULL
           )
        UNION ALL
        SELECT w.id, w.data_waluty,
               printf('%d.%02d', p.kwota_grosze / 100, p.kwota_grosze % 100),
               w.opis, p.faktura_sprzedazy_id, NULL, w.pewnosc_dopasowania
          FROM wyciag_pozycja_przypisanie AS p
          JOIN wyciag_pozycja AS w ON w.id = p.pozycja_id
         WHERE NOT EXISTS (
                SELECT 1 FROM zaliczka_ruch_wyciagu AS z
                  JOIN dekret AS dz ON dz.id = z.dekret_id
                 WHERE z.pozycja_id = w.id
                   AND dz.status = 'zatwierdzony' AND dz.storno_do_dekretu_id IS NULL
           )
           AND p.kwota_grosze > COALESCE((
                SELECT SUM(rr.kwota_grosze)
                  FROM rozliczenie_rozrachunku AS rr
                  JOIN rozrachunek AS r ON r.id = rr.rozrachunek_id
                  JOIN zapis AS z ON z.id = r.zapis_id
                  JOIN dekret AS d ON d.id = z.dekret_id
                  JOIN dokument AS dok ON dok.id = d.dokument_id
                 WHERE rr.wyciag_pozycja_id = p.pozycja_id
                   AND dok.encja_typ = 'faktura_sprzedazy'
                   AND dok.encja_id = p.faktura_sprzedazy_id
           ), 0)
        ) AS s
         WHERE (? IS NULL OR s.data_waluty >= ?)
           AND (? IS NULL OR s.data_waluty <= ?)
         ORDER BY s.data_waluty, s.id, s.faktura_sprzedazy_id, s.faktura_zakupu_id
    """
    od_iso = None if od is None else od.isoformat()
    do_iso = None if do is None else do.isoformat()
    parametry: list[object] = [od_iso, od_iso, do_iso, do_iso]

    return [
        PozycjaWyciaguDoRozliczenia(
            pozycja_id=int(w["id"]),
            data_waluty=date.fromisoformat(str(w["data_waluty"])),
            kwota=Decimal(str(w["kwota"])),
            opis=str(w["opis"]),
            faktura_sprzedazy_id=(
                None
                if w["faktura_sprzedazy_id"] is None
                else int(w["faktura_sprzedazy_id"])
            ),
            faktura_zakupu_id=(
                None if w["faktura_zakupu_id"] is None else int(w["faktura_zakupu_id"])
            ),
            pewnosc_dopasowania=str(w["pewnosc_dopasowania"] or ""),
            przydzialy_zakupu=_przydzialy_zakupu(conn, int(w["id"])),
        )
        for w in conn.execute(sql, tuple(parametry)).fetchall()
    ]
