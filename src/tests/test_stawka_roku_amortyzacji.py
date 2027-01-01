"""Zmiana stawki amortyzacyjnej na rok podatkowy (art. 22i ust. 9 PIT, art. 16i ust. 9 CIT,
DU/2026/1585 art. 1 pkt 9 i art. 2 pkt 8): liczby planu, granice ust. 2–5, terminy
zeznania i odmowy przez `uslugi.kpir.zmien_stawke_roku`, na obu torach (KPiR i księgi).

Oczekiwane kwoty liczone ręcznie: 100 000 zł × 20 % / 12 = 1 666,666… → 1 666,67 zł;
rok 2027 sumuje się do 100 000 × 20 % = 20 000,00 zł, bo grudniowa rata wyrównuje rok
(1 666,67 × 11 + 1 666,63 = 20 000,00). Obniżenie do 10 %: 833,33 zł miesięcznie,
10 000,00 zł rocznie (grudzień 833,37 zł).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import kst as kst_slownik
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.ksiegi import amortyzacja as ksiegi_amortyzacja
from eliczydlo.podatki import amortyzacja_stawki, rejestr_regul
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.zlozenia import model as zlozenia_model
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny

KST_MASZYNA = "803"  # Wykaz 14 %, grupa 8: podwyższenie do 2,0 (szybki postęp)
DZIS_PRZED_TERMINEM = date(2027, 6, 1)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path, forma: str) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nip": "1122003017",
                "nazwa": "kowalski.example Jan Kowalski",
                "forma_prawna": forma,
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


@pytest.fixture
def cfg_jdg(tmp_path) -> Konfiguracja:
    return _cfg(tmp_path, "jdg")


@pytest.fixture
def cfg_spolka(tmp_path) -> Konfiguracja:
    return _cfg(tmp_path, "sp_zoo")


def _maszyna(
    conn: sqlite3.Connection, stawka: str = "0.14", kst: str = KST_MASZYNA, niemieszkalny: bool = False
) -> int:
    return kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Maszyna",
        kst,
        date(2026, 1, 15),
        Decimal("100000"),
        Decimal(stawka),
        potwierdzam_niemieszkalny=niemieszkalny,
    )


def _zmien(cfg, conn, srodek_id: int, rok: int, stawka: str, podstawa: str | None = None,
           dzis: date = DZIS_PRZED_TERMINEM) -> None:
    uslugi_kpir.zmien_stawke_roku(
        cfg,
        conn,
        kontekst=kontekst_testowy("test stawki na rok"),
        srodek_trwaly_id=srodek_id,
        rok=rok,
        stawka=Decimal(stawka),
        podstawa=podstawa,
        dzis=dzis,
    )


def _plan_roku(conn: sqlite3.Connection, srodek_id: int, rok: int) -> list[tuple[str, Decimal]]:
    return [
        (p.miesiac, p.kwota)
        for p in kpir_srodki_trwale.plan_odpisow(conn, srodek_id)
        if p.miesiac.startswith(str(rok))
    ]


# --- kwoty planu: podwyższenie i obniżenie na rok 2027 ---


def test_podwyzszenie_do_20_procent_daje_20000_zl_w_2027(conn, cfg_jdg):
    srodek_id = _maszyna(conn)
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep")

    rok_2027 = _plan_roku(conn, srodek_id, 2027)
    kwoty = [kwota for _, kwota in rok_2027]
    assert len(kwoty) == 12
    assert kwoty[0] == Decimal("1666.67")  # 100 000 × 20 % / 12, do grosza
    assert kwoty[-1] == Decimal("1666.63")  # grudzień wyrównuje rok do 20 000,00
    assert sum(kwoty) == Decimal("20000.00")


def test_zmiana_na_2027_nie_rusza_roku_2026_ani_planu_dalej(conn, cfg_jdg):
    srodek_id = _maszyna(conn)
    base = kpir_srodki_trwale.plan_odpisow(conn, srodek_id)
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep")
    po = kpir_srodki_trwale.plan_odpisow(conn, srodek_id)

    assert [p.kwota for p in po if p.miesiac.startswith("2026")] == [
        p.kwota for p in base if p.miesiac.startswith("2026")
    ]
    assert po[0].kwota == Decimal("1166.67")  # 100 000 × 14 % / 12
    # Po 2027 stawka wraca do bazowej: 2028 to znowu 1 166,67 zł miesięcznie.
    assert [p.kwota for p in po if p.miesiac.startswith("2028")][0] == Decimal("1166.67")
    assert sum(p.kwota for p in po) == Decimal("100000.00")


def test_obnizenie_do_10_procent_daje_10000_zl_w_2027(conn, cfg_jdg):
    srodek_id = _maszyna(conn)
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.10")

    rok_2027 = _plan_roku(conn, srodek_id, 2027)
    kwoty = [kwota for _, kwota in rok_2027]
    assert kwoty[0] == Decimal("833.33")
    assert kwoty[-1] == Decimal("833.37")
    assert sum(kwoty) == Decimal("10000.00")


def test_zmiana_jest_zapisana_w_tabeli_i_w_dzienniku(conn, cfg_jdg):
    srodek_id = _maszyna(conn)
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep")

    wiersz = conn.execute(
        "SELECT rok, stawka, podstawa FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?",
        (srodek_id,),
    ).fetchone()
    assert tuple(wiersz) == (2027, "0.20", "szybki_postep")
    dziennik = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zmiana_stawki_amortyzacji_na_rok'"
    ).fetchone()[0]
    assert dziennik == 1


def test_ponowna_zmiana_za_ten_sam_rok_zastepuje_stara(conn, cfg_jdg):
    srodek_id = _maszyna(conn)
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep")
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.10")

    assert conn.execute(
        "SELECT COUNT(*) FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()[0] == 1
    assert sum(k for _, k in _plan_roku(conn, srodek_id, 2027)) == Decimal("10000.00")


# --- odmowy: rok, termin, złożone zeznanie, odpisy w KPiR ---


def test_zmiana_za_2026_jest_odmowa(conn, cfg_jdg):
    srodek_id = _maszyna(conn)
    with pytest.raises(PodatkiError) as blad:
        _zmien(cfg_jdg, conn, srodek_id, 2026, "0.20", podstawa="szybki_postep")
    assert blad.value.kod == "podatki.zmiana_stawki_przed_przepisem"


@pytest.mark.parametrize(
    ("dzis", "dozwolona"),
    [(date(2028, 5, 2), True), (date(2028, 5, 3), False)],
    ids=["ostatni_dzien_terminu_PIT", "po_terminie_PIT"],
)
def test_zmiana_za_2027_konczy_sie_terminem_zeznania_pit(conn, cfg_jdg, dzis, dozwolona):
    # 30.04.2028 to niedziela: termin przesuwa się na 2.05.2028 (dzień roboczy).
    srodek_id = _maszyna(conn)
    if dozwolona:
        _zmien(cfg_jdg, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep", dzis=dzis)
        assert sum(k for _, k in _plan_roku(conn, srodek_id, 2027)) == Decimal("20000.00")
    else:
        with pytest.raises(PodatkiError) as blad:
            _zmien(cfg_jdg, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep", dzis=dzis)
        assert blad.value.kod == "podatki.zmiana_stawki_po_terminie"
        assert "2028-05-02" in str(blad.value)


@pytest.mark.parametrize(
    ("cfg_nazwa", "rodzaj"),
    [("cfg_jdg", "PIT-36L"), ("cfg_jdg", "PIT-36"), ("cfg_spolka", "CIT-8")],
    ids=["pit36l_liniowy", "pit36_skala", "cit8_spolka"],
)
def test_zlozone_zeznanie_za_rok_blokuje_zmiane(conn, request, cfg_nazwa, rodzaj):
    # Każdy warunek z `uslugi.kpir.zmien_stawke_roku` osobno: usunięcie któregokolwiek z nich czerwieni
    # test. Okres '2027' to rok, za który złożono zeznanie (PIT-36L, PIT-36 i CIT-8 są roczne).
    cfg = request.getfixturevalue(cfg_nazwa)
    if cfg_nazwa == "cfg_spolka":
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst_testowy("okres obrotowy 2027"),
            nazwa="2027",
            data_od=date(2027, 1, 1),
            data_do=date(2027, 12, 31),
        )
    srodek_id = _maszyna(conn)
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj=rodzaj, zlozono="2028-04-20", okres="2027"
    )
    with pytest.raises(PodatkiError) as blad:
        _zmien(cfg, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep")
    assert blad.value.kod == "podatki.zmiana_stawki_zlozone_zeznanie"
    assert conn.execute("SELECT COUNT(*) FROM srodek_stawka_roku").fetchone()[0] == 0


def test_odpis_zaksiegowany_w_kpir_za_rok_blokuje_zmiane(conn, cfg_jdg):
    srodek_id = _maszyna(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2027, 1, 2), wartosc=Decimal("0")
    )
    kpir_srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2027-02")

    with pytest.raises(KpirError) as blad:
        _zmien(cfg_jdg, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep")
    assert blad.value.kod == "kpir.zmiana_stawki_odpisy_zaksiegowane"


# --- granice ust. 2–5 i stan składnika ---


@pytest.mark.parametrize(
    ("stawka", "podstawa", "kod"),
    [
        ("0.30", "szybki_postep", "podatki.zmiana_stawki_poza_granicami"),  # 14 % × 2,0 = 28 %
        ("0.20", "intensywne", "podatki.zmiana_stawki_poza_granicami"),  # 803 to grupa 8: 14 % × 1,4 = 19,6 %
        ("0.20", None, "podatki.zmiana_stawki_brak_podstawy"),
        ("0.20", "budynki_zle", "podatki.zmiana_stawki_grupa_poza_przypadkiem"),  # 803 to nie budynek
        ("0.14", None, "podatki.zmiana_stawki_bez_zmiany"),
        ("0.10", "szybki_postep", "podatki.zmiana_stawki_podstawa_przy_obnizeniu"),
        ("1.5", None, "podatki.zmiana_stawki_poza_granicami"),
    ],
)
def test_zmiana_poza_granicami_jest_odmowa(conn, cfg_jdg, stawka, podstawa, kod):
    srodek_id = _maszyna(conn)
    with pytest.raises(PodatkiError) as blad:
        _zmien(cfg_jdg, conn, srodek_id, 2027, stawka, podstawa=podstawa)
    assert blad.value.kod == kod
    assert conn.execute(
        "SELECT COUNT(*) FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()[0] == 0


def test_intensywne_granica_1_4_dla_grupy_4(conn, cfg_jdg):
    # Komputer 491 (Wykaz 30 %, grupa 4): 30 % × 1,4 = 42 % jest granicą; 45 % jest poza nią.
    srodek_id = _maszyna(conn, stawka="0.30", kst="491")
    with pytest.raises(PodatkiError) as blad:
        _zmien(cfg_jdg, conn, srodek_id, 2027, "0.45", podstawa="intensywne")
    assert blad.value.kod == "podatki.zmiana_stawki_poza_granicami"

    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.42", podstawa="intensywne")
    assert conn.execute(
        "SELECT stawka FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()[0] == "0.42"


def test_intensywne_obejmuje_grupe_8_z_granica_1_4(conn, cfg_jdg):
    # 803 (grupa 8, Wykaz 14 %): 14 % × 1,4 = 19,6 % jest granicą przypadku intensywnego.
    # Grupa 8 była odrzucana kodem zmiana_stawki_grupa_poza_przypadkiem.
    srodek_id = _maszyna(conn)
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.196", podstawa="intensywne")
    assert conn.execute(
        "SELECT stawka FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()[0] == "0.196"


def test_stawka_skladnika_spoza_wykazu_blokuje_zmiane(conn, cfg_jdg):
    # Stawka indywidualna (0,40 przy Wykazie 0,30 dla 491, czyli 487) nie jest stawką, którą art. 22i
    # ust. 2–5 zmienia. Symbolu 803 nie używamy: wiersz 803 jest węższy, więc 20 % z wiersza 8 jest
    # dla niego dopuszczalnym punktem (test_kpir_srodki_metody_limity pilnuje tej reguły).
    # Przy nowym środku 40 % odmawia się przy przyjęciu, więc składnik jest używany (art. 22j): 20 000 zł,
    # okres 24 miesiące, 0,40 × 24 = 9,6 ≤ 12.
    srodek_id = kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Maszyna", "491", date(2026, 1, 15), Decimal("20000"), Decimal("0.40"),
        uzywany=True, rodzaj_stawki="indywidualna",
    )
    with pytest.raises(PodatkiError) as blad:
        _zmien(cfg_jdg, conn, srodek_id, 2027, "0.25", podstawa="szybki_postep")
    assert blad.value.kod == "podatki.zmiana_stawki_nie_z_wykazu"


def test_wnip_i_metoda_inna_niz_liniowa_sa_odmowa(conn, cfg_jdg):
    srodek_id = kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Program",
        KST_MASZYNA,
        date(2026, 1, 15),
        Decimal("100000"),
        Decimal("0.14"),
        metoda="degresywna",
    )
    with pytest.raises(PodatkiError) as blad:
        _zmien(cfg_jdg, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep")
    assert blad.value.kod == "podatki.zmiana_stawki_metoda"


# --- tor spółki: księgi rachunkowe, termin CIT-8 ---


def test_spolka_zmienia_plan_podatkowy_za_2027_i_zamyka_sie_terminem_cit8(conn, cfg_spolka):
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres obrotowy 2027"),
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )
    srodek_id = _maszyna(conn)
    _zmien(cfg_spolka, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep")

    podatkowy_2027 = [
        r.kwota_podatkowa
        for r in ksiegi_amortyzacja.plan_amortyzacji(conn, srodek_id)
        if r.miesiac.startswith("2027")
    ]
    assert sum(podatkowy_2027) == Decimal("20000.00")
    assert podatkowy_2027[0] == Decimal("1666.67")

    # Termin CIT-8 za rok kalendarzowy 2027: koniec trzeciego miesiąca, 31.03.2028.
    with pytest.raises(PodatkiError) as blad:
        _zmien(cfg_spolka, conn, srodek_id, 2027, "0.10", dzis=date(2028, 4, 1))
    assert blad.value.kod == "podatki.zmiana_stawki_po_terminie"


def test_spolka_bez_okresu_obrotowego_za_rok_jest_odmowa(conn, cfg_spolka):
    srodek_id = _maszyna(conn)
    with pytest.raises(PodatkiError) as blad:
        _zmien(cfg_spolka, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep")
    assert blad.value.kod == "podatki.zmiana_stawki_brak_okresu"


# --- symbol węższy niż rodzaj: punkt odniesienia to stawka składnika (obie stawki Wykazu) ---


@pytest.mark.parametrize(
    ("kst", "stawka_skladnika"),
    [("103", "0.10"), ("103", "0.025"), ("101", "0.025")],
)
def test_obnizenie_na_2027_wezszy_i_pelny_symbol(conn, cfg_jdg, kst, stawka_skladnika):
    # 103 (kiosk, 10 %) i 103 z 2,5 % to dwa punkty odniesienia tego samego symbolu; 101 jest
    # pełnym symbolem i startuje z Wykazu. Obniżenie do 2 % daje 100 000 × 2 % = 2 000,00 zł.
    srodek_id = _maszyna(conn, stawka=stawka_skladnika, kst=kst, niemieszkalny=True)
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.02")
    assert sum(k for _, k in _plan_roku(conn, srodek_id, 2027)) == Decimal("2000.00")


def test_zmiana_na_rok_wezszego_ze_stawka_spoza_wykazu_odmawia():
    # Przyjęcie 20 % dla kiosku (103, Wykaz 10 %) odmawia już przy przyjęciu (art. 22i ust. 1), więc
    # odmowę punktu zmiany sprawdza się wprost: 20 % nie należy do żadnego z dwóch wierszy Wykazu.
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_do_zmiany_na_rok("103", Decimal("0.20"), date(2026, 1, 15))
    assert blad.value.kod == "kpir.kst_wezszy_wyjatek"


def test_powrot_do_stawki_z_wykazu_usuwa_zapisana_zmiane(conn, cfg_jdg):
    # Literówka 2 % zamiast 20 % na 2027, potem cofnięcie do stawki z Wykazu (803: 14 %). Wpis na rok znika,
    # więc plan 2027 wraca do planu sprzed zmiany: bez zmiany stawki rata to 100 000 × 14 % / 12 = 1 166,666… → 1 166,67 zł
    # w każdym miesiącu (grudniowe wyrównanie działa tylko w roku ze zmienioną stawką, `rozklad_liniowy`).
    srodek_id = _maszyna(conn)
    plan_przed_zmiana = kpir_srodki_trwale.plan_odpisow(conn, srodek_id)
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.02")
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.14")

    assert conn.execute(
        "SELECT COUNT(*) FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()[0] == 0
    assert kpir_srodki_trwale.plan_odpisow(conn, srodek_id) == plan_przed_zmiana
    kwoty = [kwota for _, kwota in _plan_roku(conn, srodek_id, 2027)]
    assert len(kwoty) == 12
    assert kwoty[0] == Decimal("1166.67")
    assert kwoty[-1] == Decimal("1166.67")
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zmiana_stawki_amortyzacji_na_rok'"
    ).fetchone()[0] == 2


# --- reguły zmiany bez bazy (plan liniowy i walidator) ---


def test_awaria_dziennika_nie_zostawia_zapisanej_stawki(conn, cfg_jdg, monkeypatch):
    # Zapis stawki i wpis w dzienniku idą jedną transakcją (`zmien_stawke_roku`): awaria dziennika cofa też stawkę.
    from eliczydlo.core import dziennik as core_dziennik

    srodek_id = _maszyna(conn)
    oryginalny_zapisz = core_dziennik.zapisz

    def zapisz_z_awaria(*args, **kwargs):
        if kwargs.get("operacja") == "zmiana_stawki_amortyzacji_na_rok":
            raise OSError("dziennik niedostępny")
        return oryginalny_zapisz(*args, **kwargs)

    monkeypatch.setattr(core_dziennik, "zapisz", zapisz_z_awaria)
    with pytest.raises(OSError):
        _zmien(cfg_jdg, conn, srodek_id, 2027, "0.20", podstawa="szybki_postep")

    assert conn.execute(
        "SELECT COUNT(*) FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()[0] == 0


def test_rozklad_liniowy_bez_zmian_jak_dotad():
    # Bez wpisów na rok plan to rata wartość × stawka / 12, reszta w ostatniej racie.
    plan = amortyzacja_stawki.rozklad_liniowy(Decimal("100"), Decimal("0.1"), {}, 2026, 1)
    assert plan[0] == ("2026-01", Decimal("0.83"))
    assert sum(k for _, k in plan) == Decimal("100")
    assert plan[-1][1] < Decimal("0.83")


def test_walidator_przypadek_nie_pasuje_do_grupy_budynkow():
    with pytest.raises(PodatkiError) as blad:
        amortyzacja_stawki.sprawdz_zmiane(
            rok=2027,
            stawka=Decimal("0.20"),
            podstawa="budynki_zle",
            stawka_wykazu=Decimal("0.14"),
            stawka_skladnika=Decimal("0.14"),
            grupa_kst="8",
            wiersz_roku=False,
        )
    assert blad.value.kod == "podatki.zmiana_stawki_grupa_poza_przypadkiem"


# --- stawka obniżona przy przyjęciu (art. 22i ust. 5 i 9) ---
#
# 491 (komputer, Wykaz 30 %, grupa 4) nie jest wierszem węższym, więc punktem zmiany jest
# stawka z Wykazu. Składnik 100 000 zł przyjęty z 20 % (obniżenie z Wykazu) rodzajem `obnizona`.


def _obnizony(conn: sqlite3.Connection, rodzaj: str | None = "obnizona") -> int:
    return kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Komputer",
        "491",
        date(2026, 1, 15),
        Decimal("100000"),
        Decimal("0.20"),
        rodzaj_stawki=rodzaj,
    )


def test_obnizona_stawka_wraca_do_wykazu_na_2027(conn, cfg_jdg):
    # Wykaz 30 % × 100 000 zł = 30 000,00 zł za 2027: powrót do stawki z Wykazu, bez przypadku.
    srodek_id = _obnizony(conn)
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.30")
    assert sum(k for _, k in _plan_roku(conn, srodek_id, 2027)) == Decimal("30000.00")


def test_obnizona_stawka_cofnieta_do_obnizonej_usuwa_wpis_na_rok(conn, cfg_jdg):
    # Literówka 2 % na 2027, potem powrót do obniżonych 20 % składnika: wpis znika, rata 100 000 × 20 % / 12.
    srodek_id = _obnizony(conn)
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.02")
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.20")

    assert conn.execute(
        "SELECT COUNT(*) FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()[0] == 0
    assert _plan_roku(conn, srodek_id, 2027)[0][1] == Decimal("1666.67")


def test_obnizona_stawka_podwyzszana_do_granicy_od_wykazu(conn, cfg_jdg):
    # Granica liczy się od Wykazu, nie od obniżonych 20 %: 30 % × 1,4 = 42 %, czyli 42 000,00 zł.
    srodek_id = _obnizony(conn)
    _zmien(cfg_jdg, conn, srodek_id, 2027, "0.42", podstawa="intensywne")
    assert sum(k for _, k in _plan_roku(conn, srodek_id, 2027)) == Decimal("42000.00")


def test_obnizona_stawka_powyzej_granicy_od_wykazu_jest_odmowa(conn, cfg_jdg):
    srodek_id = _obnizony(conn)
    with pytest.raises(PodatkiError) as blad:
        _zmien(cfg_jdg, conn, srodek_id, 2027, "0.45", podstawa="intensywne")
    assert blad.value.kod == "podatki.zmiana_stawki_poza_granicami"


def test_stawka_indywidualna_nie_podlega_zmianie_na_rok(conn, cfg_jdg):
    srodek_id = _obnizony(conn, rodzaj="indywidualna")
    with pytest.raises(PodatkiError) as blad:
        _zmien(cfg_jdg, conn, srodek_id, 2027, "0.30")
    assert blad.value.kod == "podatki.zmiana_stawki_nie_z_wykazu"


def test_przyjecie_obnizonej_stawki_nie_moze_byc_rowna_wykazowi(conn):
    with pytest.raises(KpirError) as blad:
        kpir_srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Komputer", "491", date(2026, 1, 15), Decimal("100000"), Decimal("0.30"),
            rodzaj_stawki="obnizona",
        )
    assert blad.value.kod == "kpir.stawka_nie_obnizona"


def test_rodzaj_stawki_bez_podanej_stawki_jest_odmowa(conn):
    with pytest.raises(KpirError) as blad:
        kpir_srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Komputer", "491", date(2026, 1, 15), Decimal("100000"), rodzaj_stawki="obnizona"
        )
    assert blad.value.kod == "kpir.rodzaj_stawki_bez_stawki"


# --- plan przy zawieszeniu (art. 22c pkt 5 ustawy o PIT) i zmianie stawki na rok ---
#
# Ręcznie: 12 000 zł, stawka 30 % (rata 12 000 × 30 % / 12 = 300,00 zł), składnik przyjęty 10.12.2026, więc pierwszy
# odpis za 01.2027. Zawieszenie od 15.12.2026 do 31.12.2027 zakazuje odpisów od 01.2027 do 12.2027. Na 2028 stawka
# 10 %: rata 12 000 × 10 % / 12 = 100,00 zł, rok 2028 = 1 200,00 zł (grudniowe wyrównanie 1 200,00 − 100,00 × 11 =
# 100,00 zł). Lata 2029–2031 wracają do 30 %: 3 × 3 600,00 zł. Suma: 1 200 + 3 × 3 600 = 12 000,00 zł, czyli 48 miesięcy
# od 01.2028 do 12.2031.


def _uzywany_30(conn: sqlite3.Connection) -> int:
    return kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Maszyna używana", "8", date(2026, 12, 10), Decimal("12000"), Decimal("0.30"), uzywany=True
    )


def _zawieszenie(conn: sqlite3.Connection, od: str, do: str) -> None:
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)", (od, do, "wniosek CEIDG testowy")
    )


def test_zawieszenie_nie_przesuwa_stawki_roku_na_cudze_miesiace(conn: sqlite3.Connection):
    srodek_id = _uzywany_30(conn)
    _zawieszenie(conn, "2026-12-15", "2027-12-31")
    amortyzacja_stawki.zapisz_zmiane(conn, srodek_trwaly_id=srodek_id, rok=2028, stawka=Decimal("0.10"), podstawa=None)

    plan = kpir_srodki_trwale.plan_odpisow(conn, srodek_id)

    assert plan[0].miesiac == "2028-01"
    assert plan[-1].miesiac == "2031-12"
    assert len(plan) == 48
    assert not any(p.miesiac.startswith("2027") for p in plan)
    assert [p.kwota for p in plan if p.miesiac.startswith("2028")] == [Decimal("100.00")] * 12
    assert all(p.kwota == Decimal("300.00") for p in plan if p.miesiac.startswith("2029"))
    assert sum((p.kwota for p in plan), Decimal("0")) == Decimal("12000.00")


def test_srodek_bez_zawieszenia_i_zmiany_stawki_ma_plan_jak_dotad(conn: sqlite3.Connection):
    # Ręcznie: 12 000 zł / 300,00 zł = 40 rat od 01.2027: ostatnia 04.2030.
    srodek_id = _uzywany_30(conn)

    plan = kpir_srodki_trwale.plan_odpisow(conn, srodek_id)

    assert plan[0].miesiac == "2027-01"
    assert plan[-1].miesiac == "2030-04"
    assert len(plan) == 40
    assert all(p.kwota == Decimal("300.00") for p in plan)
    assert sum((p.kwota for p in plan), Decimal("0")) == Decimal("12000")


def test_grudniowe_wyrownanie_liczy_miesiace_z_odpisem_w_roku_zmiany():
    # Ręcznie: grudzień 2028 zawieszony, więc rok ma 11 rat. Rok = 12 000 × 10 % × 11 / 12 = 1 100,00 zł.
    # Rata 100,00 zł za styczeń–listopad daje 1 100,00 zł, więc wyrównanie w listopadzie nic nie zmienia.
    plan = amortyzacja_stawki.rozklad_liniowy(
        Decimal("12000"), Decimal("0.30"), {2028: Decimal("0.10")}, 2028, 1, pomin=lambda m: m == "2028-12"
    )

    rok_2028 = [(m, k) for m, k in plan if m.startswith("2028")]
    assert len(rok_2028) == 11
    assert rok_2028[-1] == ("2028-11", Decimal("100.00"))
    assert sum((k for _, k in rok_2028), Decimal("0")) == Decimal("1100.00")
    assert plan[11] == ("2029-01", Decimal("300.00"))


def test_degresywna_cale_zawieszone_pierwsze_lata_zuzywa_wspolczynnik_w_pierwszym_roku_z_odpisem():
    # Ręcznie: 2027 cały zawieszony, więc pierwszy rok z odpisem to 2028. 12 000 × 30 % × 2,0 = 7 200 zł,
    # 600,00 zł miesięcznie. Zostaje 4 800 zł; 4 800 × 30 % × 2,0 = 2 880 zł < liniowy 12 000 × 30 % = 3 600 zł,
    # więc 2029 idzie liniowo: 3 600 zł, 300,00 zł miesięcznie. Zostaje 1 200 zł, 2030 bierze resztę: 100,00 zł.
    plan = amortyzacja_stawki.rozklad_degresywny(
        Decimal("12000"), Decimal("0.30"), 2027, 1, rejestr_regul.AMORT_DEGRESYWNA_WSPOLCZYNNIK,
        pomin=lambda m: m.startswith("2027-"),
    )

    oczekiwane = (
        [(f"2028-{m:02d}", Decimal("600.00")) for m in range(1, 13)]
        + [(f"2029-{m:02d}", Decimal("300.00")) for m in range(1, 13)]
        + [(f"2030-{m:02d}", Decimal("100.00")) for m in range(1, 13)]
    )
    assert plan == oczekiwane


def test_degresywna_pol_roku_zawieszonego_liczy_tylko_miesiace_z_odpisem():
    # Ręcznie: 2027 pełny: 12 000 × 30 % × 2,0 = 7 200 zł (600,00 zł × 12), zostaje 4 800 zł. 2028 bez 01–06:
    # sześć miesięcy, liniowo 3 600 zł × 6 / 12 = 1 800 zł (300,00 zł × 6), zostaje 3 000 zł. 2029 w całości:
    # 3 000 zł (250,00 zł × 12), bo liniowy odpis roku 3 600 zł jest większy od reszty.
    zawieszone_2028 = {f"2028-{m:02d}" for m in range(1, 7)}
    plan = amortyzacja_stawki.rozklad_degresywny(
        Decimal("12000"), Decimal("0.30"), 2027, 1, rejestr_regul.AMORT_DEGRESYWNA_WSPOLCZYNNIK,
        pomin=lambda m: m in zawieszone_2028,
    )

    oczekiwane = (
        [(f"2027-{m:02d}", Decimal("600.00")) for m in range(1, 13)]
        + [(f"2028-{m:02d}", Decimal("300.00")) for m in range(7, 13)]
        + [(f"2029-{m:02d}", Decimal("250.00")) for m in range(1, 13)]
    )
    assert plan == oczekiwane
    assert sum((k for _, k in plan), Decimal("0")) == Decimal("12000.00")


def test_ewidencja_pokazuje_rate_biezacego_miesiaca_a_nie_pierwsza_rate_planu(
    conn: sqlite3.Connection, monkeypatch
):
    # Ręcznie: w czerwcu 2029 rata to 300,00 zł (rok 2029 w 30 %). W czerwcu 2027, gdy odpisy są zawieszone,
    # bieżącego miesiąca nie ma w planie, więc pokazuje się pierwsza niezaksięgowana rata: 01.2028, 100,00 zł.
    srodek_id = _uzywany_30(conn)
    _zawieszenie(conn, "2026-12-15", "2027-12-31")
    amortyzacja_stawki.zapisz_zmiane(conn, srodek_trwaly_id=srodek_id, rok=2028, stawka=Decimal("0.10"), podstawa=None)

    def odpis_w_dniu(dzien: date) -> Decimal:
        monkeypatch.setattr(kpir_srodki_trwale, "_dzis", lambda: dzien)
        return next(w for w in kpir_srodki_trwale.wszystkie_srodki_trwale(conn) if w.id == srodek_id).odpis_miesieczny

    assert odpis_w_dniu(date(2029, 6, 10)) == Decimal("300.00")
    assert odpis_w_dniu(date(2027, 6, 10)) == Decimal("100.00")
