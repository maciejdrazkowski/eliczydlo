"""Dostawa towaru od podatnika bez siedziby w Polsce, dla której nabywca rozlicza VAT
(art. 17 ust. 1 pkt 5 ustawy o VAT): faktura zakupu z flagą, K_31/K_32 po stronie sprzedaży,
K_42/K_43 po stronie zakupu, koszt w KPiR i odmowy, gdy brakuje warunku, którego program nie
ustali.

Oczekiwane kwoty liczone RĘCZNIE: podatek = podstawa × stawka (23 %, 8 %, 5 %), kurs × netto
zaokrąglony do grosza, VAT nieodliczony trafia do kosztu KPiR (art. 23 ust. 1 pkt 43 lit. a PIT)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from lxml import etree

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import v7m
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import korekty_vat
from eliczydlo.uslugi import zakupy_zagraniczne
from tests.conftest import NIP_TESTOWY, REPO_ROOT, oznacz_podmiot, oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.test_jpk_v7m import _zapisz_config

_XSD = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd" / "JPK_V7M(3)_schemat.xsd"
_DOSTAWCA_DE = ("Dostawca Rhein GmbH", "DE", "DE123456789")
_NS = {"j": "http://crd.gov.pl/wzor/2025/12/19/14090/"}


@pytest.fixture
def cfg(tmp_path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    oznacz_profil_vat(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture(scope="module")
def walidator() -> WalidatorXSD:
    return WalidatorXSD(_XSD)


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="test", reason="test: dostawa art. 17 ust. 1 pkt 5")


def _dodaj(cfg, conn, **zmiany):
    dane = dict(
        numer_faktury="DE-0001",
        nazwa_dostawcy=_DOSTAWCA_DE[0],
        kraj_dostawcy=_DOSTAWCA_DE[1],
        nr_vat_dostawcy=_DOSTAWCA_DE[2],
        data_wystawienia="2026-10-05",
        data_wykonania="2026-10-05",
        data_zaplaty="2026-10-20",
        waluta="PLN",
        kwota_netto="10000,00",
        odliczenie="pelne",
        towar_art17=True,
        stawka_vat="23",
        oswiadczenie_art17=True,
    )
    dane.update(zmiany)
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(cfg, conn, kontekst=_kontekst(), **dane)


def _wiersze_xml(xml: bytes, element: str) -> list[dict[str, str]]:
    korzen = etree.fromstring(xml)
    return [
        {etree.QName(p).localname: (p.text or "") for p in wiersz}
        for wiersz in korzen.iterfind(f".//j:{element}", _NS)
    ]


def _rzad(conn, sql: str) -> list[tuple]:
    """Wiersze jako krotki: usługa ustawia `sqlite3.Row` na wspólnym połączeniu."""
    return [tuple(w) for w in conn.execute(sql).fetchall()]


def _jpk(conn, cfg, okres):
    _zapisz_nadwyzke_otwarcia_testu(conn, okres, Decimal("0"))
    return v7m.generuj(conn, cfg, okres, data_wytworzenia=datetime(2026, 12, 20, 8, 0, 0))


def test_dostawa_art17_od_2027_bez_odpowiedzi_o_zwolnieniu_wymienia_art_82(cfg, conn):
    """Od 1.01.2027 odpowiedź o zwolnieniu u dostawcy jest obowiązkowa, a odmowa wymienia art. 82 ust. 3, bo ust. 1k
    wyłącza pkt 5 także dla dostawy zwolnionej na tej podstawie."""
    with pytest.raises(NieprawidloweDaneError, match="art. 82 ust. 3") as blad:
        _dodaj(cfg, conn, data_wykonania="2027-03-10", data_zaplaty="")

    assert blad.value.kod == "rejestr_vat.zakup_towaru_art17"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0


def test_adres_dostawcy_przy_art17_zapisuje_sie_w_fakturze_zakupu(cfg, conn):
    """Adres dostawcy przy dostawie z art. 17 idzie do faktury zakupu w tym samym zapisie co ona, zamiast odmowy
    i polecenia `kpir zaksieguj adres-dostawcy`. Dane fikcyjne: 10 000,00 zł netto, stawka 23 %, K_32 = 2 300,00 zł."""
    wynik = _dodaj(cfg, conn, adres_dostawcy="Hauptstrasse 1, 10115 Berlin, Niemcy")

    assert wynik.pola_jpk == "K_31/K_32"
    assert tuple(
        conn.execute(
            "SELECT sprzedawca_adres, art17_dostawa FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
        ).fetchone()
    ) == ("Hauptstrasse 1, 10115 Berlin, Niemcy", 1)


def test_dostawa_10000_zl_23_proc_daje_2300_nalezny_i_naliczony_w_jpk(cfg, conn, walidator):
    """Obowiązek 5.10.2026 (dostawa; zapłata 20.10 jest później). Podatek 10 000 × 23 % = 2 300 zł.
    Sprzedaż K_31/K_32 i zakup K_42/K_43 w JPK za październik, deklaracja P_31/P_32 i P_38 = 2 300."""
    wynik = _dodaj(cfg, conn)

    assert wynik.pola_jpk == "K_31/K_32"
    assert wynik.okres_vat == "2026-10"
    assert wynik.podatek_import_pln == Decimal("2300.00")
    assert wynik.koszt_pln == Decimal("10000.00")
    assert _rzad(conn, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("10000.00", "2300.00")]
    assert _rzad(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [("10000.00", "2300.00")]
    flaga = conn.execute("SELECT art17_dostawa, art17_stawka, zrodlo FROM faktura_zakupu").fetchone()
    assert tuple(flaga) == (1, "23", "poza_ksef")

    wynik_jpk = _jpk(conn, cfg, "2026-10")
    assert walidator.waliduj(wynik_jpk.xml_bytes).ok is True
    sprzedaz = _wiersze_xml(wynik_jpk.xml_bytes, "SprzedazWiersz")
    assert [(w["K_31"], w["K_32"]) for w in sprzedaz] == [("10000.00", "2300.00")]
    zakup = _wiersze_xml(wynik_jpk.xml_bytes, "ZakupWiersz")
    assert [(w["K_42"], w["K_43"]) for w in zakup] == [("10000.00", "2300.00")]
    deklaracja = _wiersze_xml(wynik_jpk.xml_bytes, "PozycjeSzczegolowe")[0]
    # P_37 = P_31 = 10 000 (podstawy), P_38 = P_32 = 2 300 (należny), P_48 = K_43 = 2 300, P_51 = 0.
    # Pole zerowe XML pomija, więc brak elementu czytamy jako zero.
    assert {k: deklaracja.get(k, "0") for k in ("P_31", "P_32", "P_37", "P_38", "P_48", "P_51")} == {
        "P_31": "10000", "P_32": "2300", "P_37": "10000", "P_38": "2300", "P_48": "2300", "P_51": "0",
    }


def test_brak_prawa_do_odliczenia_nalezny_zostaje_a_vat_idzie_do_kosztu(cfg, conn, walidator):
    """Prawo `brak`: K_42/K_43 puste, a VAT 2 300 zł nieodliczony idzie do kosztu KPiR razem z netto
    (10 000 + 2 300 = 12 300). W deklaracji należny 2 300 zostaje bez odliczenia, więc P_51 = 2 300."""
    wynik = _dodaj(cfg, conn, odliczenie="brak")

    assert wynik.koszt_pln == Decimal("12300.00")
    assert _rzad(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [(None, None)]
    wynik_jpk = _jpk(conn, cfg, "2026-10")
    assert walidator.waliduj(wynik_jpk.xml_bytes).ok is True
    deklaracja = _wiersze_xml(wynik_jpk.xml_bytes, "PozycjeSzczegolowe")[0]
    assert (deklaracja.get("P_38", "0"), deklaracja.get("P_48", "0"), deklaracja.get("P_51", "0")) == (
        "2300", "0", "2300",
    )


def test_faktura_w_euro_kurs_kosztu_i_kurs_vat_z_dnia_obowiazku(cfg, conn):
    """1 000 EUR × kurs PIT 4,3100 = 4 310,00 zł (koszt). Dzień obowiązku 10.11.2026, kurs VAT 4,2000:
    1 000 × 4,2000 = 4 200,00 zł podstawy VAT, 23 % = 966,00 zł należnego i naliczonego."""
    wynik = _dodaj(
        cfg, conn,
        data_wystawienia="2026-11-10", data_wykonania="2026-11-10", data_zaplaty="2026-11-25",
        waluta="EUR", kwota_netto="1000,00", kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2026",
        kurs_vat="4,2000", tabela_vat="232/A/NBP/2026",
    )

    assert wynik.koszt_pln == Decimal("4310.00")
    assert wynik.podatek_import_pln == Decimal("966.00")
    assert wynik.okres_vat == "2026-11"
    assert _rzad(conn, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("4200.00", "966.00")]
    assert _rzad(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [("4200.00", "966.00")]


def test_dostawa_niezaplacona_ma_obowiazek_w_dniu_dostawy(cfg, conn, walidator):
    """Dostawa 5.10.2026, faktura jeszcze niezapłacona (brak daty zapłaty). Obowiązek powstaje w dniu dostawy
    (art. 19a ust. 1), więc VAT 10 000 × 23 % = 2 300 zł idzie do JPK za październik. Data zapłaty w bazie pusta."""
    wynik = _dodaj(cfg, conn, data_zaplaty="")

    assert wynik.okres_vat == "2026-10"
    assert wynik.podatek_import_pln == Decimal("2300.00")
    assert _rzad(conn, "SELECT data_zaplaty FROM faktura_zakupu") == [(None,)]
    assert _rzad(conn, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("10000.00", "2300.00")]
    assert walidator.waliduj(_jpk(conn, cfg, "2026-10").xml_bytes).ok is True


def test_import_uslug_bez_zaplaty_wchodzi_z_data_wykonania(cfg, conn):
    """Import usług bez zapłaty (faktura niezapłacona): obowiązek przypada z wykonaniem usługi (art. 19a ust. 1),
    a nie z datą wystawienia. Ręcznie: wykonana 5.10.2026, netto 1000,00 PLN, VAT 23 % = 230,00 zł, okres VAT 2026-10.
    W bazie data zapłaty zostaje pusta (NULL)."""
    wynik = zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
        cfg, conn, kontekst=_kontekst(), numer_faktury="US-1", nazwa_dostawcy="Vendor Inc",
        kraj_dostawcy="US", nr_vat_dostawcy="US123456789", data_wystawienia="2026-10-05",
        data_wykonania="2026-10-05", data_zaplaty="", waluta="PLN", kwota_netto="1000,00",
        odliczenie="pelne", stawka_vat="23", potwierdzam_art_28b=True,
    )

    assert wynik.okres_vat == "2026-10"
    assert wynik.podatek_import_pln == Decimal("230.00")
    assert _rzad(conn, "SELECT data_zaplaty, data_obowiazku FROM faktura_zakupu") == [(None, "2026-10-05")]


def test_zaplata_przed_dostawa_to_odmowa_bez_zapisu(cfg, conn):
    """Zapłata 30.09 przed dostawą 5.10. Obowiązek przy zapłacie dotyczy tylko otrzymanej kwoty (art. 19a ust. 8),
    a program kwoty zaliczki nie zna. Dawniej cała dostawa 10 000 zł × 23 % = 2 300 zł szła za wrzesień. Teraz
    odmowa i zero wierszy."""
    with pytest.raises(NieprawidloweDaneError, match="jest przed dostawą"):
        _dodaj(cfg, conn, data_zaplaty="2026-09-30")

    assert conn.execute("SELECT count(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def test_zaplata_calej_faktury_przed_dostawa_daje_obowiazek_w_dniu_zaplaty(cfg, conn):
    """Faktura 10 000 zł zapłacona w całości 30.09, dostawa 5.10. Potwierdzona zapłata całości przesuwa obowiązek na
    30.09 (art. 19a ust. 8), więc VAT 10 000 × 23 % = 2 300 zł idzie do JPK za wrzesień, a nie za październik."""
    wynik = _dodaj(cfg, conn, data_zaplaty="2026-09-30", zaplata_calosc=True)

    assert wynik.okres_vat == "2026-09"
    assert wynik.podatek_import_pln == Decimal("2300.00")
    assert _rzad(conn, "SELECT okres, k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("2026-09", "10000.00", "2300.00")]
    assert _rzad(conn, "SELECT okres, k_42, k_43 FROM rejestr_vat_zakup") == [("2026-09", "10000.00", "2300.00")]


def test_zaplata_w_dniu_dostawy_nie_przesuwa_okresu_vat(cfg, conn):
    """Zapłata równa dniu dostawy (5.10) nie jest przed dostawą: obowiązek zostaje w dniu dostawy, 10 000 × 23 % =
    2 300 zł idzie do JPK za październik."""
    wynik = _dodaj(cfg, conn, data_zaplaty="2026-10-05")

    assert wynik.okres_vat == "2026-10"
    assert _rzad(conn, "SELECT okres FROM rejestr_vat_dostawa_art17") == [("2026-10",)]


@pytest.mark.parametrize(
    ("zmiana", "fragment"),
    [
        ({"oswiadczenie_art17": None}, "oświadczenie dostawcy"),
        ({"oswiadczenie_art17": False}, "Bez oświadczenia dostawcy"),
        ({"stawka_vat": None}, "stawkę VAT"),
        ({"stawka_vat": "7"}, "stawkę VAT"),
        ({"kwota_vat": "230,00"}, "polskim VAT"),
        ({"kraj_dostawcy": "PL", "nr_vat_dostawcy": "1234567890"}, "z Polski"),
        ({"usluga_zwolniona": False}, "Przed 1.01.2027"),
        ({"vat_do_kosztow": True}, "importu usług"),
        ({"odliczenie": None}, "prawo do odliczenia"),
        ({"zaplata_calosc": True}, "ma sens tylko"),
    ],
)
def test_brak_warunku_to_odmowa_bez_zapisu(cfg, conn, zmiana, fragment):
    with pytest.raises(NieprawidloweDaneError, match=fragment):
        _dodaj(cfg, conn, **zmiana)

    assert conn.execute("SELECT count(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


@pytest.mark.parametrize("status", ["niezarejestrowany", "zwolniony"])
def test_nabywca_bez_statusu_czynnego_to_odmowa_z_obowiazkiem_vat_9m(cfg, conn, monkeypatch, status):
    # Status czyta kartoteka VAT (sprawdzona w `podatki.profil`), tu tylko wymuszamy wynik odczytu.
    # Art. 17 ust. 1 pkt 5 lit. b obejmuje też zwolnionego z siedzibą w kraju: podatek jest należny,
    # a program go nie deklaruje, więc odmowa ma wskazać VAT-9M, nie twierdzić, że przepis nie dotyczy nabywcy.
    monkeypatch.setattr(podatki_profil, "status_vat_biezacy", lambda cfg_, conn_, dzien: status)

    with pytest.raises(NieprawidloweDaneError, match="art. 99 ust. 9") as blad:
        _dodaj(cfg, conn)
    assert "Art. 17 ust. 1 pkt 5 lit. b" in str(blad.value)
    assert "nie dotyczy" not in str(blad.value)
    assert conn.execute("SELECT count(*) FROM faktura_zakupu").fetchone()[0] == 0


def test_od_2027_zwolnienie_dostawcy_wylacza_art17(cfg, conn):
    # Od 1.01.2027 art. 17 ust. 1k wyłącza pkt 5 dla dostawy zwolnionej u dostawcy: odmowa bez zapisu.
    with pytest.raises(NieprawidloweDaneError, match="się nie stosuje"):
        _dodaj(
            cfg, conn,
            data_wystawienia="2027-03-10", data_wykonania="2027-03-10", data_zaplaty="2027-03-20",
            usluga_zwolniona=True,
        )
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 0


def test_od_2027_bez_odpowiedzi_o_zwolnieniu_to_odmowa(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="Od 1.01.2027 podaj"):
        _dodaj(
            cfg, conn,
            data_wystawienia="2027-03-10", data_wykonania="2027-03-10", data_zaplaty="2027-03-20",
            usluga_zwolniona=None,
        )
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 0


def test_od_2027_dostawa_niezwolniona_idzie_do_k31_k32(cfg, conn):
    # KPiR przyjmuje zakup dopiero z remanentem początkowym roku zakupu (wymagaj_remanent).
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    wynik = _dodaj(
        cfg, conn,
        data_wystawienia="2027-03-10", data_wykonania="2027-03-10", data_zaplaty="2027-03-20",
        usluga_zwolniona=False,
    )

    assert wynik.okres_vat == "2027-03"
    assert _rzad(conn, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("10000.00", "2300.00")]


def test_faktura_korygujaca_na_minus_to_odmowa_z_korekta_reczna(cfg, conn):
    """Program nie wpisuje korekty dostawy na minus, a odmowa mówi, że korektę rejestru i kosztu wykonuje się ręcznie."""
    _dodaj(cfg, conn)

    with pytest.raises(NieprawidloweDaneError, match="wykonuje się ręcznie"):
        _dodaj(cfg, conn, numer_faktury="DE-0002", kwota_netto="-1000,00")
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 1


def test_ta_sama_faktura_dwa_razy_to_odmowa(cfg, conn):
    _dodaj(cfg, conn)

    with pytest.raises(NieprawidloweDaneError, match="już w programie"):
        _dodaj(cfg, conn)
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 1


def test_zmiana_prawa_po_zapisie_to_odmowa(cfg, conn):
    wynik = _dodaj(cfg, conn)

    with pytest.raises(NieprawidloweDaneError, match="przy zapisie faktury"):
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="brak"
        )
    assert conn.execute("SELECT k_43 FROM rejestr_vat_zakup").fetchone()[0] == "2300.00"


def test_cli_dostawa_art17_drukuje_k31_k32_i_zapisuje_koszt(cfg, tmp_path, capsys):
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    oznacz_profil_vat(baza)
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DE-0001", "--dostawca", _DOSTAWCA_DE[0], "--kraj", "DE", "--nr-vat", _DOSTAWCA_DE[2],
        "--data-wystawienia", "2026-10-05", "--data-wykonania", "2026-10-05", "--data-zaplaty", "2026-10-20",
        "--waluta", "PLN", "--netto", "10000,00", "--odliczenie", "pelne",
        "--towar-art17", "--stawka", "23", "--oswiadczenie-art17",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 0, wydruk
    assert "K_31/K_32" in wydruk and "2300.00" in wydruk
    assert "rejestr_vat_dostawa_art17" in wydruk
    baza = db.polacz(sciezka_bazy)
    try:
        assert _rzad(baza, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("10000.00", "2300.00")]
    finally:
        baza.close()


def test_cli_dostawa_art17_bez_oswiadczenia_to_odmowa(cfg, tmp_path, capsys):
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    oznacz_profil_vat(baza)
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DE-0002", "--dostawca", _DOSTAWCA_DE[0], "--kraj", "DE", "--nr-vat", _DOSTAWCA_DE[2],
        "--data-wystawienia", "2026-10-05", "--data-wykonania", "2026-10-05", "--data-zaplaty", "2026-10-20",
        "--waluta", "PLN", "--netto", "10000,00", "--odliczenie", "pelne",
        "--towar-art17", "--stawka", "23",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wydruk and "oświadczenie" in wydruk
    assert "Traceback" not in wydruk


def _cli_import_bez_zaplaty(cfg, tmp_path, *dodatkowe: str) -> int:
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    oznacz_profil_vat(baza)
    baza.close()
    return main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DE-USL-1", "--dostawca", _DOSTAWCA_DE[0], "--kraj", "DE", "--nr-vat", _DOSTAWCA_DE[2],
        "--data-wystawienia", "2026-10-05", "--data-wykonania", "2026-10-05",
        "--waluta", "PLN", "--netto", "1000,00", "--odliczenie", "pelne", "--stawka", "23",
        "--potwierdzam-art-28b", *dodatkowe,
    ])


def test_cli_import_uslug_niezaplacona_zapisuje_obowiazek_z_wykonania(cfg, tmp_path, capsys):
    # Ręcznie: usługa wykonana 5.10.2026, netto 1000,00 zł, VAT importu 23 % = 230,00 zł, okres VAT 2026-10.
    kod = _cli_import_bez_zaplaty(cfg, tmp_path, "--niezaplacona")

    assert kod == 0, capsys.readouterr().out
    baza = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert _rzad(baza, "SELECT data_zaplaty, data_obowiazku, podatek_import_pln FROM faktura_zakupu") == [
            (None, "2026-10-05", "230.00")
        ]
    finally:
        baza.close()


def test_cli_import_uslug_bez_wyboru_zaplaty_to_odmowa_bez_zapisu(cfg, tmp_path, capsys):
    # Brak daty zapłaty i brak „--niezaplacona” to odmowa: program nie zgaduje dnia obowiązku VAT.
    kod = _cli_import_bez_zaplaty(cfg, tmp_path)

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wydruk and "--niezaplacona" in wydruk
    assert "Traceback" not in wydruk
    baza = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert _rzad(baza, "SELECT COUNT(*) FROM faktura_zakupu") == [(0,)]
    finally:
        baza.close()


def test_cli_data_zaplaty_z_samych_spacji_to_odmowa_bez_zapisu(cfg, tmp_path, capsys):
    # Same spacje to nie data: bez odcięcia białych znaków przechodziły jako niezapłacona.
    kod = _cli_import_bez_zaplaty(cfg, tmp_path, "--data-zaplaty", "   ")

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wydruk and "--niezaplacona" in wydruk
    assert "Traceback" not in wydruk
    baza = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert _rzad(baza, "SELECT COUNT(*) FROM faktura_zakupu") == [(0,)]
    finally:
        baza.close()


def test_cli_data_zaplaty_z_samych_spacji_nie_koliduje_z_niezaplacona(cfg, tmp_path, capsys):
    # Pusta data (same spacje) razem z flagą to brak wyboru, więc zapis jak przy samym --niezaplacona.
    kod = _cli_import_bez_zaplaty(cfg, tmp_path, "--niezaplacona", "--data-zaplaty", "  ")

    assert kod == 0, capsys.readouterr().out
    baza = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert _rzad(baza, "SELECT data_zaplaty, data_obowiazku FROM faktura_zakupu") == [(None, "2026-10-05")]
    finally:
        baza.close()


def test_towar_art17_pojazd_50_bez_rodzaju_samochodu_odmawia_bez_wiersza(cfg, conn, monkeypatch):
    # Dostawa 10 000 zł netto, VAT 23 % = 2 300 zł. pojazd-50 daje podstawę pojazd_86a, więc bez rodzaju samochodu program
    # odmawia przed zapisem faktury. Z `bez_limitu` połowa VAT (1 150 zł) jest odliczona, a druga połowa wchodzi do kosztu:
    # 10 000 + 1 150 = 11 150 zł.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, odliczenie="pojazd-50")
    assert blad.value.kod == "kpir.pojazd_86a_bez_rodzaju_samochodu"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == 0

    wynik = _dodaj(
        cfg, conn, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="bez_limitu"),
    )
    assert wynik.koszt_pln == Decimal("11150.00")
