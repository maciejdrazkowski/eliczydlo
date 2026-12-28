"""Reguły bankowe dla pozycji wyciągu BEZ faktury (migracja 0059):
rozpoznanie po twardych cechach i propozycja wpisu do zatwierdzenia.

## Co jest rozpoznawane i po czym

Trzy rodzaje pozycji, wyłącznie WYPŁYWY (kwota < 0) — wpływy od
kontrahentów to droga dopasowania do faktur (`bank.dopasowanie`), nie
propozycji wpisu:

- **podatek** — przelew na mikrorachunek podatkowy (PIT, VAT, CIT),
  po numerze rachunku odbiorcy: `podatki.mikrorachunek.numer(NIP)`
  to wyliczalny, twardy adres tego samego podatnika z configu (algorytm
  MF, zweryfikowany na żywo — patrz docstring `podatki/mikrorachunek.py`);
- **zus** — przelew na rachunek składkowy ZUS, po numerze z
  `config.toml [zus] rachunek_skladkowy` (`KonfiguracjaError`, gdy
  właściciel go jeszcze nie wpisał, znaczy „nie rozpoznawaj", nie
  „zgadnij");
- **prowizja** — rozpoznawana WYŁĄCZNIE po regule tytułu zapisanej
  przez użytkownika (`bank_regula`), bo prowizja nie ma twardej cechy
  w numerze rachunku.

Dla podatku czytany jest TYTUŁ przelewu: symbol formularza (`PPL`,
`PIT` i `CIT` z okresem miesięcznym albo kwartalnym, `PPE`, `JPK-V7M`, `JPK-V7K`, `VAT-7`, `VAT-7K`, Dz.U. 2025
poz. 1305 i pole 11 kodu QR programu) daje rodzaj wpłaty; zeznań rocznych `PIT-36L` i `CIT-8` tytuł nie zamienia na rodzaj, a okres `RRM M`
(np. `26M11`, objaśnienia MF do wzoru polecenia, Dz.U. 2026 poz. 537)
daje okres wpłaty; kwartalny okres `RRKk` (np. `26K03`, ten sam wzór)
daje go zaliczce kwartalnej: kwartalnikowi VAT (art. 103 ust. 2 ustawy o VAT),
małemu podatnikowi z PIT i CIT (art. 44 ust. 3g i 3h ustawy o PIT, art. 25 ust.
1b ustawy o CIT) oraz ryczałtowi (art. 21 ust. 1a). Wpłata kwartału ląduje w
ewidencji za miesiąc 3 kwartału, tak samo czyta ją `uslugi.zaleglosci`. Symbol kwartalny bez okresu kwartału daje rodzaj
bez okresu, jak miesięczny bez `RRM M`.
KAŻDY z nich tylko wtedy, gdy w tytule jest jeden, jednoznaczny odczyt.
Dla ZUS tytuł nie daje ani rodzaju, ani okresu: rozporządzenie 537 dotyczy
przelewów do organów podatkowych, a składkowy tytuł ZUS tego formatu nie ma.
Brak albo niejednoznaczność to propozycja z pustym okresem i uzasadnieniem:
użytkownik uzupełnia przy zatwierdzaniu, program nigdy nie wybiera za niego.

## Propozycja niczego nie księguje sama

`zbadaj` i `propozycje` są CZYSTYMI funkcjami odczytu — liczą na każdym
wołaniu z bieżącego stanu bazy, configu i reguł i nigdy nie zapisują.
Zapisuje wyłącznie decyzja użytkownika (`bank_propozycja_decyzja`,
jeden wiersz na pozycję — odrzucona propozycja nie wraca na listę),
a wpłatę tworzy ta sama usługa, którą woła `podatki wplata dodaj`
(`uslugi.podatki.zapisz_wplate`). Skutek tej symetrii: propozycja
widziana drugi raz z zmienionymi regułami pokaże NOWY odczyt, a pozycja
z decyzją — już nigdy propozycji.
"""

from __future__ import annotations

import calendar
import functools
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bank import dopasowanie
from eliczydlo.bledy import BankError, KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.podatki import mikrorachunek

#: Rodzaje propozycji (i reguł). Stała część kontraktu ekranów i CLI.
RODZAJE = ("podatek", "zus", "prowizja")

#: Rodzaje wpłat, na jakie może wskazać zatwierdzenie propozycji
#: „podatek" — dokładnie te z `wplaty.RODZAJE`, które PŁACI osoba
#: fizyczna na mikrorachunek. Składka zdrowotna (`zus`) ma rodzaj na
#: stałe i go nie obejmuje.
RODZAJE_WPLAT_PODATKU = (
    "zaliczka_pit",
    "vat",
    "zaliczka_cit",
    "zaliczka_ryczaltu",
    "zaliczka_pit4",
    "zaliczka_pit8ar",
    "doplata_z_zeznania",
    "odsetki_zaliczek_pit",
    "doplata_cit8",
    "odsetki_zaliczek_cit",
)

#: Rodzaje wpłat na rachunek składkowy ZUS. Przelew na ten rachunek nie ma rodzaju z tytułu: obejmuje składki różnych
#: rodzajów, więc właściciel podaje rodzaj przy zatwierdzeniu, a program nie zgaduje.
RODZAJE_WPLAT_ZUS = ("skladka_zdrowotna", "skladki_spoleczne_wlasciciela", "skladki_zus_platnika")

#: Wszystko, co zatwierdzenie propozycji może zapisać jako wpłatę (podatek i ZUS).
RODZAJE_WPLAT_ZATWIERDZANE = RODZAJE_WPLAT_PODATKU + RODZAJE_WPLAT_ZUS

_RODZAJE_PODATKU_JDG = (
    "zaliczka_pit",
    "vat",
    "zaliczka_ryczaltu",
    "zaliczka_pit4",
    "zaliczka_pit8ar",
    "doplata_z_zeznania",
    "odsetki_zaliczek_pit",
)
_RODZAJE_PODATKU_SPOLKA = (
    "vat", "zaliczka_cit", "zaliczka_pit4", "zaliczka_pit8ar", "doplata_cit8", "odsetki_zaliczek_cit",
)
# Spółka cywilna nie jest podatnikiem CIT (art. 1 ustawy o CIT).
_RODZAJE_PODATKU_SP_CYWILNA = ("vat", "zaliczka_pit4", "zaliczka_pit8ar")
_RODZAJE_ZUS_SPOLKA = ("skladki_zus_platnika",)


def rodzaje_podatku_dla_formy(forma_prawna: str) -> tuple[str, ...]:
    """Rodzaje wpłat na mikrorachunek, które płaci podmiot tej formy. JDG płaci PIT, ryczałt i jako płatnik PIT-4 i PIT-8AR 
    oraz dopłatę z zeznania; spółka z o.o. CIT, VAT i jako płatnik PIT-4 oraz PIT-8AR, spółka cywilna bez CIT. Rodzaj spoza listy odmawia zatwierdzenia."""
    if forma_prawna == "jdg":
        return _RODZAJE_PODATKU_JDG
    if forma_prawna == "sp_cywilna":
        return _RODZAJE_PODATKU_SP_CYWILNA
    return _RODZAJE_PODATKU_SPOLKA


def rodzaje_zus_dla_formy(forma_prawna: str) -> tuple[str, ...]:
    """Rodzaje wpłat na rachunek składkowy ZUS dla formy. Spółka płaci tam wyłącznie składki płatnika z DRA (spółka
    nie płaci składki zdrowotnej przedsiębiorcy). JDG płaci swoje składki i, gdy zatrudnia, składki płatnika."""
    return RODZAJE_WPLAT_ZUS if forma_prawna == "jdg" else _RODZAJE_ZUS_SPOLKA

_WSPACE = re.compile(r"\s+")

#: Symbole formularzy w tytule, znormalizowane do porównania z tokenem (`casefold`).
_SYMBOL_PPL = mikrorachunek.SYMBOL_ZALICZKA_PIT_LINIOWY.casefold()
_SYMBOL_PIT = mikrorachunek.SYMBOL_ZALICZKA_PIT_SKALA.casefold()
_SYMBOL_CIT = mikrorachunek.SYMBOL_ZALICZKA_CIT.casefold()
_SYMBOL_PPE = mikrorachunek.SYMBOL_ZALICZKA_RYCZALTU.casefold()
_SYMBOL_VAT_M = mikrorachunek.SYMBOL_VAT_MIESIECZNY.casefold()
_SYMBOL_VAT_K = mikrorachunek.SYMBOL_VAT_KWARTALNY.casefold()

#: Okres przelewu podatkowego „RRM M" (np. `26M11`) — objaśnienia do wzoru
#: polecenia przelewu na rachunek organu podatkowego (rozporządzenie MF
#: z 8.04.2026, Dz.U. 2026 poz. 537).
_OKRES_MIESIECZNY = re.compile(r"\b(\d{2})m(\d{2})\b")

#: Ten sam okres miesięczny jako cały token tytułu (po podziale na tokeny).
_TOKEN_OKRES_MIESIECZNY = re.compile(r"\d{2}m\d{2}")

#: Ten sam okres kwartalny jako cały token tytułu: `26k03` albo skrócony `26k3`. Po nim `PIT` (zaliczka skali płatna
#: kwartalnie) i `PPE` (zaliczka ryczałtu za kwartał) dają rodzaj wpłaty.
_TOKEN_OKRES_KWARTALNY = re.compile(r"\d{2}k(?:0[1-4]|[1-4])")

#: Klasy wpłat, które płaci się kwartalnie i których okres kwartału jest rodzajem
#: wpłaty z tytułu: VAT (art. 103 ust. 2 ustawy o VAT), zaliczka PIT i CIT małego
#: podatnika, zaliczka ryczałtu (art. 21 ust. 1a).
_KLASY_KWARTALNE = frozenset({"vat", "zaliczka_pit", "zaliczka_cit", "zaliczka_ryczaltu"})


def _okres_zaliczki(token: str) -> bool:
    """Okres zaliczki jako cały token: miesięczny `RRMM` albo kwartalny `RRKk`."""
    return _TOKEN_OKRES_MIESIECZNY.fullmatch(token) is not None or _TOKEN_OKRES_KWARTALNY.fullmatch(token) is not None

#: Pauzy i minusy Unicode, którymi tytuły zastępują łącznik ("PIT–4R").
#: Zamieniane na zwykły łącznik przed podziałem na tokeny.
_LACZNIKI_UNICODE = re.compile(r"[\u2010-\u2015\u2212]")

#: Token tytułu: słowo albo słowa złączone łącznikiem (`pit-36l`, `4r`).
#: Wszystko inne (spacja, kropka, ukośnik, podkreślenie) jest separatorem.
_TOKEN = re.compile(r"[^\W_]+(?:-[^\W_]+)*")

#: Okres inny niż miesięczny w tytule: roczny `26R` albo kwartalny `RRKk`
#: (`26K03` wg wzoru MF i skrócony `26K3`). Dopłata roczna albo kwartalna
#: zapisana jako zaliczka miesięczna byłaby błędem, więc taki tytuł nie
#: wnosi rodzaju wpłaty — wyjątkiem są zaliczki kwartalne (VAT, PIT, CIT,
#: ryczałt), patrz `_z_tytulu`, gdzie okres kwartału musi być jedyny w tytule.
#: Wzór `26K03` (dwie cyfry kwartału) nie pasował tu do skróconego wzoru
#: `k[1-4]` i zsuwał się przez kontrolę; `k\d{1,2}` łapie obie postawy.
_OKRES_NIEMIESIECZNY = re.compile(r"\b\d{2}(?:r|k\d{1,2})\b")

#: Okres kwartalny w tytule z numerem kwartału 1-4, obie postacie wzoru MF:
#: `26K03` i skrócona `26K3`. Kwartał spoza 1-4 (np. literówka `26K5`) tu
#: nie pasuje, więc nadal zatrzymuje rodzaj przez `_OKRES_NIEMIESIECZNY`,
#: ale okresu nie podaje.
_OKRES_KWARTALNY = re.compile(r"\b(\d{2})k(0[1-4]|[1-4])\b")

#: Numer rachunku w opisie przelewu: 26 cyfr, z prefiksem PL i spacjami
#(„PL61 1090 1014 …") albo bez nich. Prefiks PL bywa przyklejony do cyfr
#podpola `:86:` (`~38PL61…`), więc przed nim granicy cyfr nie ma. Bez PL
#granica to cyfry: dłuższy ciąg cyfr nie jest rachunkiem.
_RE_RACHUNEK_W_OPISIE = re.compile(r"(?:PL ?|(?<!\d))(\d{2} ?(?:\d{4} ?){5}\d{4})(?!\d)")


def _klasy_symboli(tytul_znorm: str) -> set[str]:
    """Klasy wpłat podatku (`zaliczka_pit`, `zaliczka_cit`, `zaliczka_ryczaltu`, `vat`) wskazane
    symbolami formularza w tytule. Symbol to CAŁY token: `PPL`, `JPK-V7M`, `JPK-V7K`, `VAT-7`,
    `VAT-7K`, `PPE`. Symbole MF z wykazu rodzajów na mikrorachunek (Dz.U. 2025 poz. 1305, od 1.01.2027
    Dz.U. 2026 poz. 1510, te same symbole) i pola 11 kodu QR programu; kwartalny JPK-V7K daje tę samą
    klasę wpłaty VAT co miesięczny JPK-V7M — program prowadzi jedną ewidencję wpłat rodzaju `vat`
    dla obu metod rozliczenia.

    `PIT` z okresem miesięcznym `RRMM` albo kwartalnym `RRKk` to zaliczka przy skali (wykaz MF, część II,
    Lp. 1), tak jak `PPL` przy podatku liniowym: kod QR zaliczki skali niesie właśnie ten symbol, a `PPL`
    daje zaliczkę PIT z każdym okresem. Kwartalną zaliczkę małego podatnika (art. 44 ust. 3g i 3h PIT)
    program liczy jak ryczałt. `CIT` z okresem miesięcznym albo kwartalnym to zaliczka CIT (część I, Lp. 1;
    kwartalna dla małego podatnika, art. 25 ust. 1b CIT; taki tytuł program sam składa w
    `uslugi.rozliczenie.tytul_zaliczki_cit`). `PPE` z okresem miesięcznym albo kwartalnym to zaliczka
    ryczałtu (część II, Lp. 21); kwartalną program składa sam (art. 21 ust. 1a).
    Goły `PIT` i goły `CIT` bez okresu nie dają rodzaju: wg rozporządzenia (Dz.U. 2026 poz. 537,
    załącznik 2, pole 12 pkt 2) symbol bez formularza wpisuje się przy płatności z decyzji,
    postanowienia albo tytułu wykonawczego, a taka płatność nie jest zaliczką.
    `PIT-36L` i `CIT-8` to zeznania roczne (część II, Lp. 8, i część I, Lp. 4 wykazu), więc dopłata
    z zeznania nie jest zaliczką i symbol nie daje rodzaju. `PIT 4R`, `PIT-38`, `CIT-6R` to inne
    formularze. `DRA` i goły `VAT` nic nie wnoszą."""
    tokeny = _TOKEN.findall(_LACZNIKI_UNICODE.sub("-", tytul_znorm))
    klasy: set[str] = set()
    for i, token in enumerate(tokeny):
        nastepny = tokeny[i + 1] if i + 1 < len(tokeny) else ""
        # Symbole formularzy są te same co w kodzie QR programu (`mikrorachunek.SYMBOL_*`), więc
        # zmiana symbolu w mikrorachunku przenosi się tu bez osobnej kopii.
        if token == _SYMBOL_PPL or (token == _SYMBOL_PIT and _okres_zaliczki(nastepny)):
            klasy.add("zaliczka_pit")
        elif token == _SYMBOL_CIT and _okres_zaliczki(nastepny):
            klasy.add("zaliczka_cit")
        elif token == _SYMBOL_PPE and _okres_zaliczki(nastepny):
            # Zaliczka ryczałtu (wykaz MF, część II, Lp. 21). Okres kwartału rozstrzyga `_z_tytulu`.
            klasy.add("zaliczka_ryczaltu")
        elif token in (_SYMBOL_VAT_M, _SYMBOL_VAT_K) or (token == "jpk" and nastepny in ("v7m", "v7k")):
            klasy.add("vat")
        elif token in ("vat-7", "vat-7k") or (token == "vat" and nastepny in ("7", "7k")):
            klasy.add("vat")
    return klasy


@dataclass(frozen=True)
class Regula:
    """Jedna reguła tytułu (`bank_regula`): znormalizowany fragment
    tytułu i rodzaj propozycji, jaka z niego wynika."""

    regula_id: int
    wzorzec: str  # znormalizowany (białe znaki + casefold), dopasowanie `contains`
    rodzaj: str  # 'podatek' | 'zus' | 'prowizja'
    etykieta: str  # nazwa dla właściciela, np. „Prowizja za prowadzenie rachunku"
    aktywna: bool


@dataclass(frozen=True)
class PropozycjaWpisu:
    """Propozycja wpisu dla JEDNEJ pozycji wyciągu — do zatwierdzenia,
    odrzucenia albo poprawienia przez właściciela. NICZEGO nie księguje."""

    pozycja_id: int
    rodzaj: str  # 'podatek' | 'zus' | 'prowizja'
    #: Rodzaj wpłaty (`wplaty.RODZAJ_*`), gdy jest jednoznaczny; None,
    #: gdy użytkownik musi go wybrać przy zatwierdzaniu.
    rodzaj_wplaty: str | None
    #: 'RRRR-MM' z tytułu przelewu, gdy odczytany jednoznacznie; None,
    #: gdy tytuł okresu nie podaje albo podaje więcej niż jeden.
    okres: str | None
    #: Kwota pozycji (wartość bezwzględna) — taka wpłata się proponuje.
    kwota: Decimal
    #: 'YYYY-MM-DD' — data waluty pozycji, proponowana jako data wpłaty.
    data_wplaty: str
    opis: str
    #: Zdanie z twardą cechą, która utworzyła propozycję, plus to, czego
    #: z tytułu odczytać się nie udało.
    uzasadnienie: str


@dataclass(frozen=True)
class PominietaPozycja:
    """Pozycja, która pasowałaby do propozycji, ale jej rachunek własny nie daje złotych (brak w kartotece,
    brak waluty albo obca waluta). Program nie zgaduje PLN, więc pokazuje powód, a nie cichą nieobecność."""

    pozycja_id: int
    data_waluty: str  # 'YYYY-MM-DD'
    kwota: Decimal  # z wyciągu: ujemna = wypływ
    opis: str
    powod: str


def normalizuj_tekst(tekst: str | None) -> str:
    """Białe znaki do pojedynczych spacji + `casefold` — wspólna
    normalizacja wzorca reguły, tytułu pozycji i porównania."""
    if tekst is None:
        return ""
    return _WSPACE.sub(" ", tekst).strip().casefold()


def _normalizuj_rachunek(napis: str | None) -> str:
    """Cyfry rachunku bez prefiksu `PL`, spacji i myślników — MEKKO, bez
    odmów `przelew_qr.normalizuj_rachunek`: pozycja wyciągu z cudzym albo
    zepsutym numerem ma po prostu nie pasować do mikrorachunku, a nie
    wywalać listy propozycji. Porównanie z cechą jest eksakt na cyfrach,
    więc śmieci nigdy nie przejdą."""
    if napis is None:
        return ""
    czysty = napis.strip().replace(" ", "").replace("-", "").upper()
    if czysty.startswith("PL"):
        czysty = czysty[2:]
    return czysty


def _rachunki_w_opisie(opis: str) -> set[str]:
    """Wszystkie numery rachunku, jakie zawiera opis, znormalizowane (bez PL
    i spacji). Nie wybiera „pierwszego" numeru: porównanie z celem robi `zbadaj`."""
    return {_normalizuj_rachunek(m.group(1)) for m in _RE_RACHUNEK_W_OPISIE.finditer(opis)}


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


# --- reguły użytkownika -------------------------------------------------


def _wiersz_reguly(r) -> Regula:
    return Regula(
        regula_id=int(r[0]),
        wzorzec=str(r[1]),
        rodzaj=str(r[2]),
        etykieta=str(r[3]),
        aktywna=bool(r[4]),
    )


def reguly(conn: sqlite3.Connection) -> tuple[Regula, ...]:
    """Wszystkie reguły tytułów, w kolejności zapisu (kolejność rozstrzyga
    remis, gdy tytuł pasuje do dwóch wzorców naraz). Czysty odczyt."""
    rows = conn.execute(
        "SELECT id, wzorzec, rodzaj, etykieta, aktywna FROM bank_regula ORDER BY id"
    ).fetchall()
    return tuple(_wiersz_reguly(r) for r in rows)


def wstaw_regule(conn: sqlite3.Connection, *, wzorzec: str, rodzaj: str, etykieta: str) -> int:
    """Zapisuje regułę tytułu. Wzorzec i etykietę normalizuje (jak każde
    dopasowanie; pusta etykieta bierze znormalizowany wzorzec), odmawia
    pustego wzorca, nieznanego rodzaju i wzorca powtórzonego —
    dwie reguły o tym samym wzorcu różniłaby tylko kolejność, czyli
    przypadek."""
    wzorzec_znorm = normalizuj_tekst(wzorzec)
    if not wzorzec_znorm:
        raise BankError(
            "Reguła tytułu nie może być pusta — podaj fragment tytułu przelewu.",
            kod="bank.regula_pusty_wzorzec",
        )
    if rodzaj not in RODZAJE:
        raise BankError(
            f"Rodzaj reguły „{rodzaj}” jest nieznany. Dopuszczalne: {', '.join(RODZAJE)}.",
            kod="bank.regula_rodzaj",
        )
    etykieta_czysta = normalizuj_tekst(etykieta) or wzorzec_znorm
    try:
        cur = conn.execute(
            "INSERT INTO bank_regula (wzorzec, rodzaj, etykieta) VALUES (?, ?, ?)",
            (wzorzec_znorm, rodzaj, etykieta_czysta),
        )
    except sqlite3.IntegrityError as blad:
        raise BankError(
            f"Reguła o wzorcu „{wzorzec_znorm}” już istnieje — usuń ją, zanim dodasz nową.",
            kod="bank.regula_powtorzona",
        ) from blad
    return wymagany_lastrowid(cur)


def usun_regule(conn: sqlite3.Connection, regula_id: int) -> None:
    """Usuwa regułę tytułu. Odmowa, gdy reguły o tym id nie ma —
    „usuń drugi raz" ma powiedzieć wprost, że nie zmienił nic."""
    cur = conn.execute("DELETE FROM bank_regula WHERE id = ?", (regula_id,))
    if cur.rowcount == 0:
        raise BankError(
            f"Reguła tytułu id={regula_id} nie istnieje.",
            kod="bank.regula_nieznana",
        )


# --- decyzje użytkownika ------------------------------------------------


def decyzja_pozycji(conn: sqlite3.Connection, pozycja_id: int) -> sqlite3.Row | None:
    """Aktualna decyzja o propozycji dla pozycji albo None — czysty odczyt."""
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT * FROM bank_propozycja_decyzja WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()


def wplaty_decyzji(conn: sqlite3.Connection, pozycja_id: int) -> tuple[sqlite3.Row, ...]:
    """Wpłaty (`wplata_id`, `wplata_utworzona`) należące do decyzji o pozycji, w kolejności zapisu — czysty odczyt."""
    conn.row_factory = sqlite3.Row
    return tuple(
        conn.execute(
            "SELECT wplata_id, wplata_utworzona FROM bank_propozycja_wplata WHERE pozycja_id = ? ORDER BY id",
            (pozycja_id,),
        ).fetchall()
    )


def zapisz_decyzje(
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    decyzja: str,
    rodzaj: str | None,
    okres: str | None,
    data_wplaty: str | None,
) -> None:
    """Zapisuje JEDNĄ decyzję o propozycji pozycji (`bank_propozycja_decyzja`, indeks unikalny na `pozycja_id` — jak 0030/0031: stan
    bieżący w tabeli, historia w dzienniku). Wpłaty, na które decyzja się składa, zapisuje `zapisz_wplate_decyzji`.
    Druga decyzja o tej samej pozycji jest odmową, nie nadpisaniem."""
    try:
        conn.execute(
            "INSERT INTO bank_propozycja_decyzja (pozycja_id, decyzja, rodzaj, okres, data_wplaty) "
            "VALUES (?, ?, ?, ?, ?)",
            (pozycja_id, decyzja, rodzaj, okres, data_wplaty),
        )
    except sqlite3.IntegrityError as blad:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} ma już rozstrzygniętą propozycję.",
            kod="bank.propozycja_rozstrzygnieta",
        ) from blad


def zapisz_wplate_decyzji(conn: sqlite3.Connection, pozycja_id: int, *, wplata_id: int, utworzona: bool) -> None:
    """Wiąże wpłatę z decyzją o propozycji pozycji (`bank_propozycja_wplata`, migracja 0422). Wpłata
    należy do jednej decyzji: powtórne wiązanie tej samej wpłaty odmawia wstawienie (UNIQUE)."""
    conn.execute(
        "INSERT INTO bank_propozycja_wplata (pozycja_id, wplata_id, wplata_utworzona) VALUES (?, ?, ?)",
        (pozycja_id, wplata_id, int(utworzona)),
    )


# --- rozpoznanie --------------------------------------------------------


def _przecina_okresy_obrotowe(conn: sqlite3.Connection, koniec_kwartalu: str, poczatek: date | None = None) -> bool:
    """Czy kwartał kalendarzowy kończący się w `koniec_kwartalu` ('RRRR-MM') leży w dwóch okresach obrotowych
    (łamany rok). Okres każdego dnia bierze się z `ksiegi.model.okres_dla_daty`. Brak okresu dla obu dni
    (kalendarz bez ksiąg) to `False`: kwartał kalendarzowy jest wtedy kwartałem podatkowym. Dzień w okresie i dzień
    poza nim to `True`, bo wtedy też nie wiadomo, którego okresu zaliczka.

    `poczatek` to data rozpoczęcia działalności, gdy wypada w tym kwartale. Dni przed nią nie należą do żadnego
    okresu i nie działają, więc kwartał liczy się od tego dnia. Bez niej (albo gdy wypada poza kwartałem) liczy się
    od pierwszego dnia kwartału."""
    from eliczydlo.ksiegi import model as ksiegi_model

    rok = int(koniec_kwartalu[:4])
    koniec = int(koniec_kwartalu[5:7])
    pierwszy = date(rok, koniec - 2, 1)
    ostatni = date(rok, koniec, calendar.monthrange(rok, koniec)[1])
    if poczatek is not None and pierwszy < poczatek <= ostatni:
        pierwszy = poczatek
    return ksiegi_model.okres_dla_daty(conn, pierwszy) != ksiegi_model.okres_dla_daty(conn, ostatni)


def _z_tytulu(
    tytul: str | None,
    *,
    podatek: bool,
    przecina_okres: Callable[[str], bool] | None = None,
) -> tuple[str | None, str | None, str]:
    """Klasy symbolów i okres odczytane z tytułu: (rodzaj_wplaty, okres,
    opis). KAŻDY z dwóch składników wraca tylko, gdy odczyt jest
    jednoznaczny — jeden symbol i jeden okres (`RRM M`, a dla zaliczki
    kwartalnej `RRKk`) w tytule; dwa symbole albo dwa okresy to brak odczytu, bo
    wybranie jednego z nich byłoby zgadywaniem."""
    # Tylko podatek ma rodzaj i okres z tytułu; ZUS (stały rodzaj, bez okresu)
    # i prowizja (bez rodzaju wpłaty) nie dostają zdania o tytule.
    if not podatek:
        return None, None, ""
    znorm = normalizuj_tekst(tytul)
    if not znorm:
        return None, None, "Tytuł przelewu jest pusty, więc nie mówi ani okresu, ani rodzaju wpłaty."

    klasy = _klasy_symboli(znorm)
    okresy: set[str] = set()
    for rok, miesiac in _OKRES_MIESIECZNY.findall(znorm):
        nr_miesiaca = int(miesiac)
        if 1 <= nr_miesiaca <= 12:
            okresy.add(f"20{rok}-{miesiac}")
    kwartaly: set[str] = set()
    for rok, kwartal in _OKRES_KWARTALNY.findall(znorm):
        # Zaliczka kwartalna (VAT, PIT, CIT, ryczałt) płacona RAZ za kwartał idzie w ewidencji na
        # miesiąc 3 kwartału (`zaliczki_sposob.koniec_kwartalu`), więc okres `RRKk` jest ten sam, po
        # który pytają `uslugi.zaleglosci` i `uslugi.podatki.dane_platnosci`.
        kwartaly.add(f"20{rok}-{int(kwartal) * 3:02d}")

    niemiesieczny = _OKRES_NIEMIESIECZNY.search(znorm) is not None
    rodzaj_wplaty: str | None
    okres: str | None
    if (
        len(klasy) == 1
        and klasy <= _KLASY_KWARTALNE
        and len(kwartaly) == 1
        and not okresy
        # Każdy okres niemiesięczny w tytule (roczny `26R`, kwartał spoza 1-4) musi być odczytany
        # jako kwartał, inaczej w tytule są dwa okresy i odczyt nie jest jednoznaczny.
        and len(_OKRES_NIEMIESIECZNY.findall(znorm)) == len(_OKRES_KWARTALNY.findall(znorm))
    ):
        # Kwartalny VAT (JPK-V7K, VAT-7K z okresem kwartału) to poprawny tytuł kwartalnika, nie dopłata
        # zapisana jako zaliczka miesięczna. Tak samo zaliczka PIT, CIT i ryczałtu z okresem kwartału:
        # rodzaj i okres idą do propozycji jak przy miesięcznym tytule.
        rodzaj_wplaty = next(iter(klasy))
        okres = next(iter(kwartaly))
        # Zaliczka CIT za kwartał przecinający granicę okresów obrotowych (łamany rok) nie ma jednego okresu: tytuł
        # podaje kwartał kalendarzowy, a zaliczka wpada w ewidencję miesiąca kończącego okres, którego tytuł nie wskazuje.
        if rodzaj_wplaty == "zaliczka_cit" and przecina_okres is not None and przecina_okres(okres):
            okres = None
    else:
        rodzaj_wplaty = next(iter(klasy)) if len(klasy) == 1 and not niemiesieczny else None
        okres = next(iter(okresy)) if len(okresy) == 1 else None
    fragmenty: list[str] = []
    fragmenty.append(
        f"z tytułu odczytano rodzaj wpłaty „{rodzaj_wplaty}”"
        if rodzaj_wplaty is not None
        else "z tytułu nie da się jednoznacznie odczytać rodzaju wpłaty"
    )
    fragmenty.append(
        f"okres {okres}"
        if okres is not None
        else "z tytułu nie da się jednoznacznie odczytać okresu"
    )
    return rodzaj_wplaty, okres, "; ".join(fragmenty)


def _poczatek_dzialalnosci(cfg: Konfiguracja) -> date | None:
    """Data rozpoczęcia z config.toml [dzialalnosc]; `None`, gdy jej nie ma. Program jej nie zgaduje, więc bez niej
    okres kwartału rozpoczynającego się w łamanym roku zostaje nieznany."""
    try:
        return cfg.data_rozpoczecia
    except (KeyError, KonfiguracjaError):
        return None


def zbadaj(
    cfg: Konfiguracja,
    wiersz: sqlite3.Row,
    reguly_list: tuple[Regula, ...],
    *,
    conn: sqlite3.Connection | None = None,
) -> PropozycjaWpisu | None:
    """Propozycja wpisu dla jednej pozycji (wiersz `wyciag_pozycja`) albo
    None, gdy żadna twarda cecha nie pasuje. Czysty odczyt: brak NIP-u,
    NRS-u albo złe dane rachunku NIE są odmową całej listy — tylko brakiem
    tej jednej cechy (dokładnie jak `wiersze_rachunkow` z podmiotem bez
    NIP-u)."""
    kwota = _dec(wiersz["kwota"])
    if kwota >= 0:
        return None  # tylko wypływy — wpływy prowadzi dopasowanie do faktur

    opis = str(wiersz["opis"] or "")
    rachunek = _normalizuj_rachunek(wiersz["kontrahent_rachunek"])
    data_wplaty = str(wiersz["data_waluty"])

    rodzaj: str | None = None
    uzasadnienie: str = ""

    rachunki_opisu = _rachunki_w_opisie(opis)

    # Cecha 1: mikrorachunek podatkowy z NIP podatnika — w polu odbiorcy albo
    # w opisie przelewu (banki kładą numer w różnych polach `:86:`).
    try:
        mikrorachunek_podatnika = _normalizuj_rachunek(mikrorachunek.numer(cfg.firma_nip))
    except (KeyError, AttributeError, NieprawidloweDaneError):
        mikrorachunek_podatnika = ""
    if mikrorachunek_podatnika and (
        rachunek == mikrorachunek_podatnika or mikrorachunek_podatnika in rachunki_opisu
    ):
        rodzaj = "podatek"
        uzasadnienie = (
            "Rachunek odbiorcy jest mikrorachunkiem podatkowym wyliczonym "
            f"z NIP {cfg.firma_nip} — wpłata podatku."
        )

    # Cecha 2: rachunek składkowy ZUS z configu [zus].
    if rodzaj is None:
        try:
            nrs = _normalizuj_rachunek(cfg.zus_rachunek_skladkowy)
        except (KeyError, TypeError, KonfiguracjaError):
            nrs = ""
        if nrs and (rachunek == nrs or nrs in rachunki_opisu):
            rodzaj = "zus"
            uzasadnienie = (
                "Rachunek odbiorcy jest rachunkiem składkowym ZUS z config.toml [zus]. "
                "Przelew może obejmować kilka składek: przy zatwierdzeniu podaj rodzaj składki "
                "i jej kwotę równą całemu przelewowi. Składki płatnika (DRA) idą tą samą drogą."
            )

    # Cecha 3: reguła tytułu zapisana przez użytkownika.
    if rodzaj is None:
        znorm_opis = normalizuj_tekst(opis)
        for regula in reguly_list:
            if not regula.aktywna:
                continue
            if regula.wzorzec in znorm_opis:
                rodzaj = regula.rodzaj
                uzasadnienie = (
                    f"Tytuł pasuje do reguły „{regula.etykieta}” "
                    f"(wzorzec: „{regula.wzorzec}”)."
                )
                break
        if rodzaj is None:
            return None

    # Bez połączenia nie ma okresów obrotowych do sprawdzenia; z połączeniem łamany rok nie zgaduje okresu zaliczki CIT.
    przecina = (
        None
        if conn is None
        else functools.partial(_przecina_okresy_obrotowe, conn, poczatek=_poczatek_dzialalnosci(cfg))
    )
    rodzaj_wplaty_tytul, okres_tytul, opis_tytulu = _z_tytulu(
        opis, podatek=rodzaj == "podatek", przecina_okres=przecina
    )

    rodzaj_wplaty: str | None = None
    if rodzaj == "podatek" and rodzaj_wplaty_tytul in RODZAJE_WPLAT_PODATKU:
        rodzaj_wplaty = rodzaj_wplaty_tytul

    okres: str | None = None
    if rodzaj == "podatek":
        okres = okres_tytul

    return PropozycjaWpisu(
        pozycja_id=int(wiersz["id"]),
        rodzaj=rodzaj,
        rodzaj_wplaty=rodzaj_wplaty,
        okres=okres,
        kwota=-kwota,  # wypływ jako kwota dodatnia wpłaty
        data_wplaty=data_wplaty,
        opis=opis,
        uzasadnienie=f"{uzasadnienie} {opis_tytulu}." if opis_tytulu else uzasadnienie,
    )


def powod_braku_pln(conn: sqlite3.Connection, rachunek_wlasny: str) -> str:
    """Powód, dla którego z tego rachunku własnego nie powstaje propozycja wpisu, albo pusty napis,
    gdy jego waluta to PLN. Propozycja podaje kwotę w złotych, więc waluta obca i nieznana to odmowa:
    program nie przelicza kwoty z EUR i nie zgaduje PLN (migracja 0026)."""
    powod = dopasowanie.powod_braku_waluty(conn, rachunek_wlasny)
    if powod:
        return powod
    waluta = dopasowanie.waluta_wyciagu(conn, rachunek_wlasny)
    if waluta == "PLN":
        return ""
    return (
        f"rachunek własny ma walutę {waluta}, a propozycja wpisu jest tylko w złotych; "
        "program nie przelicza kwot z innej waluty, więc rozlicz ją ręcznie w złotych"
    )


def _pozycje_bez_faktury(
    conn: sqlite3.Connection, *, okres: str | None
) -> list[sqlite3.Row]:
    """Pozycje, o które pyta rozpoznanie: bez dopasowanej faktury (ani przydziału sprzedaży, ani rozdziału na
    faktury zakupu), bez decyzji o propozycji, z ruchem pieniędzy. Pozycja z zapisanym
    „brak dopasowania" (migracja 0031) NALEŻY do tej listy — właściciel
    już stwierdził, że faktury nie ma, więc propozycja wpisu jest tym,
    czego jej jeszcze brak."""
    conn.row_factory = sqlite3.Row
    sql = """
        SELECT id, data_waluty, kwota, opis, kontrahent_rachunek, rachunek_wlasny
        FROM wyciag_pozycja
        WHERE faktura_sprzedazy_id IS NULL
          AND faktura_zakupu_id IS NULL
          AND id NOT IN (SELECT pozycja_id FROM bank_propozycja_decyzja)
          AND id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_przypisanie)
          AND id NOT IN (SELECT pozycja_id FROM wyciag_pozycja_przypisanie_zakup)
          -- Ruch zaliczki zajmuje wpłatę tylko, dopóki jego dekret jest czynny (jak w `dopasowanie`).
          AND id NOT IN (SELECT z.pozycja_id FROM zaliczka_ruch_wyciagu AS z JOIN dekret AS d ON d.id = z.dekret_id
                         WHERE d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL)
    """
    parametry: list[str] = []
    if okres is not None:
        sql += " AND substr(data_waluty, 1, 7) = ?"
        parametry.append(okres)
    sql += " ORDER BY data_waluty, id"
    return list(conn.execute(sql, parametry).fetchall())


def propozycje(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str | None = None
) -> tuple[PropozycjaWpisu, ...]:
    """Wszystkie aktualne propozycje wpisów — czysty odczyt nad bazą,
    configiem i regułami (kolejność po dacie waluty i id, jak
    `bank.dopasowanie`). `okres` ('RRRR-MM') zawęża do miesiąca daty
    waluty, jak reszta ekranów kroku 2."""
    reguly_list = reguly(conn)
    do_przejrzenia: list[PropozycjaWpisu] = []
    for wiersz in _pozycje_bez_faktury(conn, okres=okres):
        # Pozycja z rachunku bez PLN nie ma propozycji: kwota nie idzie do ewidencji w złotych.
        if powod_braku_pln(conn, wiersz["rachunek_wlasny"]):
            continue
        prop = zbadaj(cfg, wiersz, reguly_list, conn=conn)
        if prop is not None:
            do_przejrzenia.append(prop)
    return tuple(do_przejrzenia)


def pominiete(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str | None = None
) -> tuple[PominietaPozycja, ...]:
    """Pozycje, których propozycja odpadła przez rachunek bez złotych, z powodem. Lista obejmuje tylko te,
    które pasowałyby do reguły, bo reszta pozycji bez faktury nie jest niczym, co trzeba pokazać właścicielowi.
    Czysty odczyt, ten sam zakres i ta sama reguła co `propozycje`."""
    reguly_list = reguly(conn)
    wynik: list[PominietaPozycja] = []
    for wiersz in _pozycje_bez_faktury(conn, okres=okres):
        powod = powod_braku_pln(conn, wiersz["rachunek_wlasny"])
        if not powod or zbadaj(cfg, wiersz, reguly_list, conn=conn) is None:
            continue
        wynik.append(
            PominietaPozycja(
                pozycja_id=int(wiersz["id"]),
                data_waluty=str(wiersz["data_waluty"]),
                kwota=_dec(wiersz["kwota"]),
                opis=str(wiersz["opis"] or ""),
                powod=powod,
            )
        )
    return tuple(wynik)
