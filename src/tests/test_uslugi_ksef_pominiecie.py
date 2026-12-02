"""Testy decyzji „nie księguję tej faktury zakupu" (migracja 0039,
`uslugi.ksef.pomin_fakture_zakupu` / `cofnij_pominiecie`).

Każdy test dowodzi skutku ZAOBSERWOWANEGO NIEZALEŻNIE — wiersz w bazie,
wpis w `dziennik_zdarzen`, kolumna w pliku CSV, zniknięcie problemu ze
`stan_miesiaca` — nigdy napisu zwróconego przez samą testowaną funkcję
(reguła 3 AGENTS.md: status to deklaracja, nie dowód).
"""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import kontekst_testowy, oznacz_podmiot

_OKRES = "2026-08"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _wstaw_fakture_zakupu(
    conn,
    *,
    faktura_id: int = 1,
    status_ksiegowania: str = "niezaksiegowana",
    data_wystawienia: str = "2026-08-14",
) -> int:
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            status_walidacji_xsd, status_ksiegowania
        ) VALUES (?, ?, ?, '1112223344', 'Dostawca Testowy', '1122003017',
                  ?, ?, ?, ?, '1000.00', '230.00', '1230.00', 'PLN', 'x.xml',
                  'ok', ?)
        """,
        (
            faktura_id,
            f"KSEF-ZAKUP-{faktura_id}",
            f"FV/{faktura_id}/2026",
            data_wystawienia,
            data_wystawienia,
            data_wystawienia,
            data_wystawienia,
            status_ksiegowania,
        ),
    )
    conn.commit()
    return faktura_id


def _kody_problemow(conn, cfg) -> list[str]:
    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, _OKRES)
    return [p.kod for p in stan.problemy]


def _blokady_zamkniecia(conn, cfg) -> list[str]:
    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, _OKRES)
    return [p.kod for p in stan.problemy if p.blokuje_zamkniecie]


def test_pominiecie_zdejmuje_blokade_zamkniecia(conn, cfg):
    """Sedno zadania. PRZED: faktura blokuje. PO: nie blokuje — i to
    odczytane ze `stan_miesiaca`, czyli od strony ODBIORCY blokady, nie
    z wartości zwróconej przez `pomin_fakture_zakupu`."""
    faktura_id = _wstaw_fakture_zakupu(conn)
    assert "zakup_niezaksiegowany" in _blokady_zamkniecia(conn, cfg)

    uslugi_ksef.pomin_fakture_zakupu(
        cfg,
        conn,
        faktura_id,
        powod="decyzja użytkownika",
        kontekst=kontekst_testowy(),
    )

    assert "zakup_niezaksiegowany" not in _blokady_zamkniecia(conn, cfg)


def test_pominiecie_zostawia_pozycje_informacyjna_z_powodem(conn, cfg):
    """Blokada znika, ale decyzja NIE znika z ekranu. Cichy miesiąc bez
    śladu byłby ukryciem decyzji przed tym, kto ją podjął.

    Zdanie w `opis` jest SAMODZIELNE — ekran czyta je wprost i nie
    skleja z niczym. Licznik („Pominięte (nieblokujące): N") jest
    nagłówkiem listy, nie częścią zdania o pojedynczej fakturze; jego
    obecność mierzy `test_cli_ksef_pominiecie.py`."""
    faktura_id = _wstaw_fakture_zakupu(conn)
    uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, faktura_id, powod="wydatek prywatny", kontekst=kontekst_testowy()
    )

    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, _OKRES)
    pominiete = [p for p in stan.problemy if p.kod == "zakup_pominiety"]
    assert len(pominiete) == 1
    pozycja = pominiete[0]
    assert pozycja.blokuje_zamkniecie is False
    assert pozycja.blokuje_wysylke is False
    assert "FV/1/2026" in pozycja.opis
    assert "wydatek prywatny" in pozycja.opis
    assert "cofnij-pominiecie" in pozycja.rozwiazanie


def test_pusty_powod_odrzucony_bez_zapisu(conn, cfg):
    """Reguła 5: program nie zgaduje. Sam biały znak też nie jest
    powodem — i nic nie zostaje w bazie po odmowie."""
    faktura_id = _wstaw_fakture_zakupu(conn)
    for powod in ("", "   ", "\t\n"):
        with pytest.raises(uslugi_ksef.PominiecieFakturyZakupuError):
            uslugi_ksef.pomin_fakture_zakupu(
                cfg, conn, faktura_id, powod=powod, kontekst=kontekst_testowy()
            )
    assert (
        conn.execute("SELECT COUNT(*) FROM pominiecie_faktury_zakupu").fetchone()[0] == 0
    )


def test_faktura_zaksiegowana_daje_odmowe_nie_cichy_zapis(conn, cfg):
    """Faktura w księdze jest elementem KPiR — pominięcie jej teraz nie
    usunęłoby wpisu, więc program ODMAWIA zamiast zapisać dwa sprzeczne
    zdania o tej samej fakturze."""
    faktura_id = _wstaw_fakture_zakupu(conn, status_ksiegowania="zaksiegowana")

    with pytest.raises(uslugi_ksef.PominiecieFakturyZakupuError) as wyjatek:
        uslugi_ksef.pomin_fakture_zakupu(
            cfg, conn, faktura_id, powod="pomyłka", kontekst=kontekst_testowy()
        )
    assert "zaksięgowana" in str(wyjatek.value)
    assert (
        conn.execute("SELECT COUNT(*) FROM pominiecie_faktury_zakupu").fetchone()[0] == 0
    )


def test_zamkniety_miesiac_odmawia_obu_kierunkow(conn, cfg):
    """Symetria. Pominięcie i cofnięcie
    pominięcia są po zamknięciu miesiąca jednakowo zablokowane —
    inaczej zamykanie miesiąca stałoby się sposobem na odkręcanie
    decyzji."""
    faktura_id = _wstaw_fakture_zakupu(conn)
    uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, faktura_id, powod="decyzja", kontekst=kontekst_testowy()
    )
    druga_id = _wstaw_fakture_zakupu(conn, faktura_id=2)
    kpir_zamkniecie.zamknij_miesiac(conn, _OKRES)
    conn.commit()

    with pytest.raises(uslugi_ksef.PominiecieFakturyZakupuError) as pomin:
        uslugi_ksef.pomin_fakture_zakupu(
            cfg, conn, druga_id, powod="po zamknięciu", kontekst=kontekst_testowy()
        )
    assert "zamknięty" in str(pomin.value)

    with pytest.raises(uslugi_ksef.PominiecieFakturyZakupuError) as cofnij:
        uslugi_ksef.cofnij_pominiecie(
            cfg, conn, faktura_id, kontekst=kontekst_testowy()
        )
    assert "zamknięty" in str(cofnij.value)


def test_cofniecie_przywraca_blokade(conn, cfg):
    faktura_id = _wstaw_fakture_zakupu(conn)
    uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, faktura_id, powod="decyzja", kontekst=kontekst_testowy()
    )
    assert "zakup_niezaksiegowany" not in _blokady_zamkniecia(conn, cfg)

    uslugi_ksef.cofnij_pominiecie(cfg, conn, faktura_id, kontekst=kontekst_testowy())

    assert "zakup_niezaksiegowany" in _blokady_zamkniecia(conn, cfg)
    assert "zakup_pominiety" not in _kody_problemow(conn, cfg)
    assert (
        conn.execute("SELECT COUNT(*) FROM pominiecie_faktury_zakupu").fetchone()[0] == 0
    )


def test_cofniecie_bez_pominiecia_odmawia(conn, cfg):
    """„Cofnięto" wypisane o fakturze, która nigdy nie była pominięta,
    byłoby deklaracją bez zdarzenia."""
    faktura_id = _wstaw_fakture_zakupu(conn)
    with pytest.raises(uslugi_ksef.PominiecieFakturyZakupuError) as wyjatek:
        uslugi_ksef.cofnij_pominiecie(cfg, conn, faktura_id, kontekst=kontekst_testowy())
    assert "nie jest pominięta" in str(wyjatek.value)


def test_obie_operacje_zostawiaja_wpis_w_dzienniku(conn, cfg):
    """Asercja na WIERSZ W TABELI, nie na napis wypisany na ekranie."""
    faktura_id = _wstaw_fakture_zakupu(conn)
    uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, faktura_id, powod="wydatek prywatny", kontekst=kontekst_testowy()
    )
    uslugi_ksef.cofnij_pominiecie(cfg, conn, faktura_id, kontekst=kontekst_testowy())

    operacje = [
        (w[0], w[1])
        for w in conn.execute(
            "SELECT operacja, dane_po FROM dziennik_zdarzen "
            "WHERE encja = 'pominiecie_faktury_zakupu' ORDER BY id"
        ).fetchall()
    ]
    assert [o for o, _ in operacje] == [
        "faktura_zakupu_pominieta",
        "faktura_zakupu_pominiecie_cofniete",
    ]
    assert "wydatek prywatny" in (operacje[0][1] or "")


def test_drugie_pominiecie_nadpisuje_powod_i_wskazuje_wlasny_wiersz(conn, cfg):
    """Ścieżka `ON CONFLICT DO UPDATE` — zmiana powodu, dotąd bez testu.

    Dwa dowody naraz, oba SELECT-em, nie z wartości zwróconej:

    1. `encja_id` drugiego wpisu dziennika wskazuje WIERSZ POMINIĘCIA tej
       faktury. `kursor.lastrowid` po `ON CONFLICT DO UPDATE` nie zwraca
       go wcale — nie powstaje żaden nowy wiersz, więc `lastrowid` niesie
       rowid ostatniego udanego INSERT-u na TYM POŁĄCZENIU, czyli wiersz
       `dziennik_zdarzen` z pierwszego pominięcia. `wpisy_encji` po
       takim `encja_id` gubiłoby historię tej faktury.
    2. `dane_przed` drugiego wpisu niesie STARY powód. Bez niego w
       dzienniku zostałby wyłącznie skutek zmiany decyzji, bez tego, co
       ta zmiana zastąpiła.
    """
    pierwsza_id = _wstaw_fakture_zakupu(conn, faktura_id=1)
    druga_id = _wstaw_fakture_zakupu(conn, faktura_id=2)
    # Decyzja o CUDZEJ fakturze i jej cofnięcie — po to, żeby numeracja
    # `pominiecie_faktury_zakupu` i `dziennik_zdarzen` się ROZJECHAŁA.
    # Bez tego obie rosną krok w krok (jeden wpis dziennika na jedno
    # pominięcie), obcy rowid trafiałby przypadkiem w prawidłowy i test
    # przepuściłby `lastrowid`. Tu cofnięcie dokłada wpis dziennika, a
    # wiersz pominięcia kasuje.
    uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, druga_id, powod="inna faktura", kontekst=kontekst_testowy()
    )
    uslugi_ksef.cofnij_pominiecie(cfg, conn, druga_id, kontekst=kontekst_testowy())

    uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, pierwsza_id, powod="wydatek prywatny", kontekst=kontekst_testowy()
    )
    uslugi_ksef.pomin_fakture_zakupu(
        cfg,
        conn,
        pierwsza_id,
        powod="pomyłka w kwalifikacji, jednak firmowy sprzęt",
        kontekst=kontekst_testowy(),
    )

    # Nadpisanie, nie drugi wiersz.
    wiersze = conn.execute(
        "SELECT id, powod FROM pominiecie_faktury_zakupu "
        "WHERE faktura_zakupu_id = ?",
        (pierwsza_id,),
    ).fetchall()
    assert len(wiersze) == 1
    wiersz_id, powod = wiersze[0]
    assert powod == "pomyłka w kwalifikacji, jednak firmowy sprzęt"

    wpisy = conn.execute(
        "SELECT encja_id, dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'faktura_zakupu_pominieta' "
        "  AND dane_po LIKE '%FV/1/2026%' ORDER BY id"
    ).fetchall()
    assert len(wpisy) == 2
    assert wpisy[1][0] == wiersz_id
    assert wpisy[0][1] is None
    assert "wydatek prywatny" in (wpisy[1][1] or "")
    assert "pomyłka w kwalifikacji" in (wpisy[1][2] or "")


def _atrapa_eksportu_rzucajaca(monkeypatch) -> None:
    """Podmienia regenerację CSV na `OSError` — katalog tylko do odczytu,
    dysk pełny, plik trzymany przez inny program."""
    from eliczydlo.ksef import pull as ksef_pull

    def wybuch(cfg, conn):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(ksef_pull, "eksportuj_csv", wybuch)


def test_nieudany_eksport_po_pominieciu_zostawia_slad_i_nazywa_rozjazd(
    conn, cfg, monkeypatch
):
    """Eksport idzie PO commicie — błąd zapisu pliku zostawia rozjazd:
    decyzja jest w bazie, CSV pokazuje stan sprzed niej. Dotąd wychodził
    `OSError`-em, którego handler CLI nie łapie, i nie zostawiał ANI
    JEDNEGO wiersza mówiącego, że rozjazd zaistniał."""
    faktura_id = _wstaw_fakture_zakupu(conn)
    _atrapa_eksportu_rzucajaca(monkeypatch)

    with pytest.raises(uslugi_ksef.EksportPoDecyzjiError) as wyjatek:
        uslugi_ksef.pomin_fakture_zakupu(
            cfg, conn, faktura_id, powod="wydatek prywatny", kontekst=kontekst_testowy()
        )

    # Decyzja ZOSTAŁA — commit był przed eksportem, nic się nie wycofuje.
    assert (
        conn.execute("SELECT COUNT(*) FROM pominiecie_faktury_zakupu").fetchone()[0] == 1
    )
    # Rozjazd ma własny wiersz w dzienniku, nie tylko napis w wyjątku.
    (wpis,) = conn.execute(
        "SELECT encja_id, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'eksport_faktur_zakupu_nieudany'"
    ).fetchall()
    assert wpis[0] == faktura_id
    assert "faktury-zakup.csv" in (wpis[1] or "")
    assert "Permission denied" in (wpis[1] or "")
    # Komunikat nazywa rozjazd i podaje drogę wyjścia.
    komunikat = str(wyjatek.value)
    assert "NIE został odświeżony" in komunikat
    assert "ksef pull" in komunikat
    # Dziedziczy z klasy, którą handlery CLI już łapią — kod 1, nie traceback.
    assert isinstance(wyjatek.value, uslugi_ksef.PominiecieFakturyZakupuError)


def test_nieudany_eksport_po_cofnieciu_zostawia_slad(conn, cfg, monkeypatch):
    """Drugie miejsce wołania eksportu — droga powrotna. Ten sam rozjazd
    i ten sam ślad; bez własnego testu gałąź `cofnij_pominiecie` mogłaby
    zostać przy gołym `eksportuj_csv`."""
    faktura_id = _wstaw_fakture_zakupu(conn)
    uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, faktura_id, powod="wydatek prywatny", kontekst=kontekst_testowy()
    )
    _atrapa_eksportu_rzucajaca(monkeypatch)

    with pytest.raises(uslugi_ksef.EksportPoDecyzjiError):
        uslugi_ksef.cofnij_pominiecie(cfg, conn, faktura_id, kontekst=kontekst_testowy())

    # Cofnięcie ZOSTAŁO w bazie.
    assert (
        conn.execute("SELECT COUNT(*) FROM pominiecie_faktury_zakupu").fetchone()[0] == 0
    )
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen "
            "WHERE operacja = 'eksport_faktur_zakupu_nieudany'"
        ).fetchone()[0]
        == 1
    )


def test_eksport_csv_niesie_decyzje_poza_baze(conn, cfg):
    """Odpowiedź dla urzędu ma istnieć POZA plikiem `.db` — w pliku,
    który idzie do gita."""
    faktura_id = _wstaw_fakture_zakupu(conn)
    sciezka = uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, faktura_id, powod="wydatek prywatny", kontekst=kontekst_testowy()
    )

    with sciezka.open(encoding="utf-8", newline="") as plik:
        wiersze = list(csv.DictReader(plik))
    assert len(wiersze) == 1
    assert wiersze[0]["pominieta"] == "tak"
    assert wiersze[0]["powod_pominiecia"] == "wydatek prywatny"
    assert wiersze[0]["data_pominiecia"] != ""

    sciezka = uslugi_ksef.cofnij_pominiecie(
        cfg, conn, faktura_id, kontekst=kontekst_testowy()
    )
    with sciezka.open(encoding="utf-8", newline="") as plik:
        wiersze = list(csv.DictReader(plik))
    assert wiersze[0]["pominieta"] == "nie"
    assert wiersze[0]["powod_pominiecia"] == ""
    assert wiersze[0]["data_pominiecia"] == ""


def test_ksiegowanie_pominietej_odmawia_ze_wskazaniem_drogi(conn, cfg):
    """Kierunek odwrotny. Bez tej bramki
    `kpir zaksieguj zakup` zaksięgowałby fakturę pominiętą normalnie,
    zostawiając w bazie dwa sprzeczne zdania o niej naraz."""
    faktura_id = _wstaw_fakture_zakupu(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, 2026, date(2026, 1, 1), Decimal("0"))
    uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, faktura_id, powod="wydatek prywatny", kontekst=kontekst_testowy()
    )

    with pytest.raises(kpir_model.FakturaZakupuPominietaError) as wyjatek:
        kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac=_OKRES)
    komunikat = str(wyjatek.value)
    assert "wydatek prywatny" in komunikat
    assert "ksef cofnij-pominiecie" in komunikat
    # Nic nie weszło do księgi.
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
        ).fetchone()[0]
        == 0
    )
