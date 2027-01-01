"""Zaplanowanie zmiany profilu: jak zmiana formy od 1 stycznia rusza inne profile tego roku, co trafia do dziennika
zdarzeń i co wynik mówi wołającemu (CLI, okno, strona). Dane fikcyjne; teksty i miesiące oczekiwane liczone ręcznie."""

from __future__ import annotations

import json
from datetime import date

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.zlozenia import model as zlozenia_model
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

URZAD_STARY = ("1435", "PIERWSZY URZĄD SKARBOWY WARSZAWA-ŚRÓDMIEŚCIE")
URZAD_INNY = ("0202", "URZĄD SKARBOWY W BOLESŁAWCU")


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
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


def _zapisz_profil(cfg, conn, kontekst, *, od: str, forma: str, urzad=URZAD_STARY):
    return uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst=od,
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego=urzad[0],
        nazwa_urzedu=urzad[1],
        adres_urzedu="ul. Testowa 1",
    )


def _zaplanuj(cfg, conn, kontekst, *, od: str, forma: str, urzad=URZAD_STARY):
    return uslugi_podatki.zaplanuj_zmiane_profilu(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst=od,
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego=urzad[0],
        nazwa_urzedu=urzad[1],
        adres_urzedu="ul. Testowa 1",
    )


def _dwa_profile_roku(cfg, conn, kontekst) -> tuple[int, int]:
    """Liniowy od 1 stycznia i liniowy od 1 lipca. Zmiana od 1 lipca zamyka pierwszy profil 30 czerwca."""
    id_pierwszy = _zapisz_profil(cfg, conn, kontekst, od="2026-01-01", forma="liniowy").profil_id
    id_drugi = _zaplanuj(cfg, conn, kontekst, od="2026-07-01", forma="liniowy").profil_id
    return id_pierwszy, id_drugi


def _profile(conn) -> list[tuple]:
    return conn.execute(
        "SELECT id, obowiazuje_od, obowiazuje_do, forma_opodatkowania FROM profil_podatkowy ORDER BY id"
    ).fetchall()


def _ostatni_id_dziennika(conn) -> int:
    return conn.execute("SELECT COALESCE(MAX(id), 0) FROM dziennik_zdarzen").fetchone()[0]


def _wpisy_po(conn, po_id: int) -> list[tuple]:
    """Wpisy dziennika dopisane po `po_id` (czyli przez zaplanowanie zmiany, bez wpisów przygotowania)."""
    return conn.execute(
        "SELECT operacja, encja_id, dane_przed, dane_po FROM dziennik_zdarzen WHERE id > ? ORDER BY id",
        (po_id,),
    ).fetchall()


def test_zmiana_formy_od_1_stycznia_przestawia_oba_profile_roku_i_wpisuje_kazdy(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    id_pierwszy, id_drugi = _dwa_profile_roku(cfg, conn, kontekst)
    ostatni = _ostatni_id_dziennika(conn)

    wynik = _zaplanuj(cfg, conn, kontekst, od="2026-01-01", forma="skala", urzad=URZAD_STARY)

    assert wynik.profil_id == id_pierwszy
    assert [wiersz[3] for wiersz in _profile(conn)] == ["skala", "skala"]
    assert wynik.ostrzezenia == ()
    assert wynik.zmiany == (
        f"profil nr {id_pierwszy}, okres od 2026-01-01 do 2026-06-30, forma liniowy → skala.",
        f"profil nr {id_drugi}, okres od 2026-07-01 bez końca, forma liniowy → skala.",
    )
    wpisy = _wpisy_po(conn, ostatni)
    assert [(w[0], w[1]) for w in wpisy] == [
        ("profil_podatkowy_poprawiony", id_pierwszy),
        ("profil_podatkowy_poprawiony", id_drugi),
    ]
    assert json.loads(wpisy[0][2])["forma_opodatkowania"] == "liniowy"
    assert json.loads(wpisy[0][3])["forma_opodatkowania"] == "skala"
    assert json.loads(wpisy[1][2])["forma_opodatkowania"] == "liniowy"
    assert json.loads(wpisy[1][3])["forma_opodatkowania"] == "skala"


def test_zmiana_formy_z_zlozona_dra_w_drugim_profilu_wymienia_jej_miesiac(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _dwa_profile_roku(cfg, conn, kontekst)
    zlozenia_model.zapisz(
        conn, kanal="zus_dra", rodzaj="ZUS DRA", zlozono="2026-04-10", status="przyjete", okres="2026-03"
    )
    zlozenia_model.zapisz(
        conn, kanal="zus_dra", rodzaj="ZUS DRA", zlozono="2026-10-10", status="przyjete", okres="2026-09"
    )

    wynik = _zaplanuj(cfg, conn, kontekst, od="2026-01-01", forma="skala", urzad=URZAD_STARY)

    # Miesiąc 2026-03 należy do pierwszego profilu, 2026-09 do drugiego. Oba przestawiają formę, więc oba
    # trafiają do ostrzeżenia, posortowane i bez powtórzeń.
    assert len(wynik.ostrzezenia) == 1
    assert "DRA za miesiące 2026-03, 2026-09 jest już złożona" in wynik.ostrzezenia[0]


def test_zmiana_samego_urzedu_od_1_stycznia_to_jeden_wpis_bez_ostrzezenia_dra(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    id_profilu = _zapisz_profil(cfg, conn, kontekst, od="2026-01-01", forma="liniowy").profil_id
    zlozenia_model.zapisz(
        conn, kanal="zus_dra", rodzaj="ZUS DRA", zlozono="2026-02-10", status="przyjete", okres="2026-01"
    )
    ostatni = _ostatni_id_dziennika(conn)

    wynik = _zaplanuj(cfg, conn, kontekst, od="2026-01-01", forma="liniowy", urzad=URZAD_INNY)

    assert wynik.profil_id == id_profilu
    assert wynik.ostrzezenia == ()
    assert wynik.zmiany == (
        f"profil nr {id_profilu}, okres od 2026-01-01 bez końca, forma liniowy bez zmian.",
    )
    assert [(w[0], w[1]) for w in _wpisy_po(conn, ostatni)] == [("profil_podatkowy_poprawiony", id_profilu)]


def test_zmiana_urzedu_w_srodku_roku_domyka_stary_profil_i_zaklada_nowy_z_dwoma_wpisami(tmp_path, conn, kontekst):
    """Domknięcie to zmiana istniejącego profilu, więc ma własny wpis, a nowy profil ma swój. Dwa wpisy, bez DRA,
    bo forma się nie zmienia."""
    cfg = _cfg(tmp_path)
    id_pierwszy = _zapisz_profil(cfg, conn, kontekst, od="2026-01-01", forma="liniowy").profil_id
    ostatni = _ostatni_id_dziennika(conn)

    wynik = _zaplanuj(cfg, conn, kontekst, od="2026-07-01", forma="liniowy", urzad=URZAD_INNY)

    assert wynik.ostrzezenia == ()
    assert wynik.zmiany == (
        f"profil nr {id_pierwszy}, okres od 2026-01-01 do 2026-06-30, forma liniowy bez zmian "
        "(wcześniej okres od 2026-01-01 bez końca).",
        f"nowy profil nr {wynik.profil_id}, okres od 2026-07-01 bez końca, forma liniowy bez zmian.",
    )
    assert [(w[0], w[1]) for w in _wpisy_po(conn, ostatni)] == [
        ("profil_podatkowy_poprawiony", id_pierwszy),
        ("profil_podatkowy_zmiana_zaplanowana", wynik.profil_id),
    ]


def _pola(*, od: str | None = None, jpk: str) -> dict[str, object]:
    pola: dict[str, object] = {
        "forma_opodatkowania": "liniowy",
        "status_vat": "czynny",
        "czestotliwosc_jpk": jpk,
        "kod_urzedu_skarbowego": URZAD_STARY[0],
        "nazwa_urzedu": URZAD_STARY[1],
        "adres_urzedu": "ul. Testowa 1",
    }
    return pola if od is None else {**pola, "obowiazuje_od_tekst": od}


@pytest.mark.parametrize("droga", ["popraw", "zaplanuj"])
def test_podstawa_przejscia_przy_korekcie_w_miejscu_jest_w_dzienniku(tmp_path, conn, kontekst, droga):
    """Podstawa przejścia nie jest polem profilu, więc jej jedyny ślad to dziennik, także gdy zmiana od 1 stycznia
    koryguje istniejący profil, a nie zakłada nowego."""
    cfg = _cfg(tmp_path)
    id_profilu = uslugi_podatki.zapisz_profil_podatkowy(
        cfg, conn, kontekst=kontekst, metoda_kasowa=False, **_pola(od="2026-01-01", jpk="kwartalna")
    ).profil_id
    ostatni = _ostatni_id_dziennika(conn)

    if droga == "popraw":
        uslugi_podatki.popraw_profil(
            cfg, conn, kontekst=kontekst, profil_id=id_profilu, podstawa_przejscia="prog_zal15", **_pola(jpk="miesieczna")
        )
    else:
        uslugi_podatki.zaplanuj_zmiane_profilu(
            cfg, conn, kontekst=kontekst, podstawa_przejscia="prog_zal15", **_pola(od="2026-01-01", jpk="miesieczna")
        )

    ((operacja, encja_id, _przed, po),) = [tuple(w) for w in _wpisy_po(conn, ostatni)]
    assert (operacja, encja_id) == ("profil_podatkowy_poprawiony", id_profilu)
    assert json.loads(po)["podstawa_przejscia"] == "prog_zal15"


def test_metoda_kasowa_tak_nie_przechodzi_po_cichu_na_profil_miesieczny(tmp_path, conn, kontekst):
    """Odpowiedź „tak” z kwartalnego profilu nie przechodzi na miesięczny. Przed poprawką zaplanowanie zostawiało
    odpowiedź pustą, czyli kasowało zapisane „tak” bez wiedzy podatnika. Teraz zmiana odmawia bez zapisu, a jawne „nie”
    przechodzi. Po odmowie zostaje jeden wiersz, po jawnym „nie” kolumna `metoda_kasowa` ma wartość 0."""
    cfg = _cfg(tmp_path)
    uslugi_podatki.zapisz_profil_podatkowy(
        cfg, conn, kontekst=kontekst, metoda_kasowa=True, **_pola(od="2026-01-01", jpk="kwartalna")
    )

    with pytest.raises(NieprawidloweDaneError, match="nie przechodzi na ten profil"):
        uslugi_podatki.zaplanuj_zmiane_profilu(
            cfg, conn, kontekst=kontekst, **_pola(od="2026-07-01", jpk="miesieczna")
        )
    assert conn.execute("SELECT COUNT(*) FROM profil_podatkowy").fetchone()[0] == 1

    wynik = uslugi_podatki.zaplanuj_zmiane_profilu(
        cfg, conn, kontekst=kontekst, metoda_kasowa=False, **_pola(od="2026-07-01", jpk="miesieczna")
    )

    wiersz = conn.execute(
        "SELECT czestotliwosc_jpk, metoda_kasowa FROM profil_podatkowy WHERE id = ?", (wynik.profil_id,)
    ).fetchone()
    assert tuple(wiersz) == ("miesieczna", 0)


def test_odmowa_w_trakcie_cofa_profile_i_dziennik(tmp_path, conn, kontekst):
    """Złożony PIT-36L za 2026 blokuje zmianę formy roku. Odmowa przychodzi po tym, jak pierwszy profil już został
    skorygowany w bazie, więc cofnięcie musi objąć i profile, i dziennik."""
    cfg = _cfg(tmp_path)
    _dwa_profile_roku(cfg, conn, kontekst)
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="PIT-36L", zlozono="2027-04-30", status="przyjete", okres="2026"
    )
    profile_przed = _profile(conn)
    ostatni = _ostatni_id_dziennika(conn)

    with pytest.raises(PodatkiError, match="PIT-36L za 2026"):
        _zaplanuj(cfg, conn, kontekst, od="2026-01-01", forma="skala", urzad=URZAD_STARY)

    assert _profile(conn) == profile_przed
    assert _wpisy_po(conn, ostatni) == []


def test_popraw_kwartalnego_na_miesieczne_z_v7k_za_pierwszy_kwartal_ostrzega(tmp_path, conn, kontekst):
    """Profil kwartalny od 1.07 z JPK_V7K za lipiec. Korekta w miejscu na miesięczny z podstawą progu załącznika nr 15
    przechodzi (JPK_V7K za ten kwartał nie blokuje przejścia), a wynik mówi, że za lipiec trzeba złożyć JPK_V7M.
    Bez tego ostrzeżenia `popraw` milczało, choć zaplanuj-zmiane już je pokazuje."""
    cfg = _cfg(tmp_path)
    id_profilu = uslugi_podatki.zapisz_profil_podatkowy(
        cfg, conn, kontekst=kontekst, metoda_kasowa=False, **_pola(od="2026-07-01", jpk="kwartalna")
    ).profil_id
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7K", zlozono="2026-08-25", status="przyjete", okres="2026-07"
    )

    wynik = uslugi_podatki.popraw_profil(
        cfg, conn, kontekst=kontekst, profil_id=id_profilu, podstawa_przejscia="prog_zal15",
        **_pola(jpk="miesieczna"),
    )

    assert wynik.profil_id == id_profilu
    assert any("złożono już JPK_V7K za 2026-07" in w for w in wynik.ostrzezenia)


def _cfg_rozpoczecie(tmp_path, dzien: date) -> Konfiguracja:
    """Jak `_cfg`, ale działalność zaczyna się `dzien`, więc rok rozpoczęcia nie zaczyna się 1 stycznia."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": dzien},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


def _dwa_profile_rozpoczecia(cfg, conn, kontekst) -> tuple[int, int]:
    """Skala od 15.03.2026 (rozpoczęcie działalności) i skala od 01.06.2026. Zmiana od 1.06 zamyka pierwszy profil 31.05."""
    id_pierwszy = _zapisz_profil(cfg, conn, kontekst, od="2026-03-15", forma="skala").profil_id
    id_drugi = _zaplanuj(cfg, conn, kontekst, od="2026-06-01", forma="skala").profil_id
    return id_pierwszy, id_drugi


def test_popraw_formy_w_roku_rozpoczecia_przestawia_wszystkie_nieryczaltowe_profile_roku(tmp_path, conn, kontekst):
    """Błędna skala w roku rozpoczęcia z dwoma profilami: `popraw` na liniowy zmienia formę w obu, bo rok nie zaczyna się
    1 stycznia i zmiany od 1 stycznia dla niego nie ma. Każdy przestawiony profil ma swój wpis w dzienniku i zdanie w wyniku."""
    cfg = _cfg_rozpoczecie(tmp_path, date(2026, 3, 15))
    id_pierwszy, id_drugi = _dwa_profile_rozpoczecia(cfg, conn, kontekst)
    ostatni = _ostatni_id_dziennika(conn)

    wynik = uslugi_podatki.popraw_profil(
        cfg, conn, kontekst=kontekst, profil_id=id_pierwszy,
        **{**_pola(jpk="miesieczna"), "forma_opodatkowania": "liniowy"},
    )

    assert [(wiersz[0], wiersz[3]) for wiersz in _profile(conn)] == [(id_pierwszy, "liniowy"), (id_drugi, "liniowy")]
    assert wynik.ostrzezenia == ()
    assert wynik.zmiany == (f"profil nr {id_drugi}, okres od 2026-06-01 bez końca, forma skala → liniowy.",)
    assert [(w[0], w[1]) for w in _wpisy_po(conn, ostatni)] == [
        ("profil_podatkowy_poprawiony", id_pierwszy),
        ("profil_podatkowy_poprawiony", id_drugi),
    ]


def test_popraw_formy_w_roku_rozpoczecia_ze_zlozonym_zeznaniem_cofa_profile_i_dziennik(tmp_path, conn, kontekst):
    """Złożony PIT-36L za 2026 blokuje zmianę formy. Odmowa przychodzi przed zapisem albo w trakcie, więc baza i dziennik
    wracają do stanu sprzed korekty."""
    cfg = _cfg_rozpoczecie(tmp_path, date(2026, 3, 15))
    id_pierwszy, _ = _dwa_profile_rozpoczecia(cfg, conn, kontekst)
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="PIT-36L", zlozono="2027-04-30", status="przyjete", okres="2026"
    )
    profile_przed = _profile(conn)
    ostatni = _ostatni_id_dziennika(conn)

    with pytest.raises(PodatkiError, match="PIT-36L za 2026"):
        uslugi_podatki.popraw_profil(
            cfg, conn, kontekst=kontekst, profil_id=id_pierwszy,
            **{**_pola(jpk="miesieczna"), "forma_opodatkowania": "liniowy"},
        )

    assert _profile(conn) == profile_przed
    assert _wpisy_po(conn, ostatni) == []
