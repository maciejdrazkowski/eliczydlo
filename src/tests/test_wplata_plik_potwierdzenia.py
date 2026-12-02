"""Plik potwierdzenia przelewu przy `podatki wplata dodaj --plik`.

Kryterium odbioru: plik ląduje w `dane/` (kopia w `dane/zalaczniki/`,
poza gitem — reguła twarda 1), wiersz wpłaty wskazuje go przez
`dokument_id`, a `backup zrzut --wyslij` wysyła ten katalog (dowód w
`test_uslugi_backup_pliki.py`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.podatki import wplaty
from tests.conftest import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _dodaj(repo: Path, *dodatkowe: str, kwota: str = "1234,56") -> int:
    return _uruchom(
        repo, "podatki", "wplata", "dodaj", "--rodzaj", "zaliczka_pit",
        "--data", "2026-08-20", "--okres", "2026-07", "--kwota", kwota, *dodatkowe,
    )


def _baza(repo: Path):
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    return cfg, db.polacz(cfg.sciezka("baza_danych"))


def test_plik_laduje_w_dane_a_wiersz_wplaty_go_wskazuje(repo, capsys):
    potwierdzenie = repo / "pobrane" / "potwierdzenie.pdf"
    potwierdzenie.parent.mkdir()
    potwierdzenie.write_bytes(b"%PDF przelew")

    assert _dodaj(repo, "--plik", str(potwierdzenie)) == 0
    assert "dane/zalaczniki" in capsys.readouterr().out

    cfg, conn = _baza(repo)
    try:
        (wpl,) = wplaty.lista(conn)
        assert wpl.dokument_id is not None
        dokument = dokumenty_model.po_id(conn, wpl.dokument_id)
        assert dokument is not None
        kopia = Path(dokument.sciezka)
        assert kopia.parent == repo / "dane" / "zalaczniki"
        assert kopia.read_bytes() == b"%PDF przelew"
        assert dokument.data_dokumentu == "2026-08-20"
        assert potwierdzenie.read_bytes() == b"%PDF przelew"  # oryginał nietknięty
    finally:
        conn.close()


def test_bez_pliku_dokument_id_jest_pusty_i_nic_nie_trafia_do_dane(repo):
    assert _dodaj(repo) == 0

    _cfg, conn = _baza(repo)
    try:
        (wpl,) = wplaty.lista(conn)
        assert wpl.dokument_id is None
        assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 0
    finally:
        conn.close()
    assert not (repo / "dane" / "zalaczniki").exists()


def test_ten_sam_plik_drugi_raz_odmowa_bez_drugiej_wplaty(repo, capsys):
    potwierdzenie = repo / "potwierdzenie.pdf"
    potwierdzenie.write_bytes(b"%PDF przelew")
    assert _dodaj(repo, "--plik", str(potwierdzenie)) == 0
    capsys.readouterr()

    assert _dodaj(repo, "--plik", str(potwierdzenie), kwota="10") == 1
    assert "ODMOWA" in capsys.readouterr().out

    _cfg, conn = _baza(repo)
    try:
        assert len(wplaty.lista(conn)) == 1
    finally:
        conn.close()
    assert len(list((repo / "dane" / "zalaczniki").iterdir())) == 1


def test_brak_pliku_to_blad_i_brak_wplaty(repo, capsys):
    assert _dodaj(repo, "--plik", str(repo / "nie-ma.pdf")) == 1
    assert "Nie ma pliku" in capsys.readouterr().out

    _cfg, conn = _baza(repo)
    try:
        assert wplaty.lista(conn) == []
    finally:
        conn.close()


def test_wpis_w_dzienniku_niesie_dokument_id(repo):
    potwierdzenie = repo / "potwierdzenie.pdf"
    potwierdzenie.write_bytes(b"%PDF przelew")
    assert _dodaj(repo, "--plik", str(potwierdzenie)) == 0

    _cfg, conn = _baza(repo)
    try:
        (wpl,) = wplaty.lista(conn)
        dane_po = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'wplata_zapisana'"
        ).fetchone()[0]
        assert f'"dokument_id": {wpl.dokument_id}' in dane_po
    finally:
        conn.close()


# --- Poprawki ---------------------------------------------


def test_potwierdzenie_jest_powiazane_z_wplata_a_nie_lezace(repo):
    potwierdzenie = repo / "potwierdzenie.pdf"
    potwierdzenie.write_bytes(b"%PDF przelew")
    assert _dodaj(repo, "--plik", str(potwierdzenie)) == 0

    _cfg, conn = _baza(repo)
    try:
        (wpl,) = wplaty.lista(conn)
        assert wpl.dokument_id is not None
        dokument = dokumenty_model.po_id(conn, wpl.dokument_id)
        assert dokument is not None
        assert (dokument.encja_typ, dokument.encja_id) == ("wplata", wpl.id)
        assert dokumenty_model.niezaksiegowane(conn) == []
    finally:
        conn.close()


def test_usuniecie_i_ponowne_dodanie_z_tym_samym_plikiem_uzywa_dokumentu(repo, capsys):
    potwierdzenie = repo / "potwierdzenie.pdf"
    potwierdzenie.write_bytes(b"%PDF przelew")
    assert _dodaj(repo, "--plik", str(potwierdzenie)) == 0
    _cfg, conn = _baza(repo)
    try:
        (pierwsza,) = wplaty.lista(conn)
    finally:
        conn.close()
    assert pierwsza.dokument_id is not None

    assert _uruchom(repo, "podatki", "wplata", "usun", "--id", str(pierwsza.id)) == 0
    _cfg, conn = _baza(repo)
    try:
        dokument = dokumenty_model.po_id(conn, pierwsza.dokument_id)
        assert dokument is not None and dokument.encja_typ is None  # nie wskazuje widma
    finally:
        conn.close()
    capsys.readouterr()

    assert _dodaj(repo, "--plik", str(potwierdzenie), kwota="1234,57") == 0

    _cfg, conn = _baza(repo)
    try:
        (druga,) = wplaty.lista(conn)
        assert druga.dokument_id == pierwsza.dokument_id
        assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 1
        dokument = dokumenty_model.po_id(conn, pierwsza.dokument_id)
        assert dokument is not None
        assert (dokument.encja_typ, dokument.encja_id) == ("wplata", druga.id)
        assert '"dokument_ponownie_uzyty": true' in conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'wplata_zapisana' "
            "AND encja_id = ?",
            (druga.id,),
        ).fetchone()[0]
    finally:
        conn.close()
    assert len(list((repo / "dane" / "zalaczniki").iterdir())) == 1


def test_plik_innej_wplaty_to_odmowa_z_jej_numerem(repo, capsys):
    potwierdzenie = repo / "potwierdzenie.pdf"
    potwierdzenie.write_bytes(b"%PDF przelew")
    assert _dodaj(repo, "--plik", str(potwierdzenie)) == 0
    capsys.readouterr()

    assert _dodaj(repo, "--plik", str(potwierdzenie), kwota="10") == 1
    assert "wpłaty nr 1" in capsys.readouterr().out


# --- Poprawki, ciąg dalszy ------------------------------------------------


def test_usuniecie_wplaty_odwiazuje_potwierdzenie_i_zostawia_slad_w_dzienniku(repo):
    potwierdzenie = repo / "potwierdzenie.pdf"
    potwierdzenie.write_bytes(b"%PDF przelew")
    assert _dodaj(repo, "--plik", str(potwierdzenie)) == 0
    _cfg, conn = _baza(repo)
    try:
        (wpl,) = wplaty.lista(conn)
    finally:
        conn.close()

    assert _uruchom(repo, "podatki", "wplata", "usun", "--id", str(wpl.id)) == 0

    _cfg, conn = _baza(repo)
    try:
        wpisy = conn.execute(
            "SELECT encja, encja_id, dane_przed FROM dziennik_zdarzen "
            "WHERE operacja = 'dokument_odwiazany'"
        ).fetchall()
        assert [(w[0], w[1]) for w in wpisy] == [("dokument", wpl.dokument_id)]
        assert json.loads(wpisy[0][2]) == {"encja_typ": "wplata", "encja_id": wpl.id}
    finally:
        conn.close()


def test_usuniecie_wplaty_odwiazuje_tez_dokument_powiazany_recznie(repo):
    """Powiązanie z ekranu Dokumenty (`dokumenty powiaz`) ustawia tylko
    `dokument.encja_*`, nie `wplata.dokument_id` — usunięcie wpłaty nie
    może zostawić dokumentu wskazującego widmo."""
    assert _dodaj(repo) == 0
    _cfg, conn = _baza(repo)
    try:
        (wpl,) = wplaty.lista(conn)
        assert wpl.dokument_id is None
        dokument_id = dokumenty_model.zapisz_dokument(
            conn, rodzaj="inny", sciezka="reczny.pdf", zrodlo="recznie",
            hash_sha256="h-reczny", rozmiar_bajtow=3,
        )
        dokumenty_model.powiaz_z_encja(conn, dokument_id, encja_typ="wplata", encja_id=wpl.id)
        conn.commit()
    finally:
        conn.close()

    assert _uruchom(repo, "podatki", "wplata", "usun", "--id", str(wpl.id)) == 0

    _cfg, conn = _baza(repo)
    try:
        dokument = dokumenty_model.po_id(conn, dokument_id)
        assert dokument is not None
        assert (dokument.encja_typ, dokument.encja_id) == (None, None)
        assert conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'dokument_odwiazany' "
            "AND encja_id = ?",
            (dokument_id,),
        ).fetchone()[0] == 1
    finally:
        conn.close()
