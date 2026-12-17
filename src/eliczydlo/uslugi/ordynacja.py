"""Zapis rejestrów korespondencji z organem: pełnomocnictwa, interpretacje indywidualne, pisma
z terminami i informacje MDR (Ordynacja podatkowa, art. 12, 14d, 86b, 86c, 86j, 138a-138e,
144a i 150). Każdy zapis przechodzi walidację przed wpisem do bazy i trafia do dziennika zdarzeń.
Daty końca i doręczenia liczy `podatki.ordynacja_terminy`, tu ich nie zapisujemy.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal, InvalidOperation

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import ordynacja as podatki_ordynacja
from eliczydlo.uslugi.wejscie import operacja

ENCJA_PELNOMOCNICTWO = "pelnomocnictwo"
ENCJA_INTERPRETACJA = "interpretacja_indywidualna"
ENCJA_PISMO = "pismo_organu"
ENCJA_MDR = "mdr_informacja"


def _data(tekst: str, nazwa_pola: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except (ValueError, AttributeError):
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest poprawną datą dla pola „{nazwa_pola}”, wpisz jako RRRR-MM-DD, "
            "np. 2027-03-10.",
            kod="ordynacja.zla_data",
        )


def _data_opcjonalna(tekst: str | None, nazwa_pola: str) -> date | None:
    if tekst is None or not str(tekst).strip():
        return None
    return _data(str(tekst), nazwa_pola)


def _tekst(wartosc: str, nazwa_pola: str) -> str:
    if not wartosc or not wartosc.strip():
        raise NieprawidloweDaneError(f"Pole „{nazwa_pola}” nie może być puste.", kod="ordynacja.brak_pola")
    return wartosc.strip()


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
    if dni_wylaczone < 0:
        raise NieprawidloweDaneError(
            "Liczba dni wyłączonych z art. 139 § 4 nie może być ujemna.", kod="ordynacja.ujemne_dni"
        )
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


def zapisz_doreczenie_interpretacji(
    conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_doreczenia: str
) -> None:
    """Wpisuje doręczenie interpretacji (dla doręczenia elektronicznego: dowód wysłania, art. 14d § 2).
    Data zapisuje się raz, bo od niej liczy się ochrona z art. 14k i 14m."""
    with operacja(conn, kontekst), transakcja(conn):
        zlozenie_s, dor_s = _wiersz(
            conn, "interpretacja_indywidualna", wpis_id, "data_zlozenia, data_doreczenia",
            "interpretacji indywidualnej",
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


def zapisz_zmiane_interpretacji(
    conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_zmiany: str, rozliczenie: str
) -> None:
    """Wpisuje zmianę, wygaśnięcie albo uchylenie interpretacji i rodzaj rozliczenia podatku.
    Od tej daty liczy się koniec ochrony z art. 14m § 2. Bez doręczenia interpretacji nie ma zmiany."""
    if rozliczenie not in podatki_ordynacja.ROZLICZENIA:
        raise NieprawidloweDaneError(
            f"Nieznane rozliczenie „{rozliczenie}”. Dozwolone: {', '.join(podatki_ordynacja.ROZLICZENIA)}.",
            kod="ordynacja.zle_rozliczenie",
        )
    with operacja(conn, kontekst), transakcja(conn):
        dor_s, zmiana_s = _wiersz(
            conn, "interpretacja_indywidualna", wpis_id, "data_doreczenia, data_zmiany",
            "interpretacji indywidualnej",
        )[0:2]
        if dor_s is None:
            raise NieprawidloweDaneError(
                f"Interpretacja nr {wpis_id} nie jest jeszcze doręczona, nie ma czego zmienić.",
                kod="ordynacja.zmiana_bez_doreczenia",
            )
        if zmiana_s is not None:
            raise NieprawidloweDaneError(
                f"Interpretacja nr {wpis_id} ma już datę zmiany {zmiana_s}.", kod="ordynacja.zmiana_juz_jest"
            )
        zmiana = _data(data_zmiany, "Data zmiany")
        if zmiana < date.fromisoformat(dor_s):
            raise NieprawidloweDaneError(
                f"Zmiana {zmiana.isoformat()} jest przed doręczeniem interpretacji {dor_s}.",
                kod="ordynacja.zmiana_przed_doreczeniem",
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


# --- pisma z terminem (art. 12, 144a, 150 Ordynacji; e-US; e-doręczenia) ---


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
    albo umieszczenie w e-US. Dla odpowiedzi to data nadania albo wysłania."""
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
    if kierunek == "od_organu":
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
        if (termin_rodzaj is None) != (termin_liczba is None):
            raise NieprawidloweDaneError(
                "Termin podaj w obu polach: rodzaj (dni albo miesiace) i liczbę.", kod="ordynacja.termin_niepelny"
            )
        if termin_rodzaj is not None and termin_rodzaj not in ("dni", "miesiace"):
            raise NieprawidloweDaneError(
                f"Nieznany rodzaj terminu „{termin_rodzaj}”. Dozwolone: dni, miesiace.",
                kod="ordynacja.zly_rodzaj_terminu",
            )
        if termin_liczba is not None and termin_liczba <= 0:
            raise NieprawidloweDaneError("Liczba w terminie musi być dodatnia.", kod="ordynacja.termin_niedodatni")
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
        odpowiedz_wartosc: int | None = None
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
        if sposob == "placowka" and dowod is not None:
            raise NieprawidloweDaneError(
                "Dowód otrzymania dotyczy wysłania elektronicznego, nie nadania w placówce.",
                kod="ordynacja.dowod_nie_dla_placowki",
            )
        wezwanie = conn.execute(
            "SELECT kierunek, termin_rodzaj FROM pismo_organu WHERE id = ?", (odpowiedz_na,)
        ).fetchone()
        if wezwanie is None or wezwanie[0] != "od_organu" or wezwanie[1] is None:
            raise NieprawidloweDaneError(
                f"Pismo nr {odpowiedz_na} nie jest wezwaniem z terminem, nie ma na co odpowiadać.",
                kod="ordynacja.brak_terminu_w_wezwaniu",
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
                    termin_rodzaj, termin_liczba, odpowiedz_wartosc,
                ),
            )
        )
        _dziennik(
            conn, "pismo_dodane", ENCJA_PISMO, id_nowy,
            kierunek=kierunek, znak=znak_s, sposob=sposob, data_zdarzenia=zdarzenie.isoformat(),
        )
    return id_nowy


def zapisz_odbior_pisma(conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_odebrania: str) -> None:
    """Wpisuje odebranie pisma od organu przed upływem okresu. Od tej chwili doręczenie to data odebrania,
    nie upływ okresu (art. 150 § 4, art. 144 § 1a, art. 42 ust. 1 ustawy o doręczeniach elektronicznych)."""
    with operacja(conn, kontekst), transakcja(conn):
        kierunek, sposob, zdarzenie_s, odebrane_s = _wiersz(
            conn, "pismo_organu", wpis_id, "kierunek, sposob, data_zdarzenia, data_odebrania", "pisma"
        )
        if kierunek != "od_organu" or sposob not in ("awizo", "e_doreczenie", "e_us"):
            raise NieprawidloweDaneError(
                f"Pismo nr {wpis_id} nie jest pismem do odebrania z awizo, e-doręczeń albo e-US.",
                kod="ordynacja.odbior_nie_dla_pisma",
            )
        if odebrane_s is not None:
            raise NieprawidloweDaneError(
                f"Pismo nr {wpis_id} ma już datę odebrania {odebrane_s}.", kod="ordynacja.odbior_juz_jest"
            )
        odebranie = _data(data_odebrania, "Data odebrania")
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


# --- informacje MDR (art. 86b, 86c i 86j Ordynacji) ---


def zapisz_mdr_schemat(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    rola: str,
    data_zdarzenia: str,
    podstawa: str | None = None,
) -> int:
    """Wpisuje schemat podatkowy do przekazania w 30 dni (MDR-1). `data_zdarzenia` to najwcześniejsze
    z art. 86b § 1 pkt 1 i 2 (udostępnienie, przygotowanie, pierwsza czynność) albo art. 86c § 1."""
    if rola not in ("promotor", "korzystajacy"):
        raise NieprawidloweDaneError(
            "Rola to „promotor” albo „korzystajacy”.", kod="ordynacja.zla_rola_mdr"
        )
    zdarzenie = _data(data_zdarzenia, "Data zdarzenia")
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
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = wymagany_lastrowid(
            conn.execute(
                "INSERT INTO mdr_informacja (rodzaj, rola, podstawa, data_zdarzenia) VALUES ('schemat', ?, ?, ?)",
                (rola, podstawa, zdarzenie.isoformat()),
            )
        )
        _dziennik(
            conn, "mdr_schemat_dodany", ENCJA_MDR, id_nowy,
            rola=rola, podstawa=podstawa, data_zdarzenia=zdarzenie.isoformat(),
        )
    return id_nowy


def zapisz_mdr_stosowanie(
    conn: sqlite3.Connection, kontekst: Kontekst, *, rok: int, nsp: str, korzysc: str | None = None
) -> int:
    """Wpisuje korzystającego ze schematu za rok (MDR-3, art. 86j § 1). Wymaga NSP schematu (§ 1a pkt 1).
    Korzyść podaje się, gdy wystąpiła, albo w wysokości szacunkowej, bez wymogu dokładnej kwoty."""
    if not 2000 <= rok <= 2100:
        raise NieprawidloweDaneError(f"Rok {rok} jest poza zakresem 2000-2100.", kod="ordynacja.zly_rok")
    nsp_s = _tekst(nsp, "NSP schematu")
    korzysc_s: str | None = None
    if korzysc is not None and korzysc.strip():
        try:
            kwota = Decimal(korzysc.strip().replace(",", "."))
        except InvalidOperation:
            raise NieprawidloweDaneError(
                f"„{korzysc}” nie jest kwotą w złotych, wpisz np. 1500,00.", kod="ordynacja.zla_kwota"
            )
        if kwota < 0:
            raise NieprawidloweDaneError("Korzyść podatkowa nie może być ujemna.", kod="ordynacja.ujemna_korzysc")
        korzysc_s = f"{kwota:.2f}"
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = wymagany_lastrowid(
            conn.execute(
                "INSERT INTO mdr_informacja (rodzaj, rok, nsp, korzysc) VALUES ('stosowanie', ?, ?, ?)",
                (rok, nsp_s, korzysc_s),
            )
        )
        _dziennik(conn, "mdr_stosowanie_dodane", ENCJA_MDR, id_nowy, rok=rok, nsp=nsp_s, korzysc=korzysc_s)
    return id_nowy


def zapisz_przekazanie_mdr(
    conn: sqlite3.Connection, kontekst: Kontekst, *, wpis_id: int, data_przekazania: str
) -> None:
    """Wpisuje datę przekazania informacji do Szefa KAS. Termin spełniony, gdy data nie jest po terminie."""
    with operacja(conn, kontekst), transakcja(conn):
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

