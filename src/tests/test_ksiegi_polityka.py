"""Polityka rachunkowości — decyzja dosypka do.

Macierz przypisuje do („Zakres stosowanych
uproszczeń `→ P1`"), która jest już scalona; dosypka wchodzi więc razem
z bo to zamknięcie roku jest pierwszą czynnością, która bez
polityki nie ma jak się odbyć. Cytat z 

    Rekomendacja: pakiet uproszczeń jednostki małej, zapisany JAWNIE w
    jednym miejscu jako wersjonowana „polityka rachunkowości" z datą
    obowiązywania — nie rozsiany po kodzie jako domyślne zachowania.
    […] Struktura do powtórzenia istnieje w repo i jest dobra —
    `profil_podatkowy` (`M/0026:392-426`) […]. Polityka rachunkowości ma
    być drugą taką tabelą.

Trzy rzeczy, których pilnują testy tego pliku:

* **Brak wartości domyślnych.** To jest cała treść uproszczenie
  wpisane przez program byłby rezygnacją z informacji, której nikt nie
  podjął. Test wchodzi ręcznym SQL-em, bo w Pythonie nie da się
  „zapomnieć" argumentu wymaganego przez sygnaturę.
* **Wersjonowanie datą, z domknięciem poprzedniej.** Nadpisanie wiersza
  odebrałoby zamkniętym okresom reguły, którymi je policzono — i
  zrobiłoby to bez śladu.
* **Odmowa zamiast wariantu domyślnego.** Dzień bez polityki jest
  odpowiedzią „nie ma", a nie „przyjmij typową".
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.ksiegi import polityka as ksiegi_polityka
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

PREFIKS_POZYCJI_POLITYKI = "kontrola:polityka-rowna:"

_START = date(2027, 1, 1)


def _zaloz_spolke(katalog: Path):
    return inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )


@pytest.fixture
def spolka(tmp_path: Path):
    wynik = _zaloz_spolke(tmp_path / "spolka")
    conn = db.polacz(wynik.sciezka_bazy)
    yield conn
    conn.close()


@pytest.fixture
def spolka_z_cfg(tmp_path: Path):
    """Ta sama spółka co `spolka`, z konfiguracją: `skrzynka_pracy` bierze `cfg`."""
    wynik = _zaloz_spolke(tmp_path / "spolka")
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    yield cfg, conn
    conn.close()


def _okres(conn, nazwa: str, od: date, do: date, podstawa: str | None = None) -> None:
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres obrotowy"),
        nazwa=nazwa,
        data_od=od,
        data_do=do,
        podstawa=podstawa,
    )


def _ustal(
    conn,
    *,
    od: date,
    uchwala: date,
    zalacznik: str = "5",
    amortyzacja: str = "wlasna",
    konto: str | None = None,
) -> int:
    return uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=od,
        uchwala_data=uchwala,
        uchwala_oznaczenie=f"Uchwała z {uchwala.isoformat()}",
        zalacznik_sprawozdania=zalacznik,  # type: ignore[arg-type]
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa=amortyzacja,  # type: ignore[arg-type],
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
        konto_emerytalne=konto,
    )


def _plan_z_kontem_emerytalnym(conn) -> None:
    """Plan kont wzorcowy i jedna analityka 405 — tylko ona jest w planie."""
    uslugi_ksiegi.zasiej_plan_kont(
        conn, kontekst=kontekst_testowy("plan kont"), obowiazuje_od=_START
    )
    uslugi_ksiegi.dodaj_konto(
        conn,
        kontekst=kontekst_testowy("plan kont"),
        numer="405.EMER",
        nazwa="Składki emerytalne",
        rodzaj="wynikowe",
        typ_salda="Wn",
        obowiazuje_od=_START,
    )


def test_polityka_zapisuje_pakiet_uproszczen_z_uchwala(spolka) -> None:
    """Zapisane jest to, z czego jednostka zrezygnowała — i na podstawie
    czyjej uchwały. Bez uchwały nie ma polityki."""
    conn = spolka
    _okres(conn, "2027", _START, date(2027, 12, 31))
    _ustal(conn, od=_START, uchwala=date(2026, 12, 15))

    polityka = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=date(2027, 6, 1))
    assert polityka is not None
    assert polityka.zalacznik_sprawozdania == "5"
    assert polityka.wariant_rzis == "porownawczy"
    assert polityka.obowiazuje_do is None
    assert polityka.uchwala_data == date(2026, 12, 15)
    assert polityka.prog_istotnosci_rmk == Decimal("500.00")

    zdania = polityka.uproszczenia
    assert any("odroczonego podatku" in z for z in zdania)
    assert any("przepływów pieniężnych" in z for z in zdania)


def test_brak_polityki_jest_odmowa_a_nie_wariantem_domyslnym(spolka) -> None:
    """Dzień bez polityki nie dostaje „typowego" zestawu uproszczeń."""
    conn = spolka
    assert uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=_START) is None
    with pytest.raises(KsiegiError) as blad:
        ksiegi_polityka.obowiazujaca(conn, _START)
    assert blad.value.kod == "ksiegi.polityka_nieustalona"
    assert "uchwał" in str(blad.value)


def test_nowa_polityka_domyka_poprzednia_zamiast_ja_nadpisac(spolka) -> None:
    """SEDNO WERSJONOWANIA. Okres już zamknięty ma zostać policzony
    regułami, które wtedy obowiązywały — więc poprzednia polityka
    zostaje w tabeli, domknięta dniem poprzedzającym."""
    conn = spolka
    _okres(conn, "2027", _START, date(2027, 12, 31))
    _okres(conn, "2028", date(2028, 1, 1), date(2028, 12, 31))
    pierwsza = _ustal(conn, od=_START, uchwala=date(2026, 12, 15))
    druga = _ustal(conn, od=date(2028, 1, 1), uchwala=date(2027, 12, 10), zalacznik="1")

    historia = uslugi_ksiegi.historia_polityki(conn)
    assert [p.id for p in historia] == [pierwsza, druga]
    assert historia[0].obowiazuje_do == date(2027, 12, 31)
    assert historia[1].obowiazuje_do is None

    # Dzień z roku 2027 nadal odpowiada polityką z 2027, mimo że w bazie
    # leży już nowsza.
    stara = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=date(2027, 12, 31))
    nowa = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=date(2028, 1, 1))
    assert stara is not None and nowa is not None
    assert stara.zalacznik_sprawozdania == "5"
    assert nowa.zalacznik_sprawozdania == "1"


def test_zmiana_od_poczatku_roku_przyjeta_z_uchwala_pozniejsza(spolka) -> None:
    """UoR art. 8 ust. 2: zmiana działa od pierwszego dnia roku obrotowego
    bez względu na datę decyzji, więc uchwała z 15.03.2028 dla roku od
    1.01.2028 jest ważna i wchodzi od początku roku."""
    conn = spolka
    _okres(conn, "2027", _START, date(2027, 12, 31))
    _okres(conn, "2028", date(2028, 1, 1), date(2028, 12, 31))
    _ustal(conn, od=_START, uchwala=date(2026, 12, 15))
    _ustal(conn, od=date(2028, 1, 1), uchwala=date(2028, 3, 15), zalacznik="1")

    polityka = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=date(2028, 1, 1))
    assert polityka is not None
    assert polityka.zalacznik_sprawozdania == "1"
    assert polityka.uchwala_data == date(2028, 3, 15)


def test_zmiana_od_srodka_roku_jest_odmowa(spolka) -> None:
    """Od 1.04.2028 zmiana nie jest przyjęta: to nie pierwszy dzień roku
    obrotowego, a uchwała z 15.03.2028 tego nie zmienia."""
    conn = spolka
    _okres(conn, "2027", _START, date(2027, 12, 31))
    _okres(conn, "2028", date(2028, 1, 1), date(2028, 12, 31))
    _ustal(conn, od=_START, uchwala=date(2026, 12, 15))
    with pytest.raises(ValueError) as blad:
        _ustal(conn, od=date(2028, 4, 1), uchwala=date(2028, 3, 15))
    assert "pierwszego dnia roku obrotowego" in str(blad.value)
    assert [p.obowiazuje_od for p in uslugi_ksiegi.historia_polityki(conn)] == [_START]


def test_rok_obrotowy_18_miesiecy_zmiana_tylko_od_jego_poczatku(spolka) -> None:
    """Rok obrotowy 1.07.2027 do 31.12.2028: zmiana od 1.07.2027 z uchwałą
    z 20.07.2027 przyjęta, od 1.01.2028 (środek roku) odmowa."""
    conn = spolka
    _okres(
        conn,
        "2027/2028",
        date(2027, 7, 1),
        date(2028, 12, 31),
        podstawa="pierwszy okres spółki po zmianie roku obrotowego",
    )
    _ustal(conn, od=date(2027, 7, 1), uchwala=date(2027, 7, 20))
    with pytest.raises(ValueError) as blad:
        _ustal(conn, od=date(2028, 1, 1), uchwala=date(2028, 2, 10))
    assert "pierwszego dnia roku obrotowego" in str(blad.value)


def test_brak_okresu_obrotowego_jest_odmowa(spolka) -> None:
    """Bez okresu nie wiadomo, czy dzień jest pierwszym dniem roku
    obrotowego, więc program nie zapisuje polityki."""
    conn = spolka
    with pytest.raises(ValueError) as blad:
        _ustal(conn, od=_START, uchwala=date(2026, 12, 15))
    assert "okresu obrotowego" in str(blad.value)


def test_zapis_rowna_podatkowej_jest_odmowa_w_uslugach(spolka) -> None:
    """Amortyzacja bilansowa równa podatkowej nie wchodzi do bazy ani
    przez usługę, ani przez CLI."""
    conn = spolka
    _okres(conn, "2027", _START, date(2027, 12, 31))
    with pytest.raises(ValueError) as blad:
        _ustal(conn, od=_START, uchwala=date(2026, 12, 15), amortyzacja="rowna_podatkowej")
    assert "UoR art. 32" in str(blad.value)
    assert uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=_START) is None


def test_cli_nie_przyjmuje_rowna_podatkowej() -> None:
    """Wybór wartości spoza listy kończy się odmową parsera, zanim cokolwiek
    dotknie bazy."""
    from eliczydlo.__main__ import main

    with pytest.raises(SystemExit) as blad:
        main(
            [
                "ksiegi", "polityka", "ustal",
                "--od", "2027-01-01", "--uchwala-data", "2026-12-15",
                "--uchwala", "Uchwała 1", "--zalacznik", "5", "--wariant", "porownawczy",
                "--odroczony-podatek", "pominiety",
                "--amortyzacja-bilansowa", "rowna_podatkowej",
                "--prog-istotnosci", "500", "--leasing", "podatkowy",
                "--przeplywy", "pominiety",
            ]
        )
    assert blad.value.code == 2


def test_trigger_odrzuca_zapis_rowna_podatkowej(spolka) -> None:
    """Wiersz z amortyzacją równą podatkowej nie wchodzi do tabeli nawet
    surowym SQL-em: pilnuje tego wyzwalacz z migracji 0170."""
    conn = spolka
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """
            INSERT INTO polityka_rachunkowosci (
                obowiazuje_od, uchwala_data, uchwala_oznaczenie,
                zalacznik_sprawozdania, wariant_rzis, odroczony_podatek,
                amortyzacja_bilansowa, prog_istotnosci_rmk, leasing,
                rachunek_przeplywow
            ) VALUES ('2027-01-01', '2026-12-15', 'Uchwała 1', '5',
                      'porownawczy', 'pominiety', 'rowna_podatkowej',
                      '500.00', 'podatkowy', 'pominiety')
            """
        )


def test_trigger_odrzuca_zmiane_kolumny_na_rowna_podatkowej(spolka) -> None:
    """UPDATE tej kolumny na wartość zakazaną też jest odrzucany."""
    conn = spolka
    _okres(conn, "2027", _START, date(2027, 12, 31))
    _ustal(conn, od=_START, uchwala=date(2026, 12, 15))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE polityka_rachunkowosci SET amortyzacja_bilansowa = 'rowna_podatkowej'"
        )
    conn.rollback()


def test_wiersz_sprzed_zakazu_zostaje_do_odczytu_i_daje_pozycje_skrzynki(spolka_z_cfg) -> None:
    """Wiersz zapisany przed migracją 0170 czyta się bez zmian, nowa polityka
    domyka go bez ruszania kolumny amortyzacji, a skrzynka pracy pokazuje pozycję
    dopóki ta polityka obowiązuje albo obowiązuje od przyszłości. Po dniu, w którym
    jej `obowiazuje_do` minęło, pozycja znika (zapytanie: `obowiazuje_do >= dzisiaj`)."""
    cfg, conn = spolka_z_cfg
    _okres(conn, "2027", _START, date(2027, 12, 31))
    _okres(conn, "2028", date(2028, 1, 1), date(2028, 12, 31))
    conn.execute("DROP TRIGGER trg_polityka_amortyzacja_nie_rowna_insert")
    cur = conn.execute(
        """
        INSERT INTO polityka_rachunkowosci (
            obowiazuje_od, uchwala_data, uchwala_oznaczenie,
            zalacznik_sprawozdania, wariant_rzis, odroczony_podatek,
            amortyzacja_bilansowa, prog_istotnosci_rmk, leasing,
            rachunek_przeplywow
        ) VALUES ('2027-01-01', '2026-12-15', 'Uchwała 1', '5',
                  'porownawczy', 'pominiety', 'rowna_podatkowej',
                  '500.00', 'podatkowy', 'pominiety')
        """
    )
    stary_id = int(cur.lastrowid or 0)
    conn.commit()

    _ustal(conn, od=date(2028, 1, 1), uchwala=date(2027, 12, 20), zalacznik="1")

    historia = uslugi_ksiegi.historia_polityki(conn)
    assert historia[0].amortyzacja_bilansowa == "rowna_podatkowej"
    assert historia[0].obowiazuje_do == date(2027, 12, 31)
    assert historia[1].amortyzacja_bilansowa == "wlasna"

    # Pozycję podaje `skrzynka_pracy` (ta sama funkcja, co okno, strona i CLI), nie funkcja prywatna.
    w_obowiazku = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 6, 1)).pozycje
    assert [p.identyfikator for p in w_obowiazku if p.identyfikator.startswith(PREFIKS_POZYCJI_POLITYKI)] == [
        f"{PREFIKS_POZYCJI_POLITYKI}{stary_id}"
    ]
    po_obowiazywaniu = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2028, 6, 1)).pozycje
    assert [p for p in po_obowiazywaniu if p.identyfikator.startswith(PREFIKS_POZYCJI_POLITYKI)] == []


#: Pięć kolumn NOT NULL bez wartości domyślnej (migracja 0036): każda musi być podana wprost.
_KOLUMNY_BEZ_DOMYSLNEJ = (
    "odroczony_podatek",
    "amortyzacja_bilansowa",
    "prog_istotnosci_rmk",
    "leasing",
    "rachunek_przeplywow",
)

_WARTOSCI_POLITYKI = {
    "obowiazuje_od": "2027-01-01",
    "uchwala_data": "2026-12-15",
    "uchwala_oznaczenie": "Uchwała 1",
    "zalacznik_sprawozdania": "5",
    "wariant_rzis": "porownawczy",
    "odroczony_podatek": "pominiety",
    "amortyzacja_bilansowa": "wlasna",
    "prog_istotnosci_rmk": "500.00",
    "leasing": "podatkowy",
    "rachunek_przeplywow": "pominiety",
}


def _wstaw_polityke(conn, kolumny: list[str]) -> None:
    sql = (
        f"INSERT INTO polityka_rachunkowosci ({', '.join(kolumny)}) "
        f"VALUES ({', '.join('?' for _ in kolumny)})"
    )
    conn.execute(sql, [_WARTOSCI_POLITYKI[k] for k in kolumny])


def test_pelny_wiersz_polityki_wchodzi(spolka) -> None:
    """Kontrola dla testów poniżej: pełny wiersz z tymi wartościami przechodzi,
    więc odmowa w każdym z nich wynika z jednej brakującej kolumny."""
    _wstaw_polityke(spolka, list(_WARTOSCI_POLITYKI))
    assert spolka.execute("SELECT COUNT(*) FROM polityka_rachunkowosci").fetchone()[0] == 1


@pytest.mark.parametrize("pominieta", _KOLUMNY_BEZ_DOMYSLNEJ)
def test_schemat_nie_ma_wartosci_domyslnych(spolka, pominieta: str) -> None:
    """SEDNO mierzone na schemacie, kolumna po kolumnie. Wiersz z pełnymi danymi, w którym
    brakuje dokładnie jednej z pięciu kolumn NOT NULL, nie wchodzi do tabeli, także ręcznym SQL-em.

    Gdyby ta kolumna miała `DEFAULT`, ten `INSERT` przeszedłby i zapisał jednostce rezygnację
    z informacji, której nikt nie podjął."""
    kolumny = [k for k in _WARTOSCI_POLITYKI if k != pominieta]
    with pytest.raises(sqlite3.IntegrityError):
        _wstaw_polityke(spolka, kolumny)
    assert spolka.execute("SELECT COUNT(*) FROM polityka_rachunkowosci").fetchone()[0] == 0


def test_dwie_polityki_otwarte_odbijaja_sie_o_schemat(spolka) -> None:
    """Dwie polityki obowiązujące tego samego dnia znaczą dwa różne
    sprawozdania za ten sam rok — pilnują tego indeks unikalności i
    wyzwalacz nakładania, nie warstwa usług."""
    conn = spolka
    _okres(conn, "2027", _START, date(2027, 12, 31))
    _ustal(conn, od=_START, uchwala=date(2026, 12, 15))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """
            INSERT INTO polityka_rachunkowosci (
                obowiazuje_od, uchwala_data, uchwala_oznaczenie,
                zalacznik_sprawozdania, wariant_rzis, odroczony_podatek,
                amortyzacja_bilansowa, prog_istotnosci_rmk, leasing,
                rachunek_przeplywow
            ) VALUES ('2027-06-01', '2027-05-01', 'Uchwała 2', '5',
                      'porownawczy', 'pominiety', 'wlasna',
                      '500.00', 'podatkowy', 'pominiety')
            """
        )


def test_pomylke_w_zalaczniku_poprawia_sie_zastapieniem_z_sladem(spolka) -> None:
    """Okres 2027 jeszcze niezamknięty: załącznik 5 wpisany przez pomyłkę
    zostaje ZASTĄPIONY załącznikiem 1 pod tym samym dniem. Nie powstaje druga
    polityka, poprzednia nie jest domykana, a w dzienniku zostaje jej treść
    w `dane_przed`."""
    conn = spolka
    _okres(conn, "2027", _START, date(2027, 12, 31))
    pierwsza = _ustal(conn, od=_START, uchwala=date(2026, 12, 15))
    druga = _ustal(conn, od=_START, uchwala=date(2026, 12, 15), zalacznik="1")

    assert druga == pierwsza
    historia = uslugi_ksiegi.historia_polityki(conn)
    assert [(p.id, p.zalacznik_sprawozdania, p.obowiazuje_do) for p in historia] == [
        (pierwsza, "1", None)
    ]
    wpisy = conn.execute(
        "SELECT operacja, dane_przed FROM dziennik_zdarzen "
        "WHERE encja = 'polityka_rachunkowosci' ORDER BY id"
    ).fetchall()
    assert [w[0] for w in wpisy] == [
        "ustalenie_polityki_rachunkowosci",
        "zastapienie_polityki_rachunkowosci",
    ]
    assert json.loads(wpisy[1][1])["zalacznik_sprawozdania"] == "5"


def test_brakujace_konto_emerytalne_uzupelnia_sie_zastapieniem(spolka) -> None:
    """Wiersz bez analityki emerytalnej (np. sprzed migracji 0174) nie blokuje
    już okresu: ten sam dzień dostaje politykę z kontem 405.EMER. Bez zastąpienia
    `ustal --od 2027-01-01` odmawiał, a sprawozdanie za 2027 nie mogło wyjść."""
    conn = spolka
    _okres(conn, "2027", _START, date(2027, 12, 31))
    _plan_z_kontem_emerytalnym(conn)
    _ustal(conn, od=_START, uchwala=date(2026, 12, 15))
    _ustal(conn, od=_START, uchwala=date(2026, 12, 15), konto="405.EMER")

    polityka = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=_START)
    assert polityka is not None
    assert polityka.konto_emerytalne == "405.EMER"
    assert len(uslugi_ksiegi.historia_polityki(conn)) == 1


def test_konto_emerytalne_spoza_planu_kont_odmawia(spolka) -> None:
    """Literówka w analityce (`405.EMRE` zamiast `405.EMER`) nie przechodzi.

    Sprawozdanie zrobiłoby z niej wiersz „w tym: emerytalne” o zerze, a kwota
    składki zniknęłaby po cichu (`_bez_zer`). Odmowa przy zapisie wskazuje błąd,
    zanim jakakolwiek kwota na to wpłynie."""
    conn = spolka
    _okres(conn, "2027", _START, date(2027, 12, 31))
    _plan_z_kontem_emerytalnym(conn)
    with pytest.raises(ValueError, match="nie ma w planie kont"):
        _ustal(conn, od=_START, uchwala=date(2026, 12, 15), konto="405.EMRE")
    assert uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=_START) is None


def test_nowa_polityka_przed_otwarta_dostaje_koniec_dniem_przed_nastepna(spolka) -> None:
    """Polityka 2027 jest już w bazie (otwarta), a okres 2026 nie ma jeszcze
    polityki. Dopisanie polityki od 1.01.2026 kończy ją 31.12.2026, bo następna
    zaczyna się 1.01.2027. Dzięki temu okres 2026 da się zamknąć, a przez to
    i 2027. Przed zmianą odmowa „nie wcześniej niż nowa”."""
    conn = spolka
    _okres(conn, "2027", _START, date(2027, 12, 31))
    _okres(conn, "2026", date(2026, 1, 1), date(2026, 12, 31))
    pozniejsza = _ustal(conn, od=_START, uchwala=date(2026, 12, 15))
    wczesniejsza = _ustal(
        conn, od=date(2026, 1, 1), uchwala=date(2025, 12, 15), zalacznik="1"
    )

    historia = uslugi_ksiegi.historia_polityki(conn)
    assert [(p.id, p.obowiazuje_od, p.obowiazuje_do) for p in historia] == [
        (wczesniejsza, date(2026, 1, 1), date(2026, 12, 31)),
        (pozniejsza, _START, None),
    ]
    dzien_2026 = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=date(2026, 6, 1))
    assert dzien_2026 is not None and dzien_2026.zalacznik_sprawozdania == "1"
