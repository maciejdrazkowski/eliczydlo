"""Testy `uslugi.historia` — ODCZYTOWY widok dziennika
zdarzeń dla ekranu „Historia i potwierdzenia".

Trzy tematy dostają szczególną uwagę, bo tylko one uzasadniają istnienie
tego modułu jako osobnej bramy zamiast surowego `SELECT` w ekranie:

1. **Zero mutacji.** `dziennik_zdarzen` jest append-only i jest jedynym
   śladem, po którym da się odtworzyć, co program zrobił. Widok, który
   przy okazji w nim pisze, unieważnia audyt.
   `test_zaden_odczyt_nie_mutuje_bazy` porównuje `conn.total_changes` po
   przejściu WSZYSTKICH funkcji publicznych modułu — dowód, nie
   deklaracja.
2. **Pusta baza to normalny stan.** Świeża instalacja ma dziennik pusty i
   `strona` ma wtedy zwrócić pustą listę, nie wyjątek i nie odmowę z
   instrukcją.
3. **Determinizm.** Dwa identyczne wywołania dają wynik identyczny co do
   kolejności — stąd sortowanie po `id`, nie po `ts` (dwa wpisy tej samej
   transakcji potrafią mieć znacznik czasu identyczny)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.uslugi import historia
from tests.conftest import oznacz_podmiot


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wstaw(
    conn: sqlite3.Connection,
    *,
    ts: str,
    operacja: str = "kpir_zapis",
    encja: str = "kpir_wpis",
    encja_id: int | None = None,
    source: str | None = "cli",
    reason: str | None = None,
    dane_po: str | None = None,
) -> int:
    kursor = conn.execute(
        """
        INSERT INTO dziennik_zdarzen
            (ts, operacja, encja, encja_id, source, reason, dane_po)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (ts, operacja, encja, encja_id, source, reason, dane_po),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def _wstaw_serie(conn: sqlite3.Connection, ile: int, *, miesiac: str = "2026-08") -> None:
    """`ile` wpisów w jednym miesiącu, znacznik rosnący co minutę."""
    for i in range(ile):
        _wstaw(
            conn,
            ts=f"{miesiac}-22T10:{i % 60:02d}:00.000Z",
            operacja=f"operacja_{i:03d}",
        )


# --- pusta baza: normalny stan, nie błąd ------------------------------------


def test_pusty_dziennik_daje_pusta_strone_a_nie_wyjatek(conn: sqlite3.Connection):
    """Świeża baza po migracjach. Odmowa z instrukcją należy się tam,
    gdzie program ma odmówić OPERACJI — nie tam, gdzie po prostu nic się
    jeszcze nie zdarzyło."""
    wynik = historia.strona(conn)

    assert wynik.wpisy == ()
    assert wynik.liczba_wszystkich == 0
    assert wynik.liczba_stron == 0
    assert wynik.zakres_tekst == ""
    assert wynik.pusta_z_filtru is False


def test_pusta_lista_z_filtru_odroznia_sie_od_pustego_dziennika(
    conn: sqlite3.Connection,
):
    """Dwa różne zera, dwa różne zdania dla właściciela. Bez tego pola
    świeża instalacja dostałaby komunikat o źle dobranym filtrze, a
    właściciel szukający jednej operacji — komunikat o pustej bazie.

    MUTACJA-DOWOD: celem jest `pusta_z_filtru = wszystkie > 0`
    w `historia.strona`. Odwrócony na `wszystkie < 0` (czyli stałe
    `False`) czerwieni ten test i
    `test_strona_za_ostatnia_daje_pusto_a_nie_wyjatek` — zmierzone
    dokładnie te dwa, 27 pozostałych zielonych."""
    _wstaw(conn, ts="2026-08-22T10:42:13.418Z")

    wynik = historia.strona(conn, filtr=historia.FiltrHistorii(okres="2026-01"))

    assert wynik.wpisy == ()
    assert wynik.liczba_wszystkich == 0
    assert wynik.pusta_z_filtru is True


def test_puste_listy_wyboru_na_pustej_bazie(conn: sqlite3.Connection):
    assert historia.dostepne_okresy(conn) == ()
    assert historia.dostepne_encje(conn) == ()
    assert historia.dostepne_operacje(conn) == ()
    assert historia.dostepne_zrodla(conn) == ()


# --- odczyt jednego wpisu ---------------------------------------------------


def test_wpis_rozklada_kolumny_na_pola_gotowe_do_pokazania(conn: sqlite3.Connection):
    wpis_id = _wstaw(
        conn,
        ts="2026-08-22T10:42:13.418Z",
        operacja="jpk_v7m_wysylka",
        encja="jpk_wysylka",
        encja_id=7,
        source="gui",
        reason="wysyłka deklaracji za sierpień",
        dane_po='{"status": "zwalidowany"}',
    )

    wpis = historia.wpis(conn, wpis_id)

    assert wpis is not None
    assert wpis.id == wpis_id
    assert wpis.ts == "2026-08-22T10:42:13.418Z"
    assert wpis.data_tekst == "22.08.2026 12:42"
    assert wpis.okres == "2026-08"
    assert wpis.operacja == "jpk_v7m_wysylka"
    assert wpis.encja == "jpk_wysylka"
    assert wpis.encja_id == 7
    assert wpis.udana is True
    assert wpis.zrodlo == "gui"
    assert wpis.powod == "wysyłka deklaracji za sierpień"
    assert wpis.dane_po == '{"status": "zwalidowany"}'


def test_wpis_nieistniejacy_daje_none_a_nie_wyjatek(conn: sqlite3.Connection):
    """Ekran otwarty na starym zaznaczeniu po zmianie filtru pyta o wpis,
    którego nie widać — to nie jest awaria."""
    assert historia.wpis(conn, 12345) is None


def test_operacja_z_sufiksem_nieudana_daje_udana_false(conn: sqlite3.Connection):
    wpis_id = _wstaw(conn, ts="2026-08-22T10:42:00.000Z", operacja="backup_wyslij.nieudana")
    wpis = historia.wpis(conn, wpis_id)
    assert wpis is not None
    assert wpis.udana is False


def test_nierozpoznany_znacznik_czasu_daje_pusty_napis_a_nie_zmyslona_date(
    conn: sqlite3.Connection,
):
    """Zgadywanie daty w dzienniku audytowym jest gorsze niż jej brak —
    `ts` surowy zostaje, `data_tekst` milczy."""
    wpis_id = _wstaw(conn, ts="nie-jest-data")
    wpis = historia.wpis(conn, wpis_id)
    assert wpis is not None
    assert wpis.ts == "nie-jest-data"
    assert wpis.data_tekst == ""
    assert wpis.okres == ""


def test_puste_kolumny_daja_puste_napisy_nie_none(conn: sqlite3.Connection):
    """`gui/**` dostaje napisy, nigdy `None` — inaczej każdy ekran
    powtarzałby to samo `or ""`."""
    wpis_id = _wstaw(conn, ts="2026-08-22T10:42:00.000Z", source=None, reason=None)
    wpis = historia.wpis(conn, wpis_id)
    assert wpis is not None
    assert wpis.zrodlo == ""
    assert wpis.powod == ""
    assert wpis.command_id == ""
    assert wpis.dane_przed == ""


# --- filtry -----------------------------------------------------------------


def test_filtr_okresu_idzie_po_czasie_polskim(conn: sqlite3.Connection):
    """Sierpień w czasie polskim (CEST, +2 h) zaczyna się o 22:00 UTC 31.07. Wpis z 31.07 21:59Z to
    31.07 23:59 w Polsce (lipiec), a 31.08 22:00Z to 01.09 00:00 (wrzesień). Przed poprawką filtr ciął po UTC."""
    _wstaw(conn, ts="2026-07-31T21:59:00.000Z", operacja="lipcowa")
    _wstaw(conn, ts="2026-07-31T22:00:00.000Z", operacja="sierpniowa")
    _wstaw(conn, ts="2026-08-31T20:00:00.000Z", operacja="tez_sierpniowa")
    _wstaw(conn, ts="2026-08-31T22:00:00.000Z", operacja="wrzesniowa")

    wynik = historia.strona(conn, filtr=historia.FiltrHistorii(okres="2026-08"))

    assert {w.operacja for w in wynik.wpisy} == {"sierpniowa", "tez_sierpniowa"}
    assert wynik.liczba_wszystkich == 2


def test_zima_granica_miesiaca_i_data_w_czasie_polskim(conn: sqlite3.Connection):
    """31.01 23:30Z to 01.02 00:30 w Polsce (CET, +1 h). Wpis wpada do lutego, nie do stycznia,
    a ekran pokazuje 01.02.2026 00:30, nie 31.01 23:30. Ostatnia sekunda stycznia w Polsce to 22:59:59.999Z."""
    wpis_id = _wstaw(conn, ts="2026-01-31T23:30:00.000Z", operacja="lutowa")
    _wstaw(conn, ts="2026-01-31T22:59:59.999Z", operacja="styczniowa")

    wpis = historia.wpis(conn, wpis_id)
    assert wpis is not None
    assert wpis.data_tekst == "01.02.2026 00:30"
    assert wpis.okres == "2026-02"
    styczen = historia.strona(conn, filtr=historia.FiltrHistorii(okres="2026-01"))
    assert [w.operacja for w in styczen.wpisy] == ["styczniowa"]
    assert historia.dostepne_okresy(conn) == ("2026-02", "2026-01")


def test_data_tekst_letnia_zmiana_czasu_dodaje_dwie_godziny(conn: sqlite3.Connection):
    """04.08.2026 14:00Z to 16:00 czasu letniego w Polsce (CEST, +2 h). Przed poprawką pokazywało 14:00."""
    wpis_id = _wstaw(conn, ts="2026-08-04T14:00:00.000Z")

    wpis = historia.wpis(conn, wpis_id)
    assert wpis is not None
    assert wpis.data_tekst == "04.08.2026 16:00"
    assert wpis.okres == "2026-08"


def test_filtr_encji_zaweza_do_jednej_tabeli(conn: sqlite3.Connection):
    _wstaw(conn, ts="2026-08-01T10:00:00.000Z", encja="kpir_wpis")
    _wstaw(conn, ts="2026-08-02T10:00:00.000Z", encja="faktura_sprzedazy")

    wynik = historia.strona(conn, filtr=historia.FiltrHistorii(encja="kpir_wpis"))

    assert [w.encja for w in wynik.wpisy] == ["kpir_wpis"]


def test_filtr_operacji_wymaga_dokladnej_nazwy(conn: sqlite3.Connection):
    _wstaw(conn, ts="2026-08-01T10:00:00.000Z", operacja="backup_zrzut")
    _wstaw(conn, ts="2026-08-02T10:00:00.000Z", operacja="backup_zrzut.nieudana")

    wynik = historia.strona(conn, filtr=historia.FiltrHistorii(operacja="backup_zrzut"))

    assert [w.operacja for w in wynik.wpisy] == ["backup_zrzut"]


def test_filtr_zrodla_pomija_wpisy_bez_koperty(conn: sqlite3.Connection):
    """`source IS NULL` znaczy „nie wiadomo, skąd" — a to nie jest to samo
    co „stąd". Filtr po źródle takiego wpisu NIE pokazuje."""
    _wstaw(conn, ts="2026-08-01T10:00:00.000Z", source="gui")
    _wstaw(conn, ts="2026-08-02T10:00:00.000Z", source="cli")
    _wstaw(conn, ts="2026-08-03T10:00:00.000Z", source=None)

    wynik = historia.strona(conn, filtr=historia.FiltrHistorii(zrodlo="gui"))

    assert [w.zrodlo for w in wynik.wpisy] == ["gui"]
    assert historia.dostepne_zrodla(conn) == ("cli", "gui")


def test_filtr_statusu_rozdziela_udane_od_nieudanych(conn: sqlite3.Connection):
    _wstaw(conn, ts="2026-08-01T10:00:00.000Z", operacja="backup_zrzut")
    _wstaw(conn, ts="2026-08-02T10:00:00.000Z", operacja="backup_wyslij.nieudana")
    _wstaw(conn, ts="2026-08-03T10:00:00.000Z", operacja="ksef_pull.nieudana")

    nieudane = historia.strona(conn, filtr=historia.FiltrHistorii(status="nieudane"))
    udane = historia.strona(conn, filtr=historia.FiltrHistorii(status="udane"))

    assert nieudane.liczba_wszystkich == 2
    assert all(w.udana is False for w in nieudane.wpisy)
    assert udane.liczba_wszystkich == 1
    assert all(w.udana is True for w in udane.wpisy)


def test_zakonczenie_zdalne_z_wynikiem_blad_jest_nieudane(conn: sqlite3.Connection):
    """Odmowa adaptera zostawia `zdalne.zakonczenie` bez sufiksu, z `wynik` blad.
    Rêcznie: dwa wpisy zakończenia, jeden z blad (nieudany), jeden z ok (udany)."""
    _wstaw(
        conn,
        ts="2026-08-01T10:00:00.000Z",
        operacja="zdalne.zakonczenie",
        encja="polecenie_zdalne",
        dane_po='{"nazwa": "sprawdz_kontrahenta", "wynik": "blad"}',
    )
    _wstaw(
        conn,
        ts="2026-08-02T10:00:00.000Z",
        operacja="zdalne.zakonczenie",
        encja="polecenie_zdalne",
        dane_po='{"nazwa": "sprawdz_kontrahenta", "wynik": "ok"}',
    )

    nieudane = historia.strona(conn, filtr=historia.FiltrHistorii(status="nieudane"))
    udane = historia.strona(conn, filtr=historia.FiltrHistorii(status="udane"))

    assert nieudane.liczba_wszystkich == 1
    assert [w.udana for w in nieudane.wpisy] == [False]
    assert udane.liczba_wszystkich == 1
    assert [w.udana for w in udane.wpisy] == [True]


def test_wynik_blad_poza_zakonczeniem_zdalnym_nie_czyni_operacji_nieudana(conn: sqlite3.Connection):
    _wstaw(conn, ts="2026-08-01T10:00:00.000Z", operacja="ksef_pull", dane_po='{"wynik": "blad"}')

    wynik = historia.strona(conn, filtr=historia.FiltrHistorii(status="nieudane"))

    assert wynik.liczba_wszystkich == 0


def test_filtry_lacza_sie_koniunkcja(conn: sqlite3.Connection):
    _wstaw(conn, ts="2026-08-01T10:00:00.000Z", operacja="a.nieudana", source="gui")
    _wstaw(conn, ts="2026-08-02T10:00:00.000Z", operacja="b.nieudana", source="cli")
    _wstaw(conn, ts="2026-07-03T10:00:00.000Z", operacja="c.nieudana", source="gui")

    wynik = historia.strona(
        conn,
        filtr=historia.FiltrHistorii(okres="2026-08", zrodlo="gui", status="nieudane"),
    )

    assert [w.operacja for w in wynik.wpisy] == ["a.nieudana"]


def test_pusty_filtr_przepuszcza_wszystko(conn: sqlite3.Connection):
    _wstaw_serie(conn, 3)
    assert historia.strona(conn, filtr=historia.FiltrHistorii()).liczba_wszystkich == 3


# --- stronicowanie ----------------------------------------------------------


def test_stronicowanie_dzieli_i_liczy_zakres(conn: sqlite3.Connection):
    _wstaw_serie(conn, 57)

    pierwsza = historia.strona(conn, numer=1, rozmiar=5)
    druga = historia.strona(conn, numer=2, rozmiar=5)
    ostatnia = historia.strona(conn, numer=12, rozmiar=5)

    assert len(pierwsza.wpisy) == 5
    assert pierwsza.liczba_wszystkich == 57
    assert pierwsza.liczba_stron == 12
    assert pierwsza.zakres_tekst == "1–5 z 57"
    assert druga.zakres_tekst == "6–10 z 57"
    # Reszta z dzielenia: ostatnia strona ma dwa wpisy, nie pięć.
    assert len(ostatnia.wpisy) == 2
    assert ostatnia.zakres_tekst == "56–57 z 57"


def test_strony_nie_zachodza_na_siebie_i_pokrywaja_calosc(conn: sqlite3.Connection):
    _wstaw_serie(conn, 23)

    zebrane: list[int] = []
    for numer in range(1, 4):
        zebrane.extend(w.id for w in historia.strona(conn, numer=numer, rozmiar=10).wpisy)

    assert len(zebrane) == 23
    assert len(set(zebrane)) == 23


def test_strona_za_ostatnia_daje_pusto_a_nie_wyjatek(conn: sqlite3.Connection):
    """Tak kończy się każde zawężenie filtru zrobione na dalszej stronie
    — ekran ma cofnąć się na pierwszą, nie pokazać błędu."""
    _wstaw_serie(conn, 3)

    wynik = historia.strona(conn, numer=9, rozmiar=10)

    assert wynik.wpisy == ()
    assert wynik.liczba_wszystkich == 3
    assert wynik.zakres_tekst == ""
    assert wynik.pusta_z_filtru is True


def test_liczba_wszystkich_dotyczy_filtru_nie_bazy(conn: sqlite3.Connection):
    _wstaw_serie(conn, 10, miesiac="2026-08")
    _wstaw_serie(conn, 4, miesiac="2026-07")

    wynik = historia.strona(
        conn, filtr=historia.FiltrHistorii(okres="2026-07"), rozmiar=2
    )

    assert wynik.liczba_wszystkich == 4
    assert wynik.liczba_stron == 2


@pytest.mark.parametrize(("numer", "rozmiar"), [(0, 5), (-1, 5), (1, 0), (1, -3)])
def test_niedodatnie_wymiary_strony_sa_bledem_wolajacego(
    conn: sqlite3.Connection, numer: int, rozmiar: int
):
    with pytest.raises(ValueError):
        historia.strona(conn, numer=numer, rozmiar=rozmiar)


# --- kolejność i determinizm ------------------------------------------------


def test_kolejnosc_od_najnowszego(conn: sqlite3.Connection):
    stary = _wstaw(conn, ts="2026-08-01T10:00:00.000Z", operacja="stara")
    nowy = _wstaw(conn, ts="2026-08-02T10:00:00.000Z", operacja="nowa")

    wynik = historia.strona(conn)

    assert [w.id for w in wynik.wpisy] == [nowy, stary]


def test_wpisy_o_identycznym_znaczniku_maja_kolejnosc_deterministyczna(
    conn: sqlite3.Connection,
):
    """Dwa wpisy jednej transakcji potrafią mieć `ts` co do milisekundy
    identyczny. Sortowanie po `ts` postawiłoby je w kolejności zależnej
    od planu zapytania — stąd `ORDER BY id DESC`."""
    ts = "2026-08-22T10:42:13.418Z"
    pierwszy = _wstaw(conn, ts=ts, operacja="pierwsza")
    drugi = _wstaw(conn, ts=ts, operacja="druga")

    assert [w.id for w in historia.strona(conn).wpisy] == [drugi, pierwszy]


def test_dwa_wywolania_daja_wynik_identyczny(conn: sqlite3.Connection):
    _wstaw_serie(conn, 12)
    filtr = historia.FiltrHistorii(okres="2026-08")

    assert historia.strona(conn, filtr=filtr, rozmiar=5) == historia.strona(
        conn, filtr=filtr, rozmiar=5
    )
    assert historia.dostepne_operacje(conn) == historia.dostepne_operacje(conn)


# --- listy wyboru filtrów ---------------------------------------------------


def test_listy_wyboru_biora_sie_ze_stanu_dziennika(conn: sqlite3.Connection):
    _wstaw(conn, ts="2026-08-01T10:00:00.000Z", operacja="b", encja="kpir_wpis", source="gui")
    _wstaw(conn, ts="2026-07-01T10:00:00.000Z", operacja="a", encja="faktura_sprzedazy", source="cli")
    _wstaw(conn, ts="2026-08-02T10:00:00.000Z", operacja="b", encja="kpir_wpis", source="gui")

    assert historia.dostepne_okresy(conn) == ("2026-08", "2026-07")
    assert historia.dostepne_encje(conn) == ("faktura_sprzedazy", "kpir_wpis")
    assert historia.dostepne_operacje(conn) == ("a", "b")
    assert historia.dostepne_zrodla(conn) == ("cli", "gui")


def test_okres_z_listy_wyboru_zawsze_cos_zwraca(conn: sqlite3.Connection):
    """Kontrakt listy wyboru: miesiąc bez zdarzeń nie ma czego pokazać i
    nie ma po co być do wyboru — więc każdy wymieniony okres MUSI dać
    niepustą stronę."""
    _wstaw_serie(conn, 4, miesiac="2026-08")
    _wstaw_serie(conn, 2, miesiac="2026-06")

    for okres in historia.dostepne_okresy(conn):
        wynik = historia.strona(conn, filtr=historia.FiltrHistorii(okres=okres))
        assert wynik.liczba_wszystkich > 0, okres


def _policz_okresy_lokalne(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Podmienia `_okres_lokalny` licznikiem i zwraca listę wołanych znaczników."""
    wywolania: list[str] = []
    oryginal = historia._okres_lokalny

    def liczony(ts: str) -> str:
        wywolania.append(ts)
        return oryginal(ts)

    monkeypatch.setattr(historia, "_okres_lokalny", liczony)
    return wywolania


def test_okres_liczy_konwersje_raz_na_pelna_godzine(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """1000 wpisów w tej samej godzinie UTC (14:00) różni się tylko milisekundami,
    więc to jeden klucz godziny. Wpis 2027-01-31T23:30:00.000Z to 2027-02-01 00:30
    w Polsce (UTC+1), więc drugi klucz. Oczekiwane wywołania: 1 + 1 = 2.
    Wynik: ('2027-02', '2026-08'), bo '2026-08' pochodzi z godziny 14:00 UTC."""
    for i in range(1000):
        _wstaw(conn, ts=f"2026-08-04T14:00:00.{i:03d}Z")
    _wstaw(conn, ts="2027-01-31T23:30:00.000Z")
    wywolania = _policz_okresy_lokalne(monkeypatch)

    assert historia.dostepne_okresy(conn) == ("2027-02", "2026-08")
    assert len(wywolania) == 2


def test_okres_w_czasie_letnim_jeden_klucz_na_godzine(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """100 wpisów z godziny 2026-03-31T22:00 UTC. Zmiana czasu w 2026 była 29.03,
    więc od 31.03 Polska ma UTC+2: 22:00 UTC to 00:00 1 kwietnia, okres 2026-04.
    Jeden klucz godziny, więc jedna konwersja."""
    for i in range(100):
        _wstaw(conn, ts=f"2026-03-31T22:00:00.{i:03d}Z")
    wywolania = _policz_okresy_lokalne(monkeypatch)

    assert historia.dostepne_okresy(conn) == ("2026-04",)
    assert len(wywolania) == 1


# --- zero mutacji -----------------------------------------------------------


def test_zaden_odczyt_nie_mutuje_bazy(conn: sqlite3.Connection):
    """Dowód, nie deklaracja. `dziennik_zdarzen` jest append-only i jest
    JEDYNYM śladem, po którym da się odtworzyć, co program zrobił."""
    _wstaw_serie(conn, 6)
    przed = conn.total_changes

    historia.strona(conn)
    historia.strona(conn, filtr=historia.FiltrHistorii(status="nieudane"), numer=2, rozmiar=2)
    historia.wpis(conn, 1)
    historia.wpis(conn, 99999)
    historia.dostepne_okresy(conn)
    historia.dostepne_encje(conn)
    historia.dostepne_operacje(conn)
    historia.dostepne_zrodla(conn)

    assert conn.total_changes == przed


def test_opcje_filtru_sortuja_po_napisie_a_wszystkie_sa_na_poczatku():
    """Pozycje idą po napisie, nie po surowej nazwie; polskie litery liczą się jak podstawowe. Pusta wartość to
    „Wszystkie”, zawsze pierwsza, a surowa wartość zostaje w parze, bo to ona idzie do `FiltrHistorii`."""
    opcje = historia.opcje_filtru(["zamkniecie_miesiaca", "backup_zrzut", "storno_czerwone"], historia.opis_operacji)
    # Kolejność po napisie: „Wykonano…” przed „Wystornowano…”, a „Zamknięto…” na końcu.
    assert opcje == (
        ("", "Wszystkie"),
        ("backup_zrzut", "Wykonano zrzut kopii zapasowej"),
        ("storno_czerwone", "Wystornowano dekret"),
        ("zamkniecie_miesiaca", "Zamknięto miesiąc"),
    )
    assert historia.opcje_filtru(["zeta", "łódź", "alfa"], lambda w: w) == (
        ("", "Wszystkie"),
        ("alfa", "alfa"),
        ("łódź", "łódź"),
        ("zeta", "zeta"),
    )


def test_opcje_okresu_zostawiaja_kolejnosc_od_najnowszego():
    assert historia.opcje_okresu(["2026-07", "2026-06"]) == (
        ("", "Wszystkie"),
        ("2026-07", "2026-07"),
        ("2026-06", "2026-06"),
    )


def test_opis_operacji_nazywa_nieudane_i_zostawia_nieznana_surowa():
    assert historia.opis_operacji("backup_pliki.nieudana") == "Nie udało się wysłać plików kopii zapasowej"
    assert historia.opis_operacji("faktura_zaksiegowanie.nieudana") == "Nie udało się zaksięgować faktury sprzedaży"
    # Bez pełnego zdania w `OPISY_NIEUDANYCH` nazwa dostaje przedrostek, żeby fakt porazki nie zginął.
    assert historia.opis_operacji("zamkniecie_miesiaca.nieudana") == "Nieudana próba: Zamknięto miesiąc"
    assert historia.opis_operacji("zdalne.rezerwacja") == "Zlecenie z okna: przyjęte do wykonania"
    assert historia.opis_operacji("nieznana.operacja.xyz") == "nieznana.operacja.xyz"
    assert historia.opis_encji("nieznana_encja") == "nieznana_encja"


#: Wiersze dziennika: operacja, `dane_po` (JSON albo None) i czy wpis ma być udany. Obejmuje każdy sufiks,
#: każdą nazwę z `_NAZWY_NIEUDANYCH` i każdy warunek z `_WARUNKI_BLEDU`, także wpis bez klucza (stary zapis).
_WIERSZE_STATUSU = [
    ("backup_pliki.nieudana", None, False),
    ("wysylka_jpk_v7m.odrzucona", None, False),
    ("faktura_zaksiegowanie.odmowa_kpir", None, False),
    ("faktura_zaksiegowanie.nie_dokonczono", None, False),
    ("faktura_dosylka_ksef.nie_dokonczono", None, False),
    ("kolejka_blad", None, False),
    ("kolejka_porzucono", '{"stan": "blad", "blad": "x"}', False),
    ("ksef_pull_naprawa_blad", None, False),
    ("faktura_odrzucona_ksef", None, False),
    ("faktura_storno_odrzuconej_nieudane", None, False),
    ("edeklaracje_wynik", '{"przyjete": false}', False),
    ("edeklaracje_wynik", '{"przyjete": true}', True),
    ("edeklaracje_wynik", '{"ref_id": "x"}', True),
    ("edeklaracje_odpytywanie_przerwane", '{"przyczyna": "x"}', True),
    ("zdalne.zakonczenie", '{"wynik": "blad"}', False),
    ("zdalne.zakonczenie", '{"wynik": "ok"}', True),
    ("weryfikacja_rachunku", '{"wynik": "blad"}', False),
    ("weryfikacja_rachunku", '{"wynik": "ok"}', True),
    ("weryfikacja_rachunku", '{"nip": "1"}', True),
    ("backup_sprawdz_integralnosc", '{"wynik": "blad"}', False),
    ("backup_sprawdz_integralnosc", '{"wynik": "ok"}', True),
    ("backup_sprawdz_integralnosc", '{"wynik": "1 błąd"}', True),
    ("zamkniecie_miesiaca", None, True),
    ("faktura_wyslana_ksef", None, True),
]


@pytest.mark.parametrize(("operacja", "dane_po", "udana"), _WIERSZE_STATUSU)
def test_udana_wedlug_nazwy_i_wyniku(operacja, dane_po, udana):
    assert historia._udana(operacja, dane_po) is udana


def test_sql_i_python_daja_ten_sam_status_dla_kazdego_wiersza():
    """Filtr „Nieudane" działa w SQL, a pozycja listy i eksport liczy to w Pythonie. Oba muszą dać ten sam wynik."""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE dziennik_zdarzen (id INTEGER PRIMARY KEY, operacja TEXT NOT NULL, dane_po TEXT)")
    conn.executemany(
        "INSERT INTO dziennik_zdarzen (operacja, dane_po) VALUES (?, ?)",
        [(operacja, dane_po) for operacja, dane_po, _ in _WIERSZE_STATUSU],
    )
    wszystkie = set(range(1, len(_WIERSZE_STATUSU) + 1))
    oczekiwane_nieudane = {i for i, (_, _, udana) in enumerate(_WIERSZE_STATUSU, start=1) if not udana}
    nieudane_sql = {w[0] for w in conn.execute(f"SELECT id FROM dziennik_zdarzen WHERE {historia._NIEUDANA_SQL}")}
    udane_sql = {w[0] for w in conn.execute(f"SELECT id FROM dziennik_zdarzen WHERE NOT {historia._NIEUDANA_SQL}")}
    nieudane_py = {
        i for i, (operacja, dane_po, _) in enumerate(_WIERSZE_STATUSU, start=1) if not historia._udana(operacja, dane_po)
    }
    assert nieudane_sql == oczekiwane_nieudane
    assert nieudane_py == oczekiwane_nieudane
    assert udane_sql == wszystkie - oczekiwane_nieudane
