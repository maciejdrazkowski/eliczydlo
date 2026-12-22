"""Stan próby wysyłki faktury do KSeF — jedno miejsce, w którym program
pyta „czy tę fakturę wolno teraz wysłać".

Wiersz `proba_wysylki_ksef` bez `zakonczono_ts` (migracja 0014) znaczy
dokładnie jedno: „wyszliśmy do KSeF i nie wiemy, co się stało". Każda
ścieżka wysyłkowa — `faktury.wystaw` (online) i `ksef.dosylka`
(offline24) — musi w takim stanie ODMÓWIĆ, bo ponowna wysyłka na ślepo
daje duplikat w rejestrze krajowym.

Sprawdzenie mieszka tutaj, a nie w `faktury.wystaw`, z jednego powodu:
`ksef.dosylka` świadomie NIE importuje pakietu `faktury` (ten sam wzorzec
co `ksef.pull` wobec `faktura_zakupu`), więc gdyby straż została w
`faktury`, dosyłka musiałaby albo złamać tę zasadę, albo dorobić drugą
kopię tego samego SQL-a. Druga kopia już raz powstała i to właśnie przez
nią przerwana dosyłka wysyłała fakturę drugi raz.

Tu mieszka też OTWIERANIE próby (`otworz_probe`) — z tego samego powodu:
sprawdzenie i zapis muszą być jedną rzeczą, a nie dwiema w dwóch
miejscach. Ten moduł nie otwiera transakcji; `otworz_probe` wymaga, żeby
wołający był już w bloku `core.transakcja.transakcja`. Zamykaniem
otwartych prób zajmuje się `ksef.rozstrzygnij`.
"""

from __future__ import annotations

import sqlite3

from eliczydlo.bledy import KsefError

from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import wymagaj_aktywnej

#: Podpis kolizji z częściowym indeksem unikalnym `uq_proba_wysylki_ksef
#: _otwarta` (migracja 0025): najwyżej jedna próba bez `zakonczono_ts` na
#: fakturę. To ten indeks — a nie `odmow_gdy_otwarta` — jest ostatnim
#: słowem, bo działa niezależnie od tego, jaki kod woła INSERT.
#:
#: Rozpoznajemy po KOLUMNIE, nie po nazwie indeksu, bo SQLite w treści
#: `IntegrityError` podaje kolumnę — zmierzone na tym stosie:
#:
#:     sqlite3.IntegrityError: UNIQUE constraint failed: proba_wysylki_ksef.faktura_id
#:
#: To jedyne unikalne ograniczenie na `faktura_id` w tej tabeli, więc
#: podpis jest jednoznaczny. Sprawdzenie w ogóle istnieje po to, żeby nie
#: przebrać za odmowę wysyłki innej `IntegrityError` na tym INSERT-cie
#: (klucz obcy do nieistniejącej faktury).
PODPIS_KOLIZJI_OTWARTEJ_PROBY = (
    "UNIQUE constraint failed: proba_wysylki_ksef.faktura_id"
)


#: Kod, który wysyłka zapisuje w `szczegoly` próby, gdy KSeF odpowiada 440 (duplikat): w KSeF jest już
#: dokument o tym numerze i nie wiadomo, czy to ta sama faktura. Tylko próba z tym kodem może zostać
#: rozstrzygnięta jako „numer zajęty przez inny dokument” (`ksef.rozstrzygnij.odrzuc_numer_zajety`).
KOD_DUPLIKATU_W_KSEF = "ksef.duplikat_w_ksef"


def dostala_duplikat(proba: sqlite3.Row) -> bool:
    """Czy próba dostała odpowiedź 440. Kod zapisuje wysyłka w `szczegoly` (`nazwa_bledu` + dwukropek),
    więc sprawdzamy prefiks, a nie treść wolnego tekstu."""
    return (proba["szczegoly"] or "").startswith(KOD_DUPLIKATU_W_KSEF + ":")


def otwarta_proba(conn: sqlite3.Connection, faktura_id: int) -> sqlite3.Row | None:
    """Zwraca ostatnią próbę wysyłki tej faktury bez zapisanego wyniku,
    albo `None`.

    Wiersz bez `zakonczono_ts` powstaje, gdy proces przerwał się między
    zatwierdzeniem zamiaru wysyłki a powrotem z KSeF — patrz migracja
    `0014_proba_wysylki_ksef.sql`."""
    conn.row_factory = sqlite3.Row
    wiersz: sqlite3.Row | None = conn.execute(
        """
        SELECT * FROM proba_wysylki_ksef
        WHERE faktura_id = ? AND zakonczono_ts IS NULL
        ORDER BY id DESC LIMIT 1
        """,
        (faktura_id,),
    ).fetchone()
    return wiersz


def _faktura_nalezy_do_okresu(data_wystawienia: str | None, okres: str) -> bool:
    """Czy próba, której faktura ma `data_wystawienia` ('RRRR-MM-DD'
    albo `None`), blokuje zamknięcie miesiąca `okres` ('RRRR-MM').

    **Brak daty odpowiada TAK.** Ta sama zasada i to samo uzasadnienie
    co `uslugi.rozliczenie._nalezy_do_okresu` (ten moduł nie importuje
    stamtąd — `uslugi.rozliczenie` nie jest współdzielonym miejscem na
    prywatne helpery, ma innego właściciela — więc reguła jest
    POWTÓRZONA, świadomie, nie zaimportowana): faktura bez zapisanej
    daty wystawienia mogła powstać w dowolnym miesiącu, program nie umie
    dowieść, że NIE należy do `okres`, więc nie wolno jej ukryć filtrem.
    Odwrotne domyślenie zamieniłoby filtr w narzędzie do CHOWANIA
    blokady zamiast jej pokazywania — dokładnie ten błąd, który
    `uslugi.rozliczenie._nalezy_do_okresu` już raz naprawiał (`str(None)
    [:7] != okres` wychodziło prawdą, więc otwarta próba przechodziła
    niezauważona przez wszystkie miesiące naraz)."""
    if not data_wystawienia:
        return True
    return data_wystawienia[:7] == okres


def otwarte_proby(
    conn: sqlite3.Connection, *, okres: str | None = None
) -> list[sqlite3.Row]:
    """Nierozstrzygnięte próby wysyłki, razem z numerem i statusem
    faktury, której dotyczą — materiał dla `ksef proby`.

    `okres` (opcjonalny, 'RRRR-MM') zawęża wynik do prób, które blokują
    zamknięcie TEGO miesiąca — bez niego (domyślnie) zachowanie jest
    dokładnie takie jak dotąd: wszystkie otwarte próby w bazie, bo to
    właśnie miało zostawić nietkniętym dla dotychczasowych
    wołających.

    Filtr patrzy na `data_wystawienia` FAKTURY, nie na datę samej próby
    (`rozpoczeto_ts`) — to jest sedno wyboru, nie szczegół techniczny.
    Pytanie, na które ten filtr ma odpowiadać, brzmi „co blokuje
    zamknięcie miesiąca `okres`", a miesiąc rozliczeniowy faktury
    wyznacza jej data wystawienia (dokładnie tak samo, jak liczy to
    `uslugi.rozliczenie._problemy_wysylki`/`_nalezy_do_okresu` dla
    innych bramek zamknięcia miesiąca) — nie dzień, w którym akurat
    próbowano ją wysłać do KSeF. Te dwie daty bywają różne: dosyłka
    (`ksef.dosylka`) uruchomiona spóźniona wysyła fakturę wystawioną w
    POPRZEDNIM miesiącu, a mimo to nowa próba dostaje `rozpoczeto_ts` z
    bieżącego dnia — filtrowanie po dacie próby ukryłoby tę blokadę
    przed miesiącem, którego naprawdę dotyczy, i pokazało ją przed
    miesiącem, w którym akurat ktoś nacisnął przycisk.

    Faktura bez zapisanej `data_wystawienia` (kolumna nullable —
    `faktura_sprzedazy`, migracja 0004) NALEŻY DO KAŻDEGO okresu, nigdy
    do żadnego — patrz `_faktura_nalezy_do_okresu`."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT p.id AS proba_id, p.faktura_id, p.srodowisko, p.rozpoczeto_ts,
               p.szczegoly, f.numer, f.status AS status_faktury,
               f.data_wystawienia, f.data_sprzedazy
        FROM proba_wysylki_ksef p
        JOIN faktura_sprzedazy f ON f.id = p.faktura_id
        WHERE p.zakonczono_ts IS NULL
        ORDER BY p.id
        """
    ).fetchall()
    if okres is None:
        return wiersze
    return [w for w in wiersze if _faktura_nalezy_do_okresu(w["data_wystawienia"], okres)]


def komunikat_odmowy(numer: str, proba: sqlite3.Row) -> str:
    """Treść odmowy — jedna dla wszystkich ścieżek wysyłkowych, żeby
    właściciel firmy dostał zawsze tę samą, wykonalną instrukcję."""
    proba_id = proba["id"]
    return (
        f"Faktura {numer} (id={proba['faktura_id']}) była już wysyłana do KSeF "
        f"({proba['srodowisko']}, {proba['rozpoczeto_ts']}) i program nie zna "
        "wyniku tej próby — proces przerwał się w trakcie żądania.\n"
        "NIE WOLNO wysłać jej ponownie na ślepo: jeżeli tamta wysyłka doszła, "
        "powstałby duplikat w rejestrze krajowym.\n"
        "CO ZROBIĆ: zapytaj KSeF, czy ta faktura u niego jest:\n"
        f"    python -m eliczydlo ksef rozstrzygnij --proba {proba_id}\n"
        "Jeżeli KSeF nie odpowiada, a termin goni — sprawdź fakturę sam w "
        "aplikacji KSeF i zapisz w programie to, co zastałeś:\n"
        f"    python -m eliczydlo ksef rozstrzygnij-recznie --proba {proba_id} "
        '--doszla --nr-ksef NUMER-Z-KSEF --potwierdzam --uzasadnienie "co sprawdziłem"\n'
        "    (albo `--nie-doszla` zamiast `--doszla --nr-ksef ...`, jeżeli "
        "faktury w KSeF nie ma)\n"
        + (
            "KSeF odpowiedział 440 (duplikat), a pod tym numerem jest INNY dokument? Wtedy "
            "zamknij próbę jako zajęty numer i wystaw fakturę zastępczą:\n"
            f"    python -m eliczydlo ksef odrzuc-numer-zajety --proba {proba_id} --potwierdzam "
            '--uzasadnienie "co sprawdziłem"\n'
            if dostala_duplikat(proba)
            else ""
        )
        + "Wszystkie otwarte próby wypisuje `python -m eliczydlo ksef proby`."
    )


def odmow_gdy_otwarta(conn: sqlite3.Connection, faktura_id: int, numer: str) -> None:
    """Straż przed każdą wysyłką faktury do KSeF.

    Podnosi `KsefError` (kod `ksef.nierozstrzygnieta_wysylka`), jeżeli poprzednia próba dla
    tej faktury nie ma zapisanego wyniku."""
    proba = otwarta_proba(conn, faktura_id)
    if proba is not None:
        raise KsefError(komunikat_odmowy(numer, proba), kod="ksef.nierozstrzygnieta_wysylka")


def otworz_probe(
    conn: sqlite3.Connection, faktura_id: int, numer: str, srodowisko: str
) -> int:
    """Zapisuje ZAMIAR wysyłki i zwraca id nowej próby.

    Wołane w krótkiej transakcji zatwierdzanej PRZED żądaniem HTTP — bez
    tego wiersza proces zabity w trakcie wysyłki zostawiałby stan
    nieodróżnialny od faktury, która nigdy nie ruszyła (migracja 0014).

    `odmow_gdy_otwarta` sprawdza wcześniej i daje czytelną odmowę, zanim
    cokolwiek ruszy, ale między tamtym sprawdzeniem a tym zapisem
    ścieżki wysyłkowe robią rzeczy, których w transakcji trzymać nie
    wolno (budowa XML, uwierzytelnienie w KSeF). Dwóch pisarzy mogło
    więc przejść sprawdzenie jednocześnie — zmierzone, patrz
    `tests/test_ksef_proba_wyscig.py`. Odmawia dopiero baza, indeksem
    `uq_proba_wysylki_ksef_otwarta` (migracja 0025).

    Ta funkcja tłumaczy tamtą kolizję na ten sam wyjątek i tę samą
    instrukcję, którą właściciel firmy dostaje przy zwykłej odmowie —
    surowy `UNIQUE constraint failed` nie mówi nikomu, co zrobić dalej.
    """
    wymagaj_aktywnej(conn, "Zapis zamiaru wysyłki do KSeF")
    try:
        kursor = conn.execute(
            "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, ?)",
            (faktura_id, srodowisko),
        )
    except sqlite3.IntegrityError as kolizja:
        if PODPIS_KOLIZJI_OTWARTEJ_PROBY not in str(kolizja):
            raise
        # Kolizja z indeksem znaczy, że wiersz kolidujący ISTNIEJE —
        # ale czytamy go, zamiast opisywać z pamięci, żeby komunikat
        # wskazywał prawdziwe `--proba` do rozstrzygnięcia. Gdyby go
        # jednak nie było, lepiej pokazać surowy błąd niż zmyślić.
        istniejaca = otwarta_proba(conn, faktura_id)
        if istniejaca is None:
            raise
        raise KsefError(
            komunikat_odmowy(numer, istniejaca), kod="ksef.nierozstrzygnieta_wysylka") from kolizja
    return wymagany_lastrowid(kursor)
