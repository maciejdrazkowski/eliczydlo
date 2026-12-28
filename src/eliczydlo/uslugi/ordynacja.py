"""Zapis rejestrów korespondencji z organem: pełnomocnictwa, interpretacje indywidualne, pisma
z terminami i informacje MDR (Ordynacja podatkowa, art. 12, 14d, 86b, 86c, 86j, 138a-138e,
144a i 150). Każdy zapis przechodzi walidację przed wpisem do bazy i trafia do dziennika zdarzeń.
Daty końca i doręczenia liczy `podatki.ordynacja_terminy`, tu ich nie zapisujemy.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import ordynacja as podatki_ordynacja
from eliczydlo.podatki import ordynacja_terminy as reguly
from eliczydlo.uslugi.wejscie import operacja

ENCJA_PELNOMOCNICTWO = "pelnomocnictwo"
ENCJA_INTERPRETACJA = "interpretacja_indywidualna"
ENCJA_PISMO = "pismo_organu"
ENCJA_MDR = "mdr_informacja"

#: Granice zakresu wpisywanego do rejestrów. Poza nimi data przesunięta o termin wychodziłaby poza
#: kalendarz albo wywracała odczyt całego rejestru, a wpisu nie da się potem usunąć.
MAKS_DNI_TERMINU = 366
MAKS_MIESIECY_TERMINU = 24
MAKS_DNI_WYLACZONYCH = 366
NAJMNIEJSZY_ROK = 2000
NAJWIEKSZY_ROK = 2100


def _data(tekst: str, nazwa_pola: str) -> date:
    try:
        wynik = date.fromisoformat(tekst.strip())
    except (ValueError, AttributeError):
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest poprawną datą dla pola „{nazwa_pola}”, wpisz jako RRRR-MM-DD, "
            "np. 2027-03-10.",
            kod="ordynacja.zla_data",
        )
    if not NAJMNIEJSZY_ROK <= wynik.year <= NAJWIEKSZY_ROK:
        raise NieprawidloweDaneError(
            f"Data {wynik.isoformat()} w polu „{nazwa_pola}” jest poza zakresem lat "
            f"{NAJMNIEJSZY_ROK}-{NAJWIEKSZY_ROK}.",
            kod="ordynacja.data_poza_zakresem",
        )
    return wynik


def dzisiaj() -> date:
    """Dzień dzisiejszy dla zapisów korespondencji: data z przyszłości to odmowa, bo pismo nie mogło jeszcze wpłynąć.
    Testy zamrażają tę funkcję, a nie przesuwają daty wpisów."""
    return date.today()


def _nie_z_przyszlosci(data: date, nazwa_pola: str) -> None:
    dzis = dzisiaj()
    if data > dzis:
        raise NieprawidloweDaneError(
            f"{nazwa_pola} {data:%d.%m.%Y} jest po dniu dzisiejszym ({dzis:%d.%m.%Y}). Program nie wpisuje dat z "
            "przyszłości. Popraw datę na dzień, który już nastąpił.",
            kod="ordynacja.data_z_przyszlosci",
        )


def _data_opcjonalna(tekst: str | None, nazwa_pola: str) -> date | None:
    if tekst is None or not str(tekst).strip():
        return None
    return _data(str(tekst), nazwa_pola)


def _tekst(wartosc: str, nazwa_pola: str) -> str:
    if not wartosc or not wartosc.strip():
        raise NieprawidloweDaneError(f"Pole „{nazwa_pola}” nie może być puste.", kod="ordynacja.brak_pola")
    return wartosc.strip()


def _termin(rodzaj: str | None, liczba: int | None) -> None:
    """Sprawdza termin z pisma: dni do `MAKS_DNI_TERMINU`, miesiące do `MAKS_MIESIECY_TERMINU`."""
    if rodzaj is None and liczba is None:
        return
    if (rodzaj is None) != (liczba is None):
        raise NieprawidloweDaneError(
            "Termin podaj w obu polach: rodzaj (dni albo miesiace) i liczbę.", kod="ordynacja.termin_niepelny"
        )
    if rodzaj not in ("dni", "miesiace"):
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj terminu „{rodzaj}”. Dozwolone: dni, miesiace.", kod="ordynacja.zly_rodzaj_terminu"
        )
    maks = MAKS_DNI_TERMINU if rodzaj == "dni" else MAKS_MIESIECY_TERMINU
    jednostka = "dni" if rodzaj == "dni" else "miesięcy"
    if liczba is None or not 1 <= liczba <= maks:
        raise NieprawidloweDaneError(
            f"Termin musi mieć od 1 do {maks} {jednostka}, wpisano {liczba}. Sprawdź, czy nie wpisano daty "
            "zamiast liczby.",
            kod="ordynacja.termin_poza_zakresem",
        )


def _dni_wylaczone(dni: int) -> None:
    if not 0 <= dni <= MAKS_DNI_WYLACZONYCH:
        raise NieprawidloweDaneError(
            f"Liczba dni wyłączonych z art. 139 § 4 musi być od 0 do {MAKS_DNI_WYLACZONYCH}, wpisano {dni}.",
            kod="ordynacja.dni_wylaczone_poza_zakresem",
        )


def _wiersz(conn: sqlite3.Connection, tabela: str, wpis_id: int, kolumny: str, nazwa: str) -> tuple[str | None, ...]:
    """Kolumny dat i tekstów (SELECT bez liczb): każda wartość to tekst albo NULL."""
    wiersz: tuple[str | None, ...] | None = conn.execute(
        f"SELECT {kolumny} FROM {tabela} WHERE id = ?", (wpis_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma {nazwa} nr {wpis_id}.", kod="ordynacja.brak_wpisu")
    return wiersz


def _dziennik(conn: sqlite3.Connection, operacja_nazwa: str, encja: str, encja_id: int, **dane: object) -> None:
    dziennik.zapisz(conn, operacja=operacja_nazwa, encja=encja, encja_id=encja_id, dane_po=dane)


def _uniewazniony_lub_zalatwiony(wpis_id: int, uniewazniono: str | None, zalatwione: str | None) -> None:
    if uniewazniono is not None:
        raise NieprawidloweDaneError(
            f"Pismo nr {wpis_id} jest unieważnione od {uniewazniono}, nie korzysta się z niego.",
            kod="ordynacja.pismo_uniewazniono",
        )
    if zalatwione is not None:
        raise NieprawidloweDaneError(
            f"Pismo nr {wpis_id} jest załatwione od {zalatwione}, nie korzysta się z niego.",
            kod="ordynacja.pismo_zalatwione",
        )


def _nie_uniewazniony(conn: sqlite3.Connection, tabela: str, wpis_id: int, nazwa: str) -> None:
    """Wpis unieważniony zostaje w bazie jako ślad po pomyłce, więc żadna późniejsza operacja go nie zmienia."""
    wiersz: tuple[str | None] | None = conn.execute(
        f"SELECT uniewazniono FROM {tabela} WHERE id = ?", (wpis_id,)
    ).fetchone()
    if wiersz is not None and wiersz[0] is not None:
        raise NieprawidloweDaneError(
            f"Wpis nr {wpis_id} ({nazwa}) jest unieważniony od {wiersz[0]}, nie zmienia się go.",
            kod="ordynacja.wpis_uniewazniony",
        )


# --- pełnomocnictwa (art. 138a-138e Ordynacji; PPO-1 i PPS-1 od 1.10.2026) ---


def zapisz_pelnomocnictwo(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    rodzaj: str,
    pelnomocnik: str,
    zakres: str,
    data_od: str,
    data_do: str | None = None,
    numer_crpo: str | None = None,
) -> int:
    """Wpisuje pełnomocnictwo i zwraca jego id. Odmowa przychodzi przed zapisem."""
    if rodzaj not in podatki_ordynacja.RODZAJE_PELNOMOCNICTWA:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj „{rodzaj}”. Dozwolone: {', '.join(podatki_ordynacja.RODZAJE_PELNOMOCNICTWA)}.",
            kod="ordynacja.zly_rodzaj_pelnomocnictwa",
        )
    pelnomocnik_s = _tekst(pelnomocnik, "Pełnomocnik")
    zakres_s = _tekst(zakres, "Zakres")
    od = _data(data_od, "Od")
    do = _data_opcjonalna(data_do, "Do")
    if do is not None and do < od:
        raise NieprawidloweDaneError(
            f"Pełnomocnictwo kończy się {do.isoformat()}, przed początkiem {od.isoformat()}.",
            kod="ordynacja.pelnomocnictwo_koniec_przed_poczatkiem",
        )
    crpo = numer_crpo.strip() if numer_crpo and numer_crpo.strip() else None
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = wymagany_lastrowid(
            conn.execute(
                "INSERT INTO pelnomocnictwo (rodzaj, pelnomocnik, zakres, data_od, data_do, numer_crpo) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (rodzaj, pelnomocnik_s, zakres_s, od.isoformat(), do.isoformat() if do else None, crpo),
            )
        )
        _dziennik(
            conn, "pelnomocnictwo_dodane", ENCJA_PELNOMOCNICTWO, id_nowy,
            rodzaj=rodzaj, pelnomocnik=pelnomocnik_s, data_od=od.isoformat(),
            data_do=do.isoformat() if do else None,
        )
    return id_nowy


def odwolaj_pelnomocnictwo(conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_odwolania: str) -> None:
    """Zapisuje odwołanie pełnomocnictwa (art. 138d § 3 i 138e § 3). Odwołanie tylko raz, przed końcem."""
    with operacja(conn, kontekst), transakcja(conn):
        _nie_uniewazniony(conn, "pelnomocnictwo", wpis_id, "Pełnomocnictwo")
        od_s, do_s, odwolane_s = _wiersz(
            conn, "pelnomocnictwo", wpis_id, "data_od, data_do, data_odwolania", "pełnomocnictwa"
        )[0:3]
        if odwolane_s is not None:
            raise NieprawidloweDaneError(
                f"Pełnomocnictwo nr {wpis_id} odwołano już {odwolane_s}.", kod="ordynacja.juz_odwolane"
            )
        odwolanie = _data(data_odwolania, "Data odwołania")
        assert od_s is not None  # NOT NULL w migracji 0242
        if odwolanie < date.fromisoformat(od_s):
            raise NieprawidloweDaneError(
                f"Odwołanie {odwolanie.isoformat()} jest przed początkiem pełnomocnictwa {od_s}.",
                kod="ordynacja.odwolanie_przed_poczatkiem",
            )
        if do_s is not None and odwolanie > date.fromisoformat(do_s):
            raise NieprawidloweDaneError(
                f"Pełnomocnictwo wygasa {do_s}, przed odwołaniem {odwolanie.isoformat()}.",
                kod="ordynacja.odwolanie_po_koncu",
            )
        conn.execute(
            "UPDATE pelnomocnictwo SET data_odwolania = ? WHERE id = ?", (odwolanie.isoformat(), wpis_id)
        )
        dziennik.zapisz(
            conn,
            operacja="pelnomocnictwo_odwolane",
            encja=ENCJA_PELNOMOCNICTWO,
            encja_id=wpis_id,
            dane_przed={"data_odwolania": None},
            dane_po={"data_odwolania": odwolanie.isoformat()},
        )


# --- interpretacje indywidualne (art. 14b-14o Ordynacji) ---


def zapisz_interpretacje(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    znak: str,
    zakres: str,
    data_zlozenia: str,
    dni_wylaczone: int = 0,
) -> int:
    """Wpisuje złożony wniosek o interpretację indywidualną i zwraca jego id."""
    znak_s = _tekst(znak, "Znak sprawy")
    zakres_s = _tekst(zakres, "Zakres")
    zlozenie = _data(data_zlozenia, "Data złożenia wniosku")
    _dni_wylaczone(dni_wylaczone)
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = wymagany_lastrowid(
            conn.execute(
                "INSERT INTO interpretacja_indywidualna (znak, zakres, data_zlozenia, dni_wylaczone) "
                "VALUES (?, ?, ?, ?)",
                (znak_s, zakres_s, zlozenie.isoformat(), dni_wylaczone),
            )
        )
        _dziennik(
            conn, "interpretacja_dodana", ENCJA_INTERPRETACJA, id_nowy,
            znak=znak_s, data_zlozenia=zlozenie.isoformat(), dni_wylaczone=dni_wylaczone,
        )
    return id_nowy


def zmien_dni_wylaczone(conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, dni_wylaczone: int) -> None:
    """Wpisuje albo poprawia dni z art. 139 § 4 dla wniosku, który już jest w rejestrze. Okresy zwykle
    powstają po złożeniu wniosku (wezwanie o uzupełnienie), więc nie czekają na wpis przy dodawaniu."""
    _dni_wylaczone(dni_wylaczone)
    with operacja(conn, kontekst), transakcja(conn):
        _nie_uniewazniony(conn, "interpretacja_indywidualna", wpis_id, "Wniosek")
        dni_przed, zamkniecie_s = _wiersz(
            conn, "interpretacja_indywidualna", wpis_id, "dni_wylaczone, zamkniecie", "interpretacji indywidualnej"
        )[0:2]
        if zamkniecie_s is not None:
            raise NieprawidloweDaneError(
                f"Wniosek nr {wpis_id} jest zamknięty ({zamkniecie_s}), nie zmienia się w nim dni.",
                kod="ordynacja.zamkniety_wniosek",
            )
        conn.execute(
            "UPDATE interpretacja_indywidualna SET dni_wylaczone = ? WHERE id = ?", (dni_wylaczone, wpis_id)
        )
        dziennik.zapisz(
            conn,
            operacja="interpretacja_dni_wylaczone",
            encja=ENCJA_INTERPRETACJA,
            encja_id=wpis_id,
            dane_przed={"dni_wylaczone": dni_przed},
            dane_po={"dni_wylaczone": dni_wylaczone},
        )


def zapisz_wydanie_interpretacji(conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_wydania: str) -> None:
    """Wpisuje datę wydania interpretacji (art. 14d § 1). Od niej zależy, czy milczenie z art. 14o w ogóle
    działa. Dla doręczenia elektronicznego to dowód wysłania (art. 14d § 2)."""
    with operacja(conn, kontekst), transakcja(conn):
        _nie_uniewazniony(conn, "interpretacja_indywidualna", wpis_id, "Wniosek")
        zlozenie_s, wydanie_s, dor_s, zamkniecie_s = _wiersz(
            conn, "interpretacja_indywidualna", wpis_id,
            "data_zlozenia, data_wydania, data_doreczenia, zamkniecie", "interpretacji indywidualnej",
        )
        if zamkniecie_s is not None:
            raise NieprawidloweDaneError(
                f"Wniosek nr {wpis_id} jest zamknięty ({zamkniecie_s}), nie wpisuje się w nim wydania.",
                kod="ordynacja.zamkniety_wniosek",
            )
        if wydanie_s is not None:
            raise NieprawidloweDaneError(
                f"Interpretacja nr {wpis_id} ma już datę wydania {wydanie_s}.", kod="ordynacja.wydanie_juz_jest"
            )
        wydanie = _data(data_wydania, "Data wydania")
        assert zlozenie_s is not None  # NOT NULL w migracji 0242
        if wydanie < date.fromisoformat(zlozenie_s):
            raise NieprawidloweDaneError(
                f"Wydanie {wydanie.isoformat()} jest przed złożeniem wniosku {zlozenie_s}.",
                kod="ordynacja.wydanie_przed_zlozeniem",
            )
        if dor_s is not None and wydanie > date.fromisoformat(dor_s):
            raise NieprawidloweDaneError(
                f"Wydanie {wydanie.isoformat()} jest po doręczeniu {dor_s}. Doręczenie nie może być przed wydaniem.",
                kod="ordynacja.wydanie_po_doreczeniu",
            )
        conn.execute(
            "UPDATE interpretacja_indywidualna SET data_wydania = ? WHERE id = ?", (wydanie.isoformat(), wpis_id)
        )
        dziennik.zapisz(
            conn,
            operacja="interpretacja_wydana",
            encja=ENCJA_INTERPRETACJA,
            encja_id=wpis_id,
            dane_przed={"data_wydania": None},
            dane_po={"data_wydania": wydanie.isoformat()},
        )


def zapisz_doreczenie_interpretacji(
    conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_doreczenia: str
) -> None:
    """Wpisuje doręczenie interpretacji. Dla e-doręczenia to dzień odebrania (dowód otrzymania), a bez odebrania
    dzień następujący po upływie 14 dni od wpłynięcia (art. 144a § 2 Ordynacji i art. 42 ustawy o doręczeniach
    elektronicznych). Dowód wysłania nie jest doręczeniem: art. 14d § 2 dotyczy daty wydania w terminie.
    Data zapisuje się raz, bo od niej liczy się ochrona z art. 14k i 14m."""
    with operacja(conn, kontekst), transakcja(conn):
        _nie_uniewazniony(conn, "interpretacja_indywidualna", wpis_id, "Wniosek")
        zlozenie_s, wydanie_s, dor_s, zamkniecie_s, zmiana_s = _wiersz(
            conn, "interpretacja_indywidualna", wpis_id,
            "data_zlozenia, data_wydania, data_doreczenia, zamkniecie, data_zmiany", "interpretacji indywidualnej",
        )
        if zamkniecie_s is not None:
            raise NieprawidloweDaneError(
                f"Wniosek nr {wpis_id} jest zamknięty ({zamkniecie_s}), nie ma czego doręczać.",
                kod="ordynacja.zamkniety_wniosek",
            )
        if dor_s is not None:
            raise NieprawidloweDaneError(
                f"Interpretacja nr {wpis_id} ma już datę doręczenia {dor_s}.", kod="ordynacja.doreczenie_juz_jest"
            )
        doreczenie = _data(data_doreczenia, "Data doręczenia")
        assert zlozenie_s is not None  # NOT NULL w migracji 0242
        if doreczenie < date.fromisoformat(zlozenie_s):
            raise NieprawidloweDaneError(
                f"Doręczenie {doreczenie.isoformat()} jest przed złożeniem wniosku {zlozenie_s}.",
                kod="ordynacja.doreczenie_przed_zlozeniem",
            )
        if wydanie_s is not None and doreczenie < date.fromisoformat(wydanie_s):
            raise NieprawidloweDaneError(
                f"Doręczenie {doreczenie.isoformat()} jest przed wydaniem {wydanie_s}.",
                kod="ordynacja.doreczenie_przed_wydaniem",
            )
        # Zmiana wpisana przed doręczeniem (milcząca) nie może mieć doręczenia po sobie: CHECK
        # `data_zmiany >= data_doreczenia` w migracji 0242. Odmowa zamiast błędu bazy.
        if zmiana_s is not None and doreczenie > date.fromisoformat(zmiana_s):
            raise NieprawidloweDaneError(
                f"Doręczenie {doreczenie.isoformat()} jest po zmianie interpretacji {zmiana_s}, więc nie wchodzi "
                "do wpisu. Doręczona zmiana wymaga daty zmiany nie wcześniejszej niż doręczenie.",
                kod="ordynacja.doreczenie_po_zmianie",
            )
        conn.execute(
            "UPDATE interpretacja_indywidualna SET data_doreczenia = ? WHERE id = ?",
            (doreczenie.isoformat(), wpis_id),
        )
        dziennik.zapisz(
            conn,
            operacja="interpretacja_doreczona",
            encja=ENCJA_INTERPRETACJA,
            encja_id=wpis_id,
            dane_przed={"data_doreczenia": None},
            dane_po={"data_doreczenia": doreczenie.isoformat()},
        )


def zapisz_daty_interpretacji(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    wpis_id: int,
    data_wydania: str | None,
    data_doreczenia: str | None,
) -> None:
    """Wpisuje datę wydania i/albo doręczenia interpretacji z jednego formularza. Obie usługi idą w jednej
    transakcji: odmowa doręczenia cofa też wydanie wpisane tym samym ruchem, więc nie zostaje połowa zapisu."""
    if data_wydania is None and data_doreczenia is None:
        raise NieprawidloweDaneError(
            "Podaj datę wydania albo doręczenia interpretacji.", kod="ordynacja.brak_daty"
        )
    with operacja(conn, kontekst), transakcja(conn):
        if data_wydania is not None:
            zapisz_wydanie_interpretacji(conn, kontekst, wpis_id=wpis_id, data_wydania=data_wydania)
        if data_doreczenia is not None:
            zapisz_doreczenie_interpretacji(conn, kontekst, wpis_id=wpis_id, data_doreczenia=data_doreczenia)


def zamknij_wniosek(
    conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, zamkniecie: str, data_zamkniecia: str
) -> None:
    """Zamyka wniosek bez doręczenia interpretacji: bez rozpatrzenia (art. 14g § 1), odmowa wszczęcia,
    wycofanie albo przyjęcie interpretacji milczącej przez człowieka (art. 14o). Zamknięcie zdejmuje
    pozycję ze Skrzynki. Milczącą interpretację przyjmuje się najwcześniej od dnia po upływie terminu."""
    if zamkniecie not in podatki_ordynacja.ZAMKNIECIA_INTERPRETACJI:
        raise NieprawidloweDaneError(
            f"Nieznane zamknięcie „{zamkniecie}”. Dozwolone: {', '.join(podatki_ordynacja.ZAMKNIECIA_INTERPRETACJI)}.",
            kod="ordynacja.zle_zamkniecie",
        )
    with operacja(conn, kontekst), transakcja(conn):
        _nie_uniewazniony(conn, "interpretacja_indywidualna", wpis_id, "Wniosek")
        zlozenie_s, wydanie_s, dor_s, zamkniecie_s = _wiersz(
            conn, "interpretacja_indywidualna", wpis_id,
            "data_zlozenia, data_wydania, data_doreczenia, zamkniecie", "interpretacji indywidualnej",
        )
        dni_row: tuple[int] | None = conn.execute(
            "SELECT dni_wylaczone FROM interpretacja_indywidualna WHERE id = ?", (wpis_id,)
        ).fetchone()
        assert dni_row is not None  # _wiersz wyżej już potwierdził istnienie wpisu
        if zamkniecie_s is not None:
            raise NieprawidloweDaneError(
                f"Wniosek nr {wpis_id} jest już zamknięty ({zamkniecie_s}).", kod="ordynacja.zamkniety_wniosek"
            )
        if wydanie_s is not None or dor_s is not None:
            raise NieprawidloweDaneError(
                f"Interpretacja nr {wpis_id} jest już wydana albo doręczona, wniosku nie zamyka się.",
                kod="ordynacja.wniosek_wydany",
            )
        data_zamk = _data(data_zamkniecia, "Data zamknięcia")
        assert zlozenie_s is not None  # NOT NULL w migracji 0242
        zlozenie = date.fromisoformat(zlozenie_s)
        if data_zamk < zlozenie:
            raise NieprawidloweDaneError(
                f"Zamknięcie {data_zamk.isoformat()} jest przed złożeniem wniosku {zlozenie_s}.",
                kod="ordynacja.zamkniecie_przed_zlozeniem",
            )
        if zamkniecie == reguly.ZAMKNIECIE_PRZYJETA_MILCZACA:
            termin = reguly.termin_wydania_interpretacji(zlozenie, dni_row[0])
            milczaca = reguly.interpretacja_milczaca_od(reguly.BRAK_WYDANIA, termin, zamkniecie)
            assert milczaca is not None  # przyjęcie milczenia: od dnia po terminie
            if data_zamk < milczaca:
                raise NieprawidloweDaneError(
                    f"Interpretacja milcząca obowiązuje od {milczaca.isoformat()} (art. 14o § 1), "
                    f"przyjęcie {data_zamk.isoformat()} jest wcześniej.",
                    kod="ordynacja.milczenie_przed_terminem",
                )
        conn.execute(
            "UPDATE interpretacja_indywidualna SET zamkniecie = ?, data_zamkniecia = ? WHERE id = ?",
            (zamkniecie, data_zamk.isoformat(), wpis_id),
        )
        dziennik.zapisz(
            conn,
            operacja="interpretacja_zamknieta",
            encja=ENCJA_INTERPRETACJA,
            encja_id=wpis_id,
            dane_przed={"zamkniecie": None},
            dane_po={"zamkniecie": zamkniecie, "data_zamkniecia": data_zamk.isoformat()},
        )


def zapisz_zmiane_interpretacji(
    conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_zmiany: str, rozliczenie: str,
    ksiegi_handlowe: bool,
) -> None:
    """Wpisuje zmianę, wygaśnięcie albo uchylenie interpretacji i rodzaj rozliczenia podatku.
    `data_zmiany` to dzień doręczenia zmienionej interpretacji, stwierdzenia wygaśnięcia albo doręczenia
    organowi odpisu orzeczenia (art. 14m § 2). Od niej liczy się koniec ochrony. Zmiany interpretacji
    milczącej wpisuje się bez doręczenia, ale nie wcześniej niż od dnia milczenia (art. 14o § 2)."""
    if rozliczenie not in podatki_ordynacja.ROZLICZENIA:
        raise NieprawidloweDaneError(
            f"Nieznane rozliczenie „{rozliczenie}”. Dozwolone: {', '.join(podatki_ordynacja.ROZLICZENIA)}.",
            kod="ordynacja.zle_rozliczenie",
        )
    with operacja(conn, kontekst), transakcja(conn):
        _nie_uniewazniony(conn, "interpretacja_indywidualna", wpis_id, "Wniosek")
        zlozenie_s, wydanie_s, dor_s, zmiana_s, zamkniecie_s = _wiersz(
            conn, "interpretacja_indywidualna", wpis_id,
            "data_zlozenia, data_wydania, data_doreczenia, data_zmiany, zamkniecie",
            "interpretacji indywidualnej",
        )
        dni_row: tuple[int] | None = conn.execute(
            "SELECT dni_wylaczone FROM interpretacja_indywidualna WHERE id = ?", (wpis_id,)
        ).fetchone()
        assert dni_row is not None  # _wiersz wyżej już potwierdził istnienie wpisu
        if zamkniecie_s is not None and zamkniecie_s != "przyjeta_milczaca":
            raise NieprawidloweDaneError(
                f"Wniosek nr {wpis_id} jest zamknięty ({zamkniecie_s}), nie ma czego zmieniać.",
                kod="ordynacja.zamkniety_wniosek",
            )
        if zmiana_s is not None:
            raise NieprawidloweDaneError(
                f"Interpretacja nr {wpis_id} ma już datę zmiany {zmiana_s}.", kod="ordynacja.zmiana_juz_jest"
            )
        assert zlozenie_s is not None  # NOT NULL w migracji 0242
        termin = reguly.termin_wydania_interpretacji(date.fromisoformat(zlozenie_s), dni_row[0])
        stan = reguly.stan_wydania_interpretacji(
            termin, None if wydanie_s is None else date.fromisoformat(wydanie_s),
            None if dor_s is None else date.fromisoformat(dor_s),
        )
        zmiana = _data(data_zmiany, "Data zmiany")
        if wydanie_s is not None and zmiana < date.fromisoformat(wydanie_s):
            raise NieprawidloweDaneError(
                f"Zmiana {zmiana.isoformat()} jest przed wydaniem interpretacji {wydanie_s}. Zmiana dotyczy wydanej "
                "interpretacji, więc jej data nie może być wcześniejsza.",
                kod="ordynacja.zmiana_przed_wydaniem",
            )
        if dor_s is not None:
            if zmiana < date.fromisoformat(dor_s):
                raise NieprawidloweDaneError(
                    f"Zmiana {zmiana.isoformat()} jest przed doręczeniem interpretacji {dor_s}.",
                    kod="ordynacja.zmiana_przed_doreczeniem",
                )
        else:
            milczaca = reguly.interpretacja_milczaca_od(stan, termin, zamkniecie_s)
            if milczaca is None:
                raise NieprawidloweDaneError(
                    f"Interpretacja nr {wpis_id} nie ma doręczenia, a nie wiadomo, że obowiązuje milczenie. "
                    "Najpierw wpisz doręczenie albo datę wydania po terminie, albo zamknij wniosek jako przyjęty "
                    f"milczący (`interpretacja zamknij --zamkniecie {reguly.ZAMKNIECIE_PRZYJETA_MILCZACA}`).",
                    kod="ordynacja.zmiana_bez_doreczenia",
                )
            if zmiana < milczaca:
                raise NieprawidloweDaneError(
                    f"Zmiana {zmiana.isoformat()} jest przed dniem, od którego obowiązuje milczenie "
                    f"({milczaca.isoformat()}, art. 14o § 1).",
                    kod="ordynacja.zmiana_przed_milczeniem",
                )
        if rozliczenie == "roczne" and podatki_ordynacja.koniec_roku_dla(conn, ksiegi_handlowe, zmiana) is None:
            raise NieprawidloweDaneError(
                f"Nie ma okresu obrotowego obejmującego {zmiana.isoformat()}, więc nie wiadomo, do końca którego roku "
                "podatkowego trwa ochrona (art. 14m § 2 pkt 1 Ordynacji). Otwórz okres obejmujący tę datę "
                "(`ksiegi okres otworz`).",
                kod="ordynacja.brak_okresu_obrotowego",
            )
        conn.execute(
            "UPDATE interpretacja_indywidualna SET data_zmiany = ?, rozliczenie = ? WHERE id = ?",
            (zmiana.isoformat(), rozliczenie, wpis_id),
        )
        dziennik.zapisz(
            conn,
            operacja="interpretacja_zmieniona",
            encja=ENCJA_INTERPRETACJA,
            encja_id=wpis_id,
            dane_przed={"data_zmiany": None},
            dane_po={"data_zmiany": zmiana.isoformat(), "rozliczenie": rozliczenie},
        )


# --- pisma z terminem (art. 12, 144a, 150 Ordynacji; e-US; e-doręczenia; art. 168 § 1) ---


def _sprawdz_pismo_od_organu(
    *,
    sposob: str,
    zdarzenie: date,
    odebranie: date | None,
    dowod: date | None,
    termin_rodzaj: str | None,
    termin_liczba: int | None,
    odpowiedz_na: int | None,
) -> tuple[date, date | None]:
    """Odmowa dla pisma od organu, zanim cokolwiek trafi do bazy. Zwraca doręczenie i termin do wykonania
    czynności (`None`, gdy pismo go nie ma). Zapis i podgląd idą tą samą drogą, więc podgląd nie pokaże
    terminu, którego zapis by odmówił."""
    if sposob not in podatki_ordynacja.SPOSOBY_OD_ORGANU:
        raise NieprawidloweDaneError(
            f"Nieznany sposób doręczenia „{sposob}”. Dozwolone: {', '.join(podatki_ordynacja.SPOSOBY_OD_ORGANU)}.",
            kod="ordynacja.zly_sposob",
        )
    if dowod is not None:
        raise NieprawidloweDaneError(
            "Dowód otrzymania dotyczy odpowiedzi do organu, nie pisma od organu.",
            kod="ordynacja.dowod_nie_dla_pisma_od_organu",
        )
    if odpowiedz_na is not None:
        raise NieprawidloweDaneError(
            "Pismo od organu nie odpowiada na wezwanie. Odpowiedź wpisz jako „do_organu”.",
            kod="ordynacja.pismo_od_organu_z_odpowiedzia",
        )
    _termin(termin_rodzaj, termin_liczba)
    if odebranie is not None and sposob not in ("awizo", "e_doreczenie", "e_us"):
        raise NieprawidloweDaneError(
            "Data odebrania dotyczy awizo, e-doręczenia albo e-US. Przy doręczeniu bezpośrednim podaj datę doręczenia.",
            kod="ordynacja.odebranie_nie_dla_sposobu",
        )
    if odebranie is not None and odebranie < zdarzenie:
        raise NieprawidloweDaneError(
            f"Odebranie {odebranie.isoformat()} jest przed zdarzeniem {zdarzenie.isoformat()}.",
            kod="ordynacja.odebranie_przed_zdarzeniem",
        )
    doreczenie = podatki_ordynacja.doreczenie_pisma_od_organu(sposob, zdarzenie, odebranie)
    if termin_rodzaj is None or termin_liczba is None:
        return doreczenie, None
    try:
        termin = reguly.termin_pisma(doreczenie, termin_rodzaj, termin_liczba)
    except (OverflowError, ValueError):
        raise NieprawidloweDaneError(
            "Termin wychodzi poza zakres kalendarza. Sprawdź liczbę dni albo miesięcy.",
            kod="ordynacja.termin_poza_kalendarzem",
        )
    return doreczenie, termin


@dataclass(frozen=True)
class PodgladPisma:
    #: Data doręczenia wg sposobu: awizo, e-US i e-doręczenie liczą się inaczej niż doręczenie bezpośrednie.
    doreczenie: date
    #: Koniec terminu do wykonania czynności, `None` gdy pismo go nie ma.
    termin: date | None
    zdanie: str


def podglad_pisma(
    *,
    sposob: str,
    data_zdarzenia: str,
    data_odebrania: str | None,
    termin_rodzaj: str | None,
    termin_liczba: int | None,
) -> PodgladPisma:
    """Pokazuje, co program policzy dla pisma od organu, zanim człowiek je zapisze. Nic nie zapisuje."""
    zdarzenie = _data(data_zdarzenia, "Data zdarzenia")
    odebranie = _data_opcjonalna(data_odebrania, "Data odebrania")
    doreczenie, termin = _sprawdz_pismo_od_organu(
        sposob=sposob, zdarzenie=zdarzenie, odebranie=odebranie, dowod=None,
        termin_rodzaj=termin_rodzaj, termin_liczba=termin_liczba, odpowiedz_na=None,
    )
    if termin is None:
        zdanie = f"Doręczenie {doreczenie:%d.%m.%Y}. Pismo bez terminu."
    else:
        zdanie = f"Doręczenie {doreczenie:%d.%m.%Y}. Termin do {termin:%d.%m.%Y} (art. 12 Ordynacji)."
    return PodgladPisma(doreczenie=doreczenie, termin=termin, zdanie=zdanie)


def organy_z_pism(conn: sqlite3.Connection) -> tuple[str, ...]:
    """Różne organy z rejestru pism, najnowszy pierwszy, jako podpowiedź w polu „organ”."""
    wiersze = conn.execute(
        "SELECT organ FROM pismo_organu GROUP BY organ ORDER BY MAX(data_zdarzenia) DESC, MAX(id) DESC"
    ).fetchall()
    return tuple(w[0] for w in wiersze)


def zapisz_pismo_organu(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    kierunek: str,
    organ: str,
    znak: str,
    sposob: str,
    data_zdarzenia: str,
    data_odebrania: str | None = None,
    dowod_otrzymania: str | None = None,
    termin_rodzaj: str | None = None,
    termin_liczba: int | None = None,
    odpowiedz_na: int | None = None,
) -> int:
    """Wpisuje pismo od organu (z terminem albo bez) albo odpowiedź na wezwanie (`odpowiedz_na`).
    Dla pisma od organu `data_zdarzenia` to data doręczenia bezpośredniego, pierwsze awizo, wpłynięcie
    albo umieszczenie w e-US. Dla odpowiedzi to data nadania, złożenia albo wysłania."""
    if kierunek not in ("od_organu", "do_organu"):
        raise NieprawidloweDaneError(
            "Kierunek pisma to „od_organu” (pismo organu) albo „do_organu” (nasza odpowiedź).",
            kod="ordynacja.zly_kierunek",
        )
    organ_s = _tekst(organ, "Organ")
    znak_s = _tekst(znak, "Znak pisma")
    zdarzenie = _data(data_zdarzenia, "Data zdarzenia")
    odebranie = _data_opcjonalna(data_odebrania, "Data odebrania")
    dowod = _data_opcjonalna(dowod_otrzymania, "Data dowodu otrzymania")
    odpowiedz_wartosc: int | None = None
    if kierunek == "od_organu":
        # Termin liczy się przed zapisem: odmowa przychodzi zanim cokolwiek trafi do bazy.
        _nie_z_przyszlosci(zdarzenie, "Data zdarzenia")
        if odebranie is not None:
            _nie_z_przyszlosci(odebranie, "Data odebrania")
        _sprawdz_pismo_od_organu(
            sposob=sposob, zdarzenie=zdarzenie, odebranie=odebranie, dowod=dowod,
            termin_rodzaj=termin_rodzaj, termin_liczba=termin_liczba, odpowiedz_na=odpowiedz_na,
        )
    else:
        if sposob not in podatki_ordynacja.SPOSOBY_DO_ORGANU:
            raise NieprawidloweDaneError(
                f"Nieznany sposób wysłania „{sposob}”. Dozwolone: {', '.join(podatki_ordynacja.SPOSOBY_DO_ORGANU)}.",
                kod="ordynacja.zly_sposob",
            )
        if odpowiedz_na is None:
            raise NieprawidloweDaneError(
                "Odpowiedź do organu wymaga numeru pisma, na które odpowiada (wezwania z terminem).",
                kod="ordynacja.brak_pisma_do_odpowiedzi",
            )
        if termin_rodzaj is not None or termin_liczba is not None or odebranie is not None:
            raise NieprawidloweDaneError(
                "Odpowiedź do organu nie ma własnego terminu ani daty odebrania. Termin bierze z wezwania.",
                kod="ordynacja.odpowiedz_z_terminem",
            )
        if sposob != "e_doreczenie" and dowod is not None:
            raise NieprawidloweDaneError(
                "Dowód otrzymania dotyczy wysłania na e-doręczenia, nie nadania w placówce, złożenia w urzędzie "
                "ani konta e-US.",
                kod="ordynacja.dowod_nie_dla_sposobu",
            )
        wezwanie = conn.execute(
            "SELECT kierunek, termin_rodzaj, uniewazniono, zalatwione, data_zdarzenia FROM pismo_organu WHERE id = ?",
            (odpowiedz_na,),
        ).fetchone()
        if wezwanie is None or wezwanie[0] != "od_organu" or wezwanie[1] is None:
            raise NieprawidloweDaneError(
                f"Pismo nr {odpowiedz_na} nie jest wezwaniem z terminem, nie ma na co odpowiadać.",
                kod="ordynacja.brak_terminu_w_wezwaniu",
            )
        _uniewazniony_lub_zalatwiony(odpowiedz_na, wezwanie[2], wezwanie[3])
        if zdarzenie < date.fromisoformat(str(wezwanie[4])):
            raise NieprawidloweDaneError(
                f"Odpowiedź z {zdarzenie.isoformat()} jest przed wezwaniem nr {odpowiedz_na} z {wezwanie[4]}: "
                "nie odpowiada się na pismo, którego jeszcze nie było. Sprawdź datę nadania i rok.",
                kod="ordynacja.odpowiedz_przed_wezwaniem",
            )
        odpowiedz_wartosc = odpowiedz_na
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = wymagany_lastrowid(
            conn.execute(
                "INSERT INTO pismo_organu (kierunek, organ, znak, sposob, data_zdarzenia, data_odebrania, "
                "dowod_otrzymania, termin_rodzaj, termin_liczba, odpowiedz_na) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    kierunek, organ_s, znak_s, sposob, zdarzenie.isoformat(),
                    odebranie.isoformat() if odebranie else None,
                    dowod.isoformat() if dowod else None,
                    termin_rodzaj if kierunek == "od_organu" else None,
                    termin_liczba if kierunek == "od_organu" else None,
                    odpowiedz_wartosc,
                ),
            )
        )
        _dziennik(
            conn, "pismo_dodane", ENCJA_PISMO, id_nowy,
            kierunek=kierunek, organ=organ_s, znak=znak_s, sposob=sposob, data_zdarzenia=zdarzenie.isoformat(),
            termin_rodzaj=termin_rodzaj, termin_liczba=termin_liczba, odpowiedz_na=odpowiedz_wartosc,
        )
    return id_nowy


def zapisz_odbior_pisma(conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_odebrania: str) -> None:
    """Wpisuje odebranie pisma od organu przed upływem okresu. Od tej chwili doręczenie to data odebrania,
    a bez odebrania doręczenie zastępcze następuje z upływem okresu (art. 150 § 4)."""
    with operacja(conn, kontekst), transakcja(conn):
        zdarzenie_s, odebrane_s, kierunek_s, sposob_s, uniewazniono_s, zalatwione_s = _wiersz(
            conn, "pismo_organu", wpis_id,
            "data_zdarzenia, data_odebrania, kierunek, sposob, uniewazniono, zalatwione", "pisma",
        )[0:6]
        if kierunek_s != "od_organu":
            raise NieprawidloweDaneError(
                f"Pismo nr {wpis_id} jest odpowiedzią do organu, nie ma czego odbierać.", kod="ordynacja.odbior_nie_dla_odpowiedzi"
            )
        _uniewazniony_lub_zalatwiony(wpis_id, uniewazniono_s, zalatwione_s)
        if sposob_s not in ("awizo", "e_doreczenie", "e_us"):
            raise NieprawidloweDaneError(
                "Odebranie dotyczy awizo, e-doręczenia albo e-US, nie doręczenia bezpośredniego.",
                kod="ordynacja.odebranie_nie_dla_sposobu",
            )
        if odebrane_s is not None:
            raise NieprawidloweDaneError(
                f"Pismo nr {wpis_id} ma już datę odebrania {odebrane_s}.", kod="ordynacja.odbior_juz_jest"
            )
        odebranie = _data(data_odebrania, "Data odebrania")
        _nie_z_przyszlosci(odebranie, "Data odebrania")
        assert zdarzenie_s is not None  # NOT NULL w migracji 0242
        if odebranie < date.fromisoformat(zdarzenie_s):
            raise NieprawidloweDaneError(
                f"Odebranie {odebranie.isoformat()} jest przed zdarzeniem {zdarzenie_s}.",
                kod="ordynacja.odebranie_przed_zdarzeniem",
            )
        conn.execute(
            "UPDATE pismo_organu SET data_odebrania = ? WHERE id = ?", (odebranie.isoformat(), wpis_id)
        )
        dziennik.zapisz(
            conn,
            operacja="pismo_odebrane",
            encja=ENCJA_PISMO,
            encja_id=wpis_id,
            dane_przed={"data_odebrania": None},
            dane_po={"data_odebrania": odebranie.isoformat()},
        )


def dopisz_dowod_otrzymania(conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_dowodu: str) -> None:
    """Dopisuje dowód otrzymania do odpowiedzi wysłanej e-doręczeniem (art. 12 § 6 pkt 1). Bez niego
    termin nie jest zachowany, a dowód przychodzi zwykle po wysłaniu, więc da się go dopisać później."""
    with operacja(conn, kontekst), transakcja(conn):
        _nie_uniewazniony(conn, "pismo_organu", wpis_id, "Pismo")
        kierunek_s, sposob_s, nadanie_s, dowod_s = _wiersz(
            conn, "pismo_organu", wpis_id, "kierunek, sposob, data_zdarzenia, dowod_otrzymania", "pisma"
        )
        if kierunek_s != "do_organu" or sposob_s != "e_doreczenie":
            raise NieprawidloweDaneError(
                f"Pismo nr {wpis_id} nie jest odpowiedzią wysłaną na e-doręczenia, nie ma dowodu do dopisania.",
                kod="ordynacja.dowod_nie_dla_sposobu",
            )
        if dowod_s is not None:
            raise NieprawidloweDaneError(
                f"Pismo nr {wpis_id} ma już dowód otrzymania {dowod_s}.", kod="ordynacja.dowod_juz_jest"
            )
        dowod = _data(data_dowodu, "Data dowodu otrzymania")
        assert nadanie_s is not None  # NOT NULL w migracji 0242
        if dowod < date.fromisoformat(nadanie_s):
            raise NieprawidloweDaneError(
                f"Dowód {dowod.isoformat()} jest przed wysłaniem {nadanie_s}.", kod="ordynacja.dowod_przed_wyslaniem"
            )
        conn.execute("UPDATE pismo_organu SET dowod_otrzymania = ? WHERE id = ?", (dowod.isoformat(), wpis_id))
        dziennik.zapisz(
            conn,
            operacja="pismo_dowod_otrzymania",
            encja=ENCJA_PISMO,
            encja_id=wpis_id,
            dane_przed={"dowod_otrzymania": None},
            dane_po={"dowod_otrzymania": dowod.isoformat()},
        )


#: Rejestry, w których wpis można unieważnić: tabela, encja dziennika i nazwa w komunikatach.
REJESTRY_UNIEWAZNIANIA: dict[str, tuple[str, str, str]] = {
    "pelnomocnictwo": ("pelnomocnictwo", ENCJA_PELNOMOCNICTWO, "pełnomocnictwa"),
    "interpretacja": ("interpretacja_indywidualna", ENCJA_INTERPRETACJA, "interpretacji indywidualnej"),
    "pismo": ("pismo_organu", ENCJA_PISMO, "pisma"),
    "mdr": ("mdr_informacja", ENCJA_MDR, "informacji MDR"),
}


def uniewaznij_wpis(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    rejestr: str,
    wpis_id: int,
    data_uniewaznienia: str,
    powod: str,
) -> None:
    """Unieważnia wpis z powodem: pełnomocnictwo, wniosek o interpretację, pismo albo informację MDR
    (np. literówka w dacie awiza, dwukrotne wpisanie tego samego). Jedna funkcja dla CLI, okna i strony.
    Wpis zostaje w bazie i w dzienniku z oznaczeniem, a Skrzynka i terminy go pomijają. Nie usuwa się wpisów."""
    if rejestr not in REJESTRY_UNIEWAZNIANIA:
        raise NieprawidloweDaneError(
            f"Nieznany rejestr „{rejestr}”. Dozwolone: {', '.join(REJESTRY_UNIEWAZNIANIA)}.",
            kod="ordynacja.zly_rejestr",
        )
    tabela, encja, nazwa = REJESTRY_UNIEWAZNIANIA[rejestr]
    powod_s = _tekst(powod, "Powód unieważnienia")
    with operacja(conn, kontekst), transakcja(conn):
        uniewazniono_s = _wiersz(conn, tabela, wpis_id, "uniewazniono", nazwa)[0]
        if uniewazniono_s is not None:
            raise NieprawidloweDaneError(
                f"Wpis nr {wpis_id} ({nazwa}) jest już unieważniony ({uniewazniono_s}).",
                kod="ordynacja.juz_uniewazniono",
            )
        data_u = _data(data_uniewaznienia, "Data unieważnienia")
        conn.execute(
            f"UPDATE {tabela} SET uniewazniono = ?, powod_uniewazniania = ? WHERE id = ?",
            (data_u.isoformat(), powod_s, wpis_id),
        )
        dziennik.zapisz(
            conn,
            operacja=f"{rejestr}_uniewazniono",
            encja=encja,
            encja_id=wpis_id,
            dane_przed={"uniewazniono": None},
            dane_po={"uniewazniono": data_u.isoformat(), "powod": powod_s},
        )


def zalatw_pismo(
    conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_zalatwienia: str, powod: str
) -> None:
    """Oznacza pismo jako załatwione bez odpowiedzi, np. korektą deklaracji albo anulowaniem przez organ.
    Skrzynka przestaje pokazywać jego termin, a powód zostaje w dzienniku."""
    powod_s = _tekst(powod, "Powód załatwienia")
    with operacja(conn, kontekst), transakcja(conn):
        uniewazniono_s, zalatwione_s = _wiersz(conn, "pismo_organu", wpis_id, "uniewazniono, zalatwione", "pisma")
        if uniewazniono_s is not None:
            raise NieprawidloweDaneError(
                f"Pismo nr {wpis_id} jest unieważnione ({uniewazniono_s}), nie ma czego załatwiać.",
                kod="ordynacja.pismo_uniewazniono",
            )
        if zalatwione_s is not None:
            raise NieprawidloweDaneError(
                f"Pismo nr {wpis_id} jest już załatwione ({zalatwione_s}).", kod="ordynacja.juz_zalatwione"
            )
        data_z = _data(data_zalatwienia, "Data załatwienia")
        conn.execute(
            "UPDATE pismo_organu SET zalatwione = ?, powod_zalatwienia = ? WHERE id = ?",
            (data_z.isoformat(), powod_s, wpis_id),
        )
        dziennik.zapisz(
            conn,
            operacja="pismo_zalatwione",
            encja=ENCJA_PISMO,
            encja_id=wpis_id,
            dane_przed={"zalatwione": None},
            dane_po={"zalatwione": data_z.isoformat(), "powod": powod_s},
        )


# --- informacje MDR (art. 86b, 86c i 86j Ordynacji) ---


def zapisz_mdr_schemat(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    rola: str,
    data_zdarzenia: str,
    podstawa: str | None = None,
    data_otrzymania: str | None = None,
) -> int:
    """Wpisuje schemat podatkowy do przekazania w 30 dni (MDR-1). `data_zdarzenia` to najwcześniejsze
    z art. 86b § 1 pkt 1 i 2 (udostępnienie, przygotowanie, pierwsza czynność) albo art. 86c § 1.
    `data_otrzymania` to dzień, w którym korzystający otrzymał informację o obowiązku od promotora (art. 86c § 5).
    Wymagana przy podstawie `poinformowany_o_obowiazku`, zabroniona przy innych; nie może być przed zdarzeniem."""
    if rola not in ("promotor", "korzystajacy"):
        raise NieprawidloweDaneError(
            "Rola to „promotor” albo „korzystajacy”.", kod="ordynacja.zla_rola_mdr"
        )
    zdarzenie = _data(data_zdarzenia, "Data zdarzenia")
    otrzymano = _data_opcjonalna(data_otrzymania, "Data otrzymania informacji")
    if rola == "korzystajacy":
        if podstawa not in podatki_ordynacja.PODSTAWY_KORZYSTAJACEGO:
            raise NieprawidloweDaneError(
                "Korzystający przekazuje informację tylko w przypadkach z art. 86c § 1 pkt 1-3. "
                f"Podaj podstawę: {', '.join(podatki_ordynacja.PODSTAWY_KORZYSTAJACEGO)}.",
                kod="ordynacja.brak_podstawy_korzystajacego",
            )
    elif podstawa is not None:
        raise NieprawidloweDaneError(
            "Podstawa dotyczy tylko korzystającego (art. 86c § 1), promotor jej nie wpisuje.",
            kod="ordynacja.podstawa_tylko_korzystajacego",
        )
    if podstawa == "poinformowany_o_obowiazku":
        if otrzymano is None:
            raise NieprawidloweDaneError(
                "Przy poinformowaniu o obowiązku podaj datę otrzymania informacji od promotora: od niej liczy się "
                "termin 14 dni (art. 86c § 5 Ordynacji).",
                kod="ordynacja.brak_daty_otrzymania",
            )
        if otrzymano < zdarzenie:
            raise NieprawidloweDaneError(
                f"Otrzymanie informacji {otrzymano.isoformat()} jest przed zdarzeniem {zdarzenie.isoformat()}.",
                kod="ordynacja.otrzymanie_przed_zdarzeniem",
            )
    elif otrzymano is not None:
        raise NieprawidloweDaneError(
            "Data otrzymania dotyczy tylko korzystającego poinformowanego o obowiązku (art. 86c § 1 pkt 3, § 5).",
            kod="ordynacja.otrzymanie_tylko_poinformowanego",
        )
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = wymagany_lastrowid(
            conn.execute(
                "INSERT INTO mdr_informacja (rodzaj, rola, podstawa, data_zdarzenia, otrzymano) "
                "VALUES ('schemat', ?, ?, ?, ?)",
                (rola, podstawa, zdarzenie.isoformat(), None if otrzymano is None else otrzymano.isoformat()),
            )
        )
        _dziennik(
            conn, "mdr_schemat_dodany", ENCJA_MDR, id_nowy,
            rola=rola, podstawa=podstawa, data_zdarzenia=zdarzenie.isoformat(),
            otrzymano=None if otrzymano is None else otrzymano.isoformat(),
        )
    return id_nowy


def zapisz_mdr_otrzymano(conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_otrzymania: str) -> None:
    """Uzupełnia datę otrzymania informacji o obowiązku dla wpisu sprzed migracji 0428 (art. 86c § 5). Tylko
    korzystający poinformowany o obowiązku, przed przekazaniem, i raz: wpis z datą nie jest nadpisywany."""
    with operacja(conn, kontekst), transakcja(conn):
        _nie_uniewazniony(conn, "mdr_informacja", wpis_id, "Informacja MDR")
        rola_s, podstawa_s, zdarzenie_s, otrzymano_s, przekazano_s = _wiersz(
            conn, "mdr_informacja", wpis_id, "rola, podstawa, data_zdarzenia, otrzymano, przekazano",
            "informacji MDR",
        )
        if rola_s != "korzystajacy" or podstawa_s != "poinformowany_o_obowiazku":
            raise NieprawidloweDaneError(
                "Data otrzymania dotyczy tylko korzystającego poinformowanego o obowiązku.",
                kod="ordynacja.otrzymanie_tylko_poinformowanego",
            )
        if otrzymano_s is not None:
            raise NieprawidloweDaneError(
                f"Informacja nr {wpis_id} ma już datę otrzymania {otrzymano_s}.", kod="ordynacja.otrzymanie_juz_wpisane",
            )
        if przekazano_s is not None:
            raise NieprawidloweDaneError(
                f"Informacja nr {wpis_id} ma już datę przekazania {przekazano_s}.", kod="ordynacja.mdr_juz_przekazana",
            )
        otrzymano = _data(data_otrzymania, "Data otrzymania informacji")
        # Schemat ma datę zdarzenia zawsze (CHECK w migracji 0242), a `_wiersz` podaje ogólny typ „tekst albo NULL”.
        assert zdarzenie_s is not None
        if otrzymano < date.fromisoformat(zdarzenie_s):
            raise NieprawidloweDaneError(
                f"Otrzymanie informacji {otrzymano.isoformat()} jest przed zdarzeniem {zdarzenie_s}.",
                kod="ordynacja.otrzymanie_przed_zdarzeniem",
            )
        conn.execute("UPDATE mdr_informacja SET otrzymano = ? WHERE id = ?", (otrzymano.isoformat(), wpis_id))
        dziennik.zapisz(
            conn,
            operacja="mdr_otrzymanie_wpisane",
            encja=ENCJA_MDR,
            encja_id=wpis_id,
            dane_przed={"otrzymano": None},
            dane_po={"otrzymano": otrzymano.isoformat()},
        )


def zapisz_mdr_stosowanie(
    conn: sqlite3.Connection, kontekst: Kontekst, *, koniec_okresu: str, nsp: str, korzysc: str | None = None
) -> int:
    """Wpisuje korzystającego ze schematu za rok podatkowy albo kalendarzowy (MDR-3, art. 86j § 1).
    `koniec_okresu` to ostatni dzień roku podatkowego (PIT, CIT) albo roku kalendarzowego; od niego liczą
    się cztery miesiące terminu. Wymaga NSP schematu (§ 1a pkt 1)."""
    koniec = _data(koniec_okresu, "Koniec roku podatkowego")
    nsp_s = _tekst(nsp, "NSP schematu")
    korzysc_s: str | None = None
    if korzysc is not None and korzysc.strip():
        try:
            kwota = Decimal(korzysc.strip().replace(",", "."))
        except InvalidOperation:
            raise NieprawidloweDaneError(
                f"„{korzysc}” nie jest kwotą w złotych, wpisz np. 1500,00.", kod="ordynacja.zla_kwota"
            )
        # `Decimal` przyjmuje NaN i Infinity bez wyjątku; takiej kwoty nie wolno zapisać w rejestrze.
        if not kwota.is_finite():
            raise NieprawidloweDaneError(
                f"„{korzysc}” nie jest kwotą w złotych, wpisz np. 1500,00.", kod="ordynacja.zla_kwota"
            )
        if kwota < 0:
            raise NieprawidloweDaneError("Korzyść podatkowa nie może być ujemna.", kod="ordynacja.ujemna_korzysc")
        korzysc_s = f"{kwota:.2f}"
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = wymagany_lastrowid(
            conn.execute(
                "INSERT INTO mdr_informacja (rodzaj, rok, koniec_okresu, nsp, korzysc) "
                "VALUES ('stosowanie', ?, ?, ?, ?)",
                (koniec.year, koniec.isoformat(), nsp_s, korzysc_s),
            )
        )
        _dziennik(
            conn, "mdr_stosowanie_dodane", ENCJA_MDR, id_nowy,
            koniec_okresu=koniec.isoformat(), nsp=nsp_s, korzysc=korzysc_s,
        )
    return id_nowy


def zapisz_przekazanie_mdr(
    conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_przekazania: str
) -> None:
    """Wpisuje datę przekazania informacji do Szefa KAS. Termin spełniony, gdy data nie jest po terminie."""
    with operacja(conn, kontekst), transakcja(conn):
        _nie_uniewazniony(conn, "mdr_informacja", wpis_id, "Informacja MDR")
        rodzaj_s, zdarzenie_s, przekazano_s = _wiersz(
            conn, "mdr_informacja", wpis_id, "rodzaj, data_zdarzenia, przekazano", "informacji MDR"
        )
        rok_wiersz: tuple[int | None] | None = conn.execute(
            "SELECT rok FROM mdr_informacja WHERE id = ?", (wpis_id,)
        ).fetchone()
        rok = None if rok_wiersz is None else rok_wiersz[0]
        if przekazano_s is not None:
            raise NieprawidloweDaneError(
                f"Informacja nr {wpis_id} ma już datę przekazania {przekazano_s}.", kod="ordynacja.mdr_juz_przekazana"
            )
        przekazanie = _data(data_przekazania, "Data przekazania")
        _nie_z_przyszlosci(przekazanie, "Data przekazania")
        if rodzaj_s == "schemat":
            # CHECK w migracji 0242: schemat ma zawsze datę zdarzenia.
            assert zdarzenie_s is not None
            if przekazanie < date.fromisoformat(zdarzenie_s):
                raise NieprawidloweDaneError(
                    f"Przekazanie {przekazanie.isoformat()} jest przed zdarzeniem {zdarzenie_s}.",
                    kod="ordynacja.przekazanie_przed_zdarzeniem",
                )
        conn.execute("UPDATE mdr_informacja SET przekazano = ? WHERE id = ?", (przekazanie.isoformat(), wpis_id))
        dziennik.zapisz(
            conn,
            operacja="mdr_przekazana",
            encja=ENCJA_MDR,
            encja_id=wpis_id,
            dane_przed={"przekazano": None},
            dane_po={"przekazano": przekazanie.isoformat(), "rok": rok},
        )
