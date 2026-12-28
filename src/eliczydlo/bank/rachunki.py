"""Kartoteka rachunków bankowych (`rachunek_bankowy`, migracja 0026) —
walidacja IBAN i surowy zapis/dezaktywacja wierszy (ekran Rachunki bankowe).

## Dlaczego ten moduł istnieje

Migracja 0026 postawiła tabelę `rachunek_bankowy` z twardym więzem „co
najwyżej jeden rachunek domyślny" (indeks częściowy
`uq_rachunek_bankowy_domyslny`), ale żaden kod w Pythonie do niej nie
pisał — jedyny sposób wpisania wiersza był surowy SQL. A
`faktury.wystaw.wystaw` ma TWARDY stop na braku domyślnego rachunku
(`FakturyError`, kod `faktury.brak_domyslnego_rachunku`) — bez tego modułu użytkownik nie miałby
jak ten brak usunąć, czyli program nie potrafiłby wystawić NAJCZĘŚCIEJ
wystawianego dokumentu. `uslugi.bank.dodaj_rachunek`/`ustaw_rachunek_domyslny`/
`dezaktywuj_rachunek` (warstwa usług, dziennik + koperta) delegują tu
samą mechanikę zapisu: rachunek się
DEZAKTYWUJE (nigdy `DELETE`), a ponowne dodanie IBAN-u, który już jest
w kartotece jako nieaktywny, REAKTYWUJE ten sam wiersz zamiast tworzyć
duplikat albo wywalać gołe `IntegrityError`.

## Walidacja IBAN — dlaczego własna, nie zapożyczona

W repo nie ma dziś prawdziwej walidacji IBAN: `bank.mt940._rachunki_kontrahenta` to
luźne dopasowanie 26 cyfr z opcjonalnym PL (wzorzec `reguly._RE_RACHUNEK_W_OPISIE`) (wyłącznie do WYŁOWIENIA numeru z tekstu
opisu przelewu, nie do potwierdzenia jego poprawności), a
`kontrahenci.bialalista` normalizuje numer do samych cyfr wyłącznie po
to, żeby porównać go z odpowiedzią wykazu MF — też nie liczy sumy
kontrolnej. Żadne z tych dwóch miejsc nie odpowiada na pytanie „czy ten
numer w ogóle mógł powstać z prawdziwego rachunku, czy ktoś przestawił
dwie cyfry". Rachunek trafia teraz na fakturę — literówka
w nim nie jest kosmetyczna, tylko pieniądze idące donikąd. `waliduj_iban`
liczy prawdziwą sumę kontrolną ISO 7064 MOD 97-10 (dokładnie ten sam
algorytm co ISO 13616 IBAN), a nie tylko długość i prefiks.
"""

from __future__ import annotations

import re
import sqlite3

from eliczydlo.bledy import BankError

#: Wartości dopuszczone w `rachunek_bankowy.wlasciciel_typ` (CHECK,
#: migracja 0026) — powtórzone tu jako źródło błędu CZYTELNEGO dla
#: człowieka, zanim SQLite odmówi gołym `IntegrityError`.
WLASCICIEL_TYPY = ("wlasny", "kontrahent")

#: Wartości dopuszczone w `rachunek_bankowy.zrodlo` (CHECK, migracja 0026).
ZRODLA_RACHUNKU = ("recznie", "import_z_banku", "biala_lista")

#: Długość IBAN per kraj, WYŁĄCZNIE tam, gdzie ją znamy na pewno —
#: brak wpisu NIE blokuje walidacji (patrz `waliduj_iban`), bo lista
#: pełnego ISO 13616 nie jest tu potrzebna: firma przyjmuje głównie
#: rachunki polskie, a rachunek zagraniczny i tak przechodzi przez sumę
#: kontrolną, która łapie zdecydowaną większość literówek niezależnie od
#: kraju.
_DLUGOSC_IBAN: dict[str, int] = {
    "PL": 28,
}

_DLUGOSC_MIN_ISO13616 = 15
_DLUGOSC_MAX_ISO13616 = 34


def kanoniczny_iban(iban: str) -> str:
    """Postać numeru zapisywana w kartotece: same wielkie litery i cyfry. Spacje (także niełamliwe),
    myślniki i kropki znikają; każdy inny znak to odmowa, a nie cicha zamiana."""
    znaki = re.sub(r"[\s.\-]", "", iban)
    # Sprawdzane PRZED `upper()`: znaki nie-ASCII potrafią zamienić się w ASCII (`ß` w `SS`), a to byłaby cicha zamiana.
    if not re.fullmatch(r"[A-Za-z0-9]*", znaki):
        raise BankError(
            f"Numer rachunku {iban!r} zawiera znak spoza liter i cyfr. Dopuszczalne są tylko spacje i myślniki.",
            kod="bank.rachunek_bankowy",
        )
    return znaki.upper()


def znormalizuj_rachunek_wlasny(tekst: str) -> str:
    """Postać numeru rachunku własnego, którą wchodzi w klucz idempotencji wyciągu: bez spacji, kropek
    i myślników, wielkimi literami, a numer NRB (26 cyfr) z prefiksem PL. Każdy import dostaje ten
    sam zapis, więc plik z `61109...` i plik z `PL61 1090 ...` nie dają dwóch kompletów pozycji."""
    znaki = re.sub(r"[\s.\-]", "", tekst).upper()
    if re.fullmatch(r"[0-9]{26}", znaki):
        return "PL" + znaki
    return znaki


#: Polski numer rachunku (26 cyfr) z opcjonalnym PL, także ze spacjami.
_RE_RACHUNEK_PL = re.compile(r"(?<![0-9A-Z])(?:PL)?\s*(\d{2}(?:\s?\d{4}){6})(?!\d)")

#: Kształt obcego IBAN-u: kod kraju, dwie cyfry kontrolne i BBAN. Sufiks po ukośniku odcinamy wcześniej.
_RE_IBAN_OBCY = re.compile(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}")


def rachunek_z_pola_25(tresc: str) -> str | None:
    """Rachunek własny z pola `:25:` MT940, w tej samej postaci co `znormalizuj_rachunek_wlasny` dla CSV
    (`PL` + 26 cyfr dla polskiego numeru, obcy IBAN bez spacji i sufiksu). Banki dopisują ukośnik na początku,
    walutę po ukośniku albo drugą linię z nazwą. Zapis, którego nie da się rozpoznać, wraca jako None,
    a wołający go odrzuca z numerem linii. Klucz wyciągu liczy się z tej postaci, więc wyciąg zapisany
    wcześniej surowym `:25:` rozpoznaje się przez to samo wyjście parsera (`model._wyciag_pod_starym_kluczem`)."""
    pierwsza = (tresc.strip().splitlines() or [""])[0].strip()
    trafienie = _RE_RACHUNEK_PL.search(pierwsza.upper())
    if trafienie is not None:
        return "PL" + "".join(trafienie.group(1).split())
    kandydat = pierwsza.lstrip("/").split("/")[0].replace(" ", "").upper()
    if not kandydat.startswith("PL") and _RE_IBAN_OBCY.fullmatch(kandydat):
        return kandydat
    return None


def waliduj_iban(iban: str) -> None:
    """Sprawdza `iban` jako IBAN: format (2 litery kraju + 2 cyfry
    kontrolne + BBAN alfanumeryczny) i sumę kontrolną ISO 7064 MOD 97-10.

    Podnosi `BankError` z kodem `bank.rachunek_bankowy` i konkretnym powodem
    — nie zwraca
    `bool`, bo wołający i tak nie ma nic sensownego do zrobienia poza
    odmową, a treść błędu (ZŁA DŁUGOŚĆ kontra ZŁA SUMA KONTROLNA) jest
    tym, co ma trafić do użytkownika.

    Algorytm sumy kontrolnej (ISO 13616): przenieś pierwsze 4 znaki
    (kraj + cyfry kontrolne) na koniec, zamień każdą literę na DWIE
    cyfry dziesiętne (A=10 ... Z=35 — dokładnie to, co robi
    `int(znak, 36)` w Pythonie dla pojedynczego znaku), złóż w jedną
    liczbę i sprawdź `% 97 == 1`. Ta sama suma łapie przestawienie dwóch
    cyfr i pojedynczą literówkę z prawdopodobieństwem bliskim 100% —
    dokładnie klasa błędów, przed którą ten moduł ma chronić."""
    znormalizowany = kanoniczny_iban(iban)

    if not (_DLUGOSC_MIN_ISO13616 <= len(znormalizowany) <= _DLUGOSC_MAX_ISO13616):
        raise BankError(
            f"Numer rachunku {iban!r} ma niepoprawną długość jako IBAN "
            f"({len(znormalizowany)} znaków po usunięciu spacji/myślników — "
            f"IBAN ma od {_DLUGOSC_MIN_ISO13616} do {_DLUGOSC_MAX_ISO13616}).",
            kod="bank.rachunek_bankowy"
        )
    if not (znormalizowany[:2].isalpha() and znormalizowany[2:4].isdigit()):
        raise BankError(
            f"Numer rachunku {iban!r} nie ma postaci IBAN — pierwsze dwa "
            "znaki powinny być literami kraju (np. 'PL'), a kolejne dwa "
            "cyframi kontrolnymi.", kod="bank.rachunek_bankowy"
        )

    kraj = znormalizowany[:2]
    oczekiwana_dlugosc = _DLUGOSC_IBAN.get(kraj)
    if oczekiwana_dlugosc is not None and len(znormalizowany) != oczekiwana_dlugosc:
        raise BankError(
            f"Numer rachunku {iban!r}: IBAN kraju {kraj} powinien mieć "
            f"{oczekiwana_dlugosc} znaków, ma {len(znormalizowany)}.", kod="bank.rachunek_bankowy"
        )

    przestawiony = znormalizowany[4:] + znormalizowany[:4]
    cyfrowo = "".join(str(int(znak, 36)) for znak in przestawiony)

    if int(cyfrowo) % 97 != 1:
        raise BankError(
            f"Numer rachunku {iban!r} nie przechodzi sumy kontrolnej IBAN "
            "(MOD 97) — sprawdź, czy nie ma literówki albo przestawionych "
            "cyfr.", kod="bank.rachunek_bankowy"
        )


def wstaw_rachunek(
    conn: sqlite3.Connection,
    *,
    wlasciciel_typ: str,
    wlasciciel_nip: str | None,
    wlasciciel_nazwa: str,
    iban: str,
    nazwa_banku: str | None,
    waluta: str,
    zrodlo: str,
    domyslny: bool,
) -> int:
    """Surowy zapis nowego wiersza `rachunek_bankowy`. BEZ `dziennik`/
    `operacja` — to robi wołający w `uslugi.bank.dodaj_rachunek`, warstwa
    niżej nie wie nic o kopertach ani o dzienniku zdarzeń.

    WOŁAJĄCY MUSI już być w transakcji (`core.transakcja.transakcja`):
    gdy `domyslny=True`, ta funkcja najpierw ZDEJMUJE flagę ze starego
    rachunku domyślnego, dopiero potem wstawia nowy z `domyslny=1` —
    dwa zapisy, które muszą się zatwierdzić razem. Poza transakcją
    zostawiałyby na chwilę zero rachunków domyślnych, co przy równoległym
    zapisie mogłoby zderzyć się z inną operacją. Kolejność (najpierw
    zdjęcie, potem wstawienie) współpracuje z indeksem częściowym
    `uq_rachunek_bankowy_domyslny` (migracja 0026) zamiast go obchodzić:
    gdyby wstawienie poszło PRZED zdjęciem starego, dwa wiersze z
    `domyslny=1` naruszyłyby unikalność i SQLite i tak by odmówił —
    tylko z mniej czytelnym komunikatem niż ten moduł.

    IBAN już obecny w kartotece jako NIEAKTYWNY (`dezaktywuj_rachunek`,
    NIE dostaje drugiego wiersza — ta funkcja REAKTYWUJE
    istniejący, nadpisując go najnowszymi danymi (właściciel wraca do
    banku, z którego wcześniej wyszedł, to realny przypadek, nie
    teoretyczny). IBAN już obecny jako AKTYWNY odmawia błędem, nie
    gołym `IntegrityError` z indeksu `uq_rachunek_bankowy_iban`. Zwraca
    wtedy `id` REAKTYWOWANEGO wiersza, nie nowego — wołający NIE MOŻE
    założyć, że zwrócone `id` jest zawsze świeże z `AUTOINCREMENT`.

    Zwraca `id` wiersza (nowego albo reaktywowanego)."""
    # Kod ISO 4217 sprawdza się tu, przed wstawieniem: inaczej CHECK migracji 0026 zwraca surowy
    # `IntegrityError` zamiast komunikatu. Ten sam wzorzec co `ustaw_walute_rachunku`.
    if not re.fullmatch(r"[A-Z]{3}", waluta):
        raise BankError(f"Waluta {waluta!r} nie jest trzyliterowym kodem ISO 4217 wielkimi literami.", kod="bank.waluta")
    if wlasciciel_typ not in WLASCICIEL_TYPY:
        raise BankError(
            f"wlasciciel_typ={wlasciciel_typ!r} nie jest jednym z "
            f"{WLASCICIEL_TYPY}.", kod="bank.rachunek_bankowy"
        )
    if zrodlo not in ZRODLA_RACHUNKU:
        raise BankError(
            f"zrodlo={zrodlo!r} nie jest jednym z {ZRODLA_RACHUNKU}.",
            kod="bank.rachunek_bankowy"
        )
    if not wlasciciel_nazwa.strip():
        raise BankError("wlasciciel_nazwa nie może być puste.", kod="bank.rachunek_bankowy")
    if domyslny and wlasciciel_typ != "wlasny":
        raise BankError(
            f"Rachunek domyślny może być wyłącznie WŁASNY (wlasciciel_typ="
            f"{wlasciciel_typ!r} nie kwalifikuje się) — ten sam więz pilnuje "
            "tego w schemacie (migracja 0026, CHECK na kolumnie domyslny).",
            kod="bank.rachunek_bankowy"
        )

    kanon = kanoniczny_iban(iban)
    waliduj_iban(kanon)
    # Klucz jak kolumna `iban_znormalizowany` (migracja 0026): kanoniczny numer bez prefiksu PL.
    klucz = kanon[2:] if kanon.startswith("PL") else kanon

    # Rachunek o tym samym IBAN (po normalizacji identycznej z kolumną
    # generowaną `iban_znormalizowany`, migracja 0026) MOŻE już być w
    # kartotece jako NIEAKTYWNY — realny przypadek: właściciel wraca do
    # banku, z którego wcześniej wyszedł. Naiwny INSERT
    # wpadłby na `uq_rachunek_bankowy_iban` (indeks obejmuje WSZYSTKIE
    # wiersze, nie tylko aktywne — IBAN jest z definicji unikalny w
    # skali świata niezależnie od statusu) i skończyłby gołym
    # `IntegrityError`, zamiast REAKTYWOWAĆ wiersz, który i tak już niesie
    # historyczny kontekst (nazwa banku, właściciel) dla faktur
    # wystawionych, zanim rachunek został zamknięty. Wyszukanie PRZED
    # próbą wstawienia, nie `except IntegrityError` po niej — czytelniej
    # i bez zgadywania, KTÓRY z kilku możliwych więzów odmówił.
    istniejacy = conn.execute(
        "SELECT id, aktywny, waluta FROM rachunek_bankowy WHERE iban_znormalizowany = ?",
        (klucz,),
    ).fetchone()

    if istniejacy is not None:
        istniejacy_id, istniejacy_aktywny, istniejacy_waluta = int(istniejacy[0]), istniejacy[1], istniejacy[2]
        if istniejacy_aktywny:
            raise BankError(
                f"Rachunek {kanon} już jest w kartotece jako AKTYWNY "
                f"(#{istniejacy_id}) — IBAN musi być unikalny "
                "(uq_rachunek_bankowy_iban, migracja 0026).", kod="bank.rachunek_bankowy"
            )
        # Znana waluta zmienia się przy reaktywacji tylko wtedy, gdy rachunek nie ma pozycji ani wyciągu
        # (jak w `ustaw_walute_rachunku`): dopasowania liczono w niej. Waluta NULL jest nieznana, więc podana zostaje.
        if istniejacy_waluta is not None and istniejacy_waluta != waluta and ma_pozycje_lub_wyciagi(conn, kanon):
            raise BankError(
                f"Rachunek {kanon} w kartotece (#{istniejacy_id}) ma walutę {istniejacy_waluta} "
                f"i ma pozycje albo wyciągi. Reaktywacja w walucie {waluta} odmawia: "
                f"dopasowania liczono w walucie {istniejacy_waluta}.",
                kod="bank.rachunek_bankowy",
            )
        # Nieaktywny wiersz o tym IBAN — REAKTYWACJA (nadpisanie danych
        # najnowszymi podanymi przez wołającego), nie nowy wiersz: nowy
        # i tak by nie powstał (ten sam IBAN, ten sam indeks unikalny).
        if domyslny:
            conn.execute("UPDATE rachunek_bankowy SET domyslny = 0 WHERE domyslny = 1")
        conn.execute(
            """
            UPDATE rachunek_bankowy
               SET wlasciciel_typ = ?, wlasciciel_nip = ?, wlasciciel_nazwa = ?,
                   iban = ?, nazwa_banku = ?, waluta = ?, zrodlo = ?,
                   aktywny = 1, powod_dezaktywacji = NULL, domyslny = ?
             WHERE id = ?
            """,
            (
                wlasciciel_typ,
                wlasciciel_nip,
                wlasciciel_nazwa,
                kanon,
                nazwa_banku,
                waluta,
                zrodlo,
                1 if domyslny else 0,
                istniejacy_id,
            ),
        )
        return istniejacy_id

    if domyslny:
        conn.execute("UPDATE rachunek_bankowy SET domyslny = 0 WHERE domyslny = 1")

    kursor = conn.execute(
        """
        INSERT INTO rachunek_bankowy
            (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban,
             nazwa_banku, waluta, zrodlo, aktywny, domyslny)
        VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
        """,
        (
            wlasciciel_typ,
            wlasciciel_nip,
            wlasciciel_nazwa,
            kanon,
            nazwa_banku,
            waluta,
            zrodlo,
            1 if domyslny else 0,
        ),
    )
    return int(kursor.lastrowid or 0)


def _klucz_zapisany_rachunek(surowy: str) -> str:
    """Klucz rachunku z zapisu `wyciag_pozycja` albo `bank_wyciag`, surowego albo nie: ta sama postać co
    `iban_znormalizowany` kartoteki, czyli bez prefiksu PL. Zapisy sprzed zmiany parsera mają ukośnik, walutę albo spacje."""
    postac = rachunek_z_pola_25(surowy) or znormalizuj_rachunek_wlasny(surowy)
    return postac[2:] if postac.startswith("PL") else postac


def ma_pozycje_lub_wyciagi(conn: sqlite3.Connection, iban: str) -> bool:
    """Czy rachunek o tym IBAN-ie ma choćby jedną pozycję albo wyciąg. Dopasowania i propozycje liczy się w walucie
    rachunku, więc taki rachunek nie zmienia waluty. Porównanie idzie po kluczu, żeby zapisy starym parserem też się liczyły."""
    klucz = _klucz_zapisany_rachunek(iban)
    for zapis in conn.execute(
        "SELECT rachunek_wlasny FROM wyciag_pozycja UNION SELECT rachunek_wlasny FROM bank_wyciag"
    ).fetchall():
        if _klucz_zapisany_rachunek(zapis[0]) == klucz:
            return True
    return False


def ustaw_walute_rachunku(conn: sqlite3.Connection, rachunek_id: int, waluta: str) -> None:
    """Zapisuje walutę rachunku. Rachunek bez waluty dostaje ją zawsze: nic nie było liczone w walucie, a wyciąg CSV
    jej nie podaje. Znaną walutę zmienia się tylko przy rachunku bez pozycji i bez wyciągu, bo dopasowania
    i propozycje liczy się w tej walucie. Odmawia dla nieznanego albo dezaktywowanego rachunku, dla tej samej waluty
    i dla kodu innego niż trzy wielkie litery (ISO 4217)."""
    if not re.fullmatch(r"[A-Z]{3}", waluta):
        raise BankError(f"Waluta {waluta!r} nie jest trzyliterowym kodem ISO 4217.", kod="bank.waluta")
    wiersz = conn.execute(
        "SELECT waluta, aktywny, iban FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)
    ).fetchone()
    if wiersz is None:
        raise BankError(f"Nie ma rachunku bankowego #{rachunek_id}.", kod="bank.rachunek_bankowy")
    znana, aktywny, iban = wiersz[0], wiersz[1], wiersz[2]
    if not aktywny:
        raise BankError(
            f"Rachunek #{rachunek_id} jest dezaktywowany; walutę ustawia się na aktywnym.",
            kod="bank.rachunek_bankowy",
        )
    if znana == waluta:
        raise BankError(
            f"Rachunek #{rachunek_id} ma już walutę {znana}; nic do zmiany.", kod="bank.rachunek_bankowy"
        )
    if znana is not None and ma_pozycje_lub_wyciagi(conn, iban):
        raise BankError(
            f"Rachunek #{rachunek_id} ma już walutę {znana} i ma pozycje albo wyciągi: dopasowania liczono w niej, "
            "więc waluty nie zmienia się. Zmiana jest możliwa tylko przy rachunku bez pozycji i wyciągu.",
            kod="bank.rachunek_bankowy",
        )
    conn.execute("UPDATE rachunek_bankowy SET waluta = ? WHERE id = ?", (waluta, rachunek_id))


def ustaw_rachunek_vat(conn: sqlite3.Connection, rachunek_id: int, rachunek_vat: bool) -> None:
    """Oznacza rachunek własny jako rachunek VAT (art. 108b ustawy o VAT) albo zdejmuje tę flagę. Flaga z kartoteki
    wybiera konto środków dla ruchów z wyciągu (131 zamiast 130), także gdy żaden wniosek o przekazanie środków nie
    wskazuje tego rachunku. Odmawia dla nieznanego, dezaktywowanego i obcego (kontrahenta) rachunku oraz dla tej
    samej wartości, która już stoi w kartotece."""
    wiersz = conn.execute(
        "SELECT wlasciciel_typ, aktywny, rachunek_vat FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)
    ).fetchone()
    if wiersz is None:
        raise BankError(f"Nie ma rachunku bankowego #{rachunek_id}.", kod="bank.rachunek_bankowy")
    wlasciciel_typ, aktywny, obecna = wiersz[0], wiersz[1], bool(wiersz[2])
    if wlasciciel_typ != "wlasny":
        raise BankError(
            f"Rachunek #{rachunek_id} nie jest rachunkiem WŁASNYM (wlasciciel_typ={wlasciciel_typ!r}), "
            "a flaga VAT dotyczy wyłącznie rachunku własnego.",
            kod="bank.rachunek_bankowy",
        )
    if not aktywny:
        raise BankError(
            f"Rachunek #{rachunek_id} jest dezaktywowany; flagę VAT ustawia się na aktywnym.",
            kod="bank.rachunek_bankowy",
        )
    if obecna == rachunek_vat:
        stan = "tak" if rachunek_vat else "nie"
        raise BankError(
            f"Rachunek #{rachunek_id} ma już flagę rachunku VAT ustawioną na {stan}; nic do zmiany.",
            kod="bank.rachunek_bankowy",
        )
    conn.execute("UPDATE rachunek_bankowy SET rachunek_vat = ? WHERE id = ?", (int(rachunek_vat), rachunek_id))


def ustaw_domyslny_rachunek(conn: sqlite3.Connection, rachunek_id: int) -> None:
    """Przełącza rachunek domyślny na `rachunek_id` — zdejmuje flagę ze
    starego, ustawia na nowym, w JEDNEJ transakcji otwartej przez
    wołającego (ten sam powód co w `wstaw_rachunek`).

    Nie dotyka ŻADNEJ już wystawionej faktury: `faktura_sprzedazy.
    rachunek_bankowy_iban`/`_bank` (migracja 0027) to SNAPSHOT wzięty w
    chwili wystawienia, nie wskaźnik na ten wiersz — zmiana rachunku
    domyślnego zmienia wyłącznie to, co dostanie NASTĘPNA faktura."""
    wiersz = conn.execute(
        "SELECT wlasciciel_typ, aktywny FROM rachunek_bankowy WHERE id = ?",
        (rachunek_id,),
    ).fetchone()
    if wiersz is None:
        raise BankError(f"Nie ma rachunku bankowego #{rachunek_id}.", kod="bank.rachunek_bankowy")
    wlasciciel_typ, aktywny = wiersz[0], wiersz[1]
    if wlasciciel_typ != "wlasny":
        raise BankError(
            f"Rachunek #{rachunek_id} nie jest rachunkiem WŁASNYM "
            f"(wlasciciel_typ={wlasciciel_typ!r}) — domyślny może być "
            "wyłącznie rachunek własny.", kod="bank.rachunek_bankowy"
        )
    if not aktywny:
        raise BankError(
            f"Rachunek #{rachunek_id} jest nieaktywny — nie może być domyślny.",
            kod="bank.rachunek_bankowy"
        )

    conn.execute("UPDATE rachunek_bankowy SET domyslny = 0 WHERE domyslny = 1")
    conn.execute("UPDATE rachunek_bankowy SET domyslny = 1 WHERE id = ?", (rachunek_id,))


def dezaktywuj_rachunek(conn: sqlite3.Connection, rachunek_id: int, *, powod: str) -> None:
    """Dezaktywuje `rachunek_id` — NIGDY `DELETE` (reguła zapisana w
    migracji 0026: „Rachunek się DEZAKTYWUJE, nie kasuje"). Faktury już
    wystawione trzymają w
    migawkowych kolumnach (migracja 0027) WYŁĄCZNIE IBAN — nazwa banku i
    właściciel żyją tylko w tym wierszu kartoteki. Skasowanie go
    zostawiłoby historyczną fakturę z numerem rachunku bez kontekstu.

    Idempotentna jak `ustaw_domyslny_rachunek`: dezaktywacja już
    nieaktywnego rachunku nie jest błędem, tylko nadpisuje `powod` —
    właściciel mógł zamknąć rachunek dawno, a `powod` dopisać dopiero
    teraz, kiedy dotarł do tego ekranu.

    Rachunek DOMYŚLNY odmawia z czytelnym powodem, zanim dojdzie do
    CHECK-u `domyslny = 0 OR aktywny = 1` (migracja 0026) — ten sam wzór
    co w `wstaw_rachunek`/`ustaw_domyslny_rachunek`: kod współpracuje ze
    schematem, nie zgaduje, który więz odmówi. Wołający musi najpierw
    ustawić inny rachunek domyślny (`ustaw_domyslny_rachunek`)."""
    if not powod.strip():
        raise BankError("powod dezaktywacji nie może być pusty.", kod="bank.rachunek_bankowy")

    wiersz = conn.execute(
        "SELECT domyslny FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)
    ).fetchone()
    if wiersz is None:
        raise BankError(f"Nie ma rachunku bankowego #{rachunek_id}.", kod="bank.rachunek_bankowy")
    if wiersz[0]:
        raise BankError(
            f"Rachunek #{rachunek_id} jest domyślny — ustaw inny rachunek "
            "domyślny (ustaw_domyslny_rachunek) przed dezaktywacją tego "
            "(CHECK domyslny=0 OR aktywny=1, migracja 0026).", kod="bank.rachunek_bankowy"
        )

    conn.execute(
        "UPDATE rachunek_bankowy SET aktywny = 0, powod_dezaktywacji = ? WHERE id = ?",
        (powod.strip(), rachunek_id),
    )
