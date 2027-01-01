"""Testy zadań i: `uslugi.podatki.zapisz_wplate`/`usun_wplate`
zostawiają wpis w `dziennik_zdarzen`.

Przed poprawką `zapisz_wplate` otwierała `operacja(conn, kontekst)`,
ale nie wołała `dziennik.zapisz` — zapisanie wpłaty (mutacja) nie
zostawiało śladu, mimo że sąsiednie funkcje `zapisz_*` w tym module (np.
`zapisz_profil_ubezpieczonego`, `zapisz_okres_ubezpieczenia`) robią to
zawsze. Kontrast: `zapisz_wydruk_skladki` i inne funkcje eksportu
CELOWO nie piszą do dziennika, bo odtworzenie pliku z już
zaksięgowanej tabeli nie jest nowym zdarzeniem księgowym — wpłata jest
po drugiej stronie tej granicy.

`usun_wplate` miała tę samą lukę, w gorszym wydaniu: po zapisie
zostaje wiersz, który widać; po usunięciu nie zostaje NIC — wpłata,
która zniknęła bez śladu, jest nieodróżnialna od wpłaty, której nigdy
nie było. `dane_przed` ma nieść pełny stan sprzed usunięcia."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_zapisz_wplate_zostawia_wpis_w_dzienniku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)

    id_wplaty = uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst,
        rodzaj="skladka_zdrowotna",
        data_tekst="2026-08-20",
        okres="2026-07",
        kwota_tekst="432,54",
        uwagi="przelew testowy",
    )

    wpisy = dziennik.wpisy_encji(conn, encja="wplata", encja_id=id_wplaty)
    assert len(wpisy) == 1
    assert wpisy[0]["operacja"] == "wplata_zapisana"
    assert wpisy[0]["dane_przed"] is None
    assert wpisy[0]["dane_po"] is not None
    assert '"rodzaj": "skladka_zdrowotna"' in wpisy[0]["dane_po"]
    assert '"kwota": "432.54"' in wpisy[0]["dane_po"]
    assert '"okres": "2026-07"' in wpisy[0]["dane_po"]


def test_zapisz_wplate_odmowa_nie_zostawia_wpisu(tmp_path, conn, kontekst):
    """Odrzucona wpłata (zła kwota) nie ma zostawiać żadnego śladu —
    ani wiersza w `wplata`, ani wpisu w dzienniku."""
    cfg = _cfg(tmp_path)
    liczba_przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]

    with pytest.raises(Exception):
        uslugi_podatki.zapisz_wplate(
            cfg,
            conn,
            kontekst=kontekst,
            rodzaj="skladka_zdrowotna",
            data_tekst="2026-08-20",
            okres="2026-07",
            kwota_tekst="czterysta",
        )

    liczba_po = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    assert liczba_po == liczba_przed


def test_usun_wplate_zostawia_wpis_z_pelnym_stanem_sprzed_usuniecia(
    tmp_path, conn, kontekst
):
    cfg = _cfg(tmp_path)
    id_wplaty = uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst,
        rodzaj="zaliczka_pit",
        data_tekst="2026-08-20",
        okres="2026-07",
        kwota_tekst="950",
        uwagi="do skasowania",
    )

    uslugi_podatki.usun_wplate(cfg, conn, id_wplaty, kontekst=kontekst)

    wpisy = dziennik.wpisy_encji(conn, encja="wplata", encja_id=id_wplaty)
    # Dwa wpisy: zapisanie i usunięcie — historia rośnie, nie
    # nadpisuje się.
    assert len(wpisy) == 2
    wpis_usuniecia = wpisy[-1]
    assert wpis_usuniecia["operacja"] == "wplata_usunieta"
    assert wpis_usuniecia["dane_po"] is None
    assert wpis_usuniecia["dane_przed"] is not None
    assert '"rodzaj": "zaliczka_pit"' in wpis_usuniecia["dane_przed"]
    assert '"kwota": "950"' in wpis_usuniecia["dane_przed"]
    assert '"uwagi": "do skasowania"' in wpis_usuniecia["dane_przed"]


def test_usun_wplate_faktycznie_kasuje_wiersz(tmp_path, conn, kontekst):
    from eliczydlo.podatki import wplaty

    cfg = _cfg(tmp_path)
    id_wplaty = uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst,
        rodzaj="skladka_zdrowotna",
        data_tekst="2026-08-20",
        okres="2026-07",
        kwota_tekst="432,54",
    )

    uslugi_podatki.usun_wplate(cfg, conn, id_wplaty, kontekst=kontekst)

    assert wplaty.lista(conn) == []


def test_usun_wplate_nieznane_id_odmawia_i_nie_zostawia_wpisu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    liczba_przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]

    with pytest.raises(Exception):
        uslugi_podatki.usun_wplate(cfg, conn, 999999, kontekst=kontekst)

    liczba_po = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    assert liczba_po == liczba_przed


def test_zapis_wplaty_z_data_w_nastepnym_roku_mowi_w_ktorym_roku_wpis_jest(tmp_path, conn, kontekst):
    """Zaliczka za grudzień 2026 zapłacona 20.01.2027: ewidencja filtruje po roku daty wpłaty, więc
    potwierdzenie z numerem wpisu musi powiedzieć, że wpis jest w ewidencji za 2027 (bez tego wygląda
    na niezapisany przy roku 2026 w nagłówku)."""
    cfg = _cfg(tmp_path)
    wynik = uslugi_podatki.zapisz_wplate_i_tytul(
        cfg,
        conn,
        kontekst=kontekst,
        rodzaj="zaliczka_pit",
        data_tekst="2027-01-20",
        okres="2026-12",
        kwota_tekst="50,00",
    )
    assert wynik.id is not None
    assert wynik.zdanie == (
        f"Zapisano wpłatę (wpis #{wynik.id}). Wpis z datą 2027-01-20 jest w ewidencji za rok 2027."
    )
