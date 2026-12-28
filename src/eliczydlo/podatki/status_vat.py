"""Status VAT podmiotu w czasie — jeden odczyt dla obu form prawnych.

Dwie kartoteki trzymają ten sam fakt (czy podmiot jest czynnym podatnikiem
VAT, zwolnionym z art. 113 czy niezarejestrowany), każda dla innej formy:

* `profil_podatkowy` (migracja 0026) — podatnik PIT (JDG),
* `profil_vat_spolki` (migracja 0093) — spółka z o.o., która nie ma formy PIT.

Ten moduł czyta je obie przez jedno pytanie: `okresy` i `na_dzien`. Nie
rozgałęzia się po formie prawnej: tabela, która ma wiersze, mówi, która forma
prowadzi kartotekę. O tym, KTO może zapisać kartotekę spółki, decyduje
`uslugi.vat_spolki` (brama formy), nie ten moduł.

Oba zestawy wierszy naraz to błąd danych: dwa statusy tego samego dnia to dwie
odpowiedzi na pytanie o VAT, a program nie wybiera jednej z nich.

Ten moduł NIE importuje `podatki.profil` (ten importuje go), żeby nie powstał
cykl. Dlatego czyta tabele `profil_podatkowy` i `profil_vat_spolki` wprost, tymi
samymi pięcioma kolumnami (status, częstotliwość JPK, metoda kasowa).

Częstotliwość JPK i metodę kasową czytają WYŁĄCZNIE stąd (`na_dzien`, `okresy`).
Nie wolno ich brać z `profil_podatkowy` wprost, bo wtedy spółka dostałaby odmowę
zamiast odpowiedzi z własnej kartoteki.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core import pamiec_odczytu
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja

STATUSY_VAT_SPOLKI: tuple[str, ...] = ("czynny", "zwolniony", "niezarejestrowany")

_TABELA_PROFILU = "profil_podatkowy"
_TABELA_SPOLKI = "profil_vat_spolki"


@dataclass(frozen=True)
class OkresVat:
    """Status VAT podmiotu w okresie obowiązywania. `obowiazuje_do` `None`
    znaczy „obowiązuje nadal”.

    `czestotliwosc_jpk` i `metoda_kasowa` idą z tej samej kartoteki. `None` to brak
    odpowiedzi: wiersz spółki sprzed migracji 0480 albo pole, którego status nie wymaga.
    Wołający ODMAWIA przy `None`, nie zamienia go na miesięczną ani na „nie”."""

    obowiazuje_od: date
    obowiazuje_do: date | None
    status_vat: str
    czestotliwosc_jpk: str | None
    metoda_kasowa: bool | None

    def obowiazuje(self, dzien: date) -> bool:
        if dzien < self.obowiazuje_od:
            return False
        return self.obowiazuje_do is None or dzien <= self.obowiazuje_do


def _czytaj(conn: sqlite3.Connection, tabela: str) -> tuple[OkresVat, ...]:
    # Nazwa tabeli pochodzi z dwóch stałych powyżej, nie z wejścia użytkownika.
    wiersze = conn.execute(
        "SELECT obowiazuje_od, obowiazuje_do, status_vat, czestotliwosc_jpk, metoda_kasowa "  # noqa: S608
        f"FROM {tabela} ORDER BY obowiazuje_od"
    ).fetchall()
    return tuple(
        OkresVat(
            obowiazuje_od=date.fromisoformat(str(w[0])),
            obowiazuje_do=None if w[1] is None else date.fromisoformat(str(w[1])),
            status_vat=str(w[2]),
            czestotliwosc_jpk=None if w[3] is None else str(w[3]),
            metoda_kasowa=None if w[4] is None else bool(w[4]),
        )
        for w in wiersze
    )


def kartoteka_spolki(conn: sqlite3.Connection) -> tuple[OkresVat, ...]:
    """Okresy kartoteki statusu VAT spółki, od najstarszego. Pusta krotka:
    spółka nie ma kartoteki."""
    return _czytaj(conn, _TABELA_SPOLKI)


def z_kartoteki_spolki(conn: sqlite3.Connection) -> bool:
    """Czy statusy VAT podmiotu idą z kartoteki spółki, a nie z profilu JDG. `okresy` odmawia, gdy obie tabele mają
    wiersze naraz, więc wystarczy zajrzeć do tabeli spółki."""
    return bool(kartoteka_spolki(conn))


def podstawa_okresu_spolki(conn: sqlite3.Connection, obowiazuje_od: date) -> str | None:
    """Podstawa wpisu kartoteki spółki, którego okres zaczyna się `obowiazuje_od`; `None`, gdy takiego wpisu nie ma.
    `OkresVat` odczytu statusu podstawy nie niesie, a korekta ją porównuje, więc pyta o nią tutaj."""
    wiersz = conn.execute(
        f"SELECT podstawa FROM {_TABELA_SPOLKI} WHERE obowiazuje_od = ?",  # noqa: S608
        (obowiazuje_od.isoformat(),),
    ).fetchone()
    return None if wiersz is None else str(wiersz[0])


def okresy(conn: sqlite3.Connection) -> tuple[OkresVat, ...]:
    """Wszystkie okresy statusu VAT podmiotu, od najstarszego: z profilu
    podatkowego (JDG) albo z kartoteki spółki. Pusta krotka: brak obu.

    W bloku `pamiec_odczytu.na_wywolanie()` (np. w `zaleglosci`) czytane raz, a nie na każdy dzień."""
    return pamiec_odczytu.raz(conn, "okresy", lambda: _okresy_z_bazy(conn))


def _okresy_z_bazy(conn: sqlite3.Connection) -> tuple[OkresVat, ...]:
    """Wiersze w obu tabelach naraz odmawiają — to dwie odpowiedzi na to samo
    pytanie o VAT, a program nie zgaduje, która obowiązuje."""
    z_profilu = _czytaj(conn, _TABELA_PROFILU)
    z_spolki = _czytaj(conn, _TABELA_SPOLKI)
    if z_profilu and z_spolki:
        raise PodatkiError(
            "Podmiot ma statusy VAT w obu kartotekach naraz: w profilu podatkowym "
            "(podatnik PIT) i w kartotece statusu VAT spółki. Dwa statusy tego samego "
            "dnia to dwie odpowiedzi na pytanie o VAT — program nie wybiera żadnej.\n"
            "CO ZROBIĆ: zostaw jedną kartotekę zgodną z formą prawną podmiotu.",
            kod="podatki.vat_dwie_kartoteki",
        )
    return z_profilu or z_spolki


def na_dzien(conn: sqlite3.Connection, dzien: date) -> OkresVat | None:
    """Okres statusu VAT obejmujący `dzien`, albo `None`, gdy żadna kartoteka
    go nie obejmuje. `None` jest odpowiedzią prawdziwą: wołający wybiera
    wtedy zapasowy config, nie zgaduje."""
    return na_dzien_z_listy(okresy(conn), dzien)


def na_dzien_z_listy(kartoteki: Sequence[OkresVat], dzien: date) -> OkresVat | None:
    """To samo rozstrzygnięcie co `na_dzien`, na już odczytanej liście okresów (`okresy`). Pozwala czytać kartoteki
    raz dla wielu dni, zamiast zapytania na każdy dzień."""
    for okres in kartoteki:
        if okres.obowiazuje(dzien):
            return okres
    return None


def wymagaj_na_dzien(conn: sqlite3.Connection, dzien: date) -> OkresVat:
    """Kartoteka VAT obejmująca `dzien`. Brak kartoteki to odmowa (`podatki.brak_profilu`),
    nie zgadnięta wartość: bez niej nie wiadomo ani statusu, ani metody."""
    okres = na_dzien(conn, dzien)
    if okres is None:
        raise PodatkiError(
            f"Żadna kartoteka VAT nie obejmuje dnia {dzien.isoformat()}: program nie zna statusu VAT, "
            "częstotliwości JPK ani metody kasowej na ten dzień. Załóż profil podatkowy (podatnik PIT) "
            "albo kartotekę statusu VAT spółki (`vat-spolki ustal`).",
            kod="podatki.brak_profilu",
        )
    return okres


def _sprawdz_status_i_podstawe(status_vat: str, podstawa: str) -> None:
    if status_vat not in STATUSY_VAT_SPOLKI:
        raise NieprawidloweDaneError(
            f"Status VAT „{status_vat}” jest nieznany. Dopuszczalne: "
            + ", ".join(STATUSY_VAT_SPOLKI) + ".",
            kod="podatki.status_vat_spolki",
        )
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Kartoteka statusu VAT spółki wymaga podstawy: skąd wiadomo, że spółka "
            "ma taki status (np. zgłoszenie VAT-R, zwolnienie z art. 113). Wpis bez "
            "podstawy jest cudzą pamięcią, nie ustaleniem.",
            kod="podatki.status_vat_spolki",
        )


def sprawdz_granice_zmiany_metody(
    *,
    poprzedni_status: str,
    nowy_status: str,
    poprzednia: str,
    nowa: str,
    poprzednia_kasowa: bool | None,
    nowa_kasowa: bool | None,
    obowiazuje_od: date,
) -> None:
    """Zmiana metody JPK (miesięczna ↔ kwartalna) albo metody kasowej między dwoma okresami czynnymi (profil JDG
    albo kartoteka spółki) wchodzi tylko od pierwszego dnia kwartału. Art. 99 ust. 3 ustawy o VAT: przejście na
    kwartalne składa się po zawiadomieniu do 25. dnia drugiego miesiąca kwartału, za który złożona będzie pierwsza
    deklaracja kwartalna. Powrót na miesięczne od pierwszego miesiąca kwartału wynika z art. 99 ust. 3c–3e i ust. 4.
    Start w środku kwartału dałby miesiąc z dniami obu metod, więc zmianę odrzucamy przy zapisie.
    Okres zwolniony albo niezarejestrowany nie ma metody, więc rejestracja w środku kwartału przechodzi."""
    if poprzedni_status != "czynny" or nowy_status != "czynny":
        return
    # Brak odpowiedzi (`None`) i „nie” to ta sama metoda zwykła: zmienia się dopiero „tak”.
    zmiana_kasowej = bool(poprzednia_kasowa) != bool(nowa_kasowa)
    if poprzednia == nowa and not zmiana_kasowej:
        return
    if obowiazuje_od.month not in (1, 4, 7, 10) or obowiazuje_od.day != 1:
        co = f"metody JPK ({poprzednia} → {nowa})" if poprzednia != nowa else "metody kasowej"
        raise NieprawidloweDaneError(
            f"Zmiana {co} od {obowiazuje_od.isoformat()} "
            "jest możliwa tylko od pierwszego dnia kwartału (1 stycznia, 1 kwietnia, "
            "1 lipca albo 1 października), bo art. 99 ust. 3 ustawy o VAT zmienia metodę "
            "od początku kwartału.", kod="podatki.profil"
        )


def _sprawdz_pare_okresow(poprzedni: OkresVat, nastepny: OkresVat) -> None:
    """Granica jednej pary sąsiadów. Okres bez odpowiedzi (wiersz sprzed migracji 0480) nie blokuje: inaczej
    zamknęłaby się jedyna droga jego uzupełnienia (`popraw`)."""
    if any(
        wartosc is None
        for wartosc in (
            poprzedni.czestotliwosc_jpk,
            poprzedni.metoda_kasowa,
            nastepny.czestotliwosc_jpk,
            nastepny.metoda_kasowa,
        )
    ):
        return
    sprawdz_granice_zmiany_metody(
        poprzedni_status=poprzedni.status_vat,
        nowy_status=nastepny.status_vat,
        poprzednia=str(poprzedni.czestotliwosc_jpk),
        nowa=str(nastepny.czestotliwosc_jpk),
        poprzednia_kasowa=poprzedni.metoda_kasowa,
        nowa_kasowa=nastepny.metoda_kasowa,
        obowiazuje_od=nastepny.obowiazuje_od,
    )


def sprawdz_granice_kartoteki_spolki(okresy: Sequence[OkresVat], zmieniony_od: date) -> None:
    """Granica kwartału dla okresu kartoteki spółki, który zaczyna się `zmieniony_od`, z OBOMA sąsiadami, którzy do
    niego przylegają: poprzedni kończy się dzień przed nim, następny zaczyna się dzień po jego końcu. `okresy` to
    kartoteka PO zapisie, więc przyleganie nie zależy od kolejności zapisów. Sąsiad nieprzylegający (luka) nie jest
    zmianą między okresami czynnymi, więc go nie sprawdza."""
    indeks = next(n for n, okres in enumerate(okresy) if okres.obowiazuje_od == zmieniony_od)
    zmieniony = okresy[indeks]
    if indeks > 0 and okresy[indeks - 1].obowiazuje_do == zmieniony.obowiazuje_od - timedelta(days=1):
        _sprawdz_pare_okresow(okresy[indeks - 1], zmieniony)
    if (
        indeks + 1 < len(okresy)
        and zmieniony.obowiazuje_do is not None
        and okresy[indeks + 1].obowiazuje_od == zmieniony.obowiazuje_do + timedelta(days=1)
    ):
        _sprawdz_pare_okresow(zmieniony, okresy[indeks + 1])


def ustal_spolki(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    status_vat: str,
    podstawa: str,
    czestotliwosc_jpk: str | None = None,
    metoda_kasowa: bool | None = None,
) -> int:
    """Zapisuje kartotekę statusu VAT spółki obowiązującą od `obowiazuje_od`
    i zwraca jej `id`. Otwarta poprzednia zostaje DOMKNIĘTA dniem
    poprzedzającym, nie nadpisana: rok zamknięty ma zostać przy statusie,
    który wtedy obowiązywał.

    Bramę formy prawnej i kontrolę częstotliwości/metody stawia `uslugi.vat_spolki`, przed tą funkcją."""
    _sprawdz_status_i_podstawe(status_vat, podstawa)
    with transakcja(conn):
        otwarty = conn.execute(
            f"SELECT id, obowiazuje_od FROM {_TABELA_SPOLKI} WHERE obowiazuje_do IS NULL"  # noqa: S608
        ).fetchone()
        if otwarty is not None:
            poprzedni_od = date.fromisoformat(str(otwarty[1]))
            if poprzedni_od >= obowiazuje_od:
                raise NieprawidloweDaneError(
                    f"Otwarta kartoteka statusu VAT obowiązuje od {poprzedni_od.isoformat()}, "
                    f"czyli nie wcześniej niż nowa ({obowiazuje_od.isoformat()}). Nowa zaczyna "
                    "się PO poprzedniej — inaczej nie dałoby się rozstrzygnąć, który status "
                    "obowiązuje w dniach wspólnych.",
                    kod="podatki.status_vat_spolki",
                )
            koniec = obowiazuje_od - timedelta(days=1)
        okresy_po = list(kartoteka_spolki(conn))
        if otwarty is not None:
            okresy_po[-1] = replace(okresy_po[-1], obowiazuje_do=koniec)
        okresy_po.append(
            OkresVat(
                obowiazuje_od=obowiazuje_od,
                obowiazuje_do=None,
                status_vat=status_vat,
                czestotliwosc_jpk=czestotliwosc_jpk,
                metoda_kasowa=metoda_kasowa,
            )
        )
        sprawdz_granice_kartoteki_spolki(okresy_po, obowiazuje_od)
        if otwarty is not None:
            conn.execute(
                f"UPDATE {_TABELA_SPOLKI} SET obowiazuje_do = ? WHERE id = ?",  # noqa: S608
                (koniec.isoformat(), int(otwarty[0])),
            )
        cur = conn.execute(
            f"INSERT INTO {_TABELA_SPOLKI} "  # noqa: S608
            "(obowiazuje_od, obowiazuje_do, status_vat, podstawa, czestotliwosc_jpk, metoda_kasowa) "
            "VALUES (?, NULL, ?, ?, ?, ?)",
            (
                obowiazuje_od.isoformat(),
                status_vat,
                podstawa.strip(),
                czestotliwosc_jpk,
                None if metoda_kasowa is None else int(metoda_kasowa),
            ),
        )
        kartoteka_id = wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="ustalenie_statusu_vat_spolki",
            encja=_TABELA_SPOLKI,
            encja_id=kartoteka_id,
            dane_po={
                "obowiazuje_od": obowiazuje_od.isoformat(),
                "status_vat": status_vat,
                "podstawa": podstawa.strip(),
                "czestotliwosc_jpk": czestotliwosc_jpk,
                "metoda_kasowa": metoda_kasowa,
            },
        )
    return kartoteka_id


def popraw_spolki(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    status_vat: str,
    podstawa: str,
    powod: str,
    czestotliwosc_jpk: str | None = None,
    metoda_kasowa: bool | None = None,
    nowy_od: date | None = None,
) -> int:
    """Poprawia status i podstawę wpisu kartoteki spółki, którego okres zaczyna się
    `obowiazuje_od`. Zwykle zakres dat zostaje bez zmian. `nowy_od` przesuwa początek (błędną
    datę) tylko w OSTATNIM okresie: poprzedni okres domyka się dniem przed nowym początkiem,
    a nowy początek musi być po początku poprzedniego. Każda zmiana idzie do dziennika z
    wartością przed i po oraz z powodem.

    Odmowę dla okresów już rozliczonych stawia `uslugi.vat_spolki.popraw`, przed tą funkcją."""
    _sprawdz_status_i_podstawe(status_vat, podstawa)
    if not powod.strip():
        raise NieprawidloweDaneError(
            "Korekta statusu VAT spółki wymaga powodu: co było wpisane źle i dlaczego. "
            "Bez powodu w dzienniku nie widać, dlaczego status zmieniono.",
            kod="podatki.status_vat_spolki",
        )
    with transakcja(conn):
        okresy = conn.execute(
            f"SELECT id, obowiazuje_od, obowiazuje_do, status_vat, podstawa, czestotliwosc_jpk, metoda_kasowa "  # noqa: S608
            f"FROM {_TABELA_SPOLKI} ORDER BY obowiazuje_od"
        ).fetchall()
        wiersz = next((w for w in okresy if str(w[1]) == obowiazuje_od.isoformat()), None)
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Kartoteka statusu VAT spółki nie ma okresu od {obowiazuje_od.isoformat()}. "
                "Korektę wskazuje się dniem początku istniejącego okresu.",
                kod="podatki.status_vat_spolki",
            )
        kartoteka_id = int(wiersz[0])
        dane_przed: dict[str, Any] = {
            "status_vat": str(wiersz[3]),
            "podstawa": str(wiersz[4]),
            "czestotliwosc_jpk": wiersz[5],
            "metoda_kasowa": None if wiersz[6] is None else bool(wiersz[6]),
        }
        dane_po: dict[str, Any] = {
            "status_vat": status_vat,
            "podstawa": podstawa.strip(),
            "czestotliwosc_jpk": czestotliwosc_jpk,
            "metoda_kasowa": metoda_kasowa,
            "powod": powod.strip(),
        }
        # Walidacje przesunięcia idą przed granicą i przed każdym UPDATE, żeby błąd danych nie był zgłoszony jako granica.
        nowy_poczatek = nowy_od if nowy_od is not None and nowy_od != obowiazuje_od else None
        poprzedni = okresy[-2] if nowy_poczatek is not None and len(okresy) > 1 else None
        if nowy_poczatek is not None:
            if int(okresy[-1][0]) != kartoteka_id:
                raise NieprawidloweDaneError(
                    "Początek okresu zmienia się tylko w ostatnim okresie kartoteki: wcześniejsze okresy "
                    "mają sąsiadów, a ich zmiana przesunęłaby cudzy dzień.",
                    kod="podatki.status_vat_spolki",
                )
            dane_przed["obowiazuje_od"] = str(wiersz[1])
            dane_po["obowiazuje_od"] = nowy_poczatek.isoformat()
            if poprzedni is not None:
                poprzedni_od = date.fromisoformat(str(poprzedni[1]))
                if nowy_poczatek <= poprzedni_od:
                    raise NieprawidloweDaneError(
                        f"Nowy początek {nowy_poczatek.isoformat()} musi być po początku poprzedniego okresu "
                        f"({poprzedni_od.isoformat()}).",
                        kod="podatki.status_vat_spolki",
                    )
                dane_przed["poprzedni_obowiazuje_do"] = str(poprzedni[2])
                dane_po["poprzedni_obowiazuje_do"] = (nowy_poczatek - timedelta(days=1)).isoformat()
        # Granica kwartału na kartotece PO zmianie: nowy początek, nowe wartości i domknięty poprzedni okres.
        po_zmianie = list(kartoteka_spolki(conn))
        indeks = next(n for n, okres in enumerate(po_zmianie) if okres.obowiazuje_od == obowiazuje_od)
        if nowy_poczatek is not None and poprzedni is not None:
            po_zmianie[indeks - 1] = replace(po_zmianie[indeks - 1], obowiazuje_do=nowy_poczatek - timedelta(days=1))
        poczatek = nowy_poczatek if nowy_poczatek is not None else obowiazuje_od
        po_zmianie[indeks] = replace(
            po_zmianie[indeks],
            obowiazuje_od=poczatek,
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            metoda_kasowa=metoda_kasowa,
        )
        sprawdz_granice_kartoteki_spolki(po_zmianie, poczatek)
        if nowy_poczatek is not None:
            koniec_poprzedniego = nowy_poczatek - timedelta(days=1)
            # Kolejność ma znaczenie: wyzwalacz nakładania (0093) odrzuca UPDATE, który nakłada
            # okres na sąsiada. Przy cofnięciu początku najpierw domykamy poprzedni, przy przesunięciu
            # w prawo najpierw otwieramy bieżący.
            if poprzedni is not None and nowy_poczatek < obowiazuje_od:
                conn.execute(
                    f"UPDATE {_TABELA_SPOLKI} SET obowiazuje_do = ? WHERE id = ?",  # noqa: S608
                    (koniec_poprzedniego.isoformat(), int(poprzedni[0])),
                )
            conn.execute(
                f"UPDATE {_TABELA_SPOLKI} SET obowiazuje_od = ? WHERE id = ?",  # noqa: S608
                (nowy_poczatek.isoformat(), kartoteka_id),
            )
            if poprzedni is not None and nowy_poczatek > obowiazuje_od:
                conn.execute(
                    f"UPDATE {_TABELA_SPOLKI} SET obowiazuje_do = ? WHERE id = ?",  # noqa: S608
                    (koniec_poprzedniego.isoformat(), int(poprzedni[0])),
                )
        conn.execute(
            f"UPDATE {_TABELA_SPOLKI} SET status_vat = ?, podstawa = ?, czestotliwosc_jpk = ?, metoda_kasowa = ? "  # noqa: S608
            "WHERE id = ?",
            (
                status_vat,
                podstawa.strip(),
                czestotliwosc_jpk,
                None if metoda_kasowa is None else int(metoda_kasowa),
                kartoteka_id,
            ),
        )
        core_dziennik.zapisz(
            conn,
            operacja="korekta_statusu_vat_spolki",
            encja=_TABELA_SPOLKI,
            encja_id=kartoteka_id,
            dane_przed=dane_przed,
            dane_po=dane_po,
        )
    return kartoteka_id
