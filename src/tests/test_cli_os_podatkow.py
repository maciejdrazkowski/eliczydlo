"""`podatki os-progi` z wiersza poleceń — jedna z trzech dróg tego samego
widoku (CLI woła funkcję domenową WPROST, okno i strona przez adapter
`klienci.polecenia.pobierz_os_podatkow`).

Test jedzie przez `main(argv)` z piaskownicą configu, wzorem
`test_cli_podatki_wplata_vat.py`. Każdy test podaje `--na-dzien` jawnie —
wynik ma być odtworzalny „na dzień", niezależny od zegara maszyny.

Rachunek ręczny: trzy zamknięte miesiące po 20 000 zł dochodu → 60 000 z
progu 120 000 zł (art. 27 ust. 1), tempo 20 000/mies., przekroczenie przy
równym tempie w miesiącu siódmym (2026-07)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv
from tests.stare_fikstury import NIP_TESTOWY, zasiej_zbieg_tytulow
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _zasiej_rok_2026(repo: Path, *, sprzedaz_vat_miesiecznie: str | None = None) -> None:
    """Trzy zamknięte miesiące po 20 000 zł (skala, zwolniony VAT) w bazie
    z piaskownicy — zapis bez CLI, żeby test brał wydruk z CLI w całości.
    Przy `sprzedaz_vat_miesiecznie` każdy z tych miesięcy dostaje jeszcze fakturę
    sprzedaży netto w tej kwocie, żeby rzut VAT miał zużycie z rejestru."""
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="skala",
            status_vat="zwolniony",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="2213",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Testowo",
        )
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
        )
        for numer in range(1, 4):
            miesiac = f"2026-{numer:02d}"
            lp = conn.execute(
                "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (2026,)
            ).fetchone()[0]
            conn.execute(
                """
                INSERT INTO kpir_wpis (
                    rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa,
                    kol7_adres, kol8_opis, kol9_wartosc_sprzedanych_towarow,
                    kol10_pozostale_przychody, kol11_razem_przychod,
                    kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
                    kol14_wynagrodzenia, kol15_pozostale_wydatki,
                    kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi,
                    zrodlo_typ, miesiac_zamkniety
                ) VALUES (?, ?, ?, ?, 'RECZNY/1', 'Kontrahent', 'ul. Testowa 2',
                          'wpis testowy', 0, 20000, 20000, 0, 0, 0, 0, 0, 0, 0, '',
                          'dowod_wewnetrzny', 0)
                """,
                (2026, lp, miesiac, f"{miesiac}-15"),
            )
            if sprzedaz_vat_miesiecznie is not None:
                faktura_id = _dodaj_fakture_sprzedazy(
                    conn,
                    numer=f"FV/2026/{numer}",
                    data=f"{miesiac}-05",
                    pozycje=(
                        (
                            "23",
                            sprzedaz_vat_miesiecznie,
                            str(
                                (Decimal(sprzedaz_vat_miesiecznie) * Decimal("0.23")).quantize(
                                    Decimal("0.01")
                                )
                            ),
                        ),
                    ),
                )
                rv.zasilanie_sprzedaz(conn, faktura_id)
            zamkniecie.zamknij_miesiac(conn, miesiac)
        conn.commit()
    finally:
        conn.close()


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def test_os_progi_pokazuje_progi_i_terminy(repo, capsys):
    _zasiej_rok_2026(repo)

    kod = _uruchom(
        repo, "podatki", "os-progi", "--rok", "2026", "--na-dzien", "2026-04-10"
    )

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "Oś podatków i progów na 2026-04-10" in wydruk
    assert "forma opodatkowania (wg profilu na 1.12.2026): skala; zamknięte miesiące księgi: 3" in wydruk
    assert "Próg skali podatkowej — przed progiem" in wydruk
    assert "60000,00 z 120000,00 zł" in wydruk
    assert "tempo: 20000,00 zł na zamknięty miesiąc" in wydruk
    assert "2026-07" in wydruk  # miesiąc przekroczenia przy równym tempie
    assert "Danina solidarnościowa — przed progiem wg księgi" in wydruk
    assert "zastrzeżenie: Dolne oszacowanie" in wydruk
    assert "Terminy z terminarza programu do 31.12.2026:" in wydruk
    assert "RÓWNEGO tempa" in wydruk  # założenie pokazane wprost
    # Zwolniony VAT bez sprzedaży ma tempo 0,00, więc rzut na koniec roku to 0,00 zł i
    # żadnego przekroczenia (próg 240 000 nie spada).
    assert "prognoza końca roku przy tym tempie: 0,00 zł" in wydruk
    assert "Limit zwolnienia z VAT (art. 113) — przed progiem" in wydruk


def test_os_progi_vat_z_niezerowa_sprzedaza_pokazuje_rzut(repo, capsys):
    # Trzy zamknięte miesiące po 10 000 zł netto sprzedaży: zużycie VAT 30 000, tempo 10 000,
    # rzut na koniec roku 30 000 + 10 000 × 9 = 120 000 zł. Wartość inna niż prognoza skali
    # (240 000), więc linia trafia wyłącznie w VAT.
    _zasiej_rok_2026(repo, sprzedaz_vat_miesiecznie="10000.00")

    kod = _uruchom(
        repo, "podatki", "os-progi", "--rok", "2026", "--na-dzien", "2026-04-10"
    )

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "prognoza końca roku przy tym tempie: 120000,00 zł" in wydruk


def test_os_progi_rok_2028_to_nieznane_z_powodem(repo, capsys):
    """Brak stawek i reguł na 2028: wydruk pokazuje „nieznany" z powodem
    (skąd wziąć liczbę), a kod wyjścia zostaje zerowy — to przeczytany
    raport, nie odmowa policzenia tego, co policzalne."""
    _zasiej_rok_2026(repo)

    kod = _uruchom(
        repo, "podatki", "os-progi", "--rok", "2028", "--na-dzien", "2026-04-10"
    )

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert wydruk.count("— nieznany") == 3  # skala, danina, VAT
    assert "— nie dotyczy" in wydruk  # zdrowotna: najpierw forma (skala), potem brak wartości
    assert "Brak zakodowanych stawek podatkowych dla roku 2028" in wydruk


def test_os_progi_zla_data_to_odmowa_bez_sladu_liczb(repo, capsys):
    _zasiej_rok_2026(repo)

    kod = _uruchom(
        repo, "podatki", "os-progi", "--rok", "2026", "--na-dzien", "jutro"
    )

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD" in wydruk
    assert "Próg skali podatkowej" not in wydruk


def test_os_progi_spolka_odmawia_bledem_i_kodem_1(repo, capsys):
    # Spółka prowadzi księgi handlowe, nie KPiR: oś odmawia (RuntimeError z bramy
    # KPiR), CLI wypisuje BŁĄD i zwraca 1, a żadnej kwoty progu nie drukuje.
    konfiguracja = repo / "config.toml"
    konfiguracja.write_text(
        konfiguracja.read_text(encoding="utf-8").replace('forma_prawna = "jdg"', 'forma_prawna = "sp_zoo"'),
        encoding="utf-8",
    )

    kod = _uruchom(repo, "podatki", "os-progi", "--rok", "2026", "--na-dzien", "2026-12-07")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD: " in wydruk
    assert "Próg skali podatkowej" not in wydruk


def test_os_progi_bez_na_dzien_uzywa_dzisiejszego_dnia(repo, capsys):
    _zasiej_rok_2026(repo)

    kod = _uruchom(repo, "podatki", "os-progi", "--rok", "2026")

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert date.today().isoformat() in wydruk
