"""Przekształcenie JDG w jednoosobową spółkę kapitałową: wpis do KRS, wykaz i spis na dzień wpisu,
koniec KPiR, termin otwarcia ksiąg spółki i stawka CIT w roku wpisu i następnym.

Wartości oczekiwane liczone ręcznie z przepisów:
- wpis 1.07.2027: KPiR kończy się 30.06.2027 (dzień przed wpisem, art. 24 ust. 3f PIT
  i art. 12 ust. 1 pkt 3 UoR, który otwiera księgi na dzień zmiany formy).
- otwarcie ksiąg w ciągu 15 dni od 1.07.2027: 1 + 15 = 16.07.2027.
- spis 4 000 zł przy stawce VAT 23 %: 4 000 × 23 % = 920 zł do P_33 (art. 14 ust. 5 ustawy o VAT).
- art. 19 ust. 1a pkt 2 ustawy o CIT: bez stawki 9 % w dwóch pierwszych latach podatkowych spółki, z okresów
  obrotowych w księgach (rok od 1.07.2027: do 30.06.2029); potem stawka 9 % wraca tylko po potwierdzeniu człowieka.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.bledy import KpirError
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba, plan_kont
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi.model import OkresObrotowy
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import przeksztalcenie as uslugi_przeksztalcenie
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

WPIS = date(2027, 7, 1)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path, *, forma: str = "jdg", zakonczenie: date | None = None, rozpoczecie: date = date(2026, 7, 14)) -> Konfiguracja:
    firma = {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": forma}
    if forma == "sp_zoo":
        firma["krs"] = "0000123456"
    dzialalnosc = {"data_rozpoczecia": rozpoczecie, "status_vat": "czynny"}
    if zakonczenie is not None:
        dzialalnosc["data_zakonczenia"] = zakonczenie
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": firma,
            "dzialalnosc": dzialalnosc,
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _zapisz_wpis(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date = WPIS):
    return uslugi_przeksztalcenie.zapisz(cfg, conn, dzien, kontekst=kontekst_testowy("wpis KRS"))


def _remanent_poczatkowy(conn: sqlite3.Connection) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn,
        rok=2027,
        data_spisu=date(2027, 1, 1),
        wartosc=Decimal("10000"),
        pozycje=[kpir_model.PozycjaRemanentu("Towar startowy", Decimal("1"), "szt", Decimal("10000"), "remanent")],
    )


def test_brak_wpisu_to_stan_bez_skutkow(tmp_path, conn: sqlite3.Connection):
    stan = uslugi_przeksztalcenie.stan(_cfg(tmp_path), conn)

    assert stan.data_wpisu is None
    assert stan.konsekwencje == ()


def test_zapis_wpisu_w_bazie_jdg_zostawia_wiersz_i_slad_w_dzienniku(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path)

    wynik = _zapisz_wpis(cfg, conn)

    assert podatki_cit.wpis_przeksztalcenia(conn) == WPIS
    assert wynik.dziennik_id > 0
    zdania = " ".join(wynik.konsekwencje)
    assert "Ostatni dzień KPiR JDG: 2027-06-30" in zdania
    assert "przeksztalcenie wykaz" in zdania
    assert "przeksztalcenie spis" in zdania
    assert "Tytuł wspólnika" in zdania and "podatki wspolnik-okres" in zdania
    assert "art. 93a § 4" in zdania


def test_jdg_wpis_i_korekta_przypominaja_o_dacie_w_bazie_spolki(tmp_path, conn: sqlite3.Connection, monkeypatch):
    """Baza JDG mówi, że tę samą datę trzeba zapisać w bazie spółki, bo bez niej CIT spółki nie zna przekształcenia
    i może policzyć 9 % zamiast 19 %. Korekta daty (1.12 na 2.12.2026) powtarza to przypomnienie dla drugiej bazy."""
    monkeypatch.setattr(uslugi_przeksztalcenie, "_dzisiaj", lambda: date(2026, 12, 22))
    cfg = _cfg(tmp_path)
    wynik = _zapisz_wpis(cfg, conn, date(2026, 12, 1))
    assert any("w bazie spółki" in zdanie for zdanie in wynik.konsekwencje)
    poprawka = uslugi_przeksztalcenie.korekta(
        cfg, conn, date(2026, 12, 2), kontekst=kontekst_testowy("korekta wpisu")
    )
    assert any("w drugiej bazie" in zdanie for zdanie in poprawka.konsekwencje)


def test_druga_data_to_odmowa(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path)
    _zapisz_wpis(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_wpis(cfg, conn, date(2027, 8, 1))
    assert blad.value.kod == "przeksztalcenie.juz_zapisany"
    assert podatki_cit.wpis_przeksztalcenia(conn) == WPIS


def test_data_przed_rozpoczeciem_dzialalnosci_to_odmowa_w_bazie_jdg(tmp_path, conn: sqlite3.Connection):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_wpis(_cfg(tmp_path), conn, date(2026, 1, 1))
    assert blad.value.kod == "przeksztalcenie.data_przed_startem"
    assert podatki_cit.wpis_przeksztalcenia(conn) is None


def test_data_wpisu_nie_moze_wypasc_na_wpis_kpir_ani_po_nim(tmp_path, conn: sqlite3.Connection):
    """Przychód KPiR z 5.09.2027 odmawia wpisu z 1.07.2027 (`WPIS`): księga JDG kończy się dzień przed wpisem,
    a ten wpis jest po dacie wpisu. Wpis z 6.09.2027, dzień po ostatnim przychodzie, już przechodzi."""
    cfg = _cfg(tmp_path)
    _remanent_poczatkowy(conn)
    uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst_testowy("przychod"),
        rok=2027,
        miesiac="2027-09",
        data_zdarzenia=date(2027, 9, 5),
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura 2",
        nr_dowodu="FV 2/TEST",
        kwota_netto=Decimal("500.50"),
        nip_pracodawcow=[],
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_wpis(cfg, conn)
    assert blad.value.kod == "przeksztalcenie.kpir_po_dacie"
    assert "2027-09-05" in str(blad.value)
    assert podatki_cit.wpis_przeksztalcenia(conn) is None

    _zapisz_wpis(cfg, conn, date(2027, 9, 6))
    assert podatki_cit.wpis_przeksztalcenia(conn) == date(2027, 9, 6)


def test_spis_bez_wpisu_to_odmowa_z_kodem(tmp_path, conn: sqlite3.Connection):
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_przeksztalcenie.zapisz_spis(
            _cfg(tmp_path),
            conn,
            ("Towar:1:szt:4000:23:oba",),
            kontekst=kontekst_testowy(),
            spis_pusty=False,
        )
    assert blad.value.kod == "przeksztalcenie.brak_wpisu"


def test_spis_na_dzien_wpisu_liczy_wartosc_i_podatek_vat(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path)
    _remanent_poczatkowy(conn)
    for miesiac in range(1, 7):
        kpir_zamkniecie.zamknij_miesiac(conn, f"2027-{miesiac:02d}")
    _zapisz_wpis(cfg, conn)

    wynik = uslugi_przeksztalcenie.zapisz_spis(
        cfg,
        conn,
        ("Towar:1:szt:4000:23:oba",),
        kontekst=kontekst_testowy(),
        spis_pusty=False,
    )

    assert wynik.dzien == WPIS
    assert wynik.wartosc == Decimal("4000")
    assert wynik.podatek_vat == Decimal("920")
    wiersz = conn.execute(
        "SELECT data FROM remanent WHERE typ = 'koncowy' AND rok = 2027"
    ).fetchone()
    assert wiersz[0] == "2027-07-01"


@pytest.mark.parametrize(
    ("wpis", "data_spisu"),
    [(WPIS, WPIS), (WPIS, date(2027, 12, 31)), (date(2027, 12, 31), date(2027, 12, 31))],
)
def test_remanent_roczny_przy_wpisie_w_roku_odmawia_i_nie_blokuje_spisu(
    tmp_path, conn: sqlite3.Connection, wpis: date, data_spisu: date
):
    """Wpis przekształcenia w roku to dzień spisu z natury z VAT (art. 14 ust. 5 ustawy o VAT). Remanent roczny
    bez stawek, na ten dzień albo na 31.12 tego roku, nie może go zastąpić: odmawia przed zapisem i nie
    zostawia remanentu. Dla wpisu 1.07 sama odmowa była już przed tą zmianą; nowy skutek to odmowa remanentu
    na 31.12 (wpis 1.07) i spis na dzień wpisu, który dalej przechodzi: 4 000 zł × 23 % = 920 zł do P_33."""
    cfg = _cfg(tmp_path)
    _remanent_poczatkowy(conn)
    for miesiac in range(1, 7):
        kpir_zamkniecie.zamknij_miesiac(conn, f"2027-{miesiac:02d}")
    _zapisz_wpis(cfg, conn, wpis)

    with pytest.raises(ValueError, match="przeksztalcenie spis"):
        uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            rok=2027,
            data_spisu=data_spisu,
            wartosc=Decimal("4000"),
            pozycje=[kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"), "remanent")],
        )
    assert not kpir_model.czy_remanent_istnieje(conn, 2027, "koncowy")

    wynik = uslugi_przeksztalcenie.zapisz_spis(
        cfg,
        conn,
        ("Towar:1:szt:4000:23:oba",),
        kontekst=kontekst_testowy(),
        spis_pusty=False,
    )
    assert wynik.dzien == wpis
    assert wynik.podatek_vat == Decimal("920")


def test_kpir_po_dniu_przed_wpisem_nie_przyjmuje_wpisu(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path)
    _zapisz_wpis(cfg, conn)

    uslugi_kpir.wymagaj_przed_zakonczeniem(cfg, conn, date(2027, 6, 30))
    with pytest.raises(KpirError) as blad:
        uslugi_kpir.wymagaj_przed_zakonczeniem(cfg, conn, WPIS)
    assert blad.value.kod == "kpir.po_zakonczeniu"


def test_baza_spolki_nie_ma_bramki_kpir(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zapisz_wpis(cfg, conn)

    uslugi_kpir.wymagaj_przed_zakonczeniem(cfg, conn, date(2027, 9, 1))


def test_wpis_w_bazie_spolki_daje_skutki_ksiag_i_cit(tmp_path, conn: sqlite3.Connection):
    wynik = _zapisz_wpis(_cfg(tmp_path, forma="sp_zoo"), conn)

    zdania = " ".join(wynik.konsekwencje)
    assert "do 2027-07-16" in zdania
    assert "nie stosuje się w dwóch pierwszych latach podatkowych" in zdania
    assert "2027 i 2028" not in zdania
    assert "KPiR" not in zdania


def _zaloz_dwa_lata_spolki(conn: sqlite3.Connection) -> None:
    """Spółka z rokiem podatkowym od 1.07: 1.07.2027–30.06.2028 i 1.07.2028–30.06.2029."""
    ksiegi_model.otworz_okres(conn, nazwa="2027/2028", data_od=WPIS, data_do=date(2028, 6, 30))
    ksiegi_model.otworz_okres(conn, nazwa="2028/2029", data_od=date(2028, 7, 1), data_do=date(2029, 6, 30))


def test_wylaczenie_9_procent_obejmuje_dwa_lata_podatkowe_spolki(tmp_path, conn: sqlite3.Connection):
    """Wyręczne dane: wpis 1.07.2027, pierwszy rok 1.07.2027–30.06.2028, drugi 1.07.2028–30.06.2029.
    Wyłączenie trwa do 30.06.2029 (art. 19 ust. 1a pkt 2 i art. 8 ust. 2a CIT), a nie do końca 2028 roku."""
    _zapisz_wpis(_cfg(tmp_path, forma="sp_zoo"), conn)
    _zaloz_dwa_lata_spolki(conn)

    assert not podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2027, 6, 30))
    assert podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2027, 9, 30))
    assert podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2028, 12, 31))
    assert podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2029, 6, 30))
    assert not podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2029, 7, 1))


def test_bez_okresu_od_wpisu_wylaczenie_9_procent_odmawia(tmp_path, conn: sqlite3.Connection):
    """Bez założonego okresu program nie zna lat podatkowych spółki, więc odmawia zamiast przyjmować rok kalendarzowy."""
    _zapisz_wpis(_cfg(tmp_path, forma="sp_zoo"), conn)

    with pytest.raises(PodatkiError) as blad:
        podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2027, 9, 30))
    assert blad.value.kod == "podatki.przeksztalcenie_brak_okresu"
    assert not podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2026, 12, 31))


def test_wylaczenie_9_procent_liczy_lata_podatkowe_z_ksiag(tmp_path, conn: sqlite3.Connection):
    """Pierwszy rok podatkowy dłuższy niż kalendarzowy (art. 8 ust. 2a ustawy o CIT): od wpisu w 2027 r.
    do 31.12.2028. Drugi rok to 2029, więc stawka 9 % wraca dopiero w 2030."""
    _zapisz_wpis(_cfg(tmp_path, forma="sp_zoo"), conn)
    ksiegi_model.otworz_okres(conn, nazwa="2027/2028", data_od=WPIS, data_do=date(2028, 12, 31))

    assert podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2028, 12, 31))
    assert podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2029, 12, 31))
    assert not podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2030, 1, 1))

    ksiegi_model.otworz_okres(conn, nazwa="2029", data_od=date(2029, 1, 1), data_do=date(2029, 12, 31))
    assert podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2029, 12, 31))
    assert not podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2030, 1, 1))


def test_pierwszy_okres_z_ksiag_po_wpisie_nie_liczy_lat_od_wpisu(tmp_path, conn: sqlite3.Connection):
    """Wpis 1.03.2023 (przekształcenie JDG). Księgi spółki zaczynają się dopiero od 2026, więc lata 2023-2025
    nie są w programie. Okres 2026 nie może być pierwszym rokiem (zaczyna się po wpisie), a pierwszy rok kończy się
    najpóźniej 31.12.2024 (art. 8 ust. 2 i 2a), drugi najpóźniej 31.12.2025 (art. 8 ust. 1 i 2). Ręcznie:
    dla 2026 i 2027 wyłączenia 9 % już nie ma (stawka wraca do zwykłych zasad), a dla 2024 nie wiadomo, który to rok, więc program odmawia."""
    wpis = date(2023, 3, 1)
    _zapisz_wpis(_cfg(tmp_path, forma="sp_zoo"), conn, wpis)
    ksiegi_model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))

    assert not podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2026, 6, 30))
    assert not podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2027, 3, 31))
    with pytest.raises(PodatkiError) as blad:
        podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2024, 6, 30))
    assert blad.value.kod == "podatki.przeksztalcenie_brak_okresu"


def test_okres_od_wpisu_przy_pozniejszych_ksiegach_liczy_wylaczenie_z_okresow(tmp_path, conn: sqlite3.Connection):
    """Ten sam wpis 1.03.2023, ale okres z księgami od dnia wpisu (2023) jest w programie: wtedy lata są z ksiąg.
    Okres 1.03.2023-31.12.2023 i 2024 dają koniec wyłączenia 31.12.2024, więc 2024-12-31 wyłączenie jeszcze trwa, 2025-01-01 już nie."""
    wpis = date(2023, 3, 1)
    _zapisz_wpis(_cfg(tmp_path, forma="sp_zoo"), conn, wpis)
    ksiegi_model.otworz_okres(conn, nazwa="2023", data_od=wpis, data_do=date(2023, 12, 31))
    ksiegi_model.otworz_okres(conn, nazwa="2024", data_od=date(2024, 1, 1), data_do=date(2024, 12, 31))

    assert podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2024, 12, 31))
    assert not podatki_cit.stawka_9_wylaczona_przeksztalceniem(conn, date(2025, 1, 1))


def _okres(data_od: date, data_do: date) -> OkresObrotowy:
    return OkresObrotowy(id=1, nazwa="test", data_od=data_od, data_do=data_do, status="otwarty")


def _karta_maly() -> podatki_cit.ProfilCit:
    return podatki_cit.ProfilCit(
        id=1,
        obowiazuje_od=date(2027, 7, 1),
        obowiazuje_do=None,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="test: status małego podatnika",
        dzialalnosc_38ae="nie",
    )


def test_stawka_cit_w_roku_wpisu_i_nastepnym_to_19_procent(tmp_path, conn: sqlite3.Connection):
    _zapisz_wpis(_cfg(tmp_path, forma="sp_zoo"), conn)
    _zaloz_dwa_lata_spolki(conn)
    okres = _okres(date(2027, 7, 1), date(2028, 6, 30))

    for dzien in (date(2027, 9, 30), date(2028, 3, 31)):
        stawka = podatki_cit.stawka_cit(
            conn,
            okres=okres,
            karta=_karta_maly(),
            na_dzien=dzien,
            poczatek_dzialalnosci=WPIS,
            zaliczka=True,
        )
        assert stawka == Decimal("0.19")
        assert stawka == rejestr_regul.wartosc(rejestr_regul.CIT_STAWKA_PODSTAWOWA, dzien)


def test_stawka_cit_od_2029_bez_potwierdzenia_to_odmowa(tmp_path, conn: sqlite3.Connection):
    _zapisz_wpis(_cfg(tmp_path, forma="sp_zoo"), conn)
    _zaloz_dwa_lata_spolki(conn)
    okres = _okres(date(2029, 7, 1), date(2030, 6, 30))

    with pytest.raises(PodatkiError) as blad:
        podatki_cit.stawka_cit(
            conn,
            okres=okres,
            karta=_karta_maly(),
            na_dzien=date(2029, 7, 1),
            poczatek_dzialalnosci=WPIS,
            zaliczka=True,
        )
    assert blad.value.kod == "podatki.cit_brak_potwierdzenia_stawki"


def test_skrzynka_spolki_pokazuje_termin_otwarcia_ksiag_do_dnia_otwarcia(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zapisz_wpis(cfg, conn)
    dzisiaj = date(2027, 7, 10)

    pozycje = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj).pozycje
    otwarcie = [p for p in pozycje if p.identyfikator == "termin:otwarcie-ksiag-przeksztalcenia"]
    assert len(otwarcie) == 1
    assert otwarcie[0].termin == date(2027, 7, 16)
    assert otwarcie[0].termin_tekst == "16.07.2027"

    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy(),
        nazwa="2027",
        data_od=WPIS,
        data_do=date(2027, 12, 31),
    )
    pozycje_po = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj).pozycje
    assert not [p for p in pozycje_po if p.identyfikator == "termin:otwarcie-ksiag-przeksztalcenia"]


def test_skrzynka_jdg_nie_ma_terminu_otwarcia_ksiag(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path)
    _zapisz_wpis(cfg, conn)

    pozycje = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 7, 10)).pozycje
    assert not [p for p in pozycje if p.identyfikator == "termin:otwarcie-ksiag-przeksztalcenia"]


def test_zapis_wpisu_idzie_do_dziennika_w_tej_samej_transakcji(tmp_path, conn: sqlite3.Connection):
    _zapisz_wpis(_cfg(tmp_path), conn)

    wpisy = conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'przeksztalcenie'"
    ).fetchone()[0]
    assert wpisy == 1


def test_korekta_poprawia_date_i_zostawia_obie_w_dzienniku(tmp_path, conn: sqlite3.Connection):
    """Wpis 1.07.2027 poprawiony na 15.06.2027 (R205#3, część 2). Ręcznie: dzień przed 15.06.2027 to 14.06.2027,
    więc ostatni dzień KPiR JDG to 2027-06-14. Bez funkcji `korekta` test jest czerwony (brak funkcji)."""
    cfg = _cfg(tmp_path)
    _zapisz_wpis(cfg, conn)
    wynik = uslugi_przeksztalcenie.korekta(
        cfg, conn, date(2027, 6, 15), kontekst=kontekst_testowy("korekta wpisu")
    )
    assert wynik.data_poprzednia == WPIS
    assert wynik.data_wpisu == date(2027, 6, 15)
    assert podatki_cit.wpis_przeksztalcenia(conn) == date(2027, 6, 15)
    assert wynik.konsekwencje[0].startswith("Ostatni dzień KPiR JDG: 2027-06-14.")
    wiersze = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'przeksztalcenie.korekta'"
    ).fetchall()
    assert len(wiersze) == 1
    przed, po = wiersze[0]
    assert "2027-07-01" in przed and "2027-06-15" in po


def test_korekta_na_ta_sama_date_odmawia_bez_zmiany(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path)
    _zapisz_wpis(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_przeksztalcenie.korekta(cfg, conn, WPIS, kontekst=kontekst_testowy("korekta wpisu"))
    assert blad.value.kod == "przeksztalcenie.korekta_bez_zmiany"
    assert podatki_cit.wpis_przeksztalcenia(conn) == WPIS
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'przeksztalcenie.korekta'"
    ).fetchone()[0] == 0


def test_korekta_na_date_z_przyszlosci_odmawia_bez_zmiany_wiersza(tmp_path, conn: sqlite3.Connection, monkeypatch):
    """Dziś 22.12.2026: korekta na 2.07.2027 to data z przyszłości, więc odmowa, a stara data zostaje."""
    cfg = _cfg(tmp_path)
    _zapisz_wpis(cfg, conn)
    monkeypatch.setattr(uslugi_przeksztalcenie, "_dzisiaj", lambda: date(2026, 12, 22))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_przeksztalcenie.korekta(cfg, conn, date(2027, 7, 2), kontekst=kontekst_testowy("korekta wpisu"))
    assert blad.value.kod == "przeksztalcenie.data_z_przyszlosci"
    assert podatki_cit.wpis_przeksztalcenia(conn) == WPIS


def test_korekta_przed_startem_dzialalnosci_odmawia(tmp_path, conn: sqlite3.Connection):
    """Start działalności 14.07.2026: 13.07.2026 to data sprzed startu, więc odmowa przed zmianą."""
    cfg = _cfg(tmp_path)
    _zapisz_wpis(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_przeksztalcenie.korekta(cfg, conn, date(2026, 7, 13), kontekst=kontekst_testowy("korekta wpisu"))
    assert blad.value.kod == "przeksztalcenie.data_przed_startem"
    assert podatki_cit.wpis_przeksztalcenia(conn) == WPIS


def test_korekta_bez_wpisu_odmawia_z_kodem(tmp_path, conn: sqlite3.Connection):
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_przeksztalcenie.korekta(
            _cfg(tmp_path), conn, date(2027, 6, 15), kontekst=kontekst_testowy("korekta wpisu")
        )
    assert blad.value.kod == "przeksztalcenie.brak_wpisu"


def test_korekta_nie_rusza_daty_ze_spisem_na_starym_dniu(tmp_path, conn: sqlite3.Connection):
    """Spis z natury zapisany na 1.07.2027 (remanent końcowy tego dnia) blokuje korektę: remanent nie przesuwa się."""
    cfg = _cfg(tmp_path)
    _remanent_poczatkowy(conn)
    _zapisz_wpis(cfg, conn)
    uslugi_przeksztalcenie.zapisz_spis(
        cfg,
        conn,
        ("Towar:1:szt:4000:23:oba",),
        kontekst=kontekst_testowy("spis na dzień wpisu"),
        spis_pusty=False,
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_przeksztalcenie.korekta(cfg, conn, date(2027, 6, 15), kontekst=kontekst_testowy("korekta wpisu"))
    assert blad.value.kod == "przeksztalcenie.korekta_spis_zapisany"
    assert podatki_cit.wpis_przeksztalcenia(conn) == WPIS


def test_konfiguracja_bez_formy_nie_przechodzi(tmp_path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={"firma": {"nazwa": "X", "nip": NIP_TESTOWY}, "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)}},
    )
    with pytest.raises(KonfiguracjaError):
        _ = cfg.rodzaj_ksiegi


def test_data_wpisu_z_przyszlosci_odmawia_bez_zapisu(tmp_path, conn: sqlite3.Connection, monkeypatch):
    """Dziś 22.12.2026, wpis 1.07.2027 to data z przyszłości: odmowa przed zapisem (R205#3). Nią nie wolno zapisać
    wpisu z pomyłką w roku, bo wpis nie da się później poprawić. Bez poprawki wpis był zapisany."""
    monkeypatch.setattr(uslugi_przeksztalcenie, "_dzisiaj", lambda: date(2026, 12, 22))
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_wpis(_cfg(tmp_path), conn, WPIS)
    assert blad.value.kod == "przeksztalcenie.data_z_przyszlosci"
    assert "2027-07-01" in str(blad.value) and "2026-12-22" in str(blad.value)
    assert podatki_cit.wpis_przeksztalcenia(conn) is None
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'przeksztalcenie'"
    ).fetchone()[0] == 0


def test_data_wpisu_rownej_dzisiaj_przechodzi(tmp_path, conn: sqlite3.Connection, monkeypatch):
    """Granica: data wpisu równa dzisiejszej jest dopuszczalna (dziś 22.12.2026, KPiR bez wpisów po dacie)."""
    monkeypatch.setattr(uslugi_przeksztalcenie, "_dzisiaj", lambda: date(2026, 12, 22))
    wynik = _zapisz_wpis(_cfg(tmp_path), conn, date(2026, 12, 22))
    assert wynik.data_wpisu == date(2026, 12, 22)
    assert podatki_cit.wpis_przeksztalcenia(conn) == date(2026, 12, 22)


def test_nieudany_zapis_dziennika_cofa_wpis_przeksztalcenia(tmp_path, conn: sqlite3.Connection, monkeypatch):
    """Wpis w tabeli `przeksztalcenie` i wpis w dzienniku są w jednej transakcji (R141#2). Podmieniony
    `dziennik.zapisz` rzuca, więc wiersz przekształcenia musi się cofnąć i ponowna próba nie dostaje
    `przeksztalcenie.juz_zapisany`. Bez wspólnej transakcji wpis zostałby bez śladu."""
    from eliczydlo.core import dziennik as core_dziennik

    def awaria(*args, **kwargs):
        raise RuntimeError("awaria dziennika")

    monkeypatch.setattr(core_dziennik, "zapisz", awaria)
    with pytest.raises(RuntimeError, match="awaria dziennika"):
        _zapisz_wpis(_cfg(tmp_path), conn)
    assert podatki_cit.wpis_przeksztalcenia(conn) is None
    assert conn.execute("SELECT count(*) FROM przeksztalcenie").fetchone()[0] == 0


WPIS_SPOLKI = date(2026, 7, 1)


def _ksiegi_spolki(conn: sqlite3.Connection, daty: tuple[date, ...] = (), *, okres: bool = True) -> None:
    """Księgi spółki: plan kont, opcjonalnie okres 2026/2027 od wpisu 1.07.2026 i jedna sprzedaż brutto 1 230 zł
    z każdej podanej daty (200 Wn, 700 Ma 1 000 zł, 221 Ma 230 zł)."""
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    plan_kont.zasiej_plan_kont(conn, obowiazuje_od=date(2026, 1, 1))
    if okres:
        ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=WPIS_SPOLKI, data_do=date(2027, 6, 30))
    for dzien in daty:
        ksiegi_dziennik.zaksieguj(
            conn,
            data_operacji=dzien,
            data_zaksiegowania=dzien,
            opis="sprzedaż przed wpisem",
            pozycje=[
                PozycjaDekretu("200", "Wn", Decimal("1230.00")),
                PozycjaDekretu("700", "Ma", Decimal("1000.00")),
                PozycjaDekretu("221", "Ma", Decimal("230.00")),
            ],
        )


def test_korekta_spolki_odmawia_przy_dekretach_przed_nowa_data(tmp_path, conn: sqlite3.Connection):
    """Wpis 1.07.2026, dekrety z 10.07 i 12.07.2026 (ręcznie: dwa dekrety, pierwszy 10.07). Korekta na 15.07 odmawia,
    bo spółka istnieje od wpisu i zapisy przed nią są błędem. Wpis zostaje na 1.07."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zapisz_wpis(cfg, conn, WPIS_SPOLKI)
    _ksiegi_spolki(conn, daty=(date(2026, 7, 10), date(2026, 7, 12)))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_przeksztalcenie.korekta(cfg, conn, date(2026, 7, 15), kontekst=kontekst_testowy("korekta wpisu"))
    assert blad.value.kod == "przeksztalcenie.dekrety_przed_wpisem"
    assert "Liczba dekretów przed tą datą: 2; pierwszy z 2026-07-10." in str(blad.value)
    assert podatki_cit.wpis_przeksztalcenia(conn) == WPIS_SPOLKI
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'przeksztalcenie.korekta'"
    ).fetchone()[0] == 0


def test_korekta_spolki_przechodzi_gdy_dekret_jest_w_dniu_nowej_daty(tmp_path, conn: sqlite3.Connection):
    """Granica: dekret z 15.07.2026 nie jest przed nową datą 15.07.2026, więc korekta przechodzi."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zapisz_wpis(cfg, conn, WPIS_SPOLKI)
    _ksiegi_spolki(conn, daty=(date(2026, 7, 15),))
    wynik = uslugi_przeksztalcenie.korekta(cfg, conn, date(2026, 7, 15), kontekst=kontekst_testowy("korekta wpisu"))
    assert wynik.data_wpisu == date(2026, 7, 15)
    assert podatki_cit.wpis_przeksztalcenia(conn) == date(2026, 7, 15)


def test_korekta_spolki_z_okresem_na_stara_date_zapisuje_i_wypisuje_niezgodnosc(tmp_path, conn: sqlite3.Connection):
    """Okres 2026/2027 zaczyna się 1.07.2026, czyli w dniu wpisu. Korekta na 15.06.2026 przechodzi, bo przed nią nie ma
    dekretów, ale okres zostaje od 1.07.2026 i wynik to wypisuje. Program nie ma drogi zmiany ani usunięcia okresu."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zapisz_wpis(cfg, conn, WPIS_SPOLKI)
    _ksiegi_spolki(conn)
    wynik = uslugi_przeksztalcenie.korekta(cfg, conn, date(2026, 6, 15), kontekst=kontekst_testowy("korekta wpisu"))
    assert podatki_cit.wpis_przeksztalcenia(conn) == date(2026, 6, 15)
    assert wynik.konsekwencje[0].startswith(
        "Niezgodny okres: pierwszy okres obrotowy „2026/2027” zaczyna się 2026-07-01, a spółka zaczyna się 2026-06-15"
    )
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'przeksztalcenie.korekta'"
    ).fetchone()[0] == 1


def test_niezgodny_okres_widac_po_drugiej_korekcie_i_w_stanie(tmp_path, conn: sqlite3.Connection):
    """Okres od 1.07.2026, korekty na 15.07 i 20.07.2026. Po drugiej korekcie okres dalej zaczyna się w złym dniu,
    więc wynik i stan nadal o nim mówią; po powrocie na 1.07 zdanie znika."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zapisz_wpis(cfg, conn, WPIS_SPOLKI)
    _ksiegi_spolki(conn)
    assert not any(z.startswith("Niezgodny okres") for z in uslugi_przeksztalcenie.stan(cfg, conn).konsekwencje)
    for dzien in (date(2026, 7, 15), date(2026, 7, 20)):
        wynik = uslugi_przeksztalcenie.korekta(cfg, conn, dzien, kontekst=kontekst_testowy("korekta wpisu"))
        zdanie = f"zaczyna się 2026-07-01, a spółka zaczyna się {dzien.isoformat()}"
        assert zdanie in wynik.konsekwencje[0]
        assert zdanie in uslugi_przeksztalcenie.stan(cfg, conn).konsekwencje[0]
    uslugi_przeksztalcenie.korekta(cfg, conn, WPIS_SPOLKI, kontekst=kontekst_testowy("korekta wpisu"))
    assert not any(z.startswith("Niezgodny okres") for z in uslugi_przeksztalcenie.stan(cfg, conn).konsekwencje)


def test_korekta_spolki_bez_okresu_na_stara_date_nie_wypisuje_niezgodnosci(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zapisz_wpis(cfg, conn, WPIS_SPOLKI)
    wynik = uslugi_przeksztalcenie.korekta(cfg, conn, date(2026, 6, 15), kontekst=kontekst_testowy("korekta wpisu"))
    assert podatki_cit.wpis_przeksztalcenia(conn) == date(2026, 6, 15)
    assert not any(zdanie.startswith("Niezgodny okres") for zdanie in wynik.konsekwencje)


def test_zapis_spolki_odmawia_przy_dekretach_przed_wpisem(tmp_path, conn: sqlite3.Connection):
    """Ta sama reguła przy zapisie: dekret z 10.07.2026 wyklucza wpis na 15.07.2026, a wpisu nie ma w bazie."""
    _ksiegi_spolki(conn, daty=(date(2026, 7, 10),))
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_wpis(_cfg(tmp_path, forma="sp_zoo"), conn, date(2026, 7, 15))
    assert blad.value.kod == "przeksztalcenie.dekrety_przed_wpisem"
    assert podatki_cit.wpis_przeksztalcenia(conn) is None


def _profil_ryczaltu(conn: sqlite3.Connection) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 14),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )


def _przychod_ryczaltu(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date, *, dowod: str):
    return uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy("przychod ryczaltu"),
        data_uzyskania=dzien,
        kwota=Decimal("1000"),
        punkt="1",
        numer_dowodu=dowod,
        data_wpisu=dzien,
        dzisiaj=date(2026, 12, 22),
    )


def test_przychod_ryczaltu_z_data_po_wpisie_odmawia_i_nic_nie_zapisuje(
    tmp_path, conn: sqlite3.Connection, monkeypatch
):
    """Ryczałtowiec ma przychód z 30.11.2026, więc wpis przekształcenia z 1.10.2026 odmawia jak przy KPiR.
    Ewidencja ryczałtu jest w tej samej bazie JDG, a odmowa nie zostawia wpisu ani zdarzenia w dzienniku."""
    monkeypatch.setattr(uslugi_przeksztalcenie, "_dzisiaj", lambda: date(2026, 12, 22))
    cfg = _cfg(tmp_path)
    _profil_ryczaltu(conn)
    _przychod_ryczaltu(cfg, conn, date(2026, 11, 30), dowod="FV/11")
    dziennik_przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_wpis(cfg, conn, date(2026, 10, 1))
    assert blad.value.kod == "przeksztalcenie.kpir_po_dacie"
    assert "2026-11-30" in str(blad.value)
    assert podatki_cit.wpis_przeksztalcenia(conn) is None
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == dziennik_przed


def test_przychod_ryczaltu_po_koncu_ksiegi_odmawia_wpisu_i_korekty(tmp_path, conn: sqlite3.Connection, monkeypatch):
    """Po wpisie z 1.10.2026 księga JDG kończy się 30.09.2026. Przychód z 30.09 przechodzi, z 15.10 odmawia,
    a korekta z datą 15.10 na wpisie z 30.09 też odmawia. Ewidencja ma wtedy jeden wiersz."""
    monkeypatch.setattr(uslugi_przeksztalcenie, "_dzisiaj", lambda: date(2026, 12, 22))
    cfg = _cfg(tmp_path)
    _profil_ryczaltu(conn)
    _zapisz_wpis(cfg, conn, date(2026, 10, 1))
    wpis = _przychod_ryczaltu(cfg, conn, date(2026, 9, 30), dowod="FV/9")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ryczalt.dodaj_przychod(
            cfg,
            conn,
            kontekst=kontekst_testowy("przychod ryczaltu"),
            data_uzyskania=date(2026, 10, 15),
            kwota=Decimal("500"),
            punkt="1",
            numer_dowodu="FV/10",
            data_wpisu=date(2026, 10, 15),
            dzisiaj=date(2026, 12, 22),
        )
    assert blad.value.kod == "ryczalt.po_koncu_ksiegi"
    assert "2026-09-30" in str(blad.value)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ryczalt.skoryguj_przychod(
            cfg,
            conn,
            kontekst=kontekst_testowy("korekta ryczaltu"),
            id_wpisu=wpis.id,
            kwota=Decimal("100"),
            numer_dowodu="FV/9-k",
            data_uzyskania=date(2026, 10, 15),
            data_wpisu=date(2026, 10, 15),
            dzisiaj=date(2026, 12, 22),
        )
    assert blad.value.kod == "ryczalt.po_koncu_ksiegi"
    assert conn.execute("SELECT COUNT(*) FROM ryczalt_przychod").fetchone()[0] == 1


def test_przychod_ryczaltu_po_zakonczeniu_dzialalnosci_odmawia(tmp_path, conn: sqlite3.Connection):
    """Bez wpisu przekształcenia koniec księgi to dzień zakończenia z configu. Przychód z 15.10.2026 po zakończeniu
    30.09.2026 odmawia, a przychód z 30.09 przechodzi."""
    cfg = _cfg(tmp_path, zakonczenie=date(2026, 9, 30))
    _profil_ryczaltu(conn)
    _przychod_ryczaltu(cfg, conn, date(2026, 9, 30), dowod="FV/9")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przychod_ryczaltu(cfg, conn, date(2026, 10, 15), dowod="FV/10")
    assert blad.value.kod == "ryczalt.po_koncu_ksiegi"
    assert conn.execute("SELECT COUNT(*) FROM ryczalt_przychod").fetchone()[0] == 1


def test_rozjazd_konca_dzialalnosci_podaje_polecenie_korekty_a_nie_zapisu(tmp_path, conn: sqlite3.Connection):
    """Rozjazd daty końca JDG każe poprawić wpis poleceniem, które działa: `przeksztalcenie korekta`.
    `przeksztalcenie zapisz` odmawia, gdy wpis już jest, więc radzenie nim prowadzi w ślepy zaułek.

    Ręcznie: wpis przekształcenia 1.07.2026 daje koniec działalności 30.06.2026, a config podaje 31.05.2026.
    Stary kod w komunikacie radzi `przeksztalcenie zapisz --data`, więc asercja na `przeksztalcenie korekta`
    z flagą `--potwierdz` pada na nim. Start działalności w configu ustawiony wcześniej niż wpis, bo zapis
    wpisu odmawia daty przed startem."""
    cfg = _cfg(tmp_path, rozpoczecie=date(2026, 1, 1))
    _zapisz_wpis(cfg, conn, date(2026, 7, 1))

    with pytest.raises(KpirError) as blad:
        kpir_zamkniecie_roku.koniec_dzialalnosci(conn, date(2026, 5, 31))
    assert blad.value.kod == "kpir.rozjazd_konca_dzialalnosci"
    komunikat = str(blad.value)
    assert 'przeksztalcenie korekta --data RRRR-MM-DD --potwierdz "KORYGUJ WPIS PRZEKSZTAŁCENIA"' in komunikat
    assert "przeksztalcenie zapisz" not in komunikat


def test_ostatni_dzien_jdg_w_zamknieciu_roku_podaje_korekte(tmp_path, conn: sqlite3.Connection, monkeypatch):
    """Zamknięcie roku czyta `ostatni_dzien_jdg`, a ten przy rozjeździe remanentu z wpisem podaje polecenie
    `przeksztalcenie korekta`, nie zapis.

    Ręcznie: wpis przekształcenia 1.07.2026, remanent końcowy na 30.06.2026. Spis zamykający JDG idzie na dzień wpisu,
    więc 30.06 ≠ 1.07 i program odmawia. Remanent podstawiony przez monkeypatch, bo zapis spisu na 30.06 ma własne
    wymagania (pozycje, dni zakończenia) i nie jest tu przedmiotem testu."""
    cfg = _cfg(tmp_path, rozpoczecie=date(2026, 1, 1))
    _zapisz_wpis(cfg, conn, date(2026, 7, 1))
    monkeypatch.setattr(kpir_zamkniecie_roku, "_data_remanentu_koncowego", lambda _conn, _rok: date(2026, 6, 30))

    with pytest.raises(KpirError) as blad:
        kpir_zamkniecie_roku.ostatni_dzien_jdg(conn, 2026)
    assert blad.value.kod == "kpir.rozjazd_konca_dzialalnosci"
    assert 'przeksztalcenie korekta --data RRRR-MM-DD --potwierdz "KORYGUJ WPIS PRZEKSZTAŁCENIA"' in str(blad.value)
    assert "przeksztalcenie zapisz" not in str(blad.value)


def test_rozjazd_konca_w_skrzynce_podaje_korekte_w_naprawie(tmp_path, conn: sqlite3.Connection):
    """Pozycja Skrzynki o końcu działalności niesie w `naprawa` polecenie `przeksztalcenie korekta`.

    Ręcznie: wpis przekształcenia 1.07.2026 daje koniec 30.06.2026, config podaje 31.05.2026, więc rozjazd. Asercja
    czyta pole `naprawa` pozycji, bo żaden inny test go nie sprawdza."""
    cfg = _cfg(tmp_path, zakonczenie=date(2026, 5, 31), rozpoczecie=date(2026, 1, 1))
    _zapisz_wpis(cfg, conn, date(2026, 7, 1))

    brak = uslugi_skrzynka._brak_konca_dzialalnosci(cfg, conn)

    assert brak is not None
    assert brak.identyfikator == "termin:koniec-dzialalnosci"
    assert brak.naprawa == (
        'python -m eliczydlo przeksztalcenie korekta --data RRRR-MM-DD --potwierdz "KORYGUJ WPIS PRZEKSZTAŁCENIA"'
    )
