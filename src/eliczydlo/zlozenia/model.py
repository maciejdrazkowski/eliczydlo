"""Rejestr złożeń dokumentów do urzędów — zapis, odczyt, zestawienie.

## Po co to istnieje

Zapłata i złożenie deklaracji to DWA osobne obowiązki, z osobnymi
sankcjami. Program dowodził dotąd tylko tego, co wysyłał sam:
`jpk_v7m_wysylka` i `proba_wysylki_ksef`. ZUS DRA składana przez
ePłatnik nie zostawiała w bazie śladu, więc na pytanie „czy deklaracja
za lipiec poszła" program odpowiadał wyłącznie kwotą z `wplata` — czyli
odpowiadał na inne pytanie.

## Dlaczego wpis bywa ręczny

ZUS nie udostępnia publicznego API dla płatnika składek
a e-Deklaracje wymagają podpisu
kwalifikowanego albo danych autoryzujących. Plik KEDU z DRA program
tworzy sam (`zus dra-kedu`), ale import do ePłatnika i wysyłkę robi
właściciel. Tych torów program nie wykona za człowieka i nie udaje, że
wykona. Kolumna `zrodlo`
rozstrzyga, kto złożył: `'program'` czy `'recznie'`. Bez niej rejestr
sugerowałby wysyłkę, której nie było.

## Co ten moduł mierzy, a czego nie

`zapisz` przyjmuje to, co widnieje na POTWIERDZENIU urzędu — datę,
identyfikator, status. Nie wylicza ich i nie zgaduje. Wyjątkiem jest
`sha256_pliku` (migracja 0049): skrót złożonego pliku liczy warstwa
usług z samego pliku, nigdy nie przepisuje go z ręki człowieka. `zestawienie`
czyta widok `v_zlozenie`, który scala tę tabelę z dwoma istniejącymi
torami wysyłki; próba KSeF nierozstrzygnięta nie jest złożeniem i widok
jej nie pokazuje."""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.core.kwoty import parsuj_kwote

#: Kanały, którymi dokument trafia do urzędu poza torami JPK i KSeF.
#: Kanały, którymi dokument trafia do urzędu poza torami JPK i KSeF, plus
#: `jpk_v7k` — ręczne odnotowanie kwartalnego JPK_V7K złożonego poza
#: programem. Wartość jest ta sama, którą widok `v_zlozenie` (migracja 0057)
#: nadaje wysyłkom programu, więc predykat złożenia
#: (`WARUNEK_JPK_V7K`: `kanal = 'jpk_v7k' OR rodzaj = 'JPK_V7K'`) czyta
#: złożenie z obu torów tak samo.
KANALY: tuple[str, ...] = ("zus_dra", "edeklaracje", "ceidg", "jpk_v7k", "inny")

#: Stany złożenia. `wyslane` znaczy „poszło i czeka", `przyjete` —
#: „urząd potwierdził", `odrzucone` — „wróciło z błędem".
STATUSY: tuple[str, ...] = ("wyslane", "przyjete", "odrzucone")

ZRODLA: tuple[str, ...] = ("program", "recznie")

_OKRES_MIESIAC = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
#: Data złożenia: dzień, a opcjonalnie godzina i minuta. Ta sama postać, co w
#: potwierdzeniach urzędów; resztę odmawiamy, a daty nieistniejącej nie przepuszczamy.
_ZLOZONO = re.compile(r"\d{4}-\d{2}-\d{2}( ([01]\d|2[0-3]):[0-5]\d)?")
_OKRES_ROK = re.compile(r"\d{4}")
#: Ten sam warunek co CHECK kolumny `zlozenie.sha256_pliku` (migracja 0049).
_SHA256 = re.compile(r"[0-9a-f]{64}")

#: Dokumenty roczne (rodzaj po normalizacji `klucz_rodzaju`: wielkie litery, bez
#: spacji, myślników i podkreśleń) → nazwa w komunikacie. Okres miesiąca albo brak okresu przy
#: nich zrywa dopasowanie złożenia do roku, za który zeznanie jest składane
#: (zaległość PIT-36L, bramka wpłat). PIT-36, PIT-28 i CIT-8 mają okres roczny,
#: bo do nich wchodzą zaliczki liczone per okres.
_RODZAJE_ROCZNE: dict[str, str] = {
    "PIT36L": "PIT-36L",
    "PIT36": "PIT-36",
    "PIT28": "PIT-28",
    "CIT8": "CIT-8",
    "CIT8E": "CIT-8E",
    "PIT8AR": "PIT-8AR",
    "PIT11": "PIT-11",
    "PIT4R": "PIT-4R",
}

#: Dokumenty bezokresowe (rodzaj po `klucz_rodzaju`) → nazwa w komunikacie. Okres przy nich to wpisanie
#: wartości, której na dokumencie nie ma, więc program go odmawia zamiast zapisać.
_RODZAJE_BEZOKRESOWE: dict[str, str] = {
    "VATZ": "VAT-Z",
    "VATR": "VAT-R",
    "CEIDG1": "CEIDG-1",
}


@dataclass(frozen=True)
class Zlozenie:
    """Jeden fakt złożenia dokumentu w urzędzie."""

    id: int | None
    kanal: str
    rodzaj: str
    okres: str | None
    identyfikator: str | None
    kwota: str | None
    zlozono: str
    status: str
    zrodlo: str
    sciezka_potwierdzenia: str | None
    uwagi: str | None
    sha256_pliku: str | None = None
    #: Numer deklaracji DRA z pliku (01 pierwotna, 02 i dalej korekty); `None` poza ZUS DRA i przy wpisie bez pliku.
    numer_dokumentu: int | None = None


def _sprawdz_ze_zbioru(nazwa: str, wartosc: str, dozwolone: tuple[str, ...]) -> None:
    if wartosc not in dozwolone:
        raise NieprawidloweDaneError(
            f"Nieznana wartość pola „{nazwa}”: {wartosc!r}.\n"
            f"CO ZROBIĆ: użyj jednej z: {', '.join(dozwolone)}.", kod="zlozenia.zle_dane"
        )


def _sprawdz_okres(okres: str | None) -> None:
    """Okres to 'YYYY-MM', 'YYYY' albo nic.

    Dokumenty bezokresowe (CEIDG-1, VAT-R) okresu nie mają i wymuszanie
    go byłoby wpisaniem wartości, której na dokumencie nie ma."""
    if okres is None:
        return
    if not (_OKRES_MIESIAC.fullmatch(okres) or _OKRES_ROK.fullmatch(okres)):
        raise NieprawidloweDaneError(
            f"Okres {okres!r} nie jest ani miesiącem 'YYYY-MM', ani rokiem "
            "'YYYY'.\nCO ZROBIĆ: podaj np. '2026-08' albo '2026', albo "
            "pomiń okres dla dokumentu bezokresowego.", kod="zlozenia.zle_dane"
        )


def _sprawdz_okres_roczny(rodzaj: str, okres: str | None) -> None:
    """Dokument roczny (PIT-36L, PIT-11) wymaga okresu 'YYYY'."""
    nazwa = _RODZAJE_ROCZNE.get(klucz_rodzaju(rodzaj))
    if nazwa is not None and (okres is None or not _OKRES_ROK.fullmatch(okres)):
        raise NieprawidloweDaneError(
            f"{nazwa} wymaga okresu RRRR (podano {okres!r}).\n"
            "CO ZROBIĆ: wpisz rok, którego dotyczy dokument, np. '2026'.", kod="zlozenia.zle_dane"
        )


def _sprawdz_okres_bezokresowy(rodzaj: str, okres: str | None) -> None:
    """Dokument bezokresowy (VAT-Z, VAT-R, CEIDG-1) nie przyjmuje okresu."""
    nazwa = _RODZAJE_BEZOKRESOWE.get(klucz_rodzaju(rodzaj))
    if nazwa is not None and okres is not None:
        raise NieprawidloweDaneError(
            f"{nazwa} jest dokumentem bezokresowym, okres {okres!r} nie pasuje do niego.\n"
            "CO ZROBIĆ: wyczyść pole okresu, zostaw je puste.", kod="zlozenia.zle_dane"
        )


def _okres_ift_ma_ksztalt(rodzaj: str, okres: str | None) -> bool:
    """Kształt okresu IFT: IFT-1R za rok wypłat (`RRRR`), IFT-2R za miesiąc końca okresu obrotowego spółki (`RRRR-MM`).
    Inne rodzaje tej reguły nie mają."""
    klucz = klucz_rodzaju(rodzaj)
    if klucz == "IFT1R":
        return okres is not None and _OKRES_ROK.fullmatch(okres) is not None
    if klucz == "IFT2R":
        return okres is not None and _OKRES_MIESIAC.fullmatch(okres) is not None
    return True


def _sprawdz_okres_ift(rodzaj: str, okres: str | None) -> None:
    """IFT-2R z samym rokiem albo bez okresu wskazywałby dwa okresy obrotowe naraz (oba zaczynające się w tym roku),
    a IFT-1R bez roku nie wskazuje, za który rok wypłat jest informacja. Skrzynka czyta ten sam kształt."""
    if _okres_ift_ma_ksztalt(rodzaj, okres):
        return
    if klucz_rodzaju(rodzaj) == "IFT1R":
        raise NieprawidloweDaneError(
            f"IFT-1R wymaga okresu RRRR, czyli roku wypłat (podano {okres!r}).\n"
            "CO ZROBIĆ: wpisz rok, którego dotyczy informacja, np. '2026'.", kod="zlozenia.zle_dane"
        )
    raise NieprawidloweDaneError(
        f"IFT-2R wymaga okresu RRRR-MM, czyli miesiąca końca okresu obrotowego (podano {okres!r}).\n"
        "CO ZROBIĆ: wpisz miesiąc końca okresu, np. '2027-06' dla okresu 01.07.2026–30.06.2027.",
        kod="zlozenia.zle_dane",
    )


_NAZWY_MIESIECZNE = {"ZUSDRA": "ZUS DRA", "JPKV7M": "JPK_V7M", "JPKV7K": "JPK_V7K"}


def _sprawdz_okres_dra(kanal: str, rodzaj: str, okres: str | None) -> None:
    """DRA i JPK składają się za miesiąc. Predykat złożenia szuka po `okres = ?`, więc wpis bez okresu
    nie zamknąłby żadnego obowiązku, a okres roczny rozliczenia z umowami nie wskaże. Rejestr odmawia go od razu."""
    klucz = klucz_rodzaju(rodzaj)
    if not ((kanal == "zus_dra" and klucz == "ZUSDRA") or klucz in ("JPKV7M", "JPKV7K")):
        return
    if okres is not None and _OKRES_MIESIAC.fullmatch(okres):
        return
    podano = "brak okresu" if okres is None else f"okres {okres!r}"
    raise NieprawidloweDaneError(
        f"{_NAZWY_MIESIECZNE.get(klucz, 'ZUS DRA')} składa się za miesiąc (RRRR-MM), podano {podano}.\n"
        "CO ZROBIĆ: wpisz miesiąc, którego dotyczy złożenie, np. '2026-08'.", kod="zlozenia.zle_dane"
    )


def sprawdz_zlozono(zlozono: str) -> None:
    """Data albo znacznik czasu z potwierdzenia urzędu.

    Minimum to 'YYYY-MM-DD'; dłuższy zapis (np. '2026-03-02 11:03')
    zostaje w takiej postaci, w jakiej wystawił go urząd — obcinanie
    godziny gubiłoby część dowodu."""
    odmowa = NieprawidloweDaneError(
        f"Data złożenia {zlozono!r} musi mieć postać 'RRRR-MM-DD' albo 'RRRR-MM-DD GG:MM', "
        "z istniejącą datą.\n"
        "CO ZROBIĆ: przepisz datę z potwierdzenia urzędu, np. "
        "'2026-09-01' albo '2026-09-01 11:03'.", kod="zlozenia.zle_dane"
    )
    if not _ZLOZONO.fullmatch(zlozono):
        raise odmowa
    try:
        date.fromisoformat(zlozono[:10])
    except ValueError as blad:
        raise odmowa from blad


def _kwota_zapisu(kwota: str | None) -> str | None:
    """Kwota złożenia zapisana w groszach jak `800.00`. `parsuj_kwote` czyta „800,00” i „1 234,56”; zapis z przecinkiem
    trafiał dotąd do bazy tekstem, którego czytnik nadpłat nie rozumiał. Ułamek poniżej grosza to odmowa, nie zaokrąglenie."""
    if kwota is None or not kwota.strip():
        return None
    wartosc = parsuj_kwote(kwota)
    if wartosc != wartosc.quantize(Decimal("0.01")):
        raise NieprawidloweDaneError(
            f"Kwota złożenia „{kwota}” ma więcej niż dwa miejsca po przecinku.", kod="zlozenia.zle_dane"
        )
    return f"{wartosc:.2f}"


def zapisz(
    conn: sqlite3.Connection,
    *,
    kanal: str,
    rodzaj: str,
    zlozono: str,
    status: str = "wyslane",
    zrodlo: str = "recznie",
    okres: str | None = None,
    identyfikator: str | None = None,
    kwota: str | None = None,
    sciezka_potwierdzenia: str | None = None,
    uwagi: str | None = None,
    sha256_pliku: str | None = None,
    numer_dokumentu: int | None = None,
) -> int:
    """Zapisuje fakt złożenia i zwraca `id` wiersza."""
    _sprawdz_ze_zbioru("kanal", kanal, KANALY)
    _sprawdz_ze_zbioru("status", status, STATUSY)
    _sprawdz_ze_zbioru("zrodlo", zrodlo, ZRODLA)
    _sprawdz_okres(okres)
    _sprawdz_okres_roczny(rodzaj, okres)
    _sprawdz_okres_ift(rodzaj, okres)
    _sprawdz_okres_dra(kanal, rodzaj, okres)
    kwota = _kwota_zapisu(kwota)
    sprawdz_zlozono(zlozono)
    if kanal == "zus_dra" and klucz_rodzaju(rodzaj) != "ZUSDRA":
        raise NieprawidloweDaneError(
            f"Kanał „zus_dra” przyjmuje wyłącznie rodzaj „ZUS DRA”, podano {rodzaj!r}.\n"
            "CO ZROBIĆ: odnotuj ten dokument w kanale „inny”, a DRA z rodzajem „ZUS DRA”.",
            kod="zlozenia.zle_dane",
        )
    _sprawdz_okres_bezokresowy(rodzaj, okres)
    if not rodzaj.strip():
        raise NieprawidloweDaneError(
            "Pole „rodzaj” jest puste.\nCO ZROBIĆ: podaj nazwę dokumentu "
            "tak, jak nazywa go urząd, np. 'ZUS DRA' albo 'PIT-36L'.", kod="zlozenia.zle_dane"
        )
    if sha256_pliku is not None and not _SHA256.fullmatch(sha256_pliku):
        raise NieprawidloweDaneError(
            f"Skrót pliku {sha256_pliku!r} nie jest SHA-256 (64 znaki 0-9a-f).", kod="zlozenia.zle_dane"
        )
    if numer_dokumentu is not None and not (1 <= numer_dokumentu <= 99):
        raise NieprawidloweDaneError(
            f"Numer dokumentu {numer_dokumentu!r} nie jest z zakresu 1-99.", kod="zlozenia.zle_dane"
        )

    kursor = conn.execute(
        """
        INSERT INTO zlozenie (
            kanal, rodzaj, okres, identyfikator, kwota, zlozono,
            status, zrodlo, sciezka_potwierdzenia, uwagi, sha256_pliku,
            numer_dokumentu
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            kanal,
            rodzaj.strip(),
            okres,
            identyfikator,
            kwota,
            zlozono,
            status,
            zrodlo,
            sciezka_potwierdzenia,
            uwagi,
            sha256_pliku,
            numer_dokumentu,
        ),
    )
    id_wiersza = kursor.lastrowid
    assert id_wiersza is not None
    return id_wiersza


def uzupelnij_sciezke_potwierdzenia(conn: sqlite3.Connection, *, id_wpisu: int, sciezka: str) -> None:
    """Wpisuje ścieżkę potwierdzenia (UPO) do wiersza, który jej jeszcze nie ma. Istniejącej ścieżki nie rusza:
    wiersz z UPO już wskazuje dokument, który mógł wyjść do urzędu."""
    kursor = conn.execute(
        "UPDATE zlozenie SET sciezka_potwierdzenia = ? WHERE id = ? AND sciezka_potwierdzenia IS NULL",
        (sciezka, id_wpisu),
    )
    if kursor.rowcount != 1:
        raise NieprawidloweDaneError(
            f"Wpis złożenia {id_wpisu} ma już ścieżkę potwierdzenia albo go nie ma.", kod="zlozenia.zle_dane"
        )


def zmien_status(conn: sqlite3.Connection, *, id_wpisu: int, status: str) -> None:
    """Zmienia stan wpisu rejestru, np. `odrzucone`, gdy urząd odrzucił dokument.

    Wiersz zostaje w rejestrze (ślad w dzienniku), a predykaty złożenia pomijają
    `odrzucone`, więc wpis przestaje zamykać obowiązek. Usunięcia wpisu nie ma:
    pomyłkę w okresie i błędny stan koryguje się tą samą drogą."""
    _sprawdz_ze_zbioru("status", status, STATUSY)
    kursor = conn.execute("UPDATE zlozenie SET status = ? WHERE id = ?", (status, id_wpisu))
    if kursor.rowcount != 1:
        raise NieprawidloweDaneError(
            f"Nie ma wpisu złożenia o numerze {id_wpisu}.", kod="zlozenia.zle_dane"
        )


def _z_wiersza(r: sqlite3.Row | tuple) -> Zlozenie:
    return Zlozenie(
        id=r[0],
        kanal=r[1],
        rodzaj=r[2],
        okres=r[3],
        identyfikator=r[4],
        kwota=r[5],
        zlozono=r[6],
        status=r[7],
        zrodlo=r[8],
        sciezka_potwierdzenia=r[9],
        uwagi=r[10],
        sha256_pliku=r[11],
        numer_dokumentu=r[12],
    )


def lista(
    conn: sqlite3.Connection,
    *,
    kanal: str | None = None,
    okres: str | None = None,
) -> tuple[Zlozenie, ...]:
    """Zwraca wpisy z tabeli `zlozenie`, najnowsze pierwsze."""
    warunki: list[str] = []
    parametry: list[str] = []
    if kanal is not None:
        _sprawdz_ze_zbioru("kanal", kanal, KANALY)
        warunki.append("kanal = ?")
        parametry.append(kanal)
    if okres is not None:
        _sprawdz_okres(okres)
        warunki.append("okres = ?")
        parametry.append(okres)

    gdzie = f" WHERE {' AND '.join(warunki)}" if warunki else ""
    wiersze = conn.execute(
        "SELECT id, kanal, rodzaj, okres, identyfikator, kwota, zlozono, "
        "status, zrodlo, sciezka_potwierdzenia, uwagi, sha256_pliku, numer_dokumentu FROM zlozenie"
        f"{gdzie} ORDER BY zlozono DESC, id DESC",
        tuple(parametry),
    ).fetchall()
    return tuple(_z_wiersza(r) for r in wiersze)


@dataclass(frozen=True)
class PozycjaZestawienia:
    """Wiersz wspólnego rejestru — z tabeli `zlozenie` albo z toru
    wysyłki, który program obsługuje sam."""

    zrodlo_wiersza: str
    kanal: str
    rodzaj: str
    okres: str | None
    identyfikator: str | None
    kwota: str | None
    zlozono: str
    status: str
    zrodlo: str
    sciezka_potwierdzenia: str | None
    #: NULL w gałęziach JPK i KSeF widoku (migracja 0049).
    sha256_pliku: str | None = None


def zestawienie(
    conn: sqlite3.Connection, *, okres: str | None = None
) -> tuple[PozycjaZestawienia, ...]:
    """Wspólny rejestr: ZUS i pozostałe kanały plus JPK i KSeF.

    Czyta widok `v_zlozenie` (migracja 0038). Filtr po okresie pomija
    wiersze bezokresowe — faktura KSeF okresu nie ma i pytanie „co
    złożono za 2026-08" jej nie dotyczy."""
    _sprawdz_okres(okres)
    gdzie = " WHERE okres = ?" if okres is not None else ""
    parametry = (okres,) if okres is not None else ()
    wiersze = conn.execute(
        "SELECT zrodlo_wiersza, kanal, rodzaj, okres, identyfikator, kwota, "
        "zlozono, status, zrodlo, sciezka_potwierdzenia, sha256_pliku FROM v_zlozenie"
        f"{gdzie} ORDER BY zlozono DESC",
        parametry,
    ).fetchall()
    return tuple(
        PozycjaZestawienia(
            zrodlo_wiersza=r[0],
            kanal=r[1],
            rodzaj=r[2],
            okres=r[3],
            identyfikator=r[4],
            kwota=r[5],
            zlozono=r[6],
            status=r[7],
            zrodlo=r[8],
            sciezka_potwierdzenia=r[9],
            sha256_pliku=r[10],
        )
        for r in wiersze
    )


#: Warunki SQL na widoku `v_zlozenie`: „złożono ten obowiązek”. Są w jednym
#: miejscu, żeby zaległości (`uslugi.zaleglosci`) i bramka wpłat
#: (`uslugi.podatki._zeznanie_obejmujace_wplate`) liczyły złożenie tak samo.
#: Rodzaj w postaci porównywalnej: bez spacji, myślników i podkreśleń, wielkimi
#: literami. `ZUS DRA`, `zus-dra` i `ZUS_DRA` to ten sam dokument, więc każdy
#: predykat złożenia (SQL i Python) porównuje rodzaj tą samą miarą.
_KLUCZ_RODZAJU = "upper(replace(replace(replace(rodzaj, ' ', ''), '-', ''), '_', ''))"


def klucz_rodzaju(rodzaj: str) -> str:
    return re.sub(r"[ _-]", "", rodzaj).upper()


#: Złożenie DRA: kanał ZUS i rodzaj DRA. Sam kanał nie wystarcza, bo okno i strona
#: zapisują pod nim także inne dokumenty (VAT-R, ZUS RCA), a te nie zamykają DRA.
WARUNEK_DRA = f"kanal = 'zus_dra' AND {_KLUCZ_RODZAJU} = 'ZUSDRA'"
WARUNEK_JPK = f"kanal = 'jpk_v7m' OR {_KLUCZ_RODZAJU} = 'JPKV7M'"
#: Kwartalny JPK_V7K: gałąź widoku z migracji 0057 (wysyłki produkcyjne
#: `jpk_v7k_wysylka`) albo złożenie odnotowane ręcznie o rodzaju JPK_V7K.
WARUNEK_JPK_V7K = f"kanal = 'jpk_v7k' OR {_KLUCZ_RODZAJU} = 'JPKV7K'"
#: Zeznanie liniowe PIT-36L: obowiązek zaległości i zeznanie, do którego wchodzi
#: odliczona składka zdrowotna oraz zaliczki PIT.
WARUNEK_PIT36L = f"{_KLUCZ_RODZAJU} = 'PIT36L'"
#: Zeznanie skalowe PIT-36: do niego wchodzą zaliczki PIT.
WARUNEK_PIT36 = f"{_KLUCZ_RODZAJU} = 'PIT36'"
#: Zeznanie ryczałtowe PIT-28: do niego wchodzą zaliczki PIT.
WARUNEK_PIT28 = f"{_KLUCZ_RODZAJU} = 'PIT28'"
#: Zeznanie roczne CIT-8: do ewidencji CIT wchodzą zaliczki CIT.
WARUNEK_CIT8 = f"{_KLUCZ_RODZAJU} = 'CIT8'"
#: IFT-1R za rok (art. 42 ust. 2 pkt 2 PIT): złożenie z okresem `RRRR`, czyli rokiem wypłat, których dotyczy.
WARUNEK_IFT1R = f"{_KLUCZ_RODZAJU} = 'IFT1R'"
#: IFT-2R za okres obrotowy spółki (art. 26 ust. 3 pkt 2 i ust. 3a CIT): złożenie z okresem `RRRR-MM`, czyli miesiącem
#: końca tego okresu. Rok początku nie wystarcza: dwa okresy zaczynające się w tym samym roku mają różne końce.
WARUNEK_IFT2R = f"{_KLUCZ_RODZAJU} = 'IFT2R'"
#: Deklaracja CIT-8E za rok w ryczałcie od dochodów spółek (art. 28r ust. 1 ustawy o CIT), okres roczny.
WARUNEK_CIT8E = f"{_KLUCZ_RODZAJU} = 'CIT8E'"
#: Roczna deklaracja PIT-8AR o zryczałtowanym podatku (art. 42 ust. 1a ustawy o PIT), okres roczny.
WARUNEK_PIT8AR = f"{_KLUCZ_RODZAJU} = 'PIT8AR'"
#: Roczna informacja PIT-11 o dochodach z umów o pracę (art. 42g ustawy o PIT), okres roczny.
WARUNEK_PIT11 = f"{_KLUCZ_RODZAJU} = 'PIT11'"
#: Roczna deklaracja PIT-4R o zaliczkach płatnika (art. 38 ust. 1a ustawy o PIT), okres roczny.
WARUNEK_PIT4R = f"{_KLUCZ_RODZAJU} = 'PIT4R'"
#: Informacja TPR spółki za okres obrotowy (art. 11t ust. 1 ustawy o CIT), odnotowana jako `TPR`.
WARUNEK_TPR = f"{_KLUCZ_RODZAJU} = 'TPR'"
#: Sprawozdanie finansowe: ręczne `Sprawozdanie finansowe` albo e-Sprawozdanie z eksportu ksiąg.
WARUNEK_SPRAWOZDANIE = (
    f"{_KLUCZ_RODZAJU} = 'SPRAWOZDANIEFINANSOWE' OR {_KLUCZ_RODZAJU} LIKE 'ESPRAWOZDANIE%'"
)


def zlozono_warunkiem(conn: sqlite3.Connection, warunek: str, okres: str) -> bool:
    """Czy za `okres` jest złożenie spełniające `warunek`, nieodrzucone.
    `warunek` to wyłącznie stała SQL z tego modułu, nigdy dane od użytkownika."""
    wiersz = conn.execute(
        f"SELECT 1 FROM v_zlozenie WHERE ({warunek}) AND okres = ? "
        "AND status <> 'odrzucone' LIMIT 1",
        (okres,),
    ).fetchone()
    return wiersz is not None


def data_zlozenia_warunkiem(conn: sqlite3.Connection, warunek: str, okres: str) -> date | None:
    """Najwcześniejsza data złożenia spełniającego `warunek` za `okres`, nieodrzucone; `None`, gdy go nie ma.
    Data w rejestrze to 'RRRR-MM-DD' albo 'RRRR-MM-DD GG:MM', więc bierze się pierwsze dziesięć znaków.
    `warunek` to wyłącznie stała SQL z tego modułu, nigdy dane od użytkownika."""
    wiersz = conn.execute(
        f"SELECT MIN(zlozono) FROM v_zlozenie WHERE ({warunek}) AND okres = ? "
        "AND status <> 'odrzucone'",
        (okres,),
    ).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return date.fromisoformat(wiersz[0][:10])


def daty_zlozen_warunkiem(conn: sqlite3.Connection, warunek: str, okres: str) -> list[date]:
    """Daty wszystkich nieodrzuconych złożeń spełniających `warunek` za `okres`, rosnąco. Data w rejestrze to
    'RRRR-MM-DD' albo 'RRRR-MM-DD GG:MM', więc bierze się pierwsze dziesięć znaków. `warunek` to wyłącznie stała SQL z tego modułu."""
    wiersze = conn.execute(
        f"SELECT zlozono FROM v_zlozenie WHERE ({warunek}) AND okres = ? "
        "AND status <> 'odrzucone' ORDER BY zlozono",
        (okres,),
    ).fetchall()
    return [date.fromisoformat(str(w[0])[:10]) for w in wiersze]


def sha256_ostatniego_zlozenia(conn: sqlite3.Connection, warunek: str, okres: str) -> str | None:
    """SHA-256 pliku z ostatniego nieodrzuconego złożenia spełniającego `warunek` za `okres`.

    None, gdy złożenia nie ma, gdy ostatnie nie ma pliku, albo gdy złożenia z tego samego dnia mają różne
    pliki i nie da się ustalić, które było ostatnie: program nie zgaduje, który plik poszedł do urzędu.
    `warunek` to wyłącznie stała SQL z tego modułu."""
    wiersze = conn.execute(
        f"SELECT zlozono, sha256_pliku FROM v_zlozenie WHERE ({warunek}) AND okres = ? "
        "AND status <> 'odrzucone' ORDER BY zlozono DESC",
        (okres,),
    ).fetchall()
    if not wiersze:
        return None
    # Ostatni dzień złożenia. Wpis z godziną jest dokładniejszy: gdy wszystkie wpisy dnia mają godzinę,
    # liczy się najpóźniejsza, a gdy któryś ma samą datę, kolejność nie jest znana i bierze się cały dzień.
    dzien = wiersze[0][0][:10]
    z_dnia = [(zlozono, sha) for zlozono, sha in wiersze if zlozono[:10] == dzien]
    if all(len(zlozono) > 10 for zlozono, _ in z_dnia):
        najpozniej = max(zlozono for zlozono, _ in z_dnia)
        z_dnia = [(zlozono, sha) for zlozono, sha in z_dnia if zlozono == najpozniej]
    najnowsze = {sha for _, sha in z_dnia}
    if len(najnowsze) != 1:
        return None
    return najnowsze.pop()


def okresy_zlozone_warunkiem(
    conn: sqlite3.Connection, warunek: str, *, od: str, do: str | None
) -> frozenset[str]:
    """Miesiące (`RRRR-MM`) z przedziału od `od` do `do` włącznie (`do=None` bez końca), za które
    jest złożenie spełniające `warunek`, nieodrzucone. `warunek` to wyłącznie stała SQL z tego modułu."""
    granica = "" if do is None else " AND okres <= ?"
    parametry = (od,) if do is None else (od, do)
    wiersze = conn.execute(
        f"SELECT DISTINCT okres FROM v_zlozenie WHERE ({warunek}) AND okres >= ?{granica} "
        "AND status <> 'odrzucone'",
        parametry,
    ).fetchall()
    return frozenset(w[0] for w in wiersze)


def czy_zlozono(
    conn: sqlite3.Connection, *, kanal: str, rodzaj: str, okres: str
) -> bool:
    """Czy za dany okres jest złożenie NIEODRZUCONE.

    Odrzucone nie liczy się jako złożenie — dokument wrócił i obowiązek
    trwa. To jest ta różnica, dla której `status` w ogóle istnieje."""
    _sprawdz_ze_zbioru("kanal", kanal, KANALY)
    _sprawdz_okres(okres)
    wiersz = conn.execute(
        f"SELECT 1 FROM zlozenie WHERE kanal = ? AND {_KLUCZ_RODZAJU} = ? "
        "AND okres = ? AND status <> 'odrzucone' LIMIT 1",
        (kanal, klucz_rodzaju(rodzaj), okres),
    ).fetchone()
    return wiersz is not None


def czy_zlozono_bezokresowo_od(conn: sqlite3.Connection, *, rodzaj: str, od: date) -> bool:
    """Czy dokument bezokresowy (VAT-Z, CEIDG-1) złożono w dniu `od` albo później i nieodrzucono.

    Rodzaj porównuje się bez spacji i myślników, jak w `WARUNEK_PIT36L`: „VAT-Z” i „VATZ”
    to ten sam dokument. Kanał nie wchodzi do warunku, bo VAT-Z i wniosek do CEIDG mogą
    być odnotowane różnie (`inny`, `ceidg`)."""
    wiersz = conn.execute(
        f"SELECT 1 FROM zlozenie WHERE okres IS NULL AND {_KLUCZ_RODZAJU} = ? "
        "AND zlozono >= ? AND status <> 'odrzucone' LIMIT 1",
        (klucz_rodzaju(rodzaj), od.isoformat()),
    ).fetchone()
    return wiersz is not None


def wpisy_ift_zlego_okresu(conn: sqlite3.Connection) -> int:
    """Liczba nieodrzuconych wpisów IFT-1R i IFT-2R, których okres nie ma kształtu z `_okres_ift_ma_ksztalt`
    (zapisane przed tą regułą: IFT-2R z rokiem, IFT-1R albo IFT bez okresu). Predykaty ich nie dopasowują, więc nie
    zamykają pozycji; skrzynka to pokazuje, zamiast pomijać je po cichu. Stary wpis z rokiem nie jest liczony, gdy
    poprawny wpis tego samego rodzaju za ten sam rok został złożony nie wcześniej niż stary: odnotowanie poprawione
    zastępuje stare, więc pozycja ma znikać."""
    wiersze = conn.execute(
        f"SELECT rodzaj, okres, zlozono FROM v_zlozenie WHERE status <> 'odrzucone' AND (({WARUNEK_IFT1R}) OR ({WARUNEK_IFT2R}))"
    ).fetchall()
    poprawne = [
        (klucz_rodzaju(rodzaj), okres[:4], zlozono)
        for rodzaj, okres, zlozono in wiersze
        if okres is not None and _okres_ift_ma_ksztalt(rodzaj, okres)
    ]
    liczba = 0
    for rodzaj, okres, zlozono in wiersze:
        if _okres_ift_ma_ksztalt(rodzaj, okres):
            continue
        klucz = klucz_rodzaju(rodzaj)
        if okres is not None and any(
            k == klucz and rok == okres[:4] and z >= zlozono for k, rok, z in poprawne
        ):
            continue
        liczba += 1
    return liczba


def sha256_zlozonych(conn: sqlite3.Connection, warunek: str, okres: str) -> frozenset[str]:
    """Skróty plików wszystkich nieodrzuconych złożeń spełniających `warunek` za `okres`.

    Każda złożona korekta ma własny skrót, więc plik, który poszedł do urzędu, poznaje się po
    treści także wtedy, gdy nie jest ostatnim złożeniem. `warunek` to wyłącznie stała SQL z tego modułu."""
    wiersze = conn.execute(
        f"SELECT sha256_pliku FROM v_zlozenie WHERE ({warunek}) AND okres = ? "
        "AND status <> 'odrzucone' AND sha256_pliku IS NOT NULL",
        (okres,),
    ).fetchall()
    return frozenset(w[0] for w in wiersze)
