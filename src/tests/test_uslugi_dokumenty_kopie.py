"""`uslugi.dokumenty.zarejestruj_kopie` i `kopia_dla_wpisu`.

Sprawdzane na dysku i w bazie: co zostaje w `dane/zalaczniki/` po
błędzie zapisu, co mówi odmowa duplikatu, gdy pliku z rejestru brak, i
kiedy istniejący wiersz `dokument` wolno użyć ponownie."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import DokumentyError
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_dokumenty import _wstaw_fakture_zakupu

def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {
                "baza_danych": "dane/eliczydlo.db",
                "eksport": "dane/eksport",
                "biezace": "20_BIEZACE",
            },
        },
    )

@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

def _plik(tmp_path: Path, nazwa: str = "przelew.pdf", tresc: bytes = b"%PDF przelew") -> Path:
    sciezka = tmp_path / "pobrane" / nazwa
    sciezka.parent.mkdir(exist_ok=True)
    sciezka.write_bytes(tresc)
    return sciezka

def _kopia(cfg, conn, plik):
    return uslugi_dokumenty.zarejestruj_kopie(
        cfg, conn, plik, rodzaj="inny", kontekst=kontekst_testowy("kopia")
    )

@pytest.mark.parametrize("psuje", ["write_bytes", "replace"])
def test_blad_zapisu_kopii_nie_zostawia_tmp(tmp_path, conn, monkeypatch, psuje):
    """Pkt 9: sprzątanie zarejestrowane przed zapisem — po błędzie
    `write_bytes` albo `replace` w `dane/zalaczniki/` nic nie zostaje."""
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)
    oryginal = getattr(Path, psuje)

    def awaria(self, *a, **k):
        if self.name.endswith(".tmp"):
            if psuje == "write_bytes":
                oryginal(self, b"pol")  # plik częściowo zapisany
            raise OSError("dysk pełny")
        return oryginal(self, *a, **k)

    monkeypatch.setattr(Path, psuje, awaria)

    with pytest.raises(OSError, match="dysk pełny"):
        _kopia(cfg, conn, plik)

    monkeypatch.undo()
    assert list(cfg.katalog_zalacznikow.iterdir()) == []
    assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 0

def test_duplikat_z_brakujacym_plikiem_mowi_o_braku(tmp_path, conn):
    """Pkt 10: wiersz `dokument` jest, pliku na dysku nie ma — odmowa
    mówi to wprost i nie zostawia nowej kopii."""
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)
    wynik = _kopia(cfg, conn, plik)
    kopia = Path(
        conn.execute("SELECT sciezka FROM dokument WHERE id = ?", (wynik.dokument_id,))
        .fetchone()[0]
    )
    kopia.unlink()

    with pytest.raises(uslugi_dokumenty.DuplikatDokumentuError) as blad:
        _kopia(cfg, conn, plik)

    assert "nie ma na dysku" in str(blad.value)
    assert str(kopia) in str(blad.value)
    assert list(cfg.katalog_zalacznikow.iterdir()) == []

def test_duplikat_z_plikiem_na_miejscu_nie_dotyka_dysku(tmp_path, conn):
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)
    _kopia(cfg, conn, plik)

    with pytest.raises(uslugi_dokumenty.DuplikatDokumentuError) as blad:
        _kopia(cfg, conn, plik)

    assert "nie ma na dysku" not in str(blad.value)
    assert len(list(cfg.katalog_zalacznikow.iterdir())) == 1

def test_kolizja_nazwy_to_wyjatek_domenowy(tmp_path, conn):
    """Pkt 11: inny plik pod nazwą kopii — odmowa `dokumenty.kolizja_nazwy_kopii`, nie
    goły `RuntimeError` z tracebackiem w CLI."""
    import hashlib

    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)
    cfg.katalog_zalacznikow.mkdir(parents=True)
    obcy = (
        cfg.katalog_zalacznikow
        / f"{hashlib.sha256(b'%PDF przelew').hexdigest()[:16]}-przelew.pdf"
    )
    obcy.write_bytes(b"obcy")

    with pytest.raises(uslugi_dokumenty.DokumentyError):
        _kopia(cfg, conn, plik)
    assert obcy.read_bytes() == b"obcy"

def test_kopia_dla_wpisu_nie_uzywa_dokumentu_powiazanego_z_faktura(tmp_path, conn):
    """Pkt 3: ponowne użycie tylko dla dokumentu bez encji — dokument
    powiązany z czymkolwiek innym to zwykła odmowa duplikatu."""
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)
    wynik = _kopia(cfg, conn, plik)
    conn.execute(
        "UPDATE dokument SET encja_typ = 'faktura_zakupu', encja_id = 1 WHERE id = ?",
        (wynik.dokument_id,),
    )

    with pytest.raises(uslugi_dokumenty.DuplikatDokumentuError, match="już jest w rejestrze"):
        uslugi_dokumenty.kopia_dla_wpisu(cfg, conn, plik, kontekst=kontekst_testowy("k"))

def test_kopia_dla_wpisu_nie_uzywa_dokumentu_innego_rodzaju(tmp_path, conn):
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)
    uslugi_dokumenty.zarejestruj_kopie(
        cfg, conn, plik, rodzaj="faktura_zakupu", kontekst=kontekst_testowy("kopia")
    )

    with pytest.raises(uslugi_dokumenty.DuplikatDokumentuError):
        uslugi_dokumenty.kopia_dla_wpisu(cfg, conn, plik, kontekst=kontekst_testowy("k"))

def test_kopia_dla_wpisu_nie_uzywa_dokumentu_bez_pliku(tmp_path, conn):
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)
    wynik = _kopia(cfg, conn, plik)
    Path(
        conn.execute("SELECT sciezka FROM dokument WHERE id = ?", (wynik.dokument_id,))
        .fetchone()[0]
    ).unlink()

    with pytest.raises(uslugi_dokumenty.DuplikatDokumentuError, match="nie ma na dysku"):
        uslugi_dokumenty.kopia_dla_wpisu(cfg, conn, plik, kontekst=kontekst_testowy("k"))

def test_kopia_dla_wpisu_uzywa_lezacego_dokumentu_inny(tmp_path, conn):
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)
    wynik = _kopia(cfg, conn, plik)

    ponowna = uslugi_dokumenty.kopia_dla_wpisu(cfg, conn, plik, kontekst=kontekst_testowy("k"))

    assert ponowna.ponownie_uzyty is True
    assert ponowna.dokument_id == wynik.dokument_id
    assert len(list(cfg.katalog_zalacznikow.iterdir())) == 1
    # Własna kopia przypięta ponownie: bez uwagi o ręcznym dodaniu.
    assert not any("ręcznie" in o for o in ponowna.ostrzezenia)

@pytest.mark.parametrize("typ", ["wplata", "umowa"])
def test_reczne_powiazanie_z_wplata_albo_umowa_to_odmowa_z_podpowiedzia(tmp_path, conn, typ):
    """`wplata`/`umowa` wiąże tylko wpis (`wplata.dokument_id` albo odpowiednik
    w umowie idzie w parze z `dokument.encja_*`); ręczne powiązanie zostawiłoby
    wiersz bez dokumentu."""
    cfg = _cfg(tmp_path)
    wynik = _kopia(cfg, conn, _plik(tmp_path))

    with pytest.raises(ValueError, match="plik") as blad:
        uslugi_dokumenty.powiaz_z_encja(
            conn, wynik.dokument_id, encja_typ=typ, encja_id=1, kontekst=kontekst_testowy("p")
        )

    assert "podatki wplata dodaj --plik" in str(blad.value)
    assert "umowy dodaj --plik" in str(blad.value)
    assert conn.execute(
        "SELECT encja_typ FROM dokument WHERE id = ?", (wynik.dokument_id,)
    ).fetchone()[0] is None

def test_kopia_dla_wpisu_mowi_o_dokumencie_dodanym_recznie(tmp_path, conn):
    """Dokument `inny` dodany ręcznie (plik w miejscu, nie kopia w
    `dane/zalaczniki/`) też zostaje użyty, ale ostrzeżenie dla użytkownika
    podaje jego numer i mówi, że dodano go ręcznie."""
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)
    reczny = uslugi_dokumenty.zarejestruj_plik(
        conn, plik, rodzaj="inny", kontekst=kontekst_testowy("reczny")
    )

    ponowna = uslugi_dokumenty.kopia_dla_wpisu(cfg, conn, plik, kontekst=kontekst_testowy("k"))

    assert ponowna.ponownie_uzyty is True
    assert ponowna.dokument_id == reczny.dokument_id
    (ostrzezenie,) = ponowna.ostrzezenia
    assert f"Dokument #{reczny.dokument_id} dodano wcześniej ręcznie" in ostrzezenie

def test_kopia_po_zmianie_katalogu_zalacznikow_nie_jest_reczna(tmp_path, conn):
    """Ostrzeżenie o ręcznym dodaniu rozpoznaje dokument po nazwie kopii
    (`<16 znaków SHA-256>-<nazwa>`), nie po katalogu: kopia zrobiona przed
    zmianą `katalog_zalacznikow` leży poza nowym katalogiem, a ręczna nie jest
    ."""
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)
    wynik = _kopia(cfg, conn, plik)
    inny_cfg = _cfg(tmp_path / "inny_glowny")
    assert inny_cfg.katalog_zalacznikow != cfg.katalog_zalacznikow

    ponowna = uslugi_dokumenty.kopia_dla_wpisu(
        inny_cfg, conn, plik, kontekst=kontekst_testowy("k")
    )

    assert ponowna.ponownie_uzyty is True
    assert ponowna.dokument_id == wynik.dokument_id
    assert not any("ręcznie" in o for o in ponowna.ostrzezenia)

def test_plik_dodany_recznie_z_wnetrza_katalogu_zalacznikow_jest_reczny(tmp_path, conn):
    """Plik położony w `dane/zalaczniki/` i dodany przez `dokumenty dodaj`
    nie ma nazwy kopii, więc ostrzeżenie o ręcznym dodaniu zostaje."""
    cfg = _cfg(tmp_path)
    cfg.katalog_zalacznikow.mkdir(parents=True)
    plik = cfg.katalog_zalacznikow / "przelew.pdf"
    plik.write_bytes(b"%PDF przelew")
    reczny = uslugi_dokumenty.zarejestruj_plik(
        conn, plik, rodzaj="inny", kontekst=kontekst_testowy("reczny")
    )

    ponowna = uslugi_dokumenty.kopia_dla_wpisu(cfg, conn, plik, kontekst=kontekst_testowy("k"))

    assert ponowna.dokument_id == reczny.dokument_id
    (ostrzezenie,) = ponowna.ostrzezenia
    assert f"Dokument #{reczny.dokument_id} dodano wcześniej ręcznie" in ostrzezenie

def _wplata_z_dokumentem(conn, dokument_id: int | None) -> int:
    kursor = conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota, dokument_id) "
        "VALUES ('zaliczka_pit', '2026-08-20', '2026-07', '100.00', ?)",
        (dokument_id,),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)

def _powiazania_w_dzienniku(conn):
    return [w for w in dziennik.wpisy(conn, "dokument") if w["operacja"] == "dokument_powiazany"]

def test_reczne_przepiecie_dokumentu_wskazanego_przez_wplate_to_odmowa(tmp_path, conn):
    """Wpłata wskazuje dokument przez `dokument_id`; ręczne przepięcie na inną
    encję zostawiłoby wpłatę z dokumentem, który wskazuje gdzie indziej
    ."""
    wynik = _kopia(_cfg(tmp_path), conn, _plik(tmp_path))
    wplata_id = _wplata_z_dokumentem(conn, wynik.dokument_id)
    faktura_id = _wstaw_fakture_zakupu(conn, "KSEF-R3-1", "hash-r3-1")

    with pytest.raises(ValueError, match=f"wpłaty nr {wplata_id}"):
        uslugi_dokumenty.powiaz_z_encja(
            conn,
            wynik.dokument_id,
            encja_typ="faktura_zakupu",
            encja_id=faktura_id,
            kontekst=kontekst_testowy("p"),
        )

    assert conn.execute(
        "SELECT encja_typ FROM dokument WHERE id = ?", (wynik.dokument_id,)
    ).fetchone()[0] is None
    assert not _powiazania_w_dzienniku(conn)

@pytest.mark.parametrize("typ", ["wplata", "umowa"])
def test_reczne_przepiecie_dokumentu_z_encja_wplata_albo_umowa_to_odmowa(tmp_path, conn, typ):
    """Także gdy żaden wiersz go nie wskazuje (wpis usunięty), a `encja_typ`
    dokumentu to dalej `wplata`/`umowa`."""
    wynik = _kopia(_cfg(tmp_path), conn, _plik(tmp_path))
    conn.execute(
        "UPDATE dokument SET encja_typ = ?, encja_id = 7 WHERE id = ?",
        (typ, wynik.dokument_id),
    )
    conn.commit()
    faktura_id = _wstaw_fakture_zakupu(conn, "KSEF-R3-2", "hash-r3-2")

    with pytest.raises(ValueError, match="przypięty do wpisu"):
        uslugi_dokumenty.powiaz_z_encja(
            conn,
            wynik.dokument_id,
            encja_typ="faktura_zakupu",
            encja_id=faktura_id,
            kontekst=kontekst_testowy("p"),
        )

    assert conn.execute(
        "SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (wynik.dokument_id,)
    ).fetchone() == (typ, 7)

def test_przepiecie_zapisuje_w_dzienniku_poprzednie_powiazanie(tmp_path, conn):
    """Przepięcie dokumentu między zwykłymi encjami zostawia w dzienniku
    `dane_przed` z poprzednim powiązaniem."""
    # Przepięcie na fakturzę zakupu wymaga dokumentu tego rodzaju (reguła typu w `powiaz_z_encja`).
    wynik = uslugi_dokumenty.zarejestruj_kopie(
        _cfg(tmp_path), conn, _plik(tmp_path), rodzaj="faktura_zakupu", kontekst=kontekst_testowy("kopia")
    )
    pierwsza = _wstaw_fakture_zakupu(conn, "KSEF-R3-3", "hash-r3-3")
    druga = _wstaw_fakture_zakupu(conn, "KSEF-R3-4", "hash-r3-4")
    uslugi_dokumenty.powiaz_z_encja(
        conn,
        wynik.dokument_id,
        encja_typ="faktura_zakupu",
        encja_id=pierwsza,
        kontekst=kontekst_testowy("p"),
    )
    # Przepięcie bez odwiązania to odmowa: pierwsze powiązanie zostaje, a odmowa ma własny kod.
    with pytest.raises(DokumentyError) as blad:
        uslugi_dokumenty.powiaz_z_encja(
            conn,
            wynik.dokument_id,
            encja_typ="faktura_zakupu",
            encja_id=druga,
            kontekst=kontekst_testowy("p"),
        )
    assert blad.value.kod == "dokumenty.juz_powiazany"
    assert conn.execute("SELECT encja_id FROM dokument WHERE id = ?", (wynik.dokument_id,)).fetchone()[0] == pierwsza

    # Przepięcie idzie drogą: odwiązanie, potem powiązanie z nową fakturą. Dziennik niesie poprzednie wartości.
    uslugi_dokumenty.odwiaz(_cfg(tmp_path), conn, wynik.dokument_id, kontekst=kontekst_testowy("o"))
    uslugi_dokumenty.powiaz_z_encja(
        conn,
        wynik.dokument_id,
        encja_typ="faktura_zakupu",
        encja_id=druga,
        kontekst=kontekst_testowy("p"),
    )

    pierwszy, drugi = _powiazania_w_dzienniku(conn)
    (odwiazanie,) = [w for w in dziennik.wpisy(conn, "dokument") if w["operacja"] == "dokument_odwiazany"]
    assert json.loads(pierwszy["dane_przed"]) == {"encja_typ": None, "encja_id": None}
    assert json.loads(odwiazanie["dane_przed"]) == {"encja_typ": "faktura_zakupu", "encja_id": pierwsza}
    assert json.loads(drugi["dane_przed"]) == {"encja_typ": None, "encja_id": None}

def test_reczne_przepiecie_dokumentu_umowy_nie_odsyla_do_usuwania_wpisu(tmp_path, conn):
    """Umowa nie ma usuwania, więc komunikat nie mówi „usuń tamten wpis”
    ."""
    wynik = _kopia(_cfg(tmp_path), conn, _plik(tmp_path))
    conn.execute(
        "UPDATE dokument SET encja_typ = 'umowa', encja_id = 7 WHERE id = ?",
        (wynik.dokument_id,),
    )
    conn.commit()
    faktura_id = _wstaw_fakture_zakupu(conn, "KSEF-R4-1", "hash-r4-1")

    with pytest.raises(ValueError) as blad:
        uslugi_dokumenty.powiaz_z_encja(
            conn,
            wynik.dokument_id,
            encja_typ="faktura_zakupu",
            encja_id=faktura_id,
            kontekst=kontekst_testowy("p"),
        )

    tresc = str(blad.value)
    assert "umowy nr 7" in tresc
    assert "usuń tamten wpis" not in tresc
    assert "dołącz inny plik" not in tresc
    assert "nie ma usuwania" in tresc

def test_kopia_dla_wpisu_nieczytelny_skrot_zawsze_ostrzega_o_recznym(tmp_path, conn, monkeypatch):
    """Gdy skrótu z rejestru nie da się zdekodować, nazwy kopii nie da się
    ustalić i ostrzeżenie o ręcznym dodaniu idzie ZAWSZE, także dla pliku,
    którego nazwa zaczyna się od `-` (dawny prefiks `-` pasował do niej)."""
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path, nazwa="-przelew.pdf")
    reczny = uslugi_dokumenty.zarejestruj_plik(
        conn, plik, rodzaj="inny", kontekst=kontekst_testowy("reczny")
    )

    def zly_skrot(_):
        raise ValueError("nieczytelny skrót")

    monkeypatch.setattr(uslugi_dokumenty.base64, "b64decode", zly_skrot)
    ponowna = uslugi_dokumenty.kopia_dla_wpisu(cfg, conn, plik, kontekst=kontekst_testowy("k"))

    assert ponowna.ponownie_uzyty is True
    (ostrzezenie,) = ponowna.ostrzezenia
    assert f"Dokument #{reczny.dokument_id} dodano wcześniej ręcznie" in ostrzezenie
