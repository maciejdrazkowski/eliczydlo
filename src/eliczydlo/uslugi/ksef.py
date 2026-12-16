"""Kompozycja `ksef dosylka` + uzupełnienie kolumny 3 KPIR + eksport,
brama do rozstrzygania nierozstrzygniętych prób wysyłki oraz deklaracja
przypadku trybu offline i daty zakończenia przyczyny po wystawieniu
(`zadeklaruj_przypadek_offline`, art. 106nha ustawy o VAT).

Po udanej dosyłce faktury wystawionej w trybie offline24,
uzupełnia kolumnę 3 (nr KSeF) odpowiadającego wpisu
KPIR przez `kpir.zamkniecie.uzupelnij_nr_ksef` — jedyny dozwolony
wyjątek od blokady zamkniętego miesiąca z użyty tu wprost, bez
budowania drugiego mechanizmu.

Ta sama kompozycja obowiązuje po rozstrzygnięciu przerwanej wysyłki na
„doszła": faktura dostaje numer KSeF dokładnie tak, jakby wysyłka się
udała, więc kolumna 3 KPIR musi zostać uzupełniona tą samą drogą — inaczej
faktura odzyskana po awarii miałaby w księdze pustą kolumnę 3, a nikt by
się o tym nie dowiedział."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx

from eliczydlo.bledy import KsefError

from eliczydlo.core import dziennik, podmiot
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst, ustaw
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.wystaw import PRZYPADKI_OFFLINE
from eliczydlo.kursy import nbp as kursy_nbp
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.uslugi.zamkniecie_okresu import czy_miesiac_zamkniety
from eliczydlo.ksef import dosylka as ksef_dosylka
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi.faktury import OdswiezenieWizualizacji, odswiez_wizualizacje
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class UzupelnienieKolumny3:
    """Co się stało z kolumną 3 (nr KSeF) wpisu KPIR odpowiadającego
    fakturze, która właśnie dostała numer KSeF."""

    #: Id wpisu KPIR, którego kolumna 3 została (albo była już)
    #: uzupełniona; `None`, jeśli faktura nie miała nadanego numeru KSeF
    #: albo brak odpowiadającego wpisu KPIR.
    kpir_wpis_id: int | None = None
    #: `True` wyłącznie, gdy numer KSeF jest znany, a mimo to nie
    #: znaleziono wpisu KPIR ze `zrodlo_id` tej faktury.
    brak_wpisu_kpir: bool = False
    #: Wartość kolumny 3 SPRZED tego wywołania, jeśli była już
    #: uzupełniona wcześniej (wtedy `uzupelniono_teraz` jest `False`).
    kolumna_juz_wypelniona: str | None = None
    uzupelniono_teraz: bool = False
    eksport: list[Path] = field(default_factory=list)


def _uzupelnij_kolumne3(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_id: int,
    numer: str,
    nr_ksef: str | None,
) -> UzupelnienieKolumny3:
    """Wspólny dla dosyłki i rozstrzygania krok „faktura ma już numer
    KSeF — wpisz go do księgi". Idempotentny: kolumna raz wypełniona nie
    jest nadpisywana."""
    if not nr_ksef:
        return UzupelnienieKolumny3()

    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT id, kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' "
        "AND zrodlo_id = ?",
        (faktura_id,),
    ).fetchone()
    if wpis is None:
        return UzupelnienieKolumny3(brak_wpisu_kpir=True)
    if wpis["kol3_nr_ksef"]:
        return UzupelnienieKolumny3(
            kpir_wpis_id=wpis["id"], kolumna_juz_wypelniona=wpis["kol3_nr_ksef"]
        )

    kpir_zamkniecie.uzupelnij_nr_ksef(conn, wpis["id"], nr_ksef)
    return UzupelnienieKolumny3(
        kpir_wpis_id=wpis["id"],
        uzupelniono_teraz=True,
        eksport=eksportuj_po_zmianie(cfg, conn, int(numer.split("/")[1])),
    )


@dataclass(frozen=True)
class WynikDosylkiPozycji:
    dosylka: ksef_dosylka.WynikDosylkiFaktury
    #: Id wpisu KPIR, którego kolumna 3 została (albo była już)
    #: uzupełniona; `None`, jeśli faktura nie miała nadanego numeru KSeF
    #: (`dosylka.nr_ksef` puste) albo brak odpowiadającego wpisu KPIR.
    kpir_wpis_id: int | None
    #: `True` wyłącznie, gdy `dosylka.nr_ksef` jest ustawione, a mimo to
    #: nie znaleziono wpisu KPIR ze `zrodlo_id=dosylka.faktura_id`.
    brak_wpisu_kpir: bool
    #: Wartość kolumny 3 SPRZED tego wywołania, jeśli była już
    #: uzupełniona wcześniej (wtedy `uzupelniono_teraz` jest `False`).
    kolumna_juz_wypelniona: str | None
    uzupelniono_teraz: bool
    eksport: list[Path]
    #: PDF odświeżony numerem KSeF nadanym przy dosyłce. Faktura
    #: wystawiona offline dostała wizualizację BEZ numeru — dopóki jej się
    #: nie odtworzy, na dysku leży dokument zaprzeczający księdze.
    wizualizacja: OdswiezenieWizualizacji = OdswiezenieWizualizacji()


def dosylka_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
) -> list[WynikDosylkiPozycji]:
    with operacja(conn, kontekst):
        conn.row_factory = sqlite3.Row

        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko=srodowisko, http=http)

        pozycje: list[WynikDosylkiPozycji] = []
        for wynik in wyniki:
            kpir = _uzupelnij_kolumne3(
                cfg,
                conn,
                faktura_id=wynik.faktura_id,
                numer=wynik.numer,
                nr_ksef=wynik.nr_ksef,
            )
            pozycje.append(
                WynikDosylkiPozycji(
                    dosylka=wynik,
                    kpir_wpis_id=kpir.kpir_wpis_id,
                    brak_wpisu_kpir=kpir.brak_wpisu_kpir,
                    kolumna_juz_wypelniona=kpir.kolumna_juz_wypelniona,
                    uzupelniono_teraz=kpir.uzupelniono_teraz,
                    eksport=kpir.eksport,
                    wizualizacja=(
                        odswiez_wizualizacje(cfg, conn, wynik.faktura_id)
                        if wynik.nr_ksef
                        else OdswiezenieWizualizacji()
                    ),
                )
            )

        return pozycje


@dataclass(frozen=True)
class WynikRozstrzygnieciaProby:
    rozstrzygniecie: ksef_rozstrzygnij.WynikRozstrzygniecia
    kpir: UzupelnienieKolumny3
    #: PDF odświeżony numerem KSeF, który dojechał dopiero teraz. Pusty
    #: (bez ścieżki i bez powodu odmowy), gdy faktura numeru nie dostała
    #: — przy „nie doszła" nie ma czego odświeżać.
    wizualizacja: OdswiezenieWizualizacji = OdswiezenieWizualizacji()


def otwarte_proby(
    conn: sqlite3.Connection, *, okres: str | None = None
) -> list[sqlite3.Row]:
    """Nierozstrzygnięte próby wysyłki — odczyt, nic nie mutuje. Brama
    istnieje, żeby okno i wiersz poleceń miały jedno wejście do tego
    tematu, obok dwóch operacji rozstrzygających niżej.

    `okres` zawęża do prób, które
    blokują zamknięcie TEGO miesiąca — bez niego zachowanie jak dotąd:
    wszystkie otwarte próby w bazie. Wybór daty (faktury, nie próby) i
    zasada „faktura bez daty należy do każdego okresu" opisane w
    `ksef.proba.otwarte_proby`, który tu jedynie deleguje."""
    return ksef_proba.otwarte_proby(conn, okres=okres)


def rozstrzygnij_probe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    kontekst: Kontekst,
    http: httpx.Client | None = None,
) -> WynikRozstrzygnieciaProby:
    """Pyta KSeF o rzeczywisty stan faktury z otwartej próby i — gdy
    faktura tam jest — domyka księgę tak samo jak udana dosyłka."""
    with operacja(conn, kontekst):
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=http)
        return WynikRozstrzygnieciaProby(
            rozstrzygniecie=wynik,
            kpir=_uzupelnij_kolumne3(
                cfg,
                conn,
                faktura_id=wynik.faktura_id,
                numer=wynik.numer,
                nr_ksef=wynik.nr_ksef if wynik.wynik == "doszla" else None,
            ),
            wizualizacja=(
                odswiez_wizualizacje(cfg, conn, wynik.faktura_id)
                if wynik.wynik == "doszla"
                else OdswiezenieWizualizacji()
            ),
        )


def uzupelnij_nr_ksef_z_sesji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    http: httpx.Client | None = None,
) -> str | None:
    """Wznowienie planu po przerwanej wysyłce: numer KSeF faktury `wyslana`
    z jej sesji, bez ponownej wysyłki. `None` znaczy, że KSeF go jeszcze nie
    podał (stan bez zmian)."""
    with operacja(conn, kontekst):
        return ksef_rozstrzygnij.przyjmij_nr_ksef_z_sesji(cfg, conn, faktura_id, http=http)


def rozstrzygnij_probe_recznie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    kontekst: Kontekst,
    doszla: bool,
    uzasadnienie: str,
    nr_ksef: str | None = None,
    potwierdzono: bool = False,
) -> WynikRozstrzygnieciaProby:
    """Zapisuje stan zastany przez człowieka w aplikacji KSeF — droga
    awaryjna na wypadek, gdy KSeF nie odpowiada, a termin goni."""
    with operacja(conn, kontekst):
        wynik = ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn,
            proba_id,
            doszla=doszla,
            uzasadnienie=uzasadnienie,
            nr_ksef=nr_ksef,
            potwierdzono=potwierdzono,
        )
        return WynikRozstrzygnieciaProby(
            rozstrzygniecie=wynik,
            kpir=_uzupelnij_kolumne3(
                cfg,
                conn,
                faktura_id=wynik.faktura_id,
                numer=wynik.numer,
                nr_ksef=wynik.nr_ksef if wynik.wynik == "doszla" else None,
            ),
            wizualizacja=(
                odswiez_wizualizacje(cfg, conn, wynik.faktura_id)
                if wynik.wynik == "doszla"
                else OdswiezenieWizualizacji()
            ),
        )


@dataclass(frozen=True)
class ZadeklarowanyPrzypadek:
    """Stan faktury po deklaracji: przypadek, data zakończenia przyczyny
    z komunikatu MF (jeśli ma zastosowanie) i dzień graniczny dosyłki,
    gdy da się go policzyć (offline24 ma go od daty wystawienia, awaria
    i niedostępność dopiero od podanej daty zakończenia)."""

    faktura_id: int
    numer: str
    offline_przypadek: str | None
    zakonczono: date | None
    #: Dzień graniczny dosyłki albo `None`, gdy nie da się go policzyć
    #: (przypadek 'komunikat' nie ma dosyłki wcale; awaria i
    #: niedostępność bez podanej daty zakończenia nie mają jeszcze
    #: punktu startu biegu).
    termin_dosylki: date | None


def zadeklaruj_przypadek_offline(
    conn: sqlite3.Connection,
    *,
    faktura_id: int,
    offline_przypadek: str | None = None,
    zakonczono: date | None = None,
    dzisiaj: date,
) -> ZadeklarowanyPrzypadek:
    """Jedno wejście dla CLI, okna i strony (reguła twarda 4) do
    zmiany przypadku trybu offline PO wystawieniu i wpisania daty
    zakończenia przyczyny (art. 106nha ustawy o VAT, t.j. Dz.U. 2026
    poz. 1263): kolejny komunikat w trakcie terminu przesuwa bieg
    (art. 106nf ust. 5; art. 106nh ust. 3 pkt 1), komunikat w środkach
    przekazu znosi obowiązek dosyłki (art. 106nf ust. 7; art. 106nh
    ust. 3 pkt 2), a faktura offline24 może po wystawieniu stać się
    'awarią' albo 'komunikatem'. Zapis idzie do kolumn
    `offline_przypadek` / `offline_przypadek_zakonczono` (migracja 0052
    i 0053) i do dziennika zdarzeń; skrzynka pracy przelicza pozycję
    za stanem.

    Data zakończenia pochodzi od użytkownika z komunikatu MF
    (art. 106ne ust. 1 i 4: to komunikaty wyznaczają okres awarii albo
    niedostępności), więc jest faktem, nie zgadywaniem — ale tylko
    dla 'awaria' i 'niedostepnosc': offline24 liczy termin od daty
    wystawienia, a 'komunikat' dosyłki nie ma, więc data dla nich jest
    bezprzedmiotowa i zostaje odmówiona, razem z datą z przyszłości
    (komunikat o zakończeniu podaje dzień miniony) i datą wcześniejszą
    niż wystawienie."""
    if offline_przypadek is None and zakonczono is None:
        raise KsefError(
            "Podaj przypadek (--awaria awaria|niedostepnosc|komunikat) "
            "albo datę zakończenia przyczyny (--zakonczono RRRR-MM-DD); "
            "polecenie bez żadnej z nich niczego nie zmienia.",
            kod="ksef.przypadek_offline",
        )
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT numer, status, data_wystawienia, offline_przypadek, "
        "offline_przypadek_zakonczono FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if wiersz is None:
        raise KsefError(f"Faktura o id={faktura_id} nie istnieje.", kod="ksef.przypadek_offline")
    if wiersz["status"] != "offline":
        raise KsefError(
            f"Faktura {wiersz['numer']} ma status {wiersz['status']!r}, "
            "a deklaracja przypadku i daty zakończenia dotyczy wyłącznie "
            "faktur czekających na dosyłkę (status 'offline').",
            kod="ksef.przypadek_offline",
        )

    nowy_przypadek = offline_przypadek or wiersz["offline_przypadek"]
    if offline_przypadek is not None and offline_przypadek not in PRZYPADKI_OFFLINE:
        raise KsefError(
            "Przypadek trybu offline musi być jednym z: awaria "
            "(art. 106ne ust. 1 i art. 106nf ustawy o VAT), niedostepnosc "
            "(art. 106nh), komunikat (art. 106ne ust. 3 i art. 106ng). "
            f"Podano: {offline_przypadek!r}.",
            kod="ksef.przypadek_offline",
        )

    data_wystawienia = (
        date.fromisoformat(str(wiersz["data_wystawienia"]))
        if wiersz["data_wystawienia"]
        else None
    )
    if zakonczono is not None:
        if nowy_przypadek not in ("awaria", "niedostepnosc"):
            raise KsefError(
                "Data zakończenia przyczyny dotyczy wyłącznie przypadków "
                "'awaria' (dosyłka 7 dni roboczych od zakończenia, "
                "art. 106nf ust. 4 ustawy o VAT) i 'niedostepnosc' "
                "(następny dzień roboczy, art. 106nh ust. 2). Offline24 "
                "liczy termin od daty wystawienia (art. 106nda ust. 2), "
                "a 'komunikat' dosyłki nie ma wcale (art. 106ng). "
                f"Przypadek tej faktury jest teraz: {nowy_przypadek!r}.",
                kod="ksef.przypadek_offline",
            )
        if data_wystawienia is None:
            raise KsefError(
                "Faktura nie ma zapisanej daty wystawienia, więc nie da "
                "się sprawdzić, czy data zakończenia nie jest wcześniejsza "
                "niż wystawienie — wpisz najpierw datę wystawienia.",
                kod="ksef.przypadek_offline",
            )
        if zakonczono > dzisiaj:
            raise KsefError(
                f"Data zakończenia {zakonczono.isoformat()} jest z "
                "przyszłości, a komunikat MF o zakończeniu awarii albo "
                "niedostępności podaje dzień miniony (art. 106ne ust. 1 "
                "i 4 ustawy o VAT). Sprawdź datę w komunikacie.",
                kod="ksef.przypadek_offline",
            )
        if zakonczono < data_wystawienia:
            raise KsefError(
                f"Data zakończenia {zakonczono.isoformat()} jest "
                "wcześniejsza niż data wystawienia faktury "
                f"({data_wystawienia.isoformat()}) — faktura nie mogła "
                "powstać przed zakończeniem przyczyny, która ją "
                "usprawiedliwia. Sprawdź datę w komunikacie MF.",
                kod="ksef.przypadek_offline",
            )

    # Data ma sens tylko przy przypadkach z dosyłką liczoną od
    # zakończenia: zmiana na 'komunikat' albo 'offline24' (NULL) czyści
    # ją, żeby skrzynka nie liczyła terminu od daty, która przestała
    # cokolwiek znaczyć.
    nowa_data = zakonczono if nowy_przypadek in ("awaria", "niedostepnosc") else None
    with transakcja(conn):
        conn.execute(
            "UPDATE faktura_sprzedazy SET offline_przypadek = ?, "
            "offline_przypadek_zakonczono = ? WHERE id = ?",
            (
                nowy_przypadek,
                nowa_data.isoformat() if nowa_data else None,
                faktura_id,
            ),
        )
        dziennik.zapisz(
            conn,
            operacja="faktura_offline_przypadek",
            encja="faktura_sprzedazy",
            dane_przed={
                "faktura_id": faktura_id,
                "offline_przypadek": wiersz["offline_przypadek"],
                "offline_przypadek_zakonczono": wiersz["offline_przypadek_zakonczono"],
            },
            dane_po={
                "faktura_id": faktura_id,
                "offline_przypadek": nowy_przypadek,
                "offline_przypadek_zakonczono": nowa_data.isoformat() if nowa_data else None,
            },
        )

    if nowy_przypadek == "awaria" and nowa_data is not None:
        termin: date | None = ksef_dosylka.termin_dosylki_awarii(nowa_data)
    elif nowy_przypadek == "niedostepnosc" and nowa_data is not None:
        termin = ksef_dosylka.termin_dosylki_niedostepnosci(nowa_data)
    elif nowy_przypadek is None and data_wystawienia is not None:
        termin = ksef_dosylka.termin_dosylki_offline24(data_wystawienia)
    else:
        termin = None
    return ZadeklarowanyPrzypadek(
        faktura_id=faktura_id,
        numer=str(wiersz["numer"]),
        offline_przypadek=nowy_przypadek,
        zakonczono=nowa_data,
        termin_dosylki=termin,
    )


def _faktura_zakupu_do_pominiecia(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int
) -> sqlite3.Row:
    """Odczyt faktury i DWIE bramki wspólne obu kierunkom decyzji.

    Miesiąc zamknięty odmawia w OBIE strony:
    zamknięty miesiąc jest zapieczętowany, a zmiana
    decyzji o dowodzie po pieczęci jest osobną decyzją i osobną drogą
    (`kpir otworz-miesiac`), nie skutkiem ubocznym pominięcia. Symetria
    jest tu regułą, nie wygodą — pominięcie odwracalne po zamknięciu,
    a nieodwracalne przed nim, byłoby zachętą do zamykania miesiąca po
    to, żeby coś odkręcić.

    `status_ksiegowania = 'zaksiegowana'` odmawia tylko przy pominięciu
    (patrz `pomin_fakture_zakupu`); tutaj jest odczytane, nie ocenione."""
    conn.row_factory = sqlite3.Row
    faktura = conn.execute(
        "SELECT id, numer_faktury, data_wystawienia, status_ksiegowania "
        "FROM faktura_zakupu WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if faktura is None:
        raise KsefError(
            f"Nie ma faktury zakupu id={faktura_id} w bazie.", kod="ksef.pominiecie_faktury_zakupu")

    okres = str(faktura["data_wystawienia"])[:7]
    if czy_miesiac_zamkniety(cfg, conn, okres):
        raise KsefError(
            f"Miesiąc {okres} jest zamknięty — decyzji o fakturze "
            f"{faktura['numer_faktury']} (id={faktura_id}) nie wolno teraz "
            "zmieniać. Otwórz miesiąc, jeśli to naprawdę ta decyzja.", kod="ksef.pominiecie_faktury_zakupu")
    # `fetchone` jest typowane jako `Any`. Jawne zawezenie tutaj,
    # nie u wolajacych: kazdy z nich odczytuje kolumny po nazwie i bez
    # tego dostawalby `Any`, ktore mypy przepuszcza wszedzie dalej.
    assert isinstance(faktura, sqlite3.Row)
    return faktura


def pomin_fakture_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    powod: str,
    kontekst: Kontekst,
) -> Path:
    """Zapis decyzji „nie księguję tej faktury" (migracja 0039).

    Faktura ZOSTAJE w bazie jako pobrana i nietknięta — ta funkcja nie
    dotyka ani jednej kolumny `faktura_zakupu`. Przestaje za to blokować
    zamknięcie miesiąca i wysyłkę, bo `ksef.widok.faktury_zakupu_roku`
    (jedyne miejsce liczące `mozna_zaksiegowac`) czyta tę tabelę
    złączeniem.

    ODMAWIA dla faktury już zaksięgowanej: faktura w księdze jest
    elementem KPiR, a wypisanie jej stamtąd to storno, nie pominięcie —
    program nie ma prawa zrobić z jednego drugiego po cichu.

    ODMAWIA dla pustego powodu, zanim dotknie bazy. `CHECK (trim(powod)
    <> '')` w migracji też to złapie, ale wtedy właściciel dostałby
    `IntegrityError` zamiast zdania o tym, czego brakuje (reguła 5).

    Zwraca ścieżkę zregenerowanego `dane/eksport/faktury-zakup.csv` —
    odpowiedź dla urzędu ma istnieć POZA plikiem `.db`, w pliku, który
    idzie do gita."""
    if not powod.strip():
        raise KsefError(
            "Powód pominięcia jest obowiązkowy. Faktura wystawiona na NIP "
            "firmy istnieje w rejestrze Ministerstwa Finansów niezależnie od "
            "tego, co zrobi ten program — powód jest odpowiedzią, której "
            "przy kontroli krzyżowej zabraknie.", kod="ksef.pominiecie_faktury_zakupu")

    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura = _faktura_zakupu_do_pominiecia(cfg, conn, faktura_id)
            if faktura["status_ksiegowania"] == "zaksiegowana":
                raise KsefError(
                    f"Faktura {faktura['numer_faktury']} (id={faktura_id}) jest już "
                    "zaksięgowana — jest elementem KPiR i pominięcie jej teraz "
                    "nie usunęłoby wpisu z księgi. Wycofanie z księgi to storno, "
                    "osobna decyzja i osobna droga.", kod="ksef.pominiecie_faktury_zakupu")

            # Stan SPRZED decyzji, odczytany PRZED upsertem. Drugie
            # `ksef pomin` tej samej faktury NADPISUJE powód, a wpis
            # dziennika bez `dane_przed` nie powiedziałby, co ten nowy
            # powód zastąpił — czyli o zmianie decyzji zostałby ślad
            # mówiący wyłącznie o jej skutku. `cofnij_pominiecie` niżej
            # wypełnia `dane_przed` od początku; to ta sama reguła.
            poprzednie = conn.execute(
                "SELECT powod FROM pominiecie_faktury_zakupu "
                "WHERE faktura_zakupu_id = ?",
                (faktura_id,),
            ).fetchone()

            # `RETURNING id`, nie `kursor.lastrowid`. Po gałęzi
            # `ON CONFLICT DO UPDATE` nie powstaje żaden nowy wiersz, a
            # `lastrowid` zwraca wtedy rowid OSTATNIEGO udanego INSERT-u na
            # TYM POŁĄCZENIU — przy drugim pominięciu tej samej faktury jest
            # nim wiersz `dziennik_zdarzen` z pierwszego. Wpis dziennika
            # wskazywałby więc cudzą encję, a `wpisy_encji` gubiłoby
            # historię tej faktury. Gałąź `or` nie ratowała: `lastrowid`
            # jest wtedy niezerowy, tylko obcy. SQLite zwraca `id` także po
            # UPDATE od 3.35 (venv projektu: 3.50.4).
            zwrocone = conn.execute(
                "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) "
                "VALUES (?, ?) "
                "ON CONFLICT (faktura_zakupu_id) DO UPDATE SET "
                "powod = excluded.powod, "
                "pominieto_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                "RETURNING id",
                (faktura_id, powod.strip()),
            ).fetchall()
            wiersz_id = int(zwrocone[0][0])
            zapisz_wpis_z_plikiem(
                conn,
                operacja="faktura_zakupu_pominieta",
                encja="pominiecie_faktury_zakupu",
                encja_id=wiersz_id,
                sciezka=ksef_pull.sciezka_csv(cfg),
                bajty=ksef_pull.csv_faktur_zakupu(cfg, conn),
                dane_przed=(
                    None
                    if poprzednie is None
                    else {
                        "faktura_zakupu_id": faktura_id,
                        "numer_faktury": faktura["numer_faktury"],
                        "powod": poprzednie["powod"],
                    }
                ),
                dane_po={
                    "faktura_zakupu_id": faktura_id,
                    "numer_faktury": faktura["numer_faktury"],
                    "powod": powod.strip(),
                },
            )

        return ksef_pull.sciezka_csv(cfg)


def cofnij_pominiecie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
) -> Path:
    """Droga powrotna z pominięcia — blokada zamknięcia wraca, faktura
    znów czeka na zaksięgowanie.

    ODMAWIA po zamknięciu miesiąca, symetrycznie do `pomin_fakture_zakupu`
    (`_faktura_zakupu_do_pominiecia`). ODMAWIA też, gdy nie ma czego
    cofać: „cofnięto" wypisane o fakturze, która nigdy nie była pominięta,
    byłoby deklaracją bez zdarzenia.

    Zwraca ścieżkę zregenerowanego eksportu — tak samo jak pominięcie,
    bo ślad w `dane/eksport/faktury-zakup.csv` ma pokazywać stan
    AKTUALNY, nie tylko moment decyzji."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura = _faktura_zakupu_do_pominiecia(cfg, conn, faktura_id)
            wiersz = conn.execute(
                "SELECT id, powod FROM pominiecie_faktury_zakupu "
                "WHERE faktura_zakupu_id = ?",
                (faktura_id,),
            ).fetchone()
            if wiersz is None:
                raise KsefError(
                    f"Faktura {faktura['numer_faktury']} (id={faktura_id}) nie jest "
                    "pominięta — nie ma czego cofać.", kod="ksef.pominiecie_faktury_zakupu")

            conn.execute(
                "DELETE FROM pominiecie_faktury_zakupu WHERE faktura_zakupu_id = ?",
                (faktura_id,),
            )
            zapisz_wpis_z_plikiem(
                conn,
                operacja="faktura_zakupu_pominiecie_cofniete",
                encja="pominiecie_faktury_zakupu",
                encja_id=int(wiersz["id"]),
                sciezka=ksef_pull.sciezka_csv(cfg),
                bajty=ksef_pull.csv_faktur_zakupu(cfg, conn),
                dane_przed={
                    "faktura_zakupu_id": faktura_id,
                    "numer_faktury": faktura["numer_faktury"],
                    "powod": wiersz["powod"],
                },
            )

        return ksef_pull.sciezka_csv(cfg)


#: Kurs w postaci, którą przyjmuje formularz i polecenie: dziesiętny z przecinkiem albo kropką,
#: najwyżej cztery miejsca, jak w tabeli NBP.
_KURS_NBP = re.compile(r"\d+(?:[.,]\d{1,4})?")
#: Numer tabeli kursów NBP, np. `170/A/NBP/2026`. Program nie zgaduje tabeli, więc bierze ją tylko w tej postaci.
_TABELA_NBP = re.compile(r"\d{1,3}/A/NBP/\d{4}")


def _faktura_ksef_bez_kursu(conn: sqlite3.Connection, faktura_id: int) -> sqlite3.Row:
    """Faktura, której kurs NBP można uzupełnić, albo odmowa z powodem.

    Kurs dotyczy tylko faktury KSeF w walucie obcej. Faktura z kursem nie dostaje nowego (program
    nie zmienia zapisanego kursu), a zaksięgowana nie zmienia się wcale: jej wpis KPiR już liczył koszt."""
    conn.row_factory = sqlite3.Row
    wiersz: sqlite3.Row | None = conn.execute(
        "SELECT * FROM faktura_zakupu WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None:
        raise KsefError(f"Brak faktury zakupu id={faktura_id}.", kod="ksef.brak_faktury_zakupu")
    if wiersz["zrodlo"] != "ksef" or wiersz["waluta"] == "PLN":
        raise KsefError(
            f"Faktura {wiersz['numer_faktury']} nie wymaga kursu NBP: kurs dotyczy faktury KSeF "
            "w walucie obcej.",
            kod="ksef.kurs_niepotrzebny",
        )
    if wiersz["kurs_nbp"] is not None:
        raise KsefError(
            f"Faktura {wiersz['numer_faktury']} ma już kurs {wiersz['kurs_nbp']} "
            f"(tabela {wiersz['tabela_nbp']}). Program nie zmienia zapisanego kursu.",
            kod="ksef.kurs_juz_jest",
        )
    if wiersz["status_ksiegowania"] == "zaksiegowana":
        raise KsefError(
            f"Faktura {wiersz['numer_faktury']} jest już zaksięgowana w KPiR. Kurs nie zmieni wpisu, "
            "który już policzył koszt.",
            kod="ksef.faktura_zaksiegowana",
        )
    return wiersz


def propozycja_kursu_faktury(
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    client: httpx.Client | None = None,
) -> kursy_nbp.WynikKursu:
    """Propozycja kursu dla faktury KSeF bez kursu: średni kurs NBP z ostatniego dnia roboczego
    przed wystawieniem (art. 11a ust. 2 PIT; dzień kosztu to dzień wystawienia, art. 22 ust. 6b).

    Sieć działa tylko na polecenie i nic nie zapisuje. Zapis robi `uzupelnij_kurs_faktury`
    z kursem i tabelą przepisanymi z tabeli NBP, tak jak przy każdym innym kursie w programie."""
    wiersz = _faktura_ksef_bez_kursu(conn, faktura_id)
    return kursy_nbp.pobierz(
        wiersz["waluta"], date.fromisoformat(wiersz["data_wystawienia"]), client=client
    )


def uzupelnij_kurs_faktury(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kurs: str,
    tabela: str,
    kontekst: Kontekst,
) -> Decimal:
    """Zapisuje kurs NBP i tabelę do faktury KSeF, która przyszła bez kursu (NBP nie odpowiedział
    przy odbiorze), i przelicza `netto_pln` tą samą regułą co odbiór. Zwraca koszt w złotych.

    Kurs wpisuje człowiek z tabeli NBP (program nie wpisuje kursu, którego nie widział). KPiR liczy
    koszt z tych kolumn, więc odmowa przy księgowaniu przestaje obowiązywać po tym zapisie."""
    if not _KURS_NBP.fullmatch(kurs.strip()):
        raise KsefError(
            f"Kurs {kurs!r} nie jest liczbą z najwyżej czterema miejscami po przecinku, np. 4,3100.",
            kod="ksef.kurs_nieprawidlowy",
        )
    wartosc = Decimal(kurs.strip().replace(",", ".")).quantize(Decimal("0.0001"))
    if wartosc <= 0:
        raise KsefError(f"Kurs {kurs!r} musi być dodatni.", kod="ksef.kurs_nieprawidlowy")
    numer_tabeli = tabela.strip()
    if not _TABELA_NBP.fullmatch(numer_tabeli):
        raise KsefError(
            f"Tabela {tabela!r} nie ma postaci numeru tabeli NBP, np. 170/A/NBP/2026.",
            kod="ksef.tabela_nbp_nieprawidlowa",
        )
    kurs_napis = f"{wartosc:.4f}".replace(".", ",")
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = _faktura_ksef_bez_kursu(conn, faktura_id)
            netto_pln = kursy_nbp.przelicz_na_zlote(Decimal(wiersz["netto"]), wartosc)
            conn.execute(
                "UPDATE faktura_zakupu SET kurs_nbp = ?, tabela_nbp = ?, netto_pln = ? WHERE id = ?",
                (kurs_napis, numer_tabeli, str(netto_pln), faktura_id),
            )
            dziennik.zapisz(
                conn,
                operacja="faktura_zakupu_kurs_uzupelniony",
                encja="faktura_zakupu",
                encja_id=faktura_id,
                dane_po={
                    "numer_faktury": wiersz["numer_faktury"],
                    "kurs_nbp": kurs_napis,
                    "tabela_nbp": numer_tabeli,
                    "netto_pln": str(netto_pln),
                },
            )
    return netto_pln


def pull_i_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodowisko: str | None = None,
    od_daty: date | None = None,
    http: httpx.Client | None = None,
) -> ksef_pull.WynikPull:
    """Brama do pobierania faktur zakupowych z KSeF.

    Przelot do `ksef.pull.pull`, bez własnej logiki — cała orkiestracja
    (okno czasowe, punkt ciągłości, kwarantanna XSD, eksport) siedzi tam
    i tam zostaje. Ta funkcja istnieje po to, żeby okno i wiersz poleceń
    nie sięgały do modułu domenowego wprost: `pull` MUTUJE bazę, a
    reguła 1 testu architektury wymaga, żeby każda mutacja miała jedno
    wejście przez `uslugi/`.

    `conn` otwiera wołający przez `klienci.sesja.otworz_baze`
    — tam są straże (baza zniknęła), (baza nowsza
    niż program), `[tryb] przeniesiono_na` i klucz migracji. Wcześniej
    `pull` otwierał własne połączenie, a ta brama sprawdzała podmiot na
    drugim, krótkotrwałym; teraz jedno połączenie wystarcza.
    """
    podmiot.wymagaj_zgodny(conn, kontekst.entity_id)

    with ustaw(kontekst):
        return ksef_pull.pull(
            cfg, conn, srodowisko=srodowisko, od_daty=od_daty, client=http
        )
