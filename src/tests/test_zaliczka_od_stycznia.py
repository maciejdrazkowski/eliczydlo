"""Zaliczka liczona od stycznia roku miesiąca docelowego (ścieżka
A, art. 44 ust. 3f ustawy o PIT, t.j. Dz.U. 2026 poz. 592: zaliczka liniowca
to różnica między podatkiem od dochodu od początku ROKU a sumą należnych
zaliczek za poprzednie miesiące).

Moduł stawek na 2027 (`podatki/stawki_2027.py`) istnieje,
ale testy dla 2027 używają ATRAPY modułu stawek oraz ATRAPY reguł rejestru
ZUS na rok składkowy 2027/2028 w miejsce prawdziwych (fikstura
`atrapa_2027` w `conftest.py`: stawka 20%, limit odliczenia 250 zł, składki
społeczne 100 zł miesięcznie, minimum 450 zł — inne niż w 2026 i w
prawdziwym 2027, więc test pada, gdy silnik policzy 2027 modułem 2026 albo
prawdziwym 2027 zamiast atrapy). Kwoty atrapy służą wyłącznie tym testom
i nie są danymi podatkowymi. Oczekiwane kwoty policzone RĘCZNIE."""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import deklaracja, pit36l_roczny, wplaty
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from tests.conftest import oznacz_profil_vat, zasiej_koszt_kpir, zasiej_zbieg_tytulow

NIP = "1122003017"
ZDANIE_O_LATACH = "Zaległości z lat przed 2027 nie są liczone na tym wydruku"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path, start: date = date(2026, 8, 13)) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": start},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _remanenty(conn: sqlite3.Connection, *lata: int) -> None:
    for rok in lata:
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
        )


def _przychod(conn: sqlite3.Connection, miesiac: str, kwota: str) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=int(miesiac[:4]),
        miesiac=miesiac,
        data_zdarzenia=date.fromisoformat(f"{miesiac}-10"),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def _profil(conn: sqlite3.Connection, forma: str, od: date) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        obowiazuje_do=None,
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )


def _zmiana_formy(conn: sqlite3.Connection, forma: str, od: date) -> None:
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )


# --- clamp w domenie (R1) -----------------------------------------------------


def test_start_w_roku_docelowym_przycina_tylko_start_sprzed_stycznia():
    assert deklaracja.start_w_roku_docelowym("2026-08", "2027-01") == "2027-01"
    assert deklaracja.start_w_roku_docelowym("2026-08", "2027-05") == "2027-01"
    assert deklaracja.start_w_roku_docelowym("2026-08", "2026-10") == "2026-08"
    assert deklaracja.start_w_roku_docelowym("2027-03", "2027-05") == "2027-03"


def test_a1_zaliczka_za_styczen_nie_bierze_dochodu_ani_zaliczek_poprzedniego_roku(
    conn: sqlite3.Connection, atrapa_2027
):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Start 2026-08, przychody w obu latach, atrapa 2027 (stawka 20%, limit
    # odliczenia 250 zł). Składki społeczne pochodzą z KARTOTEKI (tryb:
    # zbieg — 0 zł/mies.), nie z modułu stawek. Ręcznie dla 2027-01:
    #   dochód narastająco (od stycznia 2027) = 5000 - 0 = 5000
    #   składka zdrowotna zapłacona w 2027 (przelew 10.01.2027 za 2026-12) = 300,
    #   odliczenie = min(300; 250) = 250
    #   podstawa = 5000 - 250 = 4750; zaliczka = round(4750 * 0,20) = 950
    # Bez przycięcia dochód z 2026 (10000 + 40000) wszedłby do podstawy.
    _remanenty(conn, 2026, 2027)
    _przychod(conn, "2026-08", "10000")
    _przychod(conn, "2026-12", "40000")
    _przychod(conn, "2027-01", "5000")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 1, 10),
        okres="2026-12",
        kwota=Decimal("300"),
    )

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-08", "2027-01")

    assert wynik.przychod_narastajaco == Decimal("5000")
    assert wynik.dochod_narastajaco == Decimal("5000")
    assert wynik.skladka_zdrowotna_zaplacona_narastajaco == Decimal("300")
    assert wynik.zaliczka_narastajaco == Decimal("950")
    assert wynik.zaliczka_biezaca == Decimal("950")
    assert wynik.zaleglosc_zaliczek == Decimal("0")
    assert wynik.zaleglosc_skladki_zdrowotnej == Decimal("0")


def test_a1_regresja_2026_start_lipiec_zaliczki_bez_zmian(conn: sqlite3.Connection):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Start w tym samym roku co miesiąc docelowy: przycięcie nic nie zmienia.
    # Ręcznie (pusty rejestr wpłat, więc odliczenie 0): przychód 5000 w
    # sierpniu -> zaliczka narastająco round(5000 * 0,19) = 950 od sierpnia.
    _remanenty(conn, 2026)
    _przychod(conn, "2026-08", "5000")

    oczekiwane = {
        "2026-07": ("0", "0"),
        "2026-08": ("950", "950"),
        "2026-09": ("950", "0"),
        "2026-10": ("950", "0"),
        "2026-11": ("950", "0"),
        "2026-12": ("950", "0"),
    }
    for miesiac, (narastajaco, biezaca) in oczekiwane.items():
        wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", miesiac)
        assert (wynik.zaliczka_narastajaco, wynik.zaliczka_biezaca) == (
            Decimal(narastajaco),
            Decimal(biezaca),
        ), miesiac


def test_jawny_rok_rozny_od_roku_docelowego_nie_zostawia_petli_przez_granice_roku(
    conn: sqlite3.Connection,
):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # `rok=2026` (rok składkowy dla wpłat), miesiąc docelowy 2027-01, start
    # 2026-08: start jest przycinany według roku MIESIĄCA DOCELOWEGO, więc
    # zakres to 2027-01..2027-01 — bez ValueError i bez dochodu z 2026.
    _remanenty(conn, 2026, 2027)
    _przychod(conn, "2026-08", "10000")
    _przychod(conn, "2027-01", "5000")

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-08", "2027-01", rok=2026)

    assert wynik.miesiac == "2027-01"
    assert wynik.przychod_narastajaco == Decimal("5000")
    assert wynik.dochod_narastajaco == Decimal("5000")


# --- A2: zgodność z rozliczeniem rocznym --------------------------------------


@pytest.mark.parametrize("ze_strata_w_srodku", [False, True])
def test_a2_zaliczka_narastajaco_grudnia_rowna_zaliczkom_naleznym_rocznie(
    tmp_path, conn: sqlite3.Connection, ze_strata_w_srodku: bool
):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Działalność od 14.07.2026: remanent i pierwszy wpis KPiR są w lipcu, a roczne rozliczenie dostaje
    # ten sam start co zaliczki i składka narastająco (`od_dzialalnosci`, jak w usłudze). Składka zdrowotna
    # za każdy miesiąc od lipca do grudnia to minimum 432,54 zł (9 % × 4 806 zł): 4,9 % dochodu miesiąca
    # poprzedniego nie przekracza tej kwoty (sierpień 5 000 zł daje 245 zł). Razem 6 × 432,54 = 2 595,24 zł,
    # także w wariancie ze stratą we wrześniu (podstawy wrześniowa i październikowa są poniżej progu).
    cfg = _cfg(tmp_path, start=date(2026, 7, 14))
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _przychod(conn, "2026-08", "5000")
    if ze_strata_w_srodku:
        # sierpień +5000 -> narastająco 950; wrzesień -8000 (dochód narastająco
        # -3000, podatek 0, różnica -950 nie bywa zaliczką: 0); październik +5000
        # (dochód narastająco 2000 -> podatek 380, różnica 380 - 950 < 0: 0).
        # Należne razem 950 (art. 44 ust. 3f), nadpłata 570 zostaje do zeznania.
        zasiej_koszt_kpir(conn, "2026-09", 8000)
        _przychod(conn, "2026-10", "5000")
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )

    roczne = pit36l_roczny.wylicz(conn, 2026, od_dzialalnosci=cfg.data_rozpoczecia)
    miesieczne = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-12").wynik

    # Podatek narastająco za grudzień: 950 bez straty, 380 ze stratą. Suma
    # należnych zaliczek: 950 w obu przypadkach, bo miesiąc ze stratą nie wnosi do
    # niej ujemnej zaliczki. To ona trafia do zeznania rocznego.
    assert miesieczne.zaliczka_narastajaco == Decimal("380" if ze_strata_w_srodku else "950")
    assert roczne.zaliczki_nalezne_rocznie == miesieczne.zaliczki_nalezne_narastajaco
    assert roczne.zaliczki_nalezne_rocznie == Decimal("950")
    assert miesieczne.skladka_zdrowotna_narastajaco == Decimal("2595.24")
    assert roczne.skladka_zdrowotna_roczna == Decimal("2595.24")


def test_a2_zaliczka_narastajaco_grudnia_2027_rowna_zaliczkom_naleznym_rocznie(
    tmp_path, conn: sqlite3.Connection, atrapa_2027, monkeypatch: pytest.MonkeyPatch
):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Działalność od 2026-08, dochód z 2026 nie może wejść do 2027. Atrapa bez
    # składek społecznych: rozliczenie roczne bierze dochód z sum księgi i
    # sprawdza zgodność z narastającym, więc składki społeczne muszą być zero.
    # Ręcznie dla 2027: dochód 5000 (styczeń) + 4000 (kwiecień) = 9000; składka
    # zdrowotna zapłacona 400 (przelew 10.03.2027 za 2027-02), odliczenie
    # min(400; 250) = 250; podstawa 8750; zaliczka round(8750 * 0,20) = 1750.
    monkeypatch.setattr(atrapa_2027, "SKLADKI_SPOLECZNE_Z_DZIALALNOSCI", Decimal("0.00"))
    cfg = _cfg(tmp_path, start=date(2026, 8, 13))
    _remanenty(conn, 2026, 2027)
    _przychod(conn, "2026-08", "10000")
    _przychod(conn, "2027-01", "5000")
    _przychod(conn, "2027-04", "4000")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 3, 10),
        okres="2027-02",
        kwota=Decimal("400"),
    )
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2027-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2027, data_spisu=date(2027, 12, 31), wartosc=Decimal("0")
    )

    roczne = pit36l_roczny.wylicz(conn, 2027)
    miesieczne = uslugi_podatki.dane_zaliczki(cfg, conn, "2027-12").wynik

    assert miesieczne.dochod_narastajaco == Decimal("9000")
    assert roczne.zaliczki_nalezne_rocznie == miesieczne.zaliczki_nalezne_narastajaco
    assert roczne.zaliczki_nalezne_rocznie == Decimal("1750")


# --- A4: miesiąc ze stratą i podstawa z groszami ------------------------------


def test_a4_miesiac_ze_strata_nie_daje_ujemnej_zaliczki_i_zostaje_w_sumie_naleznych(
    conn: sqlite3.Connection,
):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Start 2026-08, stawka 19%, bez odliczenia (brak wpłat składki). Ręcznie:
    #   sierpień +5000          -> dochód 5000,  podatek 950,  zaliczka 950
    #   wrzesień -8000          -> dochód -3000, podatek 0,    różnica -950 -> zaliczka 0
    #   październik +5000        -> dochód 2000,  podatek 380,  380 - 950 < 0 -> zaliczka 0
    #   listopad +1000           -> dochód 3000,  podatek 570,  570 - 950 < 0 -> zaliczka 0
    #   grudzień +5000          -> dochód 8000,  podatek 1520, 1520 - 950 = 570
    # Suma należnych zaliczek do grudnia = 950 + 570 = 1520 = podatek narastająco.
    _remanenty(conn, 2026)
    _przychod(conn, "2026-08", "5000")
    zasiej_koszt_kpir(conn, "2026-09", 8000)
    _przychod(conn, "2026-10", "5000")
    _przychod(conn, "2026-11", "1000")
    _przychod(conn, "2026-12", "5000")

    biezace = [
        deklaracja.wylicz_narastajaco(conn, "2026-08", miesiac).zaliczka_biezaca
        for miesiac in ("2026-08", "2026-09", "2026-10", "2026-11", "2026-12")
    ]
    assert biezace == [Decimal("950"), Decimal("0"), Decimal("0"), Decimal("0"), Decimal("570")]

    grudzien = deklaracja.wylicz_narastajaco(conn, "2026-08", "2026-12")
    assert grudzien.zaliczka_narastajaco == Decimal("1520")
    assert grudzien.zaliczki_nalezne_narastajaco == Decimal("1520")


def test_a4_miesiac_ze_strata_skala_suma_naleznych_rowna_podatkowi_narastajaco(
    conn: sqlite3.Connection,
):
    # Skala 2026 (12% i kwota zmniejszająca 3600 w pełnej wysokości, art. 44 ust. 3
    # pkt 3). Start 2026-08. Ręcznie:
    #   sierpień +40000           -> podatek 4800 - 3600 = 1200, zaliczka 1200
    #   wrzesień -50000           -> dochód -10000, podatek 0, zaliczka 0
    #   październik +40000         -> dochód 30000, podatek 0, zaliczka 0
    #   listopad +20000            -> dochód 50000, podatek 2400, 2400 - 1200 = 1200
    #   grudzień +10000           -> dochód 60000, podatek 3600, 3600 - 2400 = 1200
    # Suma należnych do grudnia = 1200 + 1200 + 1200 = 3600 = podatek narastająco.
    _profil(conn, "skala", date(2026, 7, 14))
    _remanenty(conn, 2026)
    _przychod(conn, "2026-08", "40000")
    zasiej_koszt_kpir(conn, "2026-09", 50000)
    _przychod(conn, "2026-10", "40000")
    _przychod(conn, "2026-11", "20000")
    _przychod(conn, "2026-12", "10000")

    biezace = [
        deklaracja.wylicz_narastajaco(conn, "2026-08", miesiac).zaliczka_biezaca
        for miesiac in ("2026-08", "2026-09", "2026-10", "2026-11", "2026-12")
    ]
    assert biezace == [Decimal("1200"), Decimal("0"), Decimal("0"), Decimal("1200"), Decimal("1200")]

    grudzien = deklaracja.wylicz_narastajaco(conn, "2026-08", "2026-12")
    assert grudzien.zaliczka_narastajaco == Decimal("3600")
    assert grudzien.zaliczki_nalezne_narastajaco == Decimal("3600")


@pytest.mark.parametrize(
    ("przychod", "podstawa", "podatek"),
    [("1313.20", "1313", "249"), ("1328.50", "1329", "253")],
)
def test_a4_podstawa_z_groszami_zaokraglona_tak_samo_w_zaliczce_i_w_rocznym_zeznaniu(
    tmp_path, conn: sqlite3.Connection, przychod: str, podstawa: str, podatek: str
):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Ordynacja art. 63 § 1: podstawa do pełnych złotych PRZED stawką 19%.
    # 1313,20 -> 1313 zł -> 249,47 -> 249 zł (bez zaokrąglenia podstawy 249,508 -> 250 zł).
    # 1328,50 -> 1329 zł -> 252,51 -> 253 zł (bez zaokrąglenia podstawy 252,415 -> 252 zł).
    cfg = _cfg(tmp_path)
    _remanenty(conn, 2026)
    _przychod(conn, "2026-08", przychod)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )

    roczne = pit36l_roczny.wylicz(conn, 2026)
    miesieczne = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-12").wynik

    assert roczne.podstawa_opodatkowania == Decimal(podstawa)
    assert roczne.podatek_nalezny_roczny == Decimal(podatek)
    assert miesieczne.zaliczka_narastajaco == Decimal(podatek)


# --- A3: przełom roku ---------------------------------------------------------


def _baza_przelom_roku(conn: sqlite3.Connection) -> None:
    """Start 2026-08; zaliczka za 2026-08 wpłacona, za 2026-12 i składka za
    2026-12 niewpłacone; w styczniu 2027 przychód 3000. Dla 2027 liczy atrapa
    (stawka 20%, składki społeczne 100 zł/mies.), dla 2026 prawdziwy moduł."""
    _remanenty(conn, 2026, 2027)
    _przychod(conn, "2026-08", "10000")
    _przychod(conn, "2026-12", "10000")
    _przychod(conn, "2027-01", "3000")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 9, 10),
        okres="2026-08",
        kwota=Decimal("1900"),
    )


def test_a3_wydruk_stycznia_nie_ma_zaleglosci_z_poprzedniego_roku_ma_zdanie_odsylajace(
    tmp_path, conn: sqlite3.Connection, atrapa_2027
):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _baza_przelom_roku(conn)

    tresc = deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy="2026-08",
        miesiac_docelowy="2027-01",
        dzisiaj=date(2027, 1, 28),
        nip_firmy=NIP,
        koniec_dzialalnosci=None,
    )

    assert "## Zaległości" not in tresc
    assert ZDANIE_O_LATACH in tresc
    assert "patrz `rozliczenie zaleglosci`" in tresc
    # Ręcznie: dochód narastająco 2027-01 = 3000 - 0 = 3000 (bez 2026), brak
    # wpłaconej składki zdrowotnej, zaliczka round(3000 * 0,20) = 600. Podstawa
    # składki za 2027-01 to dochód 2026-12: 10000 - 0 = 10000.
    assert "Przychód narastająco (2027-01 – 2027-01) | 3000" in tresc
    assert "| Dochód za 2026-12 (podstawa naliczenia) | 10000" in tresc
    assert "**Zaliczka do zapłaty za 2027-01** | **600 zł**" in tresc


def test_a3_rozliczenie_zaleglosci_zglasza_grudzien_2026_w_lutym(
    tmp_path, conn: sqlite3.Connection, atrapa_2027
):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _baza_przelom_roku(conn)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 2, 1))

    zaliczki = [z for z in wynik.pozycje if z.obowiazek.startswith("Zaliczka PIT")]
    # Ręcznie: dochód narastająco 2026-12 = 20000 -> 3800, wpłacone 1900.
    assert [(z.okres, z.brakuje) for z in zaliczki] == [("2026-12", Decimal("1900"))]
    assert ("Składka zdrowotna", "2026-12") in [
        (z.obowiazek, z.okres) for z in wynik.pozycje if z.czego_brak == "wpłata"
    ]


def test_a3_wydruk_lutego_liczy_zaleglosc_ze_stycznia_bez_grudnia_i_ma_zdanie(
    conn: sqlite3.Connection, atrapa_2027
):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _baza_przelom_roku(conn)

    w = deklaracja.wylicz_narastajaco(conn, "2026-08", "2027-02")
    tresc = deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy="2026-08",
        miesiac_docelowy="2027-02",
        dzisiaj=date(2027, 2, 28),
        nip_firmy=NIP,
        koniec_dzialalnosci=None,
    )

    # Ręcznie: zaliczka za 2027-01 = round((3000 - 0) * 0,20) = 600,
    # niewpłacona; składka za 2027-01 = 4,9% z grudniowego dochodu
    # (10000 - 0) = 10000 * 0,049 = 490,00, niewpłacona. Niewpłaconych pozycji
    # z grudnia 2026 (zaliczka 1900, składka 432,54) nie ma w sumach.
    assert w.zaleglosc_zaliczek == Decimal("600")
    assert w.zaleglosc_skladki_zdrowotnej == Decimal("490.00")
    assert "| Zaliczki PIT-36L za okresy wymagalne | **600 zł** |" in tresc
    assert ZDANIE_O_LATACH in tresc
    # Zdanie o latach wcześniejszych stoi tuż przed sekcją zaległości.
    assert tresc.index(ZDANIE_O_LATACH) < tresc.index("## Zaległości")
    # Próg odsetek ZUS na wydruku liczy się z minimalnego wynagrodzenia
    # ROKU MIESIĄCA DOCELOWEGO, nie z roku zaległości: 1% z 4950 zł
    # (rozporządzenie na 2027 r.) = 49,50 zł. Wydruk zawija wiersze, więc
    # asercje celują w fragmenty nieprzecięte przełamaniem.
    assert "w 2027 r. to 49,50 zł" in tresc
    assert "wynagrodzeniu 4950,00 zł" in tresc
    assert "6,60" not in tresc


def test_a3_wydruk_za_miesiac_roku_startu_nie_ma_zdania_odsylajacego(
    conn: sqlite3.Connection,
):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _remanenty(conn, 2026)
    _przychod(conn, "2026-08", "10000")

    tresc = deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy="2026-08",
        miesiac_docelowy="2026-10",
        dzisiaj=date(2026, 10, 28),
        nip_firmy=NIP,
        koniec_dzialalnosci=None,
    )

    assert "Zaległości z lat przed" not in tresc
    assert "Przychód narastająco (2026-08 – 2026-10)" in tresc


def test_wydruk_2026_podaje_prog_odsetek_zus_z_minimalnego_wynagrodzenia_2026(
    conn: sqlite3.Connection,
):
    """Nic nie wpłacono, więc zaliczka za sierpień jest zaległa na wydruku
    za październik i sekcja zaległości się pojawia. Próg odsetek ZUS: 1% z
    4806 zł (minimalne wynagrodzenie w 2026 r.) = 48,06 zł. Stała 6,60 zł,
    którą wydruk podawał wcześniej, była w ustawie tylko do 17.09.2021 r.
    Próg podatkowy nie jest kwotą z ustawy, więc wydruk odsyła do przepisu
    i cennika operatora, zamiast podawać liczbę."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _remanenty(conn, 2026)
    _przychod(conn, "2026-08", "10000")

    tresc = deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy="2026-08",
        miesiac_docelowy="2026-10",
        dzisiaj=date(2026, 10, 28),
        nip_firmy=NIP,
        koniec_dzialalnosci=None,
    )

    assert "## Zaległości" in tresc
    assert "w 2026 r. to 48,06 zł" in tresc
    assert "wynagrodzeniu 4806,00 zł" in tresc
    assert "art. 23 ust. 1a" in tresc
    assert "art. 54 § 1 pkt" in tresc
    assert "trzykrotność opłaty operatora pocztowego" in tresc
    assert "6,60" not in tresc


def test_a3_zmiana_formy_miedzy_latami_nie_odmawia_dla_calego_okresu(
    conn: sqlite3.Connection, atrapa_2027
):
    # Liniowy w 2026, skala od 2027-01-01. Forma jest sprawdzana per rok:
    # okno 2027 ma jedną formę, więc zaliczka za 2027-03 się liczy; 2026-12
    # nadal liniowa. Ręcznie dla 2027-03 (kartoteka: zbieg, składki
    # społeczne 0 zł w każdym z trzech miesięcy okna): dochód 4000 - 0 = 4000;
    # skala: 4000 * 0,12 = 480 < kwota zmniejszająca 3600, więc zaliczka 0
    # (składka zdrowotna nie pomniejsza podstawy na skali). Składka zdrowotna 9%
    # narastająco: styczeń minimum 432,54 (dochód 2026-12 ujemny), luty
    # max(9% * 4000 = 360,00; minimum atrapy 450,00) = 450,00, marzec (dochód
    # lutego ujemny) 450,00; razem 1332,54.
    _profil(conn, "liniowy", date(2026, 7, 14))
    _zmiana_formy(conn, "skala", date(2027, 1, 1))
    _remanenty(conn, 2026, 2027)
    _przychod(conn, "2026-08", "10000")
    _przychod(conn, "2027-01", "4000")

    grudzien = deklaracja.wylicz_narastajaco(conn, "2026-08", "2026-12")
    marzec = deklaracja.wylicz_narastajaco(conn, "2026-08", "2027-03")

    assert grudzien.zaliczka_narastajaco == Decimal("1900")
    assert marzec.miesiac == "2027-03"
    assert marzec.dochod_narastajaco == Decimal("4000")
    assert marzec.zaliczka_narastajaco == Decimal("0")
    assert marzec.skladka_zdrowotna_narastajaco == Decimal("1332.54")


def test_a3_zmiana_formy_w_srodku_roku_docelowego_nadal_odmawia(
    conn: sqlite3.Connection, atrapa_2027
):
    # `zaplanuj_zmiane` nie przyjmuje zmiany liniowy→skala w środku roku (art. 9a PIT), więc stan z dwiema
    # formami w 2027 zapisujemy wprost. Guard w `deklaracja.wylicz_narastajaco` ma działać także na taki stan.
    for forma, od, do in (("liniowy", date(2026, 7, 14), date(2027, 1, 31)), ("skala", date(2027, 2, 1), None)):
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=od,
            obowiazuje_do=do,
            forma_opodatkowania=forma,
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102",
        )
    _remanenty(conn, 2026, 2027)

    with pytest.raises(PodatkiError):
        deklaracja.wylicz_narastajaco(conn, "2026-08", "2027-03")
