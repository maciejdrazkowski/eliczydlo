"""`bank propozycje zatwierdz --skladka`, `bank propozycje cofnij` i
`bank salda rozstrzygnij` z wiersza poleceń (uwagi 1 i 7 kontroli 2).

Ten sam drut co u właściciela: przez `main(argv)`. Skutek sprawdzany w bazie
(`wplata`, `bank_propozycja_decyzja`, rozjazdy sald), nie tylko w wydruku."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bank import salda as bank_salda
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki import mikrorachunek, wplaty
from eliczydlo.uslugi import bank as uslugi_bank
from tests.conftest import NIP_TESTOWY
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje
from tests.test_bank_salda import _zaladuj_wyciag

_IBAN = "PL61109010140000071219812874"
#: Rachunek składkowy ZUS z configu (w postaci z spacjami) i te same cyfry w pozycji wyciągu.
_NRS_CONFIG = "61 1090 1014 0000 0712 1981 2874"
_NRS_CYFRY = "61109010140000071219812874"
_MIKRO = mikrorachunek.numer(NIP_TESTOWY)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        f'[zus]\nrachunek_skladkowy = "{_NRS_CONFIG}"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _polacz(repo: Path):
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    return db.polacz(cfg.sciezka("baza_danych"))


def _bootstrap(repo: Path) -> None:
    """Zakłada bazę tą samą drogą co CLI, zanim cokolwiek zostanie dopisane."""
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN) == 0


def _przygotuj_podatek(repo: Path) -> int:
    _bootstrap(repo)
    conn = _polacz(repo)
    try:
        return _dodaj_pozycje(
            conn,
            rachunek_wlasny=_IBAN,
            kwota=Decimal("-1073.00"),
            opis="PPL 26M11 / NIP 1122003017",
            kontrahent_rachunek=_MIKRO,
            data_waluty="2026-11-07",
        )
    finally:
        conn.close()


def _przygotuj_zus(repo: Path, kwota: str = "-200.00") -> int:
    _bootstrap(repo)
    conn = _polacz(repo)
    try:
        return _dodaj_pozycje(
            conn,
            rachunek_wlasny=_IBAN,
            kwota=Decimal(kwota),
            opis="ZUS składki za 11.2026",
            kontrahent_rachunek=_NRS_CYFRY,
            data_waluty="2026-12-07",
        )
    finally:
        conn.close()


def _wplaty(repo: Path) -> list[tuple[str, Decimal]]:
    conn = _polacz(repo)
    try:
        return [(w.rodzaj, w.kwota) for w in wplaty.lista(conn)]
    finally:
        conn.close()


def _nierozliczone(repo: Path, okres: str) -> list[int]:
    conn = _polacz(repo)
    try:
        return [p.pozycja_id for p in uslugi_bank.nierozliczone_pozycje(conn, okres)]
    finally:
        conn.close()


def test_zatwierdz_zus_bez_podzialu_konczy_sie_bledem(repo, capsys):
    pozycja_id = _przygotuj_zus(repo)
    capsys.readouterr()
    kod = _uruchom(repo, "bank", "propozycje", "zatwierdz", "--pozycja", str(pozycja_id), "--okres", "2026-11")
    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD" in wydruk and "Podaj, z jakich składek" in wydruk
    assert _wplaty(repo) == []


def test_zatwierdz_zus_podzial_2000_na_1500_i_500_zapisuje_dwie_wplaty(repo, capsys):
    pozycja_id = _przygotuj_zus(repo, "-2000.00")
    capsys.readouterr()
    kod = _uruchom(
        repo,
        "bank",
        "propozycje",
        "zatwierdz",
        "--pozycja",
        str(pozycja_id),
        "--okres",
        "2026-11",
        "--skladka",
        "skladki_spoleczne_wlasciciela=1500,00",
        "--skladka",
        "skladka_zdrowotna=500,00",
    )
    assert kod == 0
    wydruk = capsys.readouterr().out
    assert wydruk.count("zatwierdzona") == 2
    assert sorted(_wplaty(repo)) == [
        ("skladka_zdrowotna", Decimal("500.00")),
        ("skladki_spoleczne_wlasciciela", Decimal("1500.00")),
    ]
    assert _nierozliczone(repo, "2026-12") == []


def test_zatwierdz_zus_podzial_1999_99_odmawia_bez_zapisu(repo, capsys):
    pozycja_id = _przygotuj_zus(repo, "-2000.00")
    capsys.readouterr()
    kod = _uruchom(
        repo,
        "bank",
        "propozycje",
        "zatwierdz",
        "--pozycja",
        str(pozycja_id),
        "--okres",
        "2026-11",
        "--skladka",
        "skladki_spoleczne_wlasciciela=1500,00",
        "--skladka",
        "skladka_zdrowotna=499,99",
    )
    assert kod == 1
    assert "1999,99 zł" in capsys.readouterr().out
    assert _wplaty(repo) == []
    assert _nierozliczone(repo, "2026-12") == [pozycja_id]


def test_zatwierdz_podatek_z_podzialem_skladek_odmawia(repo, capsys):
    pozycja_id = _przygotuj_podatek(repo)
    capsys.readouterr()
    kod = _uruchom(
        repo, "bank", "propozycje", "zatwierdz", "--pozycja", str(pozycja_id), "--skladka", "skladka_zdrowotna=100,00"
    )
    assert kod == 1
    assert "wyłącznie przelewu na rachunek składkowy ZUS" in capsys.readouterr().out


def test_zatwierdz_skladki_platnika_wypisuje_zdanie_z_zapisu(repo, capsys, monkeypatch):
    """Zdanie z zapisu wpłaty składek płatnika (nkup, korekta CIT-8) jest w wydruku zatwierdzenia, a nie tylko id wpłaty."""
    from dataclasses import replace

    from eliczydlo.uslugi import place as uslugi_place

    prawdziwa = uslugi_place.zaplac_skladki_platnika
    zdanie = "Nkup za DRA 2026-11 nie został ujęty: test."
    monkeypatch.setattr(
        uslugi_place, "zaplac_skladki_platnika", lambda *args, **kwargs: replace(prawdziwa(*args, **kwargs), komunikat=zdanie)
    )
    pozycja_id = _przygotuj_zus(repo, "-2000.00")
    capsys.readouterr()
    kod = _uruchom(
        repo, "bank", "propozycje", "zatwierdz", "--pozycja", str(pozycja_id), "--okres", "2026-11",
        "--skladka", "skladki_zus_platnika=2000,00",
    )
    assert kod == 0
    assert zdanie in capsys.readouterr().out


def test_cofnij_zatwierdzenie_podzialu_usuwa_cale_rozbicie_i_zwraca_pozycje(repo, capsys):
    pozycja_id = _przygotuj_zus(repo, "-2000.00")
    assert (
        _uruchom(
            repo,
            "bank",
            "propozycje",
            "zatwierdz",
            "--pozycja",
            str(pozycja_id),
            "--okres",
            "2026-11",
            "--skladka",
            "skladki_spoleczne_wlasciciela=1500,00",
            "--skladka",
            "skladka_zdrowotna=500,00",
        )
        == 0
    )
    capsys.readouterr()
    assert _uruchom(repo, "bank", "propozycje", "cofnij", "--pozycja", str(pozycja_id)) == 0
    assert "decyzja cofnięta" in capsys.readouterr().out
    assert _wplaty(repo) == []
    assert _nierozliczone(repo, "2026-12") == [pozycja_id]


def test_decyzje_pokazuje_wszystkie_wplaty_podzialu_i_znika_po_cofnieciu(repo, capsys):
    pozycja_id = _przygotuj_zus(repo, "-2000.00")
    capsys.readouterr()
    assert (
        _uruchom(
            repo,
            "bank",
            "propozycje",
            "zatwierdz",
            "--pozycja",
            str(pozycja_id),
            "--okres",
            "2026-11",
            "--skladka",
            "skladki_spoleczne_wlasciciela=1500,00",
            "--skladka",
            "skladka_zdrowotna=500,00",
        )
        == 0
    )
    capsys.readouterr()
    assert _uruchom(repo, "bank", "propozycje", "decyzje", "--okres", "2026-12") == 0
    wyjscie = capsys.readouterr().out
    assert f"pozycja #{pozycja_id} z 2026-12" in wyjscie
    assert "zatwierdzona" in wyjscie
    assert "skladki_spoleczne_wlasciciela" in wyjscie and "skladka_zdrowotna" in wyjscie
    assert "1500,00 zł" in wyjscie and "500,00 zł" in wyjscie
    assert _uruchom(repo, "bank", "propozycje", "cofnij", "--pozycja", str(pozycja_id)) == 0
    capsys.readouterr()
    assert _uruchom(repo, "bank", "propozycje", "decyzje", "--okres", "2026-12") == 0
    assert "Brak rozstrzygniętych propozycji." in capsys.readouterr().out


def test_decyzje_zly_okres_odmawia_zamiast_pustej_listy(repo, capsys):
    """Okres `2026/12` nie ma postaci RRRR-MM: odmowa z komunikatem, kod 1, a nie pusta lista z kodem 0.
    Przed poprawką zapytanie po `substr(data_waluty, 1, 7)` nic nie znajdowało i CLI pisało
    "Brak rozstrzygniętych propozycji."""
    assert _uruchom(repo, "bank", "propozycje", "decyzje", "--okres", "2026/12") == 1
    assert "RRRR-MM" in capsys.readouterr().out


def test_cofnij_bez_decyzji_konczy_sie_bledem(repo, capsys):
    pozycja_id = _przygotuj_podatek(repo)
    capsys.readouterr()
    assert _uruchom(repo, "bank", "propozycje", "cofnij", "--pozycja", str(pozycja_id)) == 1
    assert "nie ma decyzji" in capsys.readouterr().out


def test_odrzucenie_propozycji_mowi_ze_pozycja_nie_wraca_do_dopasowania(repo, capsys):
    """Odrzucenie zdejmuje pozycję także z dopasowania do faktur, więc wydruk ma to powiedzieć
    obok informacji o cofnięciu. Na starym kodzie wydruk mówił tylko o cofnięciu i asercja padała."""
    pozycja_id = _przygotuj_podatek(repo)
    capsys.readouterr()
    assert _uruchom(repo, "bank", "propozycje", "odrzuc", "--pozycja", str(pozycja_id)) == 0
    assert "dopasowania do faktur" in capsys.readouterr().out


def test_bank_dopasuj_podaje_powod_braku_zamiast_ogolnego_brak_propozycji(repo, capsys):
    """C160#2: pozycja z rachunkiem spoza kartoteki dostaje w konsoli powód z usługi, tak jak w oknie i na stronie,
    a nie samo „brak propozycji”. Faktura FV/2026/1 na 1230,00 zł brutto jest, rachunek PL98 nie jest w kartotece."""
    _bootstrap(repo)
    conn = _polacz(repo)
    try:
        _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
        _dodaj_pozycje(conn, rachunek_wlasny="PL98", kwota=Decimal("1230.00"), opis="Zapłata za FV/2026/1")
        conn.commit()
    finally:
        conn.close()
    capsys.readouterr()

    assert _uruchom(repo, "bank", "dopasuj") == 0

    wyjscie = capsys.readouterr().out
    assert "nie ma w kartotece" in wyjscie
    assert "brak propozycji" not in wyjscie


def test_salda_rozstrzygnij_zdejmuje_rozjazd(repo, capsys):
    _bootstrap(repo)
    conn = _polacz(repo)
    try:
        _zaladuj_wyciag(
            conn,
            numer="STMT1",
            data_zamkniecia="2026-08-31",
            saldo_otwarcia=Decimal("500.00"),
            saldo_zamkniecia=Decimal("870.00"),
            kwoty=(Decimal("370.00"),),
        )
        wyciag_id, _ = _zaladuj_wyciag(
            conn,
            numer="STMT2",
            data_zamkniecia="2026-09-30",
            saldo_otwarcia=Decimal("900.00"),  # zgodne byłoby 870,00
            saldo_zamkniecia=Decimal("950.00"),
            kwoty=(Decimal("50.00"),),
        )
        assert len(bank_salda.rozjazdy(conn)) == 1
    finally:
        conn.close()
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "bank",
        "salda",
        "rozstrzygnij",
        "--wyciag",
        str(wyciag_id),
        "--uzasadnienie",
        "bank poprawi wyciąg w kolejnym dniu",
    )
    assert kod == 0
    conn = _polacz(repo)
    try:
        assert bank_salda.rozjazdy(conn) == ()
    finally:
        conn.close()
