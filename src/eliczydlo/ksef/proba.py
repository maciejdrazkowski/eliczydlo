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

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import KsefError

from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.plik_wyniku import zalegly_zapis
from eliczydlo.core.transakcja import wymagaj_aktywnej
from eliczydlo.dokumenty import model as dokumenty_model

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

#: Odmowa, gdy wznowiony szkic ma inną treść niż ta, którą wysłano w próbie, która nie ma wyniku. Kod
#: idzie przed każdą wysyłką, zapisem dokumentu i zapisem pliku XML, więc żadna z tych rzeczy się nie dzieje.
KOD_INNA_TRESC = "ksef.inna_tresc_po_probie"

#: Wynik próby zamkniętej jako „nie doszła” (`ksef.rozstrzygnij`, rozstrzygnięcie ręczne i z KSeF). CHECK z migracji
#: 0014 dopuszcza ten zapis, a szkic z takim wynikiem można wysłać ponownie tą samą treścią.
WYNIK_NIE_DOSZLA = "blad"

#: Odmowa, gdy nie da się ustalić skrótu XML wysłanego w próbie (brak wpisu w dzienniku, brak pliku, plik
#: nieczytelny albo z inną treścią niż wpis). Program nie zgaduje, którą treść wysłano.
KOD_BRAK_SKROTU_PROBY = "ksef.brak_skrotu_proby"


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


def ma_probe(conn: sqlite3.Connection, faktura_id: int) -> bool:
    """Czy faktura kiedykolwiek wyszła do KSeF (otwarta albo zamknięta próba)."""
    return (
        conn.execute(
            "SELECT 1 FROM proba_wysylki_ksef WHERE faktura_id = ? LIMIT 1", (faktura_id,)
        ).fetchone()
        is not None
    )


def _zapisana_tresc(conn: sqlite3.Connection, faktura_id: int) -> str:
    """SHA-256 (hex) treści, która poszła w próbie tej faktury. Ścieżkę XML bierze się z wiersza faktury, nie z dziennika.

    Źródłem jest wpis `faktura_zbudowana` z dziennika zdarzeń z plikiem wynikowym. Wpis powstaje w tej samej
    transakcji co każdy zapis treści i nigdy nie jest nadpisywany. Szkic bez takiego wpisu (starszy niż wpis)
    wznawia się tylko przez `_zapisana_tresc_z_dokumentu`, która sprawdza wiersz `dokument` i plik. Każde inne
    rozstrzygnięcie to odmowa z instrukcją, nie zgadywanie."""
    # Wysłana jest treść zbudowana PRZED ostatnią próbą. Wpis zbudowania z późniejszego, nieudanego wznowienia
    # opisuje treść, której nie wysłano, więc odcina się go czasem rozpoczęcia próby (oba znaczniki to UTC w tym
    # samym formacie, porównanie tekstowe jest poprawne).
    wiersz = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'faktura_zbudowana' AND encja = 'faktura_sprzedazy' "
        "AND json_extract(dane_po, '$.faktura_id') = ? "
        "AND ts <= COALESCE((SELECT MAX(rozpoczeto_ts) FROM proba_wysylki_ksef WHERE faktura_id = ?), '9999') "
        "ORDER BY id DESC LIMIT 1",
        (faktura_id, faktura_id),
    ).fetchone()
    if wiersz is None:
        # Wpis zbudowania jest, ale żaden nie leży przed próbą: dokument z późniejszego wznowienia nie dowodzi, co
        # poszło, więc odmowa zamiast zejścia do wiersza `dokument`. Szkic bez żadnego wpisu (sprzed wpisu) idzie dalej.
        if conn.execute(
            "SELECT 1 FROM dziennik_zdarzen WHERE operacja = 'faktura_zbudowana' AND encja = 'faktura_sprzedazy' "
            "AND json_extract(dane_po, '$.faktura_id') = ? LIMIT 1",
            (faktura_id,),
        ).fetchone() is not None:
            raise KsefError(
                f"Dziennik nie ma zapisu treści faktury id={faktura_id} sprzed ostatniej próby wysyłki, a późniejsze "
                "wznowienia nie były wysłane. Program nie zgaduje, która treść poszła do KSeF. Nic nie wysłano.\n"
                "CO ZROBIĆ: sprawdź w aplikacji KSeF, czy faktura jest, i zamknij szkic jako nie doszedł albo odrzucony "
                "(`faktury zamknij-szkic`), a nie wysyłaj ponownie na ślepo.",
                kod=KOD_BRAK_SKROTU_PROBY,
            )
        return _zapisana_tresc_z_dokumentu(conn, faktura_id)
    opis = json.loads(wiersz[0]).get("plik_wynikowy")
    if not opis:
        return _zapisana_tresc_z_dokumentu(conn, faktura_id)
    return str(opis["sha256"])


def _zapisana_tresc_z_dokumentu(conn: sqlite3.Connection, faktura_id: int) -> str:
    """Skrót XML dla szkicu, którego dziennik nie niesie (zapis sprzed wpisu `faktura_zbudowana`).

    Skrót bierze się z NAJNOWSZEGO wiersza `dokument` tej faktury i tylko wtedy, gdy plik pod `sciezka_xml`
    ma ten sam skrót i nie czeka na nim zaległy zapis w `plik_oczekujacy`. Sam wiersz nie dowodzi, co poszło do KSeF:
    jest pisany od nowa przy każdym wznowieniu, a plik trafia na dysk po commicie. Dopiero zgodność obu jest
    dowodem. Każde inne rozstrzygnięcie to odmowa wskazująca, że plik trzeba przywrócić z własnej kopii."""
    sciezka_wiersz = conn.execute(
        "SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    sciezka = None if sciezka_wiersz is None or not sciezka_wiersz[0] else Path(str(sciezka_wiersz[0]))
    sciezka_tekst = str(sciezka) if sciezka is not None else "(faktura nie ma zapisanej ścieżki XML)"
    if sciezka is not None and zalegly_zapis(conn, sciezka):
        raise KsefError(
            f"Plik XML faktury id={faktura_id} ({sciezka}) ma zapis czekający w `plik_oczekujacy`, a w dzienniku "
            "nie ma zapisu treści, z którego dawałoby się ustalić, co poszło do KSeF. Najpierw "
            "w Centrum systemu > Diagnostyka naciśnij „Zapisz zaległe pliki” (albo uruchom `eliczydlo plik ponow`), potem ponów polecenie, które zgłosiło odmowę.",
            kod=KOD_BRAK_SKROTU_PROBY,
        )
    dokumenty = dokumenty_model.po_encji(conn, encja_typ="faktura_sprzedazy", encja_id=faktura_id)
    if dokumenty and sciezka is not None and sciezka.is_file():
        skrot_dokumentu = dokumenty[-1].hash_sha256
        bajty = sciezka.read_bytes()
        if skrot_dokumentu is not None and dokumenty_model.skrot(bajty) == skrot_dokumentu:
            return hashlib.sha256(bajty).hexdigest()
    raise KsefError(
        f"Nie ma w dzienniku zapisu treści faktury id={faktura_id}, a plik {sciezka_tekst} nie zgadza się ze "
        "skrótem wiersza dokumentu (albo pliku, albo wiersza brakuje), więc nie wiadomo, która treść poszła "
        "do KSeF. Program niczego nie wysyła i nie zgaduje.\n"
        f"CO ZROBIĆ: przywróć plik XML z własnej kopii pod ścieżkę {sciezka_tekst}, a potem uruchom "
        "ponownie polecenie, które zgłosiło odmowę.",
        kod=KOD_BRAK_SKROTU_PROBY,
    )


def _sciezka_xml_faktury(conn: sqlite3.Connection, faktura_id: int) -> Path:
    """Ścieżka XML faktury z jej wiersza. Przenoszenie plików przepisuje tę kolumnę, dziennik zostaje jak był."""
    wiersz = conn.execute("SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    if wiersz is None or not wiersz[0]:
        raise KsefError(
            f"Faktura id={faktura_id} nie ma zapisanej ścieżki XML, więc nie da się sprawdzić, co poszło do KSeF.",
            kod=KOD_BRAK_SKROTU_PROBY,
        )
    return Path(str(wiersz[0]))


def zapisany_xml(conn: sqlite3.Connection, faktura_id: int) -> bytes:
    """Bajty XML, które wysłano w próbie tej faktury, sprawdzone skrótem z dziennika.

    Plik, który czeka w `plik_oczekujacy`, jest starszy od wpisu dziennika, więc go nie czytamy. Plik, którego
    skrót nie zgadza się z dziennikiem, też nie. W obu przypadkach odmowa."""
    sha = _zapisana_tresc(conn, faktura_id)
    sciezka = _sciezka_xml_faktury(conn, faktura_id)
    if zalegly_zapis(conn, sciezka):
        raise KsefError(
            f"Plik XML faktury id={faktura_id} ({sciezka}) ma zapis czekający w `plik_oczekujacy`, więc "
            "na dysku nie ma jeszcze wysłanej treści. Najpierw "
            "w Centrum systemu > Diagnostyka naciśnij „Zapisz zaległe pliki” (albo uruchom `eliczydlo plik ponow`).",
            kod=KOD_BRAK_SKROTU_PROBY,
        )
    if not sciezka.is_file():
        raise KsefError(
            f"Nie ma pliku XML wysłanej treści faktury id={faktura_id} ({sciezka}), więc nie da się "
            "sprawdzić, co poszło do KSeF.",
            kod=KOD_BRAK_SKROTU_PROBY,
        )
    bajty = sciezka.read_bytes()
    if hashlib.sha256(bajty).hexdigest() != sha:
        raise KsefError(
            f"Plik XML faktury id={faktura_id} ({sciezka}) nie zgadza się z wpisem dziennika (inny skrót), "
            "więc nie wiadomo, która treść poszła do KSeF. Program nie wysyła ani nie zgaduje.",
            kod=KOD_BRAK_SKROTU_PROBY,
        )
    return bajty


def data_wytworzenia_z_proby(conn: sqlite3.Connection, faktura_id: int) -> datetime | None:
    """`DataWytworzeniaFa` z XML wysłanej w próbie, albo `None`, gdy próby nie było.

    Bez tego pola ta sama treść zbudowana ponownie ma inny skrót (nagłówek bierze czas z zegara), więc
    wznowienie buduje XML z czasem z zapisanego dokumentu i porównanie skrótu zostaje dokładne."""
    if not ma_probe(conn, faktura_id):
        return None
    tekst = etree.fromstring(zapisany_xml(conn, faktura_id)).xpath(
        "/*/*[local-name()='Naglowek']/*[local-name()='DataWytworzeniaFa']/text()"
    )
    if not tekst:
        raise KsefError(
            f"Zapisany XML faktury id={faktura_id} nie ma DataWytworzeniaFa, więc nie da się odtworzyć "
            "tej samej treści.",
            kod=KOD_BRAK_SKROTU_PROBY,
        )
    return datetime.strptime(str(tekst[0]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def komunikat_innej_tresci(numer: str, faktura_id: int, polecenie_zastepcze: str) -> str:
    """Treść odmowy przy wznowieniu szkicu z inną treścią niż wysłana w próbie. Podaje drogę dalej dosłownie.

    `polecenie_zastepcze` to polecenie właściwe dla serii faktury (`POLECENIE_ZASTEPCZEJ` z `faktury.wystaw`), bo korekta
    i rozliczenie nie wystawiają się zwykłym `wystaw --zastepuje`. Moduł `ksef` nie importuje `faktury`, więc wołający je podaje."""
    return (
        f"Szkic {numer} (id={faktura_id}) był już wysyłany do KSeF, a próba nie ma wyniku albo została "
        "zamknięta jako nie doszła. Wznowiona faktura ma INNĄ treść niż wysłana (inny XML: kwota, data, "
        "pozycje, nabywca, rachunek albo inne pole, które trafia do XML). Program jej nie wysyła i niczego "
        "nie zapisuje. Ta sama numeracja z inną treścią mogłaby dać w KSeF dwie różne faktury o numerze "
        f"{numer}.\n"
        "CO ZROBIĆ: wyślij zapisaną treść bez zmian, tym samym przyciskiem w każdym kliencie:\n"
        "    okno: Faktury sprzedaży, zaznacz tę fakturę, „Ponów wysyłkę”\n"
        "    strona: szczegóły faktury, „Ponów wysyłkę”\n"
        f"    wiersz poleceń: python -m eliczydlo faktury ponow-wysylke --id {faktura_id}\n"
        "Gdy KSeF ją przyjmie, zmianę zrobi korekta (`python -m eliczydlo faktury koryguj`). "
        f"Gdy ją odrzuci, zmianę zrobi nowe wystawienie: `python -m eliczydlo {polecenie_zastepcze}`."
    )


def odmow_gdy_inna_tresc(
    conn: sqlite3.Connection, faktura_id: int, numer: str, xml_bytes: bytes, *, polecenie_zastepcze: str
) -> None:
    """Straż na każdej drodze wystawienia: po próbie bez wyniku wolno zapisać tylko TĘ SAMĄ treść.

    Wołać PRZED zapisem dokumentu i pliku nowej treści, bo wtedy wpis dziennika wciąż opisuje treść wysłaną.
    Szkic bez żadnej próby nie ma tu nic do pilnowania i przyjmuje każdą zmianę, jak dotąd."""
    if not ma_probe(conn, faktura_id):
        return
    sha_wyslany = _zapisana_tresc(conn, faktura_id)
    if hashlib.sha256(xml_bytes).hexdigest() != sha_wyslany:
        raise KsefError(komunikat_innej_tresci(numer, faktura_id, polecenie_zastepcze), kod=KOD_INNA_TRESC)
