"""`uslugi.kpir.dane_zamkniec` i `uslugi.kpir.blokady_zamkniecia_miesiaca`
 — ekran „Rozliczenia > Zamknięcia" (makieta 13) nie ma dziś warstwy
usług, na której mógłby stanąć (audyt).

Obie funkcje są czystym odczytem: bez `kontekst`, bez wpisu w dzienniku —
ta sama granica co `uslugi.bank.eksportuj_wyciagi`/`uslugi.rejestr_vat
.eksportuj_sprzedaz`. `blokady_zamkniecia_miesiaca` nie liczy
blokad od nowa — deleguje do `uslugi.rozliczenie.stan_miesiaca`, tej
samej funkcji, na której stoi `waliduj_gotowosc_miesiaca` — testy tu
sprawdzają właśnie to dostrojenie, nie osobną logikę."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.core import config as core_config, db
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.conftest import NIP_TESTOWY


@pytest.fixture
def cfg_conn(tmp_path: Path):
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    yield cfg, conn
    conn.close()


def _wstaw_fakture_niekompletna(conn, *, numer: str = "FV/2026/1") -> None:
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef
        ) VALUES (?, 2026, 1, '2026-08-10', '2026-08-10', ?, '1112223344',
                  'Odbiorca Testowy', 'ul. Testowa 1', 'vat', '1000', '230', '1230',
                  'przyjeta', '1234567890-20260810-ABCDEF123456-A1')
        """,
        (numer, NIP_TESTOWY),
    )
    conn.commit()


# --- blokady_zamkniecia_miesiaca ---


def test_blokady_puste_gdy_stan_miesiaca_nie_ma_blokad(cfg_conn):
    cfg, conn = cfg_conn
    assert uslugi_kpir.blokady_zamkniecia_miesiaca(cfg, conn, "2026-08") == ()


def test_blokady_zwraca_opisy_problemow_blokujacych(cfg_conn):
    cfg, conn = cfg_conn
    _wstaw_fakture_niekompletna(conn)

    blokady = uslugi_kpir.blokady_zamkniecia_miesiaca(cfg, conn, "2026-08")

    assert len(blokady) == 1
    assert "Faktura sprzedaży bez" in blokady[0]


def test_blokady_filtruje_dokladnie_na_blokuje_zamkniecie_nie_na_blokuje_wysylke(cfg_conn):
    """Różnicujący test na flagę: `duplikat_dokumentu` ma
    `blokuje_zamkniecie=True, blokuje_wysylke=False`
    (`uslugi/rozliczenie.py`, `_problemy_dokumenty`) — jeśli funkcja
    filtrowałaby po `blokuje_wysylke` zamiast po `blokuje_zamkniecie`,
    ten problem zniknąłby z wyniku."""
    cfg, conn = cfg_conn
    for i, encja_id in ((1, 101), (2, 102)):
        conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip,
                                  data_dokumentu, hash_sha256, sciezka, zrodlo,
                                  encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'F/1', '1112223344', '2026-08-15', ?, ?,
                    'recznie', 'faktura_zakupu', ?)
            """,
            (f"hash-dup-{i}", f"plik-dup-{i}.pdf", encja_id),
        )
    conn.commit()

    blokady = uslugi_kpir.blokady_zamkniecia_miesiaca(cfg, conn, "2026-08")

    assert len(blokady) == 1
    assert "mogą być jednym" in blokady[0]


def test_blokady_dostraja_sie_do_stan_miesiaca_nie_duplikuje(cfg_conn):
    """Sedno punkt 1: to samo źródło co `waliguj_gotowosc_miesiaca`
    (przez `stan_miesiaca`) — treść blokady musi być identyczna z opisem
    `Problem`, nie przeredagowana niezależnie."""
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    cfg, conn = cfg_conn
    _wstaw_fakture_niekompletna(conn)

    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, "2026-08")
    oczekiwane = tuple(p.opis for p in stan.problemy if p.blokuje_zamkniecie)

    assert uslugi_kpir.blokady_zamkniecia_miesiaca(cfg, conn, "2026-08") == oczekiwane


# --- dane_zamkniec ---


def test_dane_zamkniec_zakres_miesiecy_od_daty_rozpoczecia(cfg_conn):
    """`cfg.data_rozpoczecia` = 2026-07-14 -> miesiące od lipca (7) do
    grudnia (12), sześć wierszy — nie wszystkie dwanaście."""
    cfg, conn = cfg_conn
    dane = uslugi_kpir.dane_zamkniec(cfg, conn, 2026)

    assert [w.okres for w in dane.miesiace] == [f"2026-{m:02d}" for m in range(7, 13)]
    assert all(w.poziom == "miesiac" for w in dane.miesiace)
    assert dane.rok == 2026


def test_dane_zamkniec_miesiac_bez_wpisow_ma_zera_nie_brak(cfg_conn):
    cfg, conn = cfg_conn
    dane = uslugi_kpir.dane_zamkniec(cfg, conn, 2026)
    sierpien = next(w for w in dane.miesiace if w.okres == "2026-08")

    assert sierpien.zamkniety is False
    assert sierpien.zamknieto_ts is None
    assert sierpien.przychody == 0
    assert sierpien.koszty == 0
    assert sierpien.suma_kontrolna is None
    assert sierpien.wersja_regul is None
    assert sierpien.liczba_wpisow is None


def test_dane_zamkniec_rok_niezamkniety(cfg_conn):
    cfg, conn = cfg_conn
    dane = uslugi_kpir.dane_zamkniec(cfg, conn, 2026)

    assert dane.rok_zamkniecie.poziom == "rok"
    assert dane.rok_zamkniecie.okres == "2026"
    assert dane.rok_zamkniecie.zamkniety is False
    assert dane.rok_zamkniecie.zamknieto_ts is None
    assert dane.rok_zamkniecie.wersja_regul is None
    assert dane.rok_zamkniecie.liczba_wpisow is None


def test_dane_zamkniec_wczesniejszy_rok_pusta_lista_miesiecy(cfg_conn):
    """`data_rozpoczecia` jest w 2026 — rok 2025 nie ma ani jednego
    miesiąca do pokazania."""
    cfg, conn = cfg_conn
    dane = uslugi_kpir.dane_zamkniec(cfg, conn, 2025)

    assert dane.miesiace == ()
    assert dane.rok == 2025


def test_dane_zamkniec_zamkniety_miesiac_ma_zamknieto_ts_i_wersje_regul(cfg_conn):
    """Zamknięcie prawdziwym poleceniem domenowym (nie ręczny INSERT) —
    dowód, że `dane_zamkniec` czyta te same kolumny, które
    `kpir.zamkniecie.zamknij_miesiac` naprawdę zapisuje."""
    from datetime import date as _date
    from decimal import Decimal

    from tests.conftest import kontekst_testowy, oznacz_podmiot

    cfg, conn = cfg_conn
    oznacz_podmiot(conn)
    kontekst = kontekst_testowy()
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        rok=2026,
        data_spisu=_date(2026, 7, 14),
        wartosc=Decimal("0"),
    )
    uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, "2026-07", kontekst=kontekst)

    dane = uslugi_kpir.dane_zamkniec(cfg, conn, 2026)
    lipiec = next(w for w in dane.miesiace if w.okres == "2026-07")

    assert lipiec.zamkniety is True
    assert lipiec.zamknieto_ts is not None
    assert lipiec.suma_kontrolna is not None
    assert lipiec.wersja_regul is not None
    assert lipiec.liczba_wpisow == 1


def test_dane_zamkniec_blokady_biezacego_miesiaca_reeksportuje_blokady_funkcje(cfg_conn, monkeypatch):
    """`blokady_biezacego_miesiaca` musi wołać `blokady_zamkniecia_miesiaca`
    dla miesiąca DZISIEJSZEGO, nie liczyć nic sama — dowód przez
    monkeypatch: podmieniona funkcja musi zostać wywołana."""
    cfg, conn = cfg_conn
    from datetime import date as _date

    wywolania: list[tuple] = []

    def _falszywe_blokady(cfg_arg, conn_arg, okres_arg):
        wywolania.append((cfg_arg, conn_arg, okres_arg))
        return ("blokada testowa",)

    monkeypatch.setattr(uslugi_kpir, "blokady_zamkniecia_miesiaca", _falszywe_blokady)

    rok_dzisiaj = _date.today().year
    dane = uslugi_kpir.dane_zamkniec(cfg, conn, rok_dzisiaj)

    assert len(wywolania) == 1
    assert wywolania[0][2] == _date.today().strftime("%Y-%m")
    assert dane.blokady_biezacego_miesiaca == ("blokada testowa",)
