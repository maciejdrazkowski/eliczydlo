"""JPK_PKPiR i JPK_ST na terminarzu JDG: za który rok obowiązek, z profilu
podatkowego (art. 66 ust. 1 pkt 1 i 2 ustawy zmieniającej, Dz.U. 2021 poz.
2105), i termin 30 kwietnia roku następnego, przesuwany na dzień roboczy.

Wartości oczekiwane liczone ręcznie: 30.04.2027 to piątek; 30.04.2028 to
niedziela, 1.05.2028 to poniedziałek (święto), więc termin wypada 2.05.2028."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.stare_fikstury import kontekst_testowy, zasiej_zbieg_tytulow

DZIS = date(2026, 10, 27)
POCZATEK_DZIALALNOSCI = date(2026, 7, 14)
POCZATEK_JPK = "JPK_PKPiR"

_WSPOLNE = dict(
    forma_opodatkowania="liniowy",
    kod_urzedu_skarbowego="1471",
    nazwa_urzedu="Urząd Skarbowy Testowy",
    adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
)


def _cfg(tmp_path, *, status_vat: str = "niezarejestrowany") -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {
                "data_rozpoczecia": POCZATEK_DZIALALNOSCI,
                "status_vat": status_vat,
            },
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil(conn, *, od: date, do: date | None = None, jpk: str) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        obowiazuje_do=do,
        status_vat="czynny",
        czestotliwosc_jpk=jpk,
        metoda_kasowa=False,
        **_WSPOLNE,
    )


def _profil_niezarejestrowany(conn, *, od: date, do: date) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        obowiazuje_do=do,
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        **_WSPOLNE,
    )


def _jpk_kpir(terminy):
    return [t for t in terminy if t.opis.startswith(POCZATEK_JPK)]


def test_firma_miesieczna_ma_jpk_za_2026_do_30_04_2027(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=POCZATEK_DZIALALNOSCI, jpk="miesieczna")

    terminy = _jpk_kpir(uslugi_skrzynka.terminy_podmiotu(cfg, conn, DZIS))

    assert [(t.data, t.data_ustawowa) for t in terminy] == [(date(2027, 4, 30), date(2027, 4, 30))]
    # Za 2026 r. zwolnienie z DU/2026/1695 § 1 pkt 2 znosi JPK_ST, zostaje sam JPK_PKPiR.
    assert terminy[0].opis == (
        "JPK_PKPiR (ryczałt: JPK_EWP) za 2026 r.: wysyłka do urzędu skarbowego"
    )


@pytest.mark.parametrize(
    ("dzisiaj", "rok", "termin_ustawowy", "opis"),
    [
        # 30.04.2029 to poniedziałek, bez przesunięcia.
        (
            date(2028, 10, 27),
            2028,
            date(2029, 4, 30),
            "JPK_PKPiR (ryczałt: JPK_EWP) za 2028 r.: wysyłka do urzędu skarbowego",
        ),
        # Od 2029 r. zwolnienie się kończy, więc JPK_ST wraca. 30.04.2030 to wtorek, bez przesunięcia.
        (
            date(2029, 10, 27),
            2029,
            date(2030, 4, 30),
            "JPK_PKPiR i JPK_ST (ryczałt: JPK_EWP) za 2029 r.: wysyłka do urzędu skarbowego",
        ),
    ],
)
def test_jdg_jpk_st_zwolniony_za_2026_2028_wraca_za_2029(tmp_path, conn, dzisiaj, rok, termin_ustawowy, opis):
    cfg = _cfg(tmp_path)
    _profil(conn, od=POCZATEK_DZIALALNOSCI, jpk="miesieczna")

    terminy = _jpk_kpir(uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj))

    assert [(t.data, t.data_ustawowa, t.opis) for t in terminy] == [(termin_ustawowy, termin_ustawowy, opis)]
    assert f" za {rok} r.:" in terminy[0].opis


def test_firma_kwartalna_pierwszy_plik_za_2027_przesuniety_do_2_05_2028(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=POCZATEK_DZIALALNOSCI, jpk="kwartalna")

    terminy = _jpk_kpir(uslugi_skrzynka.terminy_podmiotu(cfg, conn, DZIS))

    assert [(t.data, t.data_ustawowa) for t in terminy] == [(date(2028, 5, 2), date(2028, 4, 30))]
    assert " za 2027 r.:" in terminy[0].opis


def test_rok_mieszany_liczy_wczesniejszy_obowiazek_z_uwaga(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=POCZATEK_DZIALALNOSCI, do=date(2026, 9, 30), jpk="miesieczna")
    _profil(conn, od=date(2026, 10, 1), jpk="kwartalna")

    terminy = _jpk_kpir(uslugi_skrzynka.terminy_podmiotu(cfg, conn, DZIS))

    assert [t.data for t in terminy] == [date(2027, 4, 30)]
    assert "Rok mieszany" in terminy[0].opis


def test_firma_zwolniona_w_lipcu_i_sierpniu_ma_rok_mieszany_z_uwaga(tmp_path, conn):
    # Start 14.07: niezarejestrowana do 31.08, potem JPK_V7M. Wcześniejszy obowiązek za 2026
    # zostaje, a opis mówi, że rok jest mieszany.
    cfg = _cfg(tmp_path)
    _profil_niezarejestrowany(conn, od=POCZATEK_DZIALALNOSCI, do=date(2026, 8, 31))
    _profil(conn, od=date(2026, 9, 1), jpk="miesieczna")

    terminy = _jpk_kpir(uslugi_skrzynka.terminy_podmiotu(cfg, conn, DZIS))

    assert [t.data for t in terminy] == [date(2027, 4, 30)]
    assert "Rok mieszany" in terminy[0].opis


def test_po_30_04_2027_termin_za_2026_znika_a_za_2027_jest_przesuniety(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=POCZATEK_DZIALALNOSCI, jpk="miesieczna")

    terminy = _jpk_kpir(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 5, 1)))

    # Obowiązek za 2027 r. (wszyscy podatnicy) daje termin 30.04.2028, przesunięty na 2.05.2028.
    assert [t.data for t in terminy] == [date(2028, 5, 2)]


def test_bez_profilu_przy_czynnym_vat_nie_ma_terminu_jest_brak(tmp_path, conn):
    cfg = _cfg(tmp_path, status_vat="czynny")

    assert _jpk_kpir(uslugi_skrzynka.terminy_podmiotu(cfg, conn, DZIS)) == []
    uwaga = uslugi_skrzynka.uwaga_terminow(cfg, conn, DZIS)
    assert "nie mówi jednoznacznie" in uwaga, uwaga

    pozycje = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZIS).pozycje
    braki = [p for p in pozycje if p.identyfikator == "termin:jpk-kpir-nieustalony:2026"]
    assert len(braki) == 1, [p.identyfikator for p in pozycje]
    assert braki[0].kategoria == "Zablokowane"
    assert braki[0].termin is None
    assert braki[0].naprawa == "python -m eliczydlo podatki profil pokaz"


def test_bez_statusu_vat_nie_ma_zgadnietego_terminu_jpk_v7_jest_brak(tmp_path, conn):
    """Status VAT do uzupełnienia i brak profilu: program nie zgaduje miesięcznego JPK_V7. Zamiast
    terminu jest jeden brak z naprawą profilu, za okres 2026-10 (najbliższy termin to 25.11)."""
    cfg = _cfg(tmp_path, status_vat="")

    pozycje = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZIS).pozycje
    assert not any("JPK_V7" in t.opis for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, DZIS))
    assert [p for p in pozycje if p.termin is not None and "JPK_V7" in p.tytul] == []
    braki = [p for p in pozycje if p.identyfikator == "termin:jpk-vat-nieustalony:2026-10"]
    assert len(braki) == 1, [p.identyfikator for p in pozycje]
    assert braki[0].kategoria == "Zablokowane"
    assert braki[0].termin is None
    assert "podatki profil zapisz" in braki[0].naprawa, braki[0].naprawa


def test_cli_skrzynka_pokazuje_termin_jpk_za_2027_dla_kwartalnej(tmp_path, capsys):
    from eliczydlo.__main__ import main
    from eliczydlo.uslugi import inicjacja

    plik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie podmiotu"),
        nip="1122003017",
        nazwa="Testowy Podmiot",
        data_rozpoczecia=POCZATEK_DZIALALNOSCI,
        forma_prawna="jdg",
    ).plik_config

    assert main([
        "--config", str(plik), "podatki", "profil", "zapisz",
        "--od", POCZATEK_DZIALALNOSCI.isoformat(),
        "--forma-opodatkowania", "liniowy",
        "--status-vat", "czynny",
        "--czestotliwosc-jpk", "kwartalna",
        "--metoda-kasowa", "nie",
        "--kod-urzedu-skarbowego", "1471",
        "--nazwa-urzedu", "Urząd Skarbowy Testowy",
        "--adres-urzedu", "ul. Testowa 1, 00-001 Warszawa",
    ]) == 0
    capsys.readouterr()

    assert main(["--config", str(plik), "rozliczenie", "skrzynka", "--na-dzien", "2026-10-27"]) == 0
    wyjscie = capsys.readouterr().out

    assert POCZATEK_JPK in wyjscie
    assert "02.05.2028" in wyjscie
